from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router as api_router
from backend.core.config import settings
from backend.db.session import get_db, init_db
from backend.knowledge.store import seed_knowledge_base
from sandbox_app.db import DEFAULT_LOG_PATH, seed_sandbox_data

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with get_db() as db:
        seed_knowledge_base(db)
    seed_sandbox_data(db_path=settings.sandbox_db_path, log_path=DEFAULT_LOG_PATH)
    yield


app = FastAPI(
    title="AegisOps — Autonomous AI Product & Engineering Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(api_router)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index():
    index_path = FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "AegisOps API running. Frontend not mounted yet."}
