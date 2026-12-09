import os
from pathlib import Path

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/bowc_poc"
)
WORKFLOWS_DIR = os.environ.get(
    "WORKFLOWS_DIR", str(Path(__file__).resolve().parent.parent / "workflows")
)
