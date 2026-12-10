# BOWC Workflow Service

A dynamic workflow engine for the Bihar BOCW (Building & Other Construction Workers) cess
platform POC. It drives multiple named workflows as a **generic, config-driven state
machine**: you send a workflow name plus whatever JSON data a stage needs, and the service
validates the transition, applies it, and persists both the instance's current state and a
full audit log of every action taken.

Adding a new workflow means writing a new JSON file in `workflows/` — not new engine code.

## Why this exists

The platform's full scope (12 roles, 13 end-to-end workflows — project onboarding, cess
return filing, site inspection, assessment & demand, recovery, appeals, etc.) is described in
a separate demo frontend. This service is the backend piece that will eventually run all of
those workflows. This first pass proves the engine works end-to-end on three of them:

- **Project Profiling** — maker-checker: an employer submits a project registration, an
  assessing officer approves (generating the project ID/report) or rejects it back.
- **Cess Return Filing** — an employer's return: compute the cess, declare it, send it to scrutiny.
- **Assessment & Demand** — an assessing officer's case: notice → hearing → findings → order → demand.

## How it works

```
workflows/*.json          one file per workflow: its stages, actions, and
                           legal (from_stage, action) -> to_stage transitions
        |
        v
app/engine.py              WorkflowRegistry loads the JSON into a graph at
                           startup; apply_action() is the one function every
                           workflow's transitions run through
        |
        v
app/hooks.py                the only workflow-specific code: a few small
                           functions keyed by (workflow_name, action_name)
                           for validation / ID assignment / cess calculation
        |
        v
Postgres (raw SQL,          workflow_instances: current state
no ORM, via psycopg2)       workflow_history:   every transition, ever
```

There is no ORM here deliberately — `app/db.py` hands out plain `psycopg2` connections from a
small pool, and `app/engine.py` runs plain parameterized SQL (`app/schema.sql` is the entire
schema: two tables, two indexes).

### Workflow definition format

```json
{
  "name": "project_profiling",
  "initial_stage": "DRAFT",
  "stages": ["DRAFT", "PROFILED"],
  "terminal_stages": ["PROFILED"],
  "actions": [
    {
      "name": "submit",
      "from_stage": "DRAFT",
      "to_stage": "PROFILED",
      "required_fields": [{"name": "work_category", "type": "str"}]
    }
  ]
}
```

- An action is only legal from the `from_stage` it's declared under. The same action `name`
  can appear twice with different `from_stage`s (see `assessment_demand.json`'s `serve_order`,
  which runs from either `ORDER_DRAFTED` or `BOARD_APPROVED` — Board approval is optional).
- `required_fields` is a flat, shallow presence/type check (`str`, `number`, or `bool`). It's
  only actually enforced where a hook consults it — see below.

### Hooks: where the real logic lives

The generic engine doesn't know anything about cess rates or project IDs. A handful of small
hook functions in `app/hooks.py` do:

| Hook | Workflow / action | What it does |
|---|---|---|
| `validate_profiling_submit` | `project_profiling` / `submit` | checks all 12 required fields (11 project fields + the undertaking); on failure, raises a rejection that redirects to `request_correction` instead of returning a bare error |
| `merge_payload` | `project_profiling` / `submit` | carries the maker's submitted data onto the instance (no report yet — that's the checker's job) |
| `generate_profiling_report` | `project_profiling` / `approve` | the checker's sign-off: assigns `BCP-<year>-<id>` and this is what actually produces the project record |
| `lock_cess` | `cess_return_filing` / `compute` | computes `(expenditure - exclusions) * 1%` |
| `generate_arn` | `cess_return_filing` / `declare` | assigns an ARN |

A rejection is itself a tracked transition, not an HTTP error: submitting an incomplete
Project Profiling form returns `200`, the instance stays in `DRAFT`, `status` becomes
`needs_correction`, and the history gets a `request_correction` row listing exactly which
fields were missing, the wrong type, or (for `undertaking_accepted`) not accepted.

### Project Profiling is maker-checker

Per the SoW: the employer (maker) fills the form and gives an explicit undertaking that the
information is correct; the project record is only generated once an assessing officer
(checker) signs off.

```
DRAFT --submit (employer)--> SUBMITTED --approve (assessing officer)--> PROFILED
  ^                              |
  |__________ reject (assessing officer) ___________|
```

`submit`'s `required_fields` includes `undertaking_accepted` (`type: "bool"`, must be
literally `true`) alongside the 11 project fields. `approve` is where `project_id` actually
gets assigned — not at `submit` — matching "report will be generated once the checker
validates/signs off." `reject` sends it back to `DRAFT` for the employer to fix and resubmit;
any `remarks` the checker sends land in that history row.

## Setup

Requires Python 3.10+ (uses `X | None` / `list[str]` syntax) and a running Postgres.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

createdb bowc_poc   # or point DATABASE_URL at an existing instance
export DATABASE_URL=postgresql://<user>@localhost:5432/bowc_poc   # see .env.example

uvicorn app.main:app --reload
```

Tables are created automatically on startup from `app/schema.sql` (idempotent `CREATE TABLE
IF NOT EXISTS`) — no migration tool, no manual setup step beyond `createdb`. Swap in a real
migration tool only once this schema needs to survive changes with real data in it.

Open `http://localhost:8000/docs` for interactive Swagger UI.

## API

| Method & path | What it does |
|---|---|
| `GET /workflows` | list available workflow definitions |
| `GET /workflows/{name}` | one workflow's full stage/action graph |
| `POST /instances` | start a new instance: `{"workflow_name": "...", "payload": {...}}` |
| `GET /instances/{id}` | current state + full history |
| `POST /instances/{id}/actions` | `{"action": "...", "payload": {...}, "actor": "..."}` |

- Unknown workflow or instance → `404`.
- Action not legal from the instance's current stage → `409`, with `legal_actions` in the
  body so the caller knows what it could have done instead.

### Walking a workflow end to end (curl)

```bash
# 1. Employer (maker) registers a project
curl -s -X POST localhost:8000/instances -H 'content-type: application/json' \
  -d '{"workflow_name":"project_profiling"}'
# -> {"id": 1, "current_stage": "DRAFT", ...}

curl -s -X POST localhost:8000/instances/1/actions -H 'content-type: application/json' -d '{
  "actor": "employer",
  "action": "submit",
  "payload": {
    "work_category": "residential", "ownership_type": "individual", "owner_name": "X",
    "pan_or_gstin": "ABCDE1234F", "location": "Patna", "plot_area_sqft": 1000,
    "built_up_area_sqft": 800, "num_floors": 2, "estimated_cost": 5000000,
    "plan_approval_ref": "PA-1", "start_date": "2026-01-01", "undertaking_accepted": true
  }
}'
# -> current_stage: "SUBMITTED", legal_actions: ["approve", "reject"]

# 1b. Assessing officer (checker) signs off
curl -s -X POST localhost:8000/instances/1/actions -H 'content-type: application/json' \
  -d '{"actor":"assessing_officer","action":"approve"}'
# -> current_stage: "PROFILED", payload.project_id: "BCP-2026-000001"

# 2. File a cess return against that project
curl -s -X POST localhost:8000/instances -H 'content-type: application/json' \
  -d '{"workflow_name":"cess_return_filing","payload":{"project_id":"BCP-2026-000001"}}'
# -> {"id": 2, ...}

curl -s -X POST localhost:8000/instances/2/actions -H 'content-type: application/json' \
  -d '{"action":"compute","payload":{"project_id":"BCP-2026-000001","expenditure":5000000}}'
# -> current_stage: "COMPUTED", payload.cess_amount: 50000.0

curl -s -X POST localhost:8000/instances/2/actions -H 'content-type: application/json' \
  -d '{"action":"declare","payload":{"declarant_name":"X"}}'
# -> current_stage: "DECLARED", payload.arn set

curl -s -X POST localhost:8000/instances/2/actions -H 'content-type: application/json' \
  -d '{"action":"submit_for_scrutiny"}'
# -> current_stage: "IN_SCRUTINY", status: "completed"
```

There's no foreign key between `workflow_instances` rows — chaining workflows (Profiling's
`project_id` into Cess Return Filing's initial payload, say) is a convention a caller follows,
not something the engine enforces. The engine itself stays ignorant of what `project_id`
means; it's just a key a couple of hooks happen to read and write.

## Adding a new workflow

1. Write `workflows/<name>.json`: stages, terminal stages, and actions with their
   `from_stage`/`to_stage`.
2. If any action needs real side effects (a calculation, an ID, validation with a rejection
   path), add a small function to `app/hooks.py` and register it in `PRE_HOOKS`/`POST_HOOKS`
   keyed by `(workflow_name, action_name)`. Most actions need none.
3. Restart the service — the registry loads every `*.json` in `workflows/` at startup.

No other code changes required.

## Testing

```bash
createdb bowc_poc_test
export DATABASE_URL=postgresql://<user>@localhost:5432/bowc_poc_test
pytest tests/ -v
```

`tests/conftest.py` truncates both tables before every test, so the suite is repeatable
without manual cleanup. Coverage: workflow-definition endpoints, 404s on unknown
workflows/instances, Project Profiling's reject-on-missing-fields/wrong-types/missing-
undertaking path plus both maker-checker branches (checker approves → `PROFILED`, checker
rejects → back to `DRAFT` with remarks, then resubmit), Cess Return Filing end to end
(including the exclusions calculation), Assessment & Demand on both the direct-serve and
Board-approval paths, and illegal-transition handling (`409` + `legal_actions`, including on
an already-completed instance).

A real Postgres is required for tests too — the `payload` columns are `JSONB`, which SQLite
doesn't support, so there's no in-memory fallback.

## Known POC limitations

- No auth, no roles — this service tracks workflow state only. Wiring it to real users/roles
  and a Project/BCP entity model is deliberately out of scope for this pass.
- Only 3 of the demo's 13 workflows are implemented so far (Inspection, Recovery, Appeals,
  Government Works, Data Intelligence, Revenue Monitoring, and Admin are not yet built).
- `app/schema.sql` runs on every startup via `CREATE TABLE IF NOT EXISTS` — fine for a
  disposable POC schema; move to a real migration tool before this holds data that needs to
  survive a schema change.
