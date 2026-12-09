"""
Requires a real Postgres reachable via DATABASE_URL (JSONB columns rule out
SQLite). Point it at a scratch database before running, e.g.:

    DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bowc_poc_test pytest tests/
"""

import pytest

from app.config import WORKFLOWS_DIR
from app.db import init_schema, pool
from app.engine import registry

init_schema()
registry.load(WORKFLOWS_DIR)


@pytest.fixture(autouse=True)
def clean_tables():
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE workflow_history, workflow_instances RESTART IDENTITY CASCADE")
        conn.commit()
    finally:
        pool.putconn(conn)
    yield
