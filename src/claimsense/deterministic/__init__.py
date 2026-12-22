"""Everything code decides before the model runs: rules and the frozen dossier.
Source: DECISIONS.md 2026-11-17 "Deterministic spine builds a fixed dossier before any agent runs"."""
from .dossier import (Deterministic, Dossier, build_dossier, compute_deterministic, compute_evidence_gaps,
                      compute_red_flags)
from . import rules

__all__ = ["Deterministic", "Dossier", "build_dossier", "compute_deterministic", "compute_evidence_gaps",
           "compute_red_flags", "rules"]
