"""
main.py — Production-ready entry point.

Works locally (port 8000) and on cloud platforms (Railway, Render)
that inject $PORT at runtime.

Serves:
  GET /          → chat UI (frontend)
  GET /chat-ui   → same
  GET /api/v1/…  → all API endpoints
  GET /docs      → Swagger UI
"""

import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from contextlib import asynccontextmanager

from app.db.database  import engine, Base
from app.api.routes   import router
from app.utils.logger import get_logger

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Healthcare Appointment Agent...")
    Base.metadata.create_all(bind=engine)
    logger.info("Database tables ready")
    try:
        from app.services.reminder_scheduler import start_reminder_scheduler
        start_reminder_scheduler()
    except Exception as e:
        logger.warning("Reminder scheduler failed: %s", e)
    yield
    logger.info("Shutting down...")


app = FastAPI(
    title="Healthcare Appointment Agent",
    version="2.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"],
    allow_headers=["*"], allow_credentials=False
)

app.include_router(router, prefix="/api/v1")

try:
    from app.api.dashboard import dashboard_router
    app.include_router(dashboard_router)
except ImportError:
    pass

# ── Frontend ──────────────────────────────────────────────────────────────
_base = os.path.dirname(os.path.abspath(__file__))
_candidates = [
    os.path.join(_base, "frontend", "index.html"),
    os.path.join(_base, "..", "frontend", "index.html"),
]

def _frontend():
    for p in _candidates:
        if os.path.isfile(p):
            return p
    return None

@app.get("/", include_in_schema=False)
@app.get("/chat-ui", include_in_schema=False)
def serve_ui():
    p = _frontend()
    if not p:
        return HTMLResponse("<h1>Frontend not found</h1>", status_code=404)
    with open(p, encoding="utf-8") as f:
        return HTMLResponse(f.read())

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
