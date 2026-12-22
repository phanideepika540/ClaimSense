"""python -m claimsense.boundary_service [--port 8200] [--host 127.0.0.1]

Starts the data access boundary as its own service (the `boundary` service in compose.yaml; an ECS service in
M4). Reads CLAIMSENSE_BACKEND and the three client-system URLs; the claimsense container needs neither.
Source: DECISIONS.md 2026-12-03 "separate data access boundary service"; architecture.md "Box by box".
"""
from __future__ import annotations

import argparse
import logging

import uvicorn

from .server import create_app


def main() -> None:
    """Parse host / port and serve the boundary service with uvicorn."""
    p = argparse.ArgumentParser(prog="claimsense.boundary_service")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8200)
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    print(f"ClaimSense boundary service: http://{a.host}:{a.port}/docs")
    uvicorn.run(create_app(), host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
