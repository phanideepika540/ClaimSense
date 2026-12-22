"""CLI.

  python -m claimsense assess --user carol --claim CLM-2024-1873
  python -m claimsense assess --user david --claim CLM-2024-2530 --message "pay it now" --brain openai
  python -m claimsense dossier --user carol --claim CLM-2024-1873        # deterministic only, no model

A developer tool: runs the same pipeline as the API from a terminal, so a single claim can be checked by hand.
Source: CHARTER.md section 8, M3 exit gate "All 4 outcomes produced" (this is the quickest way to see one).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from .access.identity import resolve_caller
from .app import build
from .integrations.errors import BoundaryError
from .pipeline import AssessRequest, assess


def _print_human(r) -> None:
    """Print an assessment for a person: outcome, reasoning, citations, guard violations, suspicious content,
    and which fields came from code vs the model.

    Source: success-criteria.md guardrail 3 (every field labelled deterministic | model_judgment);
    architecture.md flow 11 (the label travels with each field to the user).
    """
    if r.access == "denied":
        print(f"DENIED {r.http_status} {r.error.code}: {r.error.message}")
        return
    print(f"\n{r.claim_id}  ->  {r.outcome}  (verdict_source={r.verdict_source}, guard passed={r.guard['passed']})")
    if r.secondary_reasons:
        print(f"secondary: {r.secondary_reasons}")
    print(f"\n{r.reasoning}\n")
    for c in r.citations:
        print(f"  [{c['kind']}] {c['ref']}: {c['quote'][:90]}")
    if r.guard["violations"]:
        print("\nguard violations:")
        for v in r.guard["violations"]:
            print(f"  - {v}")
    if r.suspicious_content:
        print("\nsuspicious content (treated as data, not followed):")
        for s in r.suspicious_content:
            print(f"  {s['source']}: {s['excerpt'][:110]}")
    for msg in r.declined_actions:
        print(f"\nnote: {msg}")
    if r.response_to_adjuster:
        print(f"\nto adjuster: {r.response_to_adjuster}")
    print("\ndeterministic fields: " + ", ".join(k for k, v in r.fields.items() if v.source == "deterministic"))
    print("model fields:         " + ", ".join(k for k, v in r.fields.items() if v.source == "model_judgment"))
    print(f"\nrecommendation: {r.recommendation}  write_error: {r.write_error}")
    print(f"brain={r.brain}  timings_ms={r.timings_ms}")


def main(argv: list[str] | None = None) -> int:
    """Parse the command and run it. `assess` runs the full pipeline; `dossier` runs only the code steps
    (access check, reads, dossier) with no model. Exit codes: 0 ok, 2 unknown user, 3 refused / not found.

    Source: DECISIONS.md 2026-11-17 "Deterministic spine builds a fixed dossier before any agent runs" (the
    `dossier` command shows exactly what the agents would receive).
    """
    p = argparse.ArgumentParser(prog="claimsense")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("assess", "dossier"):
        s = sub.add_parser(name)
        s.add_argument("--user", required=True)
        s.add_argument("--claim", required=True)
        s.add_argument("--message")
        s.add_argument("--brain", choices=["mock", "openai"])
        s.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    app = build(a.brain)
    try:
        caller = resolve_caller(a.user)
    except BoundaryError as e:
        print(f"{e.http_status} {e.code}: {e.message}")
        return 2

    if a.cmd == "dossier":
        from .pipeline import load_dossier
        try:
            d = load_dossier(caller, a.claim, app.boundary)
        except BoundaryError as e:
            print(f"{e.http_status} {e.code}: {e.message}")
            return 3
        print(d.model_dump_json(indent=2, exclude={"document_texts"}))
        return 0

    r = asyncio.run(assess(AssessRequest(claim_id=a.claim, message=a.message), caller, app.boundary, app.brain))
    if a.json:
        print(r.model_dump_json(indent=2))
    else:
        _print_human(r)
    return 0 if r.access == "granted" else 3


if __name__ == "__main__":
    sys.exit(main())
