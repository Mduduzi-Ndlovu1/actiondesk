"""Run the Night Desk: ``python -m actiondesk [--host 127.0.0.1] [--port 8030]``."""
from __future__ import annotations

import argparse
import os


def main() -> None:
    parser = argparse.ArgumentParser(prog="actiondesk", description="Run ActionDesk — the Night Desk")
    parser.add_argument("--host", default=os.environ.get("ACTIONDESK_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ACTIONDESK_PORT", "8030")))
    args = parser.parse_args()
    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
