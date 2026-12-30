"""Small shared helpers."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone


def utcnow() -> str:
    """ISO-8601 UTC timestamp with millisecond precision and a Z suffix."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def new_token(length: int = 6) -> str:
    return secrets.token_hex(max(1, (length + 1) // 2))[:length].upper()
