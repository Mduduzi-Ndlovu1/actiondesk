"""Runtime configuration read from ACTIONDESK_* environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value: str | None, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    db_path: str = "data/actiondesk.db"
    engine: str = "auto"  # auto | house | ollama
    model: str = "qwen3:4b-instruct"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_timeout: float = 120.0
    max_steps: int = 10
    token_budget: int = 8000
    auto_approve_limit_cents: int = 0
    demo_mode: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        return cls(
            db_path=env.get("ACTIONDESK_DB", "data/actiondesk.db"),
            engine=(env.get("ACTIONDESK_ENGINE", "auto") or "auto").strip().lower(),
            model=env.get("ACTIONDESK_MODEL", "qwen3:4b-instruct"),
            ollama_url=env.get("ACTIONDESK_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            ollama_timeout=_float(env.get("ACTIONDESK_OLLAMA_TIMEOUT"), 120.0),
            max_steps=max(1, _int(env.get("ACTIONDESK_MAX_STEPS"), 10)),
            token_budget=max(10, _int(env.get("ACTIONDESK_TOKEN_BUDGET"), 8000)),
            auto_approve_limit_cents=max(0, _int(env.get("ACTIONDESK_AUTO_APPROVE_LIMIT_CENTS"), 0)),
            demo_mode=_bool(env.get("ACTIONDESK_DEMO_MODE"), False),
        )
