from datetime import datetime, timezone


class WorkflowRejection(Exception):
    def __init__(self, alternate_action: str, errors: dict):
        self.alternate_action = alternate_action
        self.errors = errors


def validate_profiling_submit(action_def, payload):
    errors = {}
    for f in action_def.required_fields:
        v = payload.get(f.name)
        if v in (None, ""):
            errors[f.name] = "missing"
        elif f.type == "number" and not isinstance(v, (int, float)):
            errors[f.name] = "expected number"
        elif f.type == "str" and not isinstance(v, str):
            errors[f.name] = "expected string"
    if errors:
        raise WorkflowRejection("request_correction", errors)
    return payload


def assign_project_id(instance_payload, instance_id, payload):
    merged = {**instance_payload, **payload}
    merged["project_id"] = f"BCP-{datetime.now(timezone.utc).year}-{instance_id:06d}"
    return merged


def lock_cess(instance_payload, instance_id, payload):
    cess_amount = round(max(payload["expenditure"] - payload.get("exclusions", 0), 0) * 0.01, 2)
    return {**instance_payload, **payload, "cess_amount": cess_amount, "cess_locked": True}


def generate_arn(instance_payload, instance_id, payload):
    merged = {**instance_payload, **payload}
    merged["arn"] = f"ARN{instance_id:08d}{datetime.now(timezone.utc):%Y%m%d}"
    return merged


# pre-hooks: (action_def, payload) -> payload, or raise WorkflowRejection. Run before the
# transition; never touch instance state.
PRE_HOOKS = {("project_profiling", "submit"): validate_profiling_submit}

# post-hooks: (instance_payload, instance_id, payload) -> new instance_payload. Run only on a
# successful transition; the engine persists their return value as the instance's new payload.
POST_HOOKS = {
    ("project_profiling", "submit"): assign_project_id,
    ("cess_return_filing", "compute"): lock_cess,
    ("cess_return_filing", "declare"): generate_arn,
}
