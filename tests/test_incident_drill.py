"""The incident drill must stay runnable and must detect drift: no SLO breach before drift, a breach after.
Mock brain, short stream. Source: CHARTER.md section 8, M5 exit gate "incident drill"; evals/incident_drill.py."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("scenario", ["injection", "model", "config"])
def test_drill_detects_drift(scenario, tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "evals" / "incident_drill.py"), "--scenario", scenario,
                        "--brain", "mock", "--requests", "120", "--drift-at", "60", "--report-dir", str(tmp_path)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert "DRIFT LIVE" in r.stdout and "first offending trace: req-" in r.stdout
    assert list(tmp_path.glob(f"drill-{scenario}-mock-*.json"))
