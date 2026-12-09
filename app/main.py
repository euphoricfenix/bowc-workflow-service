from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.config import WORKFLOWS_DIR
from app.db import init_schema
from app.engine import registry


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_schema()
    registry.load(WORKFLOWS_DIR)
    yield


app = FastAPI(title="BOWC Workflow Service", lifespan=lifespan)
app.include_router(router)
