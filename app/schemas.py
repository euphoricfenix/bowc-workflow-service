from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RequiredFieldOut(BaseModel):
    name: str
    type: str


class ActionOut(BaseModel):
    name: str
    from_stage: str
    to_stage: str
    required_fields: list[RequiredFieldOut]


class WorkflowSummaryOut(BaseModel):
    name: str
    initial_stage: str
    stages: list[str]
    terminal_stages: list[str]


class WorkflowDetailOut(WorkflowSummaryOut):
    actions: list[ActionOut]


class HistoryOut(BaseModel):
    id: int
    action_name: str
    from_stage: str | None
    to_stage: str
    payload: dict
    actor: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InstanceOut(BaseModel):
    id: int
    workflow_name: str
    current_stage: str
    status: str
    payload: dict
    created_at: datetime
    updated_at: datetime | None
    legal_actions: list[str] = []

    model_config = ConfigDict(from_attributes=True)


class InstanceDetailOut(InstanceOut):
    history: list[HistoryOut]


class CreateInstanceIn(BaseModel):
    workflow_name: str
    payload: dict = {}


class PerformActionIn(BaseModel):
    action: str
    payload: dict = {}
    actor: str | None = None
