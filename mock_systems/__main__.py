"""Run the three mock client systems.

  python -m mock_systems                 # claims :8101, policy :8102, documents :8103
  python -m mock_systems --host 0.0.0.0  # e.g. inside a container

OpenAPI docs: http://127.0.0.1:8101/docs, :8102/docs, :8103/docs

The `client-systems` service in compose.yaml; an ECS service in AWS until real client systems exist.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os

import uvicorn

SYSTEMS = [("mock_systems.claims_api:app", int(os.environ.get("CLAIMS_API_PORT", 8101))),
           ("mock_systems.policy_api:app", int(os.environ.get("POLICY_API_PORT", 8102))),
           ("mock_systems.documents_api:app", int(os.environ.get("DOCUMENTS_API_PORT", 8103)))]


async def _serve(host: str) -> None:
    """Run the three systems in one process, each on its own port."""
    servers = [uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning")) for app, port in SYSTEMS]
    for (app, port) in SYSTEMS:
        print(f"  {app.split('.')[1].split(':')[0]:14} http://{host}:{port}   (docs: /docs)")
    await asyncio.gather(*(s.serve() for s in servers))


def main() -> None:
    """Parse --host, report how many stored recommendations / decisions were reloaded, and serve."""
    p = argparse.ArgumentParser(prog="mock_systems")
    p.add_argument("--host", default="127.0.0.1")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    print("Mock client systems (synthetic data; dev tokens only):")
    from . import claims_api
    print(f"  reloaded {claims_api.LOADED} stored recommendation(s) from {claims_api.STORE}")
    print(f"  reloaded {claims_api.LOADED_DECISIONS} stored decision(s) from {claims_api.DECISION_STORE}")
    asyncio.run(_serve(a.host))


if __name__ == "__main__":
    main()
