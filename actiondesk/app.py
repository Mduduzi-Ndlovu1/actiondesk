"""HTTP API + the Night Desk UI for ActionDesk."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .db import Database
from .editors import pick_editor
from .engine import TERMINAL_STATUSES, Engine
from .errors import DeskError
from .ledger import list_ledger
from .policy import POLICY_SECTIONS
from .tools import ToolRegistry

WEB_DIR = Path(__file__).resolve().parent / "web"


class TicketIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)
    slug: str | None = Field(default=None, max_length=80)
    ribbon: Literal["short", "standard", "long"] = "standard"


class ApprovalIn(BaseModel):
    decision: Literal["approve", "spike"]
    approver: str = Field(default="Clerk", max_length=40)
    note: str = Field(default="", max_length=200)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = Database(settings.db_path)
    db.init()
    registry = ToolRegistry(db)
    editor = pick_editor(settings)
    engine = Engine(db, settings, editor, registry=registry)

    app = FastAPI(
        title="ActionDesk — the Night Desk",
        version=__version__,
        description="A tool-using agent with clerk-stamped approvals, token ribbons, a hash-chained ledger and trajectory evals.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.db = db
    app.state.engine = engine
    app.state.editor = editor

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "script-src 'self'; connect-src 'self'; font-src 'self'"
        )
        return response

    @app.exception_handler(DeskError)
    async def desk_error_handler(request: Request, exc: DeskError):
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "engine": engine.editor.name,
            "model": engine.editor.model,
            "version": __version__,
            "demo_mode": settings.demo_mode,
            "auto_approve_limit_cents": settings.auto_approve_limit_cents,
            "max_steps": settings.max_steps,
            "token_budget": settings.token_budget,
        }

    @app.get("/api/tools")
    def tools() -> list[dict]:
        return registry.catalog()

    @app.get("/api/policies")
    def policies() -> list[dict]:
        return [{"source": p["source"], "doc": p["doc"], "title": p["title"], "text": p["text"]} for p in POLICY_SECTIONS]

    # ------------------------------------------------------------------ slips and runs
    @app.get("/api/tickets")
    def list_tickets() -> list[dict]:
        return engine.list_tickets()

    @app.post("/api/tickets", status_code=201)
    def file_ticket(payload: TicketIn) -> dict:
        try:
            return engine.file_ticket(payload.body, slug=payload.slug, ribbon=payload.ribbon)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail={"code": "invalid_ticket", "message": str(exc)}) from exc

    @app.get("/api/tickets/{ticket_id}")
    def get_ticket(ticket_id: str) -> dict:
        ticket = engine.get_ticket(ticket_id)
        run = engine.get_run_detail(ticket["run_id"]) if ticket["run_id"] else None
        return {"ticket": ticket, "run": run}

    @app.post("/api/tickets/{ticket_id}/run")
    def start_ticket(ticket_id: str) -> dict:
        return engine.start_ticket(ticket_id)

    @app.get("/api/runs")
    def list_runs() -> list[dict]:
        return engine.list_runs()

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict:
        return engine.get_run_detail(run_id)

    @app.post("/api/runs/{run_id}/approvals/{approval_id}")
    def decide_approval(run_id: str, approval_id: str, payload: ApprovalIn) -> dict:
        return engine.decide_approval(run_id, approval_id, payload.decision, approver=payload.approver, note=payload.note)

    @app.get("/api/runs/{run_id}/ledger")
    def get_ledger(run_id: str) -> dict:
        return engine.get_ledger(run_id)

    @app.post("/api/runs/{run_id}/ledger/verify")
    def verify_ledger(run_id: str) -> dict:
        return engine.verify_run_ledger(run_id)

    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: str, after: int = 0):
        engine.get_run_detail(run_id)  # 404 before the stream starts when the run is unknown

        def generator():
            last = max(0, after)
            deadline = time.time() + 20.0
            last_waiting = 0.0
            while True:
                with db.session() as conn:
                    entries = list_ledger(conn, run_id, after=last)
                for entry in entries:
                    last = entry["seq"]
                    data = json.dumps({
                        "seq": entry["seq"], "kind": entry["kind"], "payload": entry["payload"],
                        "created_at": entry["created_at"],
                    })
                    yield f"id: {last}\nevent: ledger\ndata: {data}\n\n"
                status = engine.get_run_detail(run_id)["status"]
                if status in TERMINAL_STATUSES and not entries:
                    yield "event: done\ndata: {}\n\n"
                    break
                if status not in TERMINAL_STATUSES and not entries and time.time() - last_waiting > 1.0:
                    last_waiting = time.time()
                    yield f"event: waiting\ndata: {json.dumps({'status': status})}\n\n"
                if time.time() > deadline:
                    yield "event: timeout\ndata: {}\n\n"
                    break
                if not entries:
                    time.sleep(0.05)

        return StreamingResponse(
            generator(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/metrics")
    def metrics() -> dict:
        return engine.metrics()

    @app.post("/api/demo/reset")
    def demo_reset() -> dict:
        if not settings.demo_mode:
            raise HTTPException(status_code=403, detail={"code": "demo_mode_disabled", "message": "demo mode is disabled"})
        engine.reset_demo()
        return {"reset": True}

    # ------------------------------------------------------------------ the Night Desk UI
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    return app


app = create_app()
