from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

PROFILING_PAYLOAD = {
    "work_category": "residential",
    "ownership_type": "individual",
    "owner_name": "Test Owner",
    "pan_or_gstin": "ABCDE1234F",
    "location": "Patna",
    "plot_area_sqft": 1000,
    "built_up_area_sqft": 800,
    "num_floors": 2,
    "estimated_cost": 5000000,
    "plan_approval_ref": "PA-1",
    "start_date": "2026-01-01",
    "undertaking_accepted": True,
}


def _profile_a_project() -> str:
    """Walks the full maker-checker path: employer submits, assessing officer approves."""
    instance = client.post("/instances", json={"workflow_name": "project_profiling"}).json()
    client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "submit", "payload": PROFILING_PAYLOAD, "actor": "employer"},
    )
    profiled = client.post(
        f"/instances/{instance['id']}/actions", json={"action": "approve", "actor": "assessing_officer"}
    ).json()
    return profiled["payload"]["project_id"]


# --- workflow definition endpoints ------------------------------------------------


def test_list_workflows():
    names = {w["name"] for w in client.get("/workflows").json()}
    assert names == {"project_profiling", "cess_return_filing", "assessment_demand"}


def test_get_workflow_detail():
    defn = client.get("/workflows/project_profiling").json()
    assert defn["initial_stage"] == "DRAFT"
    assert defn["terminal_stages"] == ["PROFILED"]
    submit = next(a for a in defn["actions"] if a["name"] == "submit")
    assert len(submit["required_fields"]) == 12  # 11 project fields + the undertaking


def test_get_workflow_detail_unknown_404():
    assert client.get("/workflows/does_not_exist").status_code == 404


# --- not-found handling ------------------------------------------------------------


def test_create_instance_unknown_workflow_404():
    response = client.post("/instances", json={"workflow_name": "does_not_exist"})
    assert response.status_code == 404


def test_get_instance_unknown_404():
    assert client.get("/instances/999999").status_code == 404


def test_action_on_unknown_instance_404():
    response = client.post("/instances/999999/actions", json={"action": "submit"})
    assert response.status_code == 404


# --- project profiling ---------------------------------------------------------------


def test_profiling_rejects_incomplete_submit():
    instance = client.post("/instances", json={"workflow_name": "project_profiling"}).json()
    assert instance["current_stage"] == "DRAFT"
    assert set(instance["legal_actions"]) == {"submit", "request_correction"}

    rejected = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "submit", "payload": {"work_category": "residential"}},
    ).json()
    assert rejected["current_stage"] == "DRAFT"
    assert rejected["status"] == "needs_correction"
    last = rejected["history"][-1]
    assert last["action_name"] == "request_correction"
    assert last["payload"]["errors"]["owner_name"] == "missing"
    assert "work_category" not in last["payload"]["errors"]


def test_profiling_rejects_wrong_type_and_missing_undertaking():
    instance = client.post("/instances", json={"workflow_name": "project_profiling"}).json()
    bad_payload = {**PROFILING_PAYLOAD, "estimated_cost": "five million", "undertaking_accepted": False}
    rejected = client.post(
        f"/instances/{instance['id']}/actions", json={"action": "submit", "payload": bad_payload}
    ).json()
    assert rejected["status"] == "needs_correction"
    errors = rejected["history"][-1]["payload"]["errors"]
    assert errors["estimated_cost"] == "expected number"
    assert errors["undertaking_accepted"] == "must be true"


def test_profiling_maker_checker_approve_path():
    instance = client.post("/instances", json={"workflow_name": "project_profiling"}).json()

    submitted = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "submit", "payload": PROFILING_PAYLOAD, "actor": "employer"},
    ).json()
    assert submitted["current_stage"] == "SUBMITTED"
    assert submitted["status"] == "active"
    assert set(submitted["legal_actions"]) == {"approve", "reject"}
    assert "project_id" not in submitted["payload"]  # not generated until the checker signs off

    profiled = client.post(
        f"/instances/{instance['id']}/actions", json={"action": "approve", "actor": "assessing_officer"}
    ).json()
    assert profiled["current_stage"] == "PROFILED"
    assert profiled["status"] == "completed"
    assert profiled["legal_actions"] == []
    assert profiled["payload"]["project_id"].startswith("BCP-")
    assert [h["action_name"] for h in profiled["history"]] == ["create", "submit", "approve"]
    assert profiled["history"][-1]["actor"] == "assessing_officer"


def test_profiling_maker_checker_reject_path():
    instance = client.post("/instances", json={"workflow_name": "project_profiling"}).json()
    client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "submit", "payload": PROFILING_PAYLOAD, "actor": "employer"},
    )

    rejected = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "reject", "payload": {"remarks": "plan approval ref invalid"}, "actor": "assessing_officer"},
    ).json()
    assert rejected["current_stage"] == "DRAFT"
    assert rejected["status"] == "active"  # checker rejection, not a validation failure -> not needs_correction
    assert rejected["history"][-1]["payload"]["remarks"] == "plan approval ref invalid"

    # maker can resubmit after a checker rejection
    resubmitted = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "submit", "payload": PROFILING_PAYLOAD, "actor": "employer"},
    ).json()
    assert resubmitted["current_stage"] == "SUBMITTED"


# --- cess return filing -----------------------------------------------------------------


def test_cess_return_filing_end_to_end():
    project_id = _profile_a_project()

    instance = client.post(
        "/instances", json={"workflow_name": "cess_return_filing", "payload": {"project_id": project_id}}
    ).json()

    computed = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "compute", "payload": {"project_id": project_id, "expenditure": 5000000}},
    ).json()
    assert computed["current_stage"] == "COMPUTED"
    assert computed["payload"]["cess_amount"] == 50000.0
    assert computed["payload"]["project_id"] == project_id  # carried over from instance creation

    declared = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "declare", "payload": {"declarant_name": "Test Owner"}},
    ).json()
    assert declared["current_stage"] == "DECLARED"
    assert "arn" in declared["payload"]
    assert declared["payload"]["cess_amount"] == 50000.0  # still present from the earlier action

    scrutiny = client.post(
        f"/instances/{instance['id']}/actions", json={"action": "submit_for_scrutiny"}
    ).json()
    assert scrutiny["current_stage"] == "IN_SCRUTINY"
    assert scrutiny["status"] == "completed"
    assert len(scrutiny["history"]) == 4  # create, compute, declare, submit_for_scrutiny


def test_cess_return_filing_applies_exclusions():
    instance = client.post("/instances", json={"workflow_name": "cess_return_filing"}).json()
    computed = client.post(
        f"/instances/{instance['id']}/actions",
        json={"action": "compute", "payload": {"project_id": "BCP-x", "expenditure": 1000000, "exclusions": 200000}},
    ).json()
    assert computed["payload"]["cess_amount"] == 8000.0  # (1,000,000 - 200,000) * 1%


# --- assessment & demand -------------------------------------------------------------------


def _walk(instance_id, actions):
    state = None
    for action in actions:
        state = client.post(f"/instances/{instance_id}/actions", json={"action": action}).json()
    return state


def test_assessment_demand_direct_serve_path():
    instance = client.post("/instances", json={"workflow_name": "assessment_demand"}).json()
    actions = [
        "issue_notice",
        "record_reply",
        "hold_hearing",
        "record_findings",
        "draft_order",
        "serve_order",
        "raise_demand",
        "mark_overdue",
    ]
    final = _walk(instance["id"], actions)
    assert final["current_stage"] == "OVERDUE"
    assert final["status"] == "completed"
    assert len(final["history"]) == len(actions) + 1  # +1 for the initial "create" row


def test_assessment_demand_board_approval_path():
    instance = client.post("/instances", json={"workflow_name": "assessment_demand"}).json()
    actions = [
        "issue_notice",
        "record_reply",
        "hold_hearing",
        "record_findings",
        "draft_order",
        "approve_order",
        "serve_order",
        "raise_demand",
        "mark_overdue",
    ]
    final = _walk(instance["id"], actions)
    assert final["current_stage"] == "OVERDUE"
    assert final["status"] == "completed"


# --- illegal transitions -----------------------------------------------------------------


def test_illegal_transition_returns_409_with_legal_actions():
    instance = client.post("/instances", json={"workflow_name": "cess_return_filing"}).json()
    response = client.post(f"/instances/{instance['id']}/actions", json={"action": "declare"})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["legal_actions"] == ["compute"]


def test_completed_instance_rejects_further_actions():
    instance = client.post("/instances", json={"workflow_name": "cess_return_filing"}).json()
    client.post(f"/instances/{instance['id']}/actions", json={"action": "compute", "payload": {"expenditure": 100}})
    client.post(f"/instances/{instance['id']}/actions", json={"action": "declare"})
    client.post(f"/instances/{instance['id']}/actions", json={"action": "submit_for_scrutiny"})
    response = client.post(f"/instances/{instance['id']}/actions", json={"action": "compute"})
    assert response.status_code == 409
