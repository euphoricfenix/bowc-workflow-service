import json
from dataclasses import dataclass, field
from pathlib import Path

from psycopg2.extras import Json

from app.hooks import POST_HOOKS, PRE_HOOKS, WorkflowRejection


class UnknownWorkflow(Exception):
    def __init__(self, workflow_name: str):
        self.workflow_name = workflow_name


class InstanceNotFound(Exception):
    def __init__(self, instance_id: int):
        self.instance_id = instance_id


class IllegalTransition(Exception):
    def __init__(self, current_stage: str, action_name: str, legal_actions: list[str]):
        self.current_stage = current_stage
        self.action_name = action_name
        self.legal_actions = legal_actions


@dataclass
class RequiredField:
    name: str
    type: str


@dataclass
class ActionDef:
    name: str
    from_stage: str
    to_stage: str
    required_fields: list[RequiredField] = field(default_factory=list)


@dataclass
class WorkflowDef:
    name: str
    initial_stage: str
    stages: list[str]
    terminal_stages: list[str]
    actions: list[ActionDef]
    graph: dict = field(default_factory=dict)  # from_stage -> {action_name: ActionDef}


def _load_workflow(path: Path) -> WorkflowDef:
    raw = json.loads(path.read_text())
    actions = [
        ActionDef(
            name=a["name"],
            from_stage=a["from_stage"],
            to_stage=a["to_stage"],
            required_fields=[RequiredField(**f) for f in a.get("required_fields", [])],
        )
        for a in raw["actions"]
    ]
    graph: dict[str, dict[str, ActionDef]] = {}
    for a in actions:
        graph.setdefault(a.from_stage, {})[a.name] = a
    return WorkflowDef(
        name=raw["name"],
        initial_stage=raw["initial_stage"],
        stages=raw["stages"],
        terminal_stages=raw["terminal_stages"],
        actions=actions,
        graph=graph,
    )


class WorkflowRegistry:
    def __init__(self):
        self._workflows: dict[str, WorkflowDef] = {}

    def load(self, directory: str):
        self._workflows = {
            defn.name: defn
            for defn in (_load_workflow(p) for p in sorted(Path(directory).glob("*.json")))
        }

    def all(self) -> list[WorkflowDef]:
        return list(self._workflows.values())

    def get(self, workflow_name: str) -> WorkflowDef:
        try:
            return self._workflows[workflow_name]
        except KeyError:
            raise UnknownWorkflow(workflow_name)


registry = WorkflowRegistry()


def legal_action(defn: WorkflowDef, stage: str, action_name: str) -> ActionDef | None:
    return defn.graph.get(stage, {}).get(action_name)


def legal_actions(defn: WorkflowDef, stage: str) -> list[str]:
    return list(defn.graph.get(stage, {}).keys())


# --- persistence (raw SQL via psycopg2; no ORM) ---------------------------------


def create_instance(conn, workflow_name: str, initial_stage: str, payload: dict) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO workflow_instances (workflow_name, current_stage, status, payload)
            VALUES (%s, %s, 'active', %s)
            RETURNING *
            """,
            (workflow_name, initial_stage, Json(payload)),
        )
        instance = cur.fetchone()
        cur.execute(
            """
            INSERT INTO workflow_history (instance_id, action_name, from_stage, to_stage, payload)
            VALUES (%s, 'create', NULL, %s, %s)
            """,
            (instance["id"], initial_stage, Json(payload)),
        )
    conn.commit()
    return instance


def fetch_instance(conn, instance_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM workflow_instances WHERE id = %s", (instance_id,))
        instance = cur.fetchone()
    if instance is None:
        raise InstanceNotFound(instance_id)
    return instance


def fetch_history(conn, instance_id: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM workflow_history WHERE instance_id = %s ORDER BY id", (instance_id,)
        )
        return cur.fetchall()


def apply_action(conn, instance: dict, defn: WorkflowDef, action_name: str, payload: dict, actor: str | None):
    action_def = legal_action(defn, instance["current_stage"], action_name)
    if action_def is None:
        raise IllegalTransition(instance["current_stage"], action_name, legal_actions(defn, instance["current_stage"]))

    from_stage = instance["current_stage"]
    effective_action, to_stage, recorded_payload = action_name, action_def.to_stage, dict(payload)
    instance_payload = instance["payload"]

    pre = PRE_HOOKS.get((defn.name, action_name))
    if pre:
        try:
            recorded_payload = pre(action_def, payload)
        except WorkflowRejection as rej:
            alt = legal_action(defn, from_stage, rej.alternate_action)
            effective_action, to_stage = rej.alternate_action, alt.to_stage
            recorded_payload = {**payload, "errors": rej.errors}

    status = (
        "needs_correction"
        if effective_action != action_name
        else "completed" if to_stage in defn.terminal_stages else "active"
    )

    if effective_action == action_name:
        post = POST_HOOKS.get((defn.name, action_name))
        if post:
            instance_payload = post(instance_payload, instance["id"], recorded_payload)
            recorded_payload = instance_payload

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE workflow_instances
            SET current_stage = %s, status = %s, payload = %s, updated_at = now()
            WHERE id = %s
            RETURNING *
            """,
            (to_stage, status, Json(instance_payload), instance["id"]),
        )
        updated_instance = cur.fetchone()
        cur.execute(
            """
            INSERT INTO workflow_history (instance_id, action_name, from_stage, to_stage, payload, actor)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (instance["id"], effective_action, from_stage, to_stage, Json(recorded_payload), actor),
        )
        history_row = cur.fetchone()
    conn.commit()
    return updated_instance, history_row
