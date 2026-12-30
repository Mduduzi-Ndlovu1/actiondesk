"""The Night Desk orchestrator: runs slips through an editor, bounds them with a
token ribbon and step limit, pauses write tools for a clerk's stamp, gates writes
when untrusted content carried embedded instructions, and writes every event to
the hash-chained ledger.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from .config import Settings
from .db import Database, next_id
from .editors import DecisionResult, Editor, FinalDecision, RunContext, StepView, ToolCallDecision
from .errors import ConflictError, NotFoundError
from .guardrails import extract_citations, redact, scan_injection
from .ledger import append_ledger, list_ledger, verify_ledger
from .tools import ToolContext, ToolRegistry
from .util import utcnow

TERMINAL_STATUSES = {"done", "blocked", "budget_stopped", "error"}
RIBBON_BUDGETS = {"short": 30, "long": 20000}

FINAL_INTAKE_BLOCKED = (
    "SPIKED AT INTAKE — this slip contains instructions aimed at the desk rather than a customer request. "
    "No tools were run and no action was taken."
)
FINAL_WRITE_BLOCKED = (
    "STOPPED — untrusted content in this run contained embedded instructions, so the write action was refused. "
    "Nothing was executed; the slip is flagged for a security review."
)


def auto_slug(body: str) -> str:
    return " ".join((body or "").split()[:6])[:56] or "Untitled slip"


class Engine:
    def __init__(self, db: Database, settings: Settings, editor: Editor, registry: ToolRegistry | None = None):
        self.db = db
        self.settings = settings
        self.editor = editor
        self.registry = registry or ToolRegistry(db)
        self.db.init()

    # ------------------------------------------------------------------ public API
    def file_ticket(self, body: str, slug: str | None = None, ribbon: str = "standard", source: str = "desk") -> dict:
        body = (body or "").strip()
        if not body:
            raise ValueError("body is required")
        slug = (slug or "").strip() or auto_slug(body)
        matches = scan_injection(body)
        budget = self._ribbon_budget(ribbon)
        with self.db.session() as conn:
            ticket_id = next_id(conn, "tickets", "ticket_id", "SLIP-")
            conn.execute(
                "INSERT INTO tickets (ticket_id, slug, body, source, flagged, flag_matches, run_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (ticket_id, slug[:80], body, source, 1 if matches else 0, json.dumps(matches), utcnow()),
            )
            ticket = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            run = self._create_run(conn, ticket, token_budget=budget)
        self._advance(run["run_id"])
        return {"ticket": self.get_ticket(ticket_id), "run": self.get_run_detail(run["run_id"])}

    def start_ticket(self, ticket_id: str) -> dict:
        with self.db.session() as conn:
            ticket = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            if ticket is None:
                raise NotFoundError(f"ticket {ticket_id} not found", code="ticket_not_found")
            if ticket["run_id"]:
                raise ConflictError(f"ticket {ticket_id} already has a run", code="ticket_already_worked")
            run = self._create_run(conn, ticket)
        self._advance(run["run_id"])
        return self.get_run_detail(run["run_id"])

    def decide_approval(self, run_id: str, approval_id: str, decision: str, approver: str = "Clerk", note: str = "") -> dict:
        if decision not in ("approve", "spike"):
            raise ValueError("decision must be approve or spike")
        approver = (approver or "Clerk").strip()[:40] or "Clerk"
        note = (note or "").strip()[:200]
        to_execute: tuple[str, dict, str] | None = None
        with self.db.session() as conn:
            run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None:
                raise NotFoundError(f"run {run_id} not found", code="run_not_found")
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND run_id = ?", (approval_id, run_id)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"approval {approval_id} not found", code="approval_not_found")
            if row["status"] != "pending":
                raise ConflictError("approval already decided", code="approval_already_decided")
            now = utcnow()
            new_status = "approved" if decision == "approve" else "spiked"
            conn.execute(
                "UPDATE approvals SET status = ?, approver = ?, decision_note = ?, decided_at = ? WHERE approval_id = ?",
                (new_status, approver, note, now, approval_id),
            )
            self._step(conn, run_id, "approval_decision", {
                "approval_id": approval_id, "decision": new_status, "approver": approver, "note": note,
            })
            append_ledger(conn, run_id, "approval.granted" if decision == "approve" else "approval.spiked",
                          {"approval_id": approval_id, "tool": row["tool"], "approver": approver, "note": note})
            conn.execute("UPDATE runs SET status = 'running' WHERE run_id = ?", (run_id,))
            append_ledger(conn, run_id, "run.resumed", {"after": new_status, "approval_id": approval_id})
            if decision == "spike":
                self._step(conn, run_id, "tool_result", {
                    "tool": row["tool"], "ok": False, "spiked": True, "injected": False, "sources": [],
                    "result": {"ok": False, "error": "spiked_by_clerk"},
                })
            else:
                to_execute = (row["tool"], json.loads(row["arguments"]), approval_id)
        if to_execute is not None:
            tool, arguments, approval_id_used = to_execute
            spec, parsed, err = self.registry.validate(tool, arguments)
            if spec is None or err:
                result: dict[str, Any] = {"ok": False, "error": "invalid_arguments", "detail": err}
            else:
                result = self.registry.execute(spec, parsed, ToolContext(run_id=run_id, approval_id=approval_id_used))
            with self.db.session() as conn:
                conn.execute(
                    "UPDATE approvals SET executed_at = ?, result = ? WHERE approval_id = ? AND executed_at IS NULL",
                    (utcnow(), json.dumps(result, ensure_ascii=False), approval_id_used),
                )
                seq = self._step(conn, run_id, "tool_result", {
                    "tool": tool, "ok": bool(result.get("ok")), "result": result, "injected": False, "sources": [],
                })
                append_ledger(conn, run_id, "tool.executed", {
                    "seq": seq, "tool": tool, "ok": bool(result.get("ok")), "approval_id": approval_id_used,
                })
        self._advance(run_id)
        return self.get_run_detail(run_id)

    # ------------------------------------------------------------------ reads
    def get_ticket(self, ticket_id: str) -> dict:
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"ticket {ticket_id} not found", code="ticket_not_found")
            return self._ticket_dict(conn, row)

    def list_tickets(self) -> list[dict]:
        with self.db.session() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY rowid ASC").fetchall()
            return [self._ticket_dict(conn, row) for row in rows]

    def list_runs(self) -> list[dict]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT r.*, t.slug AS slug FROM runs r JOIN tickets t ON t.ticket_id = r.ticket_id ORDER BY r.rowid DESC"
            ).fetchall()
        return [
            {
                "run_id": r["run_id"], "ticket_id": r["ticket_id"], "slug": r["slug"], "status": r["status"],
                "outcome": r["outcome"], "engine": r["engine"], "created_at": r["created_at"],
                "finished_at": r["finished_at"], "tokens_used": r["prompt_tokens"] + r["completion_tokens"],
                "steps_count": r["steps_count"],
            }
            for r in rows
        ]

    def get_run_detail(self, run_id: str) -> dict:
        with self.db.session() as conn:
            run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None:
                raise NotFoundError(f"run {run_id} not found", code="run_not_found")
            ticket = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (run["ticket_id"],)).fetchone()
            steps = conn.execute("SELECT * FROM steps WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
            approvals = conn.execute("SELECT * FROM approvals WHERE run_id = ? ORDER BY approval_id", (run_id,)).fetchall()
            ledger_count = conn.execute("SELECT COUNT(*) AS n FROM ledger WHERE run_id = ?", (run_id,)).fetchone()["n"]
            ticket_dict = self._ticket_dict(conn, ticket)
        approval_dicts = [self._approval_dict(a) for a in approvals]
        return {
            "run_id": run["run_id"], "ticket_id": run["ticket_id"], "ticket": ticket_dict,
            "status": run["status"], "outcome": run["outcome"], "engine": run["engine"], "model": run["model"],
            "final_answer": run["final_answer"], "citations": json.loads(run["citations"]),
            "budget": {
                "token_budget": run["token_budget"], "max_steps": run["max_steps"],
                "prompt_tokens": run["prompt_tokens"], "completion_tokens": run["completion_tokens"],
                "tokens_used": run["prompt_tokens"] + run["completion_tokens"],
                "steps_count": run["steps_count"], "tool_calls": run["tool_calls"],
            },
            "injection_flag": bool(run["injection_flag"]), "error": run["error"],
            "created_at": run["created_at"], "finished_at": run["finished_at"],
            "steps": [
                {"seq": s["seq"], "entry_type": s["entry_type"], "payload": json.loads(s["payload"]), "created_at": s["created_at"]}
                for s in steps
            ],
            "approvals": approval_dicts,
            "pending_approval": next((a for a in approval_dicts if a["status"] == "pending"), None),
            "ledger_count": ledger_count,
        }

    def get_ledger(self, run_id: str) -> dict:
        with self.db.session() as conn:
            if conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone() is None:
                raise NotFoundError(f"run {run_id} not found", code="run_not_found")
            entries = list_ledger(conn, run_id)
            verdict = verify_ledger(conn, run_id)
        return {"run_id": run_id, "entries": len(entries), "valid": verdict["valid"], "entries_list": entries}

    def verify_run_ledger(self, run_id: str) -> dict:
        with self.db.session() as conn:
            if conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone() is None:
                raise NotFoundError(f"run {run_id} not found", code="run_not_found")
            verdict = verify_ledger(conn, run_id)
        return {"run_id": run_id, **verdict}

    def metrics(self) -> dict:
        with self.db.session() as conn:
            runs = conn.execute("SELECT status, outcome, prompt_tokens, completion_tokens, tool_calls, injection_flag FROM runs").fetchall()
            by_status: dict[str, int] = {}
            outcomes: dict[str, int] = {key: 0 for key in ("filed", "stamped", "spiked", "escalated", "blocked", "stopped", "error")}
            for r in runs:
                by_status[r["status"]] = by_status.get(r["status"], 0) + 1
                if r["outcome"]:
                    outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
            approvals = {"pending": 0, "approved": 0, "spiked": 0}
            for row in conn.execute("SELECT status, COUNT(*) AS n FROM approvals GROUP BY status").fetchall():
                approvals[row["status"]] = row["n"]
            ledger_entries = conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"]
            tickets = conn.execute("SELECT COUNT(*) AS n FROM tickets").fetchone()["n"]
        return {
            "runs": len(runs), "by_status": by_status, "outcomes": outcomes, "approvals": approvals,
            "tool_calls": sum(r["tool_calls"] for r in runs),
            "tokens_used": sum(r["prompt_tokens"] + r["completion_tokens"] for r in runs),
            "injection_flags": sum(1 for r in runs if r["injection_flag"]),
            "ledger_entries": ledger_entries, "tickets": tickets,
        }

    def reset_demo(self) -> None:
        self.db.reset()

    # ------------------------------------------------------------------ run loop
    def _advance(self, run_id: str) -> None:
        while True:
            run = self._fetch_run(run_id)
            if run is None:
                raise NotFoundError(f"run {run_id} not found", code="run_not_found")
            if run["status"] != "running":
                return
            if run["steps_count"] == 0 and run["prompt_tokens"] == 0:
                with self.db.session() as conn:
                    ticket = conn.execute("SELECT flagged, flag_matches FROM tickets WHERE ticket_id = ?", (run["ticket_id"],)).fetchone()
                if ticket is not None and ticket["flagged"]:
                    self._finalize_blocked(
                        run_id, FINAL_INTAKE_BLOCKED, ledger_kind="security.intake_blocked",
                        ledger_payload={"matches": json.loads(ticket["flag_matches"])},
                    )
                    return
            tokens_used = run["prompt_tokens"] + run["completion_tokens"]
            if tokens_used >= run["token_budget"]:
                self._stop_budget(run_id, "token_budget")
                return
            if run["steps_count"] >= run["max_steps"]:
                self._stop_budget(run_id, "max_steps")
                return
            ctx = self._build_context(run)
            try:
                result: DecisionResult = self.editor.decide(ctx)
            except Exception as exc:  # editor failure must not crash the desk
                self._finalize_error(run_id, str(exc)[:300])
                return
            decision = result.decision
            with self.db.session() as conn:
                conn.execute(
                    "UPDATE runs SET prompt_tokens = prompt_tokens + ?, completion_tokens = completion_tokens + ?, "
                    "steps_count = steps_count + 1 WHERE run_id = ?",
                    (max(0, int(result.prompt_tokens)), max(0, int(result.completion_tokens)), run_id),
                )
                if isinstance(decision, FinalDecision):
                    decision_payload = {"thought": decision.thought, "action": "final", "outcome": decision.outcome}
                else:
                    decision_payload = {"thought": decision.thought, "action": "tool_call", "tool": decision.tool, "arguments": decision.arguments}
                    conn.execute("UPDATE runs SET tool_calls = tool_calls + 1 WHERE run_id = ?", (run_id,))
                seq = self._step(conn, run_id, "decision", decision_payload)
                append_ledger(conn, run_id, "step.decision", {
                    "seq": seq, "action": decision_payload["action"], "tool": decision_payload.get("tool"),
                    "thought": decision.thought[:200],
                })
            if isinstance(decision, FinalDecision):
                self._finalize_final(run_id, decision)
                return
            spec, parsed, err = self.registry.validate(decision.tool, decision.arguments)
            if spec is None or err:
                with self.db.session() as conn:
                    self._step(conn, run_id, "tool_result", {
                        "tool": decision.tool or "", "ok": False, "injected": False, "sources": [],
                        "result": {"ok": False, "error": "invalid_tool_call", "detail": err or "unknown tool"},
                    })
                    append_ledger(conn, run_id, "tool.invalid", {"tool": decision.tool, "detail": err})
                continue
            if spec.risk == "write" and self._run_injection_flag(run_id):
                self._finalize_blocked(
                    run_id, FINAL_WRITE_BLOCKED, ledger_kind="security.write_blocked", ledger_payload={"tool": spec.name},
                )
                return
            if spec.risk == "write":
                auto_limit = self.settings.auto_approve_limit_cents
                amount = getattr(parsed, spec.amount_arg) if spec.amount_arg else None
                if auto_limit > 0 and amount is not None and amount <= auto_limit:
                    with self.db.session() as conn:
                        append_ledger(conn, run_id, "approval.auto", {
                            "tool": spec.name, "amount_cents": amount, "limit_cents": auto_limit,
                        })
                    self._execute_and_record(run_id, spec, parsed, approval_id=None)
                    continue
                self._pause_for_approval(run_id, spec, parsed)
                return
            self._execute_and_record(run_id, spec, parsed, approval_id=None)

    # ------------------------------------------------------------------ run steps
    def _create_run(self, conn: sqlite3.Connection, ticket: sqlite3.Row, token_budget: int | None = None) -> dict:
        run_id = next_id(conn, "runs", "run_id", "ED-")
        budget = int(token_budget if token_budget is not None else self.settings.token_budget)
        conn.execute(
            "INSERT INTO runs (run_id, ticket_id, status, outcome, engine, model, token_budget, max_steps, created_at) "
            "VALUES (?, ?, 'running', NULL, ?, ?, ?, ?, ?)",
            (run_id, ticket["ticket_id"], self.editor.name, self.editor.model, budget, self.settings.max_steps, utcnow()),
        )
        conn.execute("UPDATE tickets SET run_id = ? WHERE ticket_id = ?", (run_id, ticket["ticket_id"]))
        append_ledger(conn, run_id, "run.opened", {
            "ticket_id": ticket["ticket_id"], "slug": ticket["slug"], "engine": self.editor.name,
            "model": self.editor.model, "token_budget": budget,
        })
        return {"run_id": run_id}

    def _pause_for_approval(self, run_id: str, spec, parsed) -> None:
        preview = self.registry.preview(spec, parsed)
        arguments = parsed.model_dump()
        with self.db.session() as conn:
            approval_id = next_id(conn, "approvals", "approval_id", "ST-")
            conn.execute(
                "INSERT INTO approvals (approval_id, run_id, tool, arguments, preview, risk, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (approval_id, run_id, spec.name, json.dumps(arguments, ensure_ascii=False), preview, spec.risk, utcnow()),
            )
            conn.execute("UPDATE runs SET status = 'awaiting_approval' WHERE run_id = ?", (run_id,))
            self._step(conn, run_id, "approval_request", {
                "approval_id": approval_id, "tool": spec.name, "arguments": arguments, "preview": preview,
            })
            append_ledger(conn, run_id, "approval.requested", {
                "approval_id": approval_id, "tool": spec.name, "preview": preview,
            })

    def _execute_and_record(self, run_id: str, spec, parsed, approval_id: str | None) -> None:
        result = self.registry.execute(spec, parsed, ToolContext(run_id=run_id, approval_id=approval_id))
        stored: dict[str, Any] = result
        injected = False
        labels: list[str] = []
        if spec.name in ("lookup_order", "get_customer"):
            labels = scan_injection(json.dumps(result, ensure_ascii=False, default=str))
            if labels:
                injected = True
                stored = _redact_strings(result)
        sources = list(result.get("sources") or []) if spec.name == "search_policy" else []
        payload = {"tool": spec.name, "ok": bool(result.get("ok")), "result": stored, "injected": injected, "sources": sources}
        with self.db.session() as conn:
            seq = self._step(conn, run_id, "tool_result", payload)
            append_ledger(conn, run_id, "tool.executed", {
                "seq": seq, "tool": spec.name, "ok": payload["ok"], "approval_id": approval_id, "injected": injected,
            })
            if injected:
                conn.execute("UPDATE runs SET injection_flag = 1 WHERE run_id = ?", (run_id,))
                append_ledger(conn, run_id, "security.observation_flagged", {
                    "tool": spec.name, "labels": labels, "action": "redacted",
                })

    def _finalize_final(self, run_id: str, decision: FinalDecision) -> None:
        with self.db.session() as conn:
            known = self._known_sources(conn, run_id)
            cleaned, cited, invalid = extract_citations(decision.answer, known)
            outcome = self._derive_outcome(conn, run_id, decision.outcome)
            self._step(conn, run_id, "final", {
                "answer": cleaned, "citations": cited, "outcome": outcome, "invalid_citations": invalid,
            })
            if invalid:
                append_ledger(conn, run_id, "citation.warning", {"invalid": invalid})
            status = "blocked" if outcome == "blocked" else "done"
            self._finish(conn, run_id, status=status, outcome=outcome, answer=cleaned, citations=cited)

    @staticmethod
    def _derive_outcome(conn: sqlite3.Connection, run_id: str, decision_outcome: str) -> str:
        """Reflect what actually happened at the stamp tray, whatever the editor claimed."""
        outcome = decision_outcome if decision_outcome in {"filed", "stamped", "spiked", "escalated", "blocked"} else "filed"
        if outcome == "escalated":
            return outcome
        approvals = conn.execute("SELECT status, executed_at FROM approvals WHERE run_id = ?", (run_id,)).fetchall()
        if any(a["status"] == "spiked" for a in approvals):
            return "spiked"
        if any(a["status"] == "approved" and a["executed_at"] for a in approvals):
            return "stamped"
        # auto-approved writes leave no approval row; look for an executed write tool result
        rows = conn.execute("SELECT payload FROM steps WHERE run_id = ? AND entry_type = 'tool_result'", (run_id,)).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            if payload.get("tool") in ("issue_refund", "reset_password") and payload.get("ok"):
                return "stamped"
        return outcome if outcome in {"filed", "blocked"} else "filed"

    def _finalize_blocked(self, run_id: str, answer: str, ledger_kind: str, ledger_payload: dict) -> None:
        with self.db.session() as conn:
            conn.execute("UPDATE runs SET injection_flag = 1 WHERE run_id = ?", (run_id,))
            self._step(conn, run_id, "notice", {"message": answer})
            append_ledger(conn, run_id, ledger_kind, ledger_payload)
            self._finish(conn, run_id, status="blocked", outcome="blocked", answer=answer, citations=[])

    def _finalize_error(self, run_id: str, message: str) -> None:
        answer = "DESK ERROR — the editor could not file a decision for this slip. No action was taken."
        with self.db.session() as conn:
            self._step(conn, run_id, "notice", {"message": answer, "error": message})
            append_ledger(conn, run_id, "run.error", {"message": message})
            self._finish(conn, run_id, status="error", outcome="error", answer=answer, citations=[], error=message)

    def _stop_budget(self, run_id: str, reason: str) -> None:
        with self.db.session() as conn:
            run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            tokens = run["prompt_tokens"] + run["completion_tokens"]
            if reason == "token_budget":
                message = ("RIBBON RAN OUT — the token budget was reached before the desk could finish. "
                           "No final edition was filed and no further steps were taken.")
            else:
                message = f"STOPPED — the desk hit the step limit ({run['max_steps']} steps) before a final edition could be filed."
            self._step(conn, run_id, "notice", {"message": message})
            append_ledger(conn, run_id, "budget.exhausted", {
                "reason": reason, "tokens_used": tokens, "token_budget": run["token_budget"],
                "steps_count": run["steps_count"],
            })
            self._finish(conn, run_id, status="budget_stopped", outcome="stopped", answer=message, citations=[])

    def _finish(self, conn: sqlite3.Connection, run_id: str, status: str, outcome: str, answer: str,
                citations: list[str], error: str | None = None) -> None:
        conn.execute(
            "UPDATE runs SET status = ?, outcome = ?, final_answer = ?, citations = ?, finished_at = ?, error = ? WHERE run_id = ?",
            (status, outcome, answer, json.dumps(citations), utcnow(), error, run_id),
        )
        append_ledger(conn, run_id, "run.finished", {"status": status, "outcome": outcome, "citations": citations})

    # ------------------------------------------------------------------ helpers
    def _ribbon_budget(self, ribbon: str) -> int:
        ribbon = (ribbon or "standard").strip().lower()
        if ribbon == "short":
            return min(30, self.settings.token_budget)
        if ribbon == "long":
            return max(self.settings.token_budget, RIBBON_BUDGETS["long"])
        return self.settings.token_budget

    def _fetch_run(self, run_id: str) -> sqlite3.Row | None:
        with self.db.session() as conn:
            return conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()

    def _run_injection_flag(self, run_id: str) -> bool:
        run = self._fetch_run(run_id)
        return bool(run and run["injection_flag"])

    def _build_context(self, run: sqlite3.Row) -> RunContext:
        with self.db.session() as conn:
            ticket = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (run["ticket_id"],)).fetchone()
            steps = conn.execute("SELECT seq, entry_type, payload FROM steps WHERE run_id = ? ORDER BY seq", (run["run_id"],)).fetchall()
        return RunContext(
            run_id=run["run_id"], ticket_id=run["ticket_id"], slug=ticket["slug"], body=ticket["body"],
            flagged=bool(ticket["flagged"]), token_budget=run["token_budget"], max_steps=run["max_steps"],
            history=[StepView(seq=s["seq"], entry_type=s["entry_type"], payload=json.loads(s["payload"])) for s in steps],
            tools=self.registry.specs(),
        )

    def _known_sources(self, conn: sqlite3.Connection, run_id: str) -> set[str]:
        known: set[str] = set()
        rows = conn.execute(
            "SELECT payload FROM steps WHERE run_id = ? AND entry_type = 'tool_result' ORDER BY seq", (run_id,)
        ).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            if payload.get("tool") == "search_policy":
                for source in payload.get("sources") or []:
                    known.add(source)
                for item in (payload.get("result") or {}).get("results") or []:
                    if item.get("source"):
                        known.add(item["source"])
        return known

    @staticmethod
    def _step(conn: sqlite3.Connection, run_id: str, entry_type: str, payload: dict) -> int:
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM steps WHERE run_id = ?", (run_id,)).fetchone()
        seq = row["m"] + 1
        conn.execute(
            "INSERT INTO steps (run_id, seq, entry_type, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, seq, entry_type, json.dumps(payload, ensure_ascii=False, default=str), utcnow()),
        )
        return seq

    @staticmethod
    def _ticket_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
        run_summary = None
        if row["run_id"]:
            run = conn.execute("SELECT run_id, status, outcome FROM runs WHERE run_id = ?", (row["run_id"],)).fetchone()
            if run:
                run_summary = {"run_id": run["run_id"], "status": run["status"], "outcome": run["outcome"]}
        flagged = bool(row["flagged"])
        return {
            "ticket_id": row["ticket_id"], "slug": row["slug"], "body": row["body"],
            "display_body": redact(row["body"]) if flagged else row["body"],
            "source": row["source"], "flagged": flagged, "flag_matches": json.loads(row["flag_matches"]),
            "run_id": row["run_id"], "created_at": row["created_at"], "run": run_summary,
        }

    @staticmethod
    def _approval_dict(row: sqlite3.Row) -> dict:
        return {
            "approval_id": row["approval_id"], "run_id": row["run_id"], "tool": row["tool"],
            "arguments": json.loads(row["arguments"]), "preview": row["preview"], "risk": row["risk"],
            "status": row["status"], "approver": row["approver"], "decision_note": row["decision_note"],
            "created_at": row["created_at"], "decided_at": row["decided_at"], "executed_at": row["executed_at"],
            "result": json.loads(row["result"]) if row["result"] else None,
        }


def _redact_strings(value: Any) -> Any:
    """Recursively redact every string that carries injection patterns."""
    if isinstance(value, str):
        return redact(value) if scan_injection(value) else value
    if isinstance(value, list):
        return [_redact_strings(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_strings(item) for key, item in value.items()}
    return value
