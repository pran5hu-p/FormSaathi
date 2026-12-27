from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api.auth import router as auth_router
from app.api.forms import router as forms_router
from app.api.vault import router as vault_router
from app.config import ALLOWED_ORIGINS
from app.graph.workflow import close_form_workflow, init_form_workflow
from app.services.db import close_db, init_db
from app.services.sarvam import close_sarvam_client, init_sarvam_client


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    await init_form_workflow()
    await init_sarvam_client()
    try:
        yield
    finally:
        await close_sarvam_client()
        await close_form_workflow()
        await close_db()


app = FastAPI(
    title="FormSathi API",
    description="Voice-first HITL form-filling backend (Phase 1: PDF & Image forms).",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(forms_router)
app.include_router(vault_router)


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    """Service liveness endpoint."""
    return HealthResponse(status="ok")


@app.get("/api/health", response_model=HealthResponse, tags=["system"])
async def api_health() -> HealthResponse:
    """Deployment liveness endpoint."""
    return HealthResponse(status="ok")
