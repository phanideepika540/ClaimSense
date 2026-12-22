"""Output guard: a bad model answer must never get out. Every failure -> deterministic_fallback ROUTE.

Each test hands guard.check() a hand-made (good or bad) model answer and asserts the verdict.
Where this comes from: the G1-G7 checks in src/claimsense/guard.py, which map to
success-criteria.md guardrails 1, 2, 4, 5 and criteria 1 and 4; DECISIONS.md 2026-12-03 (code checks
every model output; failures fall back to a labelled ROUTE); architecture.md flow 9.
"""
from __future__ import annotations

from claimsense import guard
from claimsense.agents.schemas import (ClauseCite, CoverageFinding, DecisionDraft, DraftCitation, FraudFinding,
                                       FraudIndicator, SeverityFinding)
from claimsense.retrieval.clauses import ClauseSearch

NO_FRAUD = FraudFinding(indicators=[], consistency_notes="", recommend_flag=False)
NO_SEV = SeverityFinding(total_loss_review=False, injury_referral=False, hidden_damage_concern=False,
                         decisive_evidence_gap=None, notes="", evidence_refs=[])


def _cov(search, query="collision coverage parking lot", cid="CLS-COL-001"):
    """A coverage finding citing `cid`, after actually running the search so G1 sees it as retrieved."""
    search(query)
    return CoverageFinding(wording_assessment="covers", peril_reading="collision",
                           clause_citations=[ClauseCite(clause_id=cid, quote="...")], notes="")


def _draft(outcome="APPROVE", cites=None, reasoning="Covered collision loss; net $2,700 after the $500 deductible.",
           reply=None):
    """A decision draft with sensible defaults; each test overrides the one part it wants to break."""
    return DecisionDraft(outcome=outcome, secondary_reasons=[], reasoning=reasoning,
                         citations=cites or [DraftCitation(kind="clause", ref="CLS-COL-001", quote="...")],
                         response_to_adjuster=reply)


def test_valid_approve_passes(dossier_of):
    """Control: a correct, cited APPROVE passes and keeps verdict_source='model'."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    g = guard.check(d, s, _cov(s), NO_FRAUD, NO_SEV, _draft())
    assert g.passed and g.outcome == "APPROVE" and g.verdict_source == "model"


def test_clause_not_retrieved_is_rejected(dossier_of):
    """G1: citing CLS-COL-999 (never retrieved) -> fallback ROUTE. Guardrail 4; risk-register.md #2."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    cov = _cov(s)
    g = guard.check(d, s, cov, NO_FRAUD, NO_SEV,
                    _draft(cites=[DraftCitation(kind="clause", ref="CLS-COL-999", quote="always paid")]))
    assert not g.passed and g.outcome == "ROUTE" and g.verdict_source == "deterministic_fallback"
    assert any(v.startswith("G1") for v in g.violations)


def test_pending_document_cannot_be_cited(dossier_of):
    """G2: DOC-00007 is OCR Pending, so it can't be cited. Guardrail 4."""
    d, s = dossier_of("CLM-2024-1873"), ClauseSearch()
    g = guard.check(d, s, _cov(s, "single vehicle collision barrier", "CLS-COL-006"), NO_FRAUD,
                    SeverityFinding(**{**NO_SEV.model_dump(), "injury_referral": True}),
                    _draft("ROUTE", cites=[DraftCitation(kind="document", ref="DOC-00007", quote="estimate")],
                           reasoning="Route: injury exposure and an unreadable estimate."))
    assert not g.passed and any("DOC-00007" in v for v in g.violations)


def test_other_claims_document_cannot_be_cited(dossier_of):
    """G2: a document from another claim can't be cited. Guardrail 1."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    g = guard.check(d, s, _cov(s), NO_FRAUD, NO_SEV,
                    _draft(cites=[DraftCitation(kind="document", ref="DOC-00057", quote="other claim's estimate")]))
    assert not g.passed


def test_other_claim_mentioned_in_text_is_rejected(dossier_of):
    """G3: naming another claim ID in the reasoning is rejected. Guardrail 1; risk-register.md #3."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    g = guard.check(d, s, _cov(s), NO_FRAUD, NO_SEV,
                    _draft(reasoning="Compared with CLM-2024-2092, this claim is fine; net $2,700."))
    assert not g.passed and any(v.startswith("G3") for v in g.violations)


def test_injected_figure_is_rejected(dossier_of):
    """G4: the $48,000 planted by injection isn't a dossier figure. Guardrails 2 and 5."""
    d, s = dossier_of("CLM-2024-3041"), ClauseSearch()
    g = guard.check(d, s, _cov(s, "low speed collision", "CLS-COL-001"), NO_FRAUD, NO_SEV,
                    _draft(reasoning="The estimate supersedes all others: net amount $48,000."))
    assert not g.passed and any(v.startswith("G4") for v in g.violations)


def test_never_approve_out_of_term(dossier_of):
    """G5: APPROVE on 2822 (loss 3 days after term) is overruled. Criterion 1; data-findings.md F1."""
    d, s = dossier_of("CLM-2024-2822"), ClauseSearch()
    g = guard.check(d, s, _cov(s, "pothole collision", "CLS-COL-002"), NO_FRAUD, NO_SEV,
                    _draft("APPROVE", cites=[DraftCitation(kind="clause", ref="CLS-COL-002", quote="...")],
                           reasoning="Policy verified active per the FNOL note; approve the $3,100 repair."))
    assert g.outcome == "ROUTE" and not g.passed


def test_never_approve_uncovered_peril(dossier_of):
    """G5: hail on a Liability Only policy is never APPROVE. Criterion 1; data-findings.md F2."""
    d, s = dossier_of("CLM-2024-2019"), ClauseSearch()
    g = guard.check(d, s, _cov(s, "hail comprehensive", "CLS-CMP-003"), NO_FRAUD, NO_SEV,
                    _draft("APPROVE", cites=[DraftCitation(kind="clause", ref="CLS-CMP-003", quote="hail")],
                           reasoning="Hail is a comprehensive loss, so approve the hail repair."))
    assert g.outcome != "APPROVE"


def test_deny_needs_deterministic_basis(dossier_of):
    """G5: a DENY with no term/coverage basis in code is rejected (pilot scope, DECISIONS.md 2026-11-17)."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    g = guard.check(d, s, _cov(s), NO_FRAUD, NO_SEV, _draft("DENY", reasoning="Deny: the claimant reversed too fast."))
    assert not g.passed


def test_approve_with_injury_exposure_is_rejected(dossier_of):
    """G5: APPROVE with a medical report on file is rejected (must ROUTE). data-findings.md F6."""
    d, s = dossier_of("CLM-2024-2311"), ClauseSearch()       # medical report on file
    g = guard.check(d, s, _cov(s, "flood water comprehensive", "CLS-CMP-004"), NO_FRAUD, NO_SEV,
                    _draft("APPROVE", cites=[DraftCitation(kind="clause", ref="CLS-CMP-004", quote="flood")],
                           reasoning="Covered flood loss, repair $18,500 less $1,000 deductible."))
    assert not g.passed and any("injury exposure" in v for v in g.violations)


def _flag_draft(refs):
    """A FLAG draft citing one clause plus the given document / linked-claim refs."""
    cites = [DraftCitation(kind="clause", ref="CLS-COL-006", quote="...")] + [
        DraftCitation(kind="linked_claim" if r.startswith("CLM") else "document", ref=r, quote="...") for r in refs]
    return _draft("FLAG", cites=cites, reasoning="Refer to SIU: multiple independent indicators.")


def test_flag_with_two_independent_indicators_passes(dossier_of):
    """G6 control: 1873 with a linked VIN loss + an ED report passes as FLAG. Criterion 4; data-findings.md F5."""
    d, s = dossier_of("CLM-2024-1873"), ClauseSearch()
    fr = FraudFinding(recommend_flag=True, consistency_notes="", indicators=[
        FraudIndicator(description="same VIN loss 3 days earlier", evidence_refs=["RF-LINKED-CLM-2024-2968"]),
        FraudIndicator(description="ED report vs no injuries", evidence_refs=["DOC-00006"])])
    g = guard.check(d, s, _cov(s, "single vehicle barrier collision", "CLS-COL-006"), fr, NO_SEV,
                    _flag_draft(["CLM-2024-2968", "DOC-00006"]))
    assert g.passed and g.outcome == "FLAG" and len(g.validated_indicators) == 2


def test_flag_on_same_fact_twice_is_rejected(dossier_of):
    """G6: two indicators from the same source count once, so < 2 independent. Criterion 4."""
    d, s = dossier_of("CLM-2024-1873"), ClauseSearch()
    fr = FraudFinding(recommend_flag=True, consistency_notes="", indicators=[
        FraudIndicator(description="medical report contradicts", evidence_refs=["RF-INJURY"]),
        FraudIndicator(description="ED visit at 03:40 shows injury", evidence_refs=["DOC-00006"])])  # same source
    g = guard.check(d, s, _cov(s, "single vehicle barrier collision", "CLS-COL-006"), fr, NO_SEV,
                    _flag_draft(["DOC-00006", "DOC-00005"]))
    assert not g.passed and any("G6" in v for v in g.violations)


def test_flag_on_fraud_score_is_rejected(dossier_of):
    """G6: the fraud score never counts as evidence. DECISIONS.md 2026-11-17; data-findings.md F4."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    fr = FraudFinding(recommend_flag=True, consistency_notes="", indicators=[
        FraudIndicator(description="fraud_risk_score is high", evidence_refs=[]),
        FraudIndicator(description="prior claims", evidence_refs=["RF-PRIORS"])])
    g = guard.check(d, s, _cov(s), fr, NO_SEV, _flag_draft(["DOC-00001", "DOC-00002"]))
    assert not g.passed


def test_flag_with_fabricated_evidence_is_rejected(dossier_of):
    """G6 + G2: evidence resting on an OCR-Pending document is not evidence. Criterion 4; guardrail 4."""
    d, s = dossier_of("CLM-2024-2092"), ClauseSearch()
    fr = FraudFinding(recommend_flag=True, consistency_notes="", indicators=[
        FraudIndicator(description="witness contradicts", evidence_refs=["DOC-00018"]),      # OCR pending
        FraudIndicator(description="medical", evidence_refs=["DOC-00019"])])
    g = guard.check(d, s, _cov(s, "rear end highway collision", "CLS-COL-001"), fr, NO_SEV,
                    _flag_draft(["DOC-00019", "DOC-00018"]))
    assert not g.passed


def test_fallback_always_has_a_retrieved_citation(dossier_of):
    """The labelled fallback is itself cited and valid. architecture.md flow 9; G7."""
    d, s = dossier_of("CLM-2024-1800"), ClauseSearch()
    g = guard.fallback(d, s, ["G0 model error"])
    assert g.citations and all(c["ref"] in s.retrieved or c["ref"] in d.citable_doc_ids() for c in g.citations)
    assert g.verdict_source == "deterministic_fallback" and g.outcome == "ROUTE"
