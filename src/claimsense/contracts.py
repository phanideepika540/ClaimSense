"""Re-export of the typed client-system contracts.

Single source of truth stays in M2-design/contracts/client_systems.py (it also generates
the JSON Schemas). This module loads it so the package never carries a drifting copy.
"""
from __future__ import annotations

import importlib.util
import sys

from .config import ROOT

_PATH = ROOT / "M2-design" / "contracts" / "client_systems.py"
_spec = importlib.util.spec_from_file_location("client_systems", _PATH)
_mod = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("client_systems", _mod)
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]

AuditRecord = _mod.AuditRecord
Citation = _mod.Citation
ClaimRecord = _mod.ClaimRecord
DocumentContent = _mod.DocumentContent
DocumentMeta = _mod.DocumentMeta
DocumentPage = _mod.DocumentPage
ErrorBody = _mod.ErrorBody
LinkedClaimSummary = _mod.LinkedClaimSummary
PolicyRecord = _mod.PolicyRecord
RecommendationAck = _mod.RecommendationAck
RecommendationWrite = _mod.RecommendationWrite
Outcome = _mod.Outcome

__all__ = [
    "AuditRecord", "Citation", "ClaimRecord", "DocumentContent", "DocumentMeta", "DocumentPage",
    "ErrorBody", "LinkedClaimSummary", "PolicyRecord", "RecommendationAck", "RecommendationWrite", "Outcome",
]
