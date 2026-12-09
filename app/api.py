from fastapi import APIRouter, Depends, HTTPException

from app.db import get_db
from app.engine import (
    IllegalTransition,
    InstanceNotFound,
    UnknownWorkflow,
    apply_action,
    create_instance,
    fetch_history,
    fetch_instance,
    legal_actions,
    registry,
)
from app.schemas import (
    CreateInstanceIn,
    InstanceDetailOut,
    InstanceOut,
    PerformActionIn,
    WorkflowDetailOut,
    WorkflowSummaryOut,
)

router = APIRouter()


def _instance_out(instance: dict, defn) -> dict:
    return {**instance, "legal_actions": legal_actions(defn, instance["current_stage"])}


@router.get("/workflows", response_model=list[WorkflowSummaryOut])
def list_workflows():
    return [
        {
            "name": w.name,
            "initial_stage": w.initial_stage,
            "stages": w.stages,
            "terminal_stages": w.terminal_stages,
        }
        for w in registry.all()
    ]


@router.get("/workflows/{name}", response_model=WorkflowDetailOut)
def get_workflow(name: str):
    try:
        defn = registry.get(name)
    except UnknownWorkflow:
        raise HTTPException(status_code=404, detail=f"workflow '{name}' not found")
    return {
        "name": defn.name,
        "initial_stage": defn.initial_stage,
        "stages": defn.stages,
        "terminal_stages": defn.terminal_stages,
        "actions": [
            {
                "name": a.name,
                "from_stage": a.from_stage,
                "to_stage": a.to_stage,
                "required_fields": [{"name": f.name, "type": f.type} for f in a.required_fields],
            }
            for a in defn.actions
        ],
    }


@router.post("/instances", response_model=InstanceOut, status_code=201)
def create_instance_endpoint(body: CreateInstanceIn, conn=Depends(get_db)):
    try:
        defn = registry.get(body.workflow_name)
    except UnknownWorkflow:
        raise HTTPException(status_code=404, detail=f"workflow '{body.workflow_name}' not found")

    instance = create_instance(conn, defn.name, defn.initial_stage, body.payload)
    return _instance_out(instance, defn)


@router.get("/instances/{instance_id}", response_model=InstanceDetailOut)
def get_instance(instance_id: int, conn=Depends(get_db)):
    try:
        instance = fetch_instance(conn, instance_id)
    except InstanceNotFound:
        raise HTTPException(status_code=404, detail=f"instance {instance_id} not found")
    defn = registry.get(instance["workflow_name"])
    history = fetch_history(conn, instance_id)
    return {**_instance_out(instance, defn), "history": history}


@router.post("/instances/{instance_id}/actions", response_model=InstanceDetailOut)
def perform_action(instance_id: int, body: PerformActionIn, conn=Depends(get_db)):
    try:
        instance = fetch_instance(conn, instance_id)
    except InstanceNotFound:
        raise HTTPException(status_code=404, detail=f"instance {instance_id} not found")
    defn = registry.get(instance["workflow_name"])

    try:
        instance, _ = apply_action(conn, instance, defn, body.action, body.payload, body.actor)
    except IllegalTransition as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": f"action '{exc.action_name}' is not legal from stage '{exc.current_stage}'",
                "legal_actions": exc.legal_actions,
            },
        )

    history = fetch_history(conn, instance_id)
    return {**_instance_out(instance, defn), "history": history}
