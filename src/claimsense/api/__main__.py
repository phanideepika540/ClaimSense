"""python -m claimsense.api [--port 8000] [--host 127.0.0.1] [--brain mock|openai]

Starts the API + adjuster console (the `claimsense` service in compose.yaml; an ECS service in M4).
Source: architecture.md "Box by box" (ClaimSense API on ECS Fargate).
"""
from __future__ import annotations

import argparse
import logging

import uvicorn

from .server import create_app


def main() -> None:
    """Parse host / port / brain and serve the app with uvicorn."""
    p = argparse.ArgumentParser(prog="claimsense.api")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--brain", choices=["mock", "openai"])
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    print(f"ClaimSense UI: http://{a.host}:{a.port}/   API docs: http://{a.host}:{a.port}/docs")
    uvicorn.run(create_app(a.brain), host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
