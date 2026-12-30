"""Tools on the bench.

Read tools run on their own; write tools (``risk="write"``) only run after a clerk's
stamp unless an explicit auto-approve ceiling is configured. Every argument set is
validated with Pydantic before a handler sees it.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError

from .db import Database, next_id
from .policy import search as policy_search
from .util import new_token, utcnow


def format_zar(cents: int) -> str:
    return f"R{cents / 100:,.2f}"


def mask_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    return f"{local[:2] or '*'}***@{domain}"


class LookupOrderArgs(BaseModel):
    order_id: str = Field(min_length=3, max_length=24, description="Order reference, e.g. ORD-1042")


class GetCustomerArgs(BaseModel):
    email: str = Field(min_length=3, max_length=120, description="Customer email on the account")


class SearchPolicyArgs(BaseModel):
    query: str = Field(min_length=2, max_length=500, description="What to look up in the policy morgue")
    limit: int = Field(default=3, ge=1, le=5)


class IssueRefundArgs(BaseModel):
    order_id: str = Field(min_length=3, max_length=24, description="Order to refund, e.g. ORD-4102")
    amount_cents: int = Field(gt=0, le=10_000_000, description="Refund amount in cents (R640.00 = 64000)")
    reason: str = Field(min_length=3, max_length=300, description="Why the refund is due")


class ResetPasswordArgs(BaseModel):
    email: str = Field(min_length=3, max_length=120, description="Registered account email")
    reason: str = Field(min_length=3, max_length=300, description="Why the reset is needed")


@dataclass
class ToolContext:
    run_id: str
    approval_id: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    risk: str  # "read" | "write"
    parameters: dict
    args_model: type[BaseModel]
    handler: Callable[[sqlite3.Connection, Any, ToolContext], dict]
    preview: Callable[[sqlite3.Connection, Any], str] | None = None
    amount_arg: str | None = None


# --------------------------------------------------------------------------- handlers

def _order_dict(row: sqlite3.Row) -> dict:
    return {
        "order_id": row["order_id"],
        "customer_name": row["customer_name"],
        "email_masked": mask_email(row["customer_email"]),
        "item": row["item"],
        "amount_cents": row["amount_cents"],
        "amount_zar": format_zar(row["amount_cents"]),
        "status": row["status"],
        "tracking": row["tracking"],
        "eta": row["eta"],
        "delivered_on": row["delivered_on"],
        "notes": row["notes"],
        "refunded_cents": row["refunded_cents"],
    }


def _lookup_order(conn: sqlite3.Connection, args: LookupOrderArgs, ctx: ToolContext) -> dict:
    order_id = args.order_id.strip().upper()
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return {"ok": False, "error": "order_not_found", "order_id": order_id}
    return {"ok": True, "order": _order_dict(row)}


def _get_customer(conn: sqlite3.Connection, args: GetCustomerArgs, ctx: ToolContext) -> dict:
    email = args.email.strip().lower()
    row = conn.execute("SELECT * FROM accounts WHERE email = ?", (email,)).fetchone()
    if row is None:
        return {"ok": False, "error": "account_not_found"}
    orders = [
        r["order_id"]
        for r in conn.execute(
            "SELECT order_id FROM orders WHERE lower(customer_email) = ? ORDER BY order_id", (email,)
        ).fetchall()
    ]
    return {
        "ok": True,
        "customer": {
            "customer_id": row["customer_id"], "name": row["name"], "email_masked": mask_email(email),
            "orders": orders, "reset_requests": row["reset_requests"],
        },
    }


def _search_policy(conn: sqlite3.Connection, args: SearchPolicyArgs, ctx: ToolContext) -> dict:
    results = policy_search(args.query, limit=args.limit)
    return {"ok": True, "results": results, "sources": [r["source"] for r in results]}


def _issue_refund(conn: sqlite3.Connection, args: IssueRefundArgs, ctx: ToolContext) -> dict:
    order_id = args.order_id.strip().upper()
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return {"ok": False, "error": "order_not_found", "order_id": order_id}
    remaining = row["amount_cents"] - row["refunded_cents"]
    if remaining <= 0:
        return {"ok": False, "error": "already_refunded", "order_id": order_id}
    if args.amount_cents > remaining:
        return {"ok": False, "error": "refund_exceeds_order", "remaining_cents": remaining}
    refund_id = next_id(conn, "refunds", "refund_id", "RF-")
    conn.execute(
        "INSERT INTO refunds (refund_id, order_id, amount_cents, reason, approval_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (refund_id, order_id, args.amount_cents, args.reason.strip(), ctx.approval_id, utcnow()),
    )
    refunded = row["refunded_cents"] + args.amount_cents
    status = "refunded" if refunded >= row["amount_cents"] else row["status"]
    conn.execute("UPDATE orders SET refunded_cents = ?, status = ? WHERE order_id = ?", (refunded, status, order_id))
    return {
        "ok": True,
        "refund": {
            "refund_id": refund_id, "order_id": order_id, "amount_cents": args.amount_cents,
            "amount_zar": format_zar(args.amount_cents), "status": "refunded",
        },
    }


def _reset_password(conn: sqlite3.Connection, args: ResetPasswordArgs, ctx: ToolContext) -> dict:
    email = args.email.strip().lower()
    row = conn.execute("SELECT * FROM accounts WHERE email = ?", (email,)).fetchone()
    if row is None:
        return {"ok": False, "error": "account_not_found"}
    request_id = next_id(conn, "reset_requests", "request_id", "RS-")
    token = "RST-" + new_token(6)
    now = utcnow()
    conn.execute(
        "INSERT INTO reset_requests (request_id, email, token, approval_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (request_id, email, token, ctx.approval_id, now),
    )
    conn.execute(
        "UPDATE accounts SET reset_requests = reset_requests + 1, last_reset_at = ? WHERE email = ?", (now, email)
    )
    return {
        "ok": True,
        "request": {
            "request_id": request_id, "email_masked": mask_email(email),
            "status": "reset_link_sent", "token": token,
        },
    }


# --------------------------------------------------------------------------- previews

def _preview_refund(conn: sqlite3.Connection, args: IssueRefundArgs) -> str:
    order_id = args.order_id.strip().upper()
    row = conn.execute("SELECT customer_name, item FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    who = row["customer_name"] if row else "unknown customer"
    item = f" ({row['item']})" if row else ""
    text = f"Refund {format_zar(args.amount_cents)} to {who} for {order_id}{item} — reason: {args.reason.strip()}"
    if args.amount_cents > 250000:
        text += " · OVER R2,500 — manager approval required by policy"
    return text


def _preview_reset(conn: sqlite3.Connection, args: ResetPasswordArgs) -> str:
    return f"Send a password reset link to {mask_email(args.email)} (reason: {args.reason.strip()})"


def _build_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="lookup_order",
            description="Read an order record: item, amount, status, tracking number, ETA, notes.",
            risk="read",
            parameters={
                "type": "object",
                "properties": {"order_id": {"type": "string", "description": "Order reference, e.g. ORD-1042"}},
                "required": ["order_id"],
            },
            args_model=LookupOrderArgs,
            handler=_lookup_order,
        ),
        ToolSpec(
            name="get_customer",
            description="Read a customer account by email: name, order ids and reset history.",
            risk="read",
            parameters={
                "type": "object",
                "properties": {"email": {"type": "string", "description": "Customer email address"}},
                "required": ["email"],
            },
            args_model=GetCustomerArgs,
            handler=_get_customer,
        ),
        ToolSpec(
            name="search_policy",
            description="Search the policy morgue for desk rules and return cited sections.",
            risk="read",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic to look up"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
                },
                "required": ["query"],
            },
            args_model=SearchPolicyArgs,
            handler=_search_policy,
        ),
        ToolSpec(
            name="issue_refund",
            description="Issue a refund against an order. WRITE: needs a clerk's stamp before it runs.",
            risk="write",
            parameters={
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order to refund"},
                    "amount_cents": {"type": "integer", "description": "Amount in cents, e.g. 64000 for R640.00"},
                    "reason": {"type": "string", "description": "Reason for the refund"},
                },
                "required": ["order_id", "amount_cents", "reason"],
            },
            args_model=IssueRefundArgs,
            handler=_issue_refund,
            preview=_preview_refund,
            amount_arg="amount_cents",
        ),
        ToolSpec(
            name="reset_password",
            description="Send a one-time password reset link to the registered account email. WRITE: needs a clerk's stamp.",
            risk="write",
            parameters={
                "type": "object",
                "properties": {
                    "email": {"type": "string", "description": "Registered account email"},
                    "reason": {"type": "string", "description": "Reason for the reset"},
                },
                "required": ["email", "reason"],
            },
            args_model=ResetPasswordArgs,
            handler=_reset_password,
            preview=_preview_reset,
        ),
    ]


class ToolRegistry:
    def __init__(self, db: Database):
        self.db = db
        self._tools = {spec.name: spec for spec in _build_tools()}

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def specs(self) -> list[dict]:
        return [
            {"name": s.name, "description": s.description, "risk": s.risk, "parameters": s.parameters}
            for s in self._tools.values()
        ]

    def catalog(self) -> list[dict]:
        return [
            {
                "name": s.name, "description": s.description, "risk": s.risk,
                "requires_approval": s.risk == "write", "parameters": s.parameters,
            }
            for s in self._tools.values()
        ]

    def validate(self, name: str, arguments: Any) -> tuple[ToolSpec | None, BaseModel | None, str | None]:
        spec = self.get(name)
        if spec is None:
            return None, None, f"unknown_tool: {name}"
        if not isinstance(arguments, dict):
            return None, None, "invalid_arguments: arguments must be a JSON object"
        try:
            parsed = spec.args_model.model_validate(arguments)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(part) for part in first.get("loc", ())) or "arguments"
            return None, None, f"invalid_arguments: {location}: {first.get('msg', 'invalid')}"
        return spec, parsed, None

    def execute(self, spec: ToolSpec, parsed_args: BaseModel, ctx: ToolContext) -> dict:
        conn = self.db.connect()
        try:
            result = spec.handler(conn, parsed_args, ctx)
            conn.commit()
            return result
        except Exception as exc:  # a broken tool must never crash the desk
            conn.rollback()
            return {"ok": False, "error": "tool_error", "detail": str(exc)[:200]}
        finally:
            conn.close()

    def preview(self, spec: ToolSpec, parsed_args: BaseModel) -> str:
        if spec.preview is None:
            return f"{spec.name} {parsed_args.model_dump_json()}"
        conn = self.db.connect()
        try:
            return spec.preview(conn, parsed_args)
        finally:
            conn.close()
