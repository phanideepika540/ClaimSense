"""Assessment metrics for CloudWatch, written as Embedded Metric Format (EMF) log lines.

On AWS (CLAIMSENSE_METRICS=emf) each assessment prints one JSON line to stdout. The awslogs driver ships it to the
claimsense log group, and CloudWatch turns it into metrics in namespace ClaimSense, dimension Service=claimsense,
with no agent and no extra API call:
  AssessLatencyMs  end-to-end pipeline time, request in -> recommendation written (success-criteria.md #2)
  Assessments      1 per assessment
  GuardFallbacks   1 when the answer is the labelled deterministic fallback ROUTE, else 0 (risk-register.md #2)
The same line keeps request_id, claim_id, outcome, verdict_source, guard_passed and brain as plain fields, so Logs
Insights can find the first slow or fallback run and join it to the audit table by request_id. No user names, no
claim content. Locally (the default, off) nothing is printed.
"""
from __future__ import annotations

import json
import sys
import time

from .config import SETTINGS

NAMESPACE = "ClaimSense"
SERVICE = "claimsense"


def assessment_record(*, request_id: str, claim_id: str, outcome: str, verdict_source: str, guard_passed: bool,
                      brain: str, latency_ms: int, now_ms: int | None = None) -> dict:
    """The EMF document for one assessment (pure: no I/O)."""
    return {
        "_aws": {
            "Timestamp": now_ms if now_ms is not None else int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": NAMESPACE,
                "Dimensions": [["Service"]],
                "Metrics": [
                    {"Name": "AssessLatencyMs", "Unit": "Milliseconds"},
                    {"Name": "Assessments", "Unit": "Count"},
                    {"Name": "GuardFallbacks", "Unit": "Count"},
                ],
            }],
        },
        "Service": SERVICE,
        "AssessLatencyMs": latency_ms,
        "Assessments": 1,
        "GuardFallbacks": 1 if verdict_source == "deterministic_fallback" else 0,
        "event": "assessed",
        "request_id": request_id,
        "claim_id": claim_id,
        "outcome": outcome,
        "verdict_source": verdict_source,
        "guard_passed": guard_passed,
        "brain": brain,
    }


def emit_assessment(**fields) -> None:
    """Print the EMF line when CLAIMSENSE_METRICS=emf; otherwise do nothing. Never raises into the pipeline."""
    if SETTINGS.metrics != "emf":
        return
    try:
        sys.stdout.write(json.dumps(assessment_record(**fields), separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except Exception:                                   # a metrics hiccup must not fail an assessment
        pass
