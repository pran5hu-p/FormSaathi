from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api.forms import router as forms_router
from app.api.vault import router as vault_router
from app.graph.workflow import close_form_workflow, init_form_workflow

load_dotenv()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_form_workflow()
    try:
        yield
    finally:
        await close_form_workflow()


app = FastAPI(
    title="FormSathi API",
    description="Voice-first HITL form-filling backend (Phase 1: PDF & Image forms).",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(forms_router)
app.include_router(vault_router)


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    """Service liveness endpoint."""
    return HealthResponse(status="ok")
