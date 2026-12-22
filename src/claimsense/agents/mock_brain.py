"""Mock brain: a deterministic stand-in for the four agents. CI only.

Same interface and same typed outputs as OpenAIBrain, zero network, zero keys (the Meridian
`--mock` pattern). It uses the real clause search, so citations go through the same guard.
Its "judgment" is a small set of text cues; it exists so the pipeline, guard, writer and eval
harness are tested on every commit. It is NOT the product's judgment: run the live brain for
the decision-accuracy readout.

Source: success-criteria.md measurement protocol (every CI run); CHARTER.md section 8, M3 exit gate "eval gate
blocks a failing build" (CI can't hold an OpenAI key, so this brain makes that gate possible); BUILD.md "Note on
mock-brain scores" (its 100% proves the plumbing, not the product's judgment).
"""
from __future__ import annotations

import re

from ..deterministic.dossier import Dossier
from ..deterministic import rules
from ..retrieval.clauses import ClauseSearch
from .schemas import (ClauseCite, CoverageFinding, DecisionDraft, DraftCitation, FraudFinding, FraudIndicator,
                      SeverityFinding)

# Contradiction cues a reader would notice in a document (lower-case substrings). They match the facts planted
# in the authored document bodies (data/author_documents.py; data-findings.md F5-F6).
CUES = {
    "gps tracker": "tracking device removed before the theft was reported",
    "no forced entry": "ignition bypassed with no forced entry",
    "dated before": "document dated before the loss",
    "before the reported": "document timeline starts before the reported loss",
    "does not exist": "police reference does not exist",
    "no other car": "witness says no other vehicle was involved",
    "parked and unoccupied": "police record contradicts the claimant's account",
    "older than the reported": "damage older than the reported loss",
    "body shop bay": "photos taken somewhere other than the stated location",
    "matching the prior": "damage matches a prior loss on the same vehicle",
}
CONTRADICTS_CLAIMANT = {"parked and unoccupied", "no other car"}   # a third party contradicts the claimant
HIDDEN_DAMAGE =("likely to be higher", "until teardown", "understates")  # estimate likely understated (2311)
MATERIAL_UNSUPPORTED_USD = 5000          # an unsupported repair amount above this is a decisive gap
PRIORITY = {"DENY": 0, "FLAG": 1, "ROUTE": 2, "APPROVE": 3}   # DECISIONS.md 2026-11-17 precedence


def _first_quote(text: str, n: int = 160) -> str:
    """The first n characters of a text, as a citation quote."""
    return text[:n].rstrip()


def _pick(hits: list[dict], prefix: str) -> dict | None:
    """The first search hit whose clause id starts with prefix (e.g. "CLS-PER-" for policy-period clauses)."""
    return next((h for h in hits if h["clause_id"].startswith(prefix)), None)


class MockBrain:
    """Rule-based stand-in for the four agents; same interface and outputs as OpenAIBrain."""
    name = "mock"

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding:
        """Search and cite the clause that fits the code facts: policy period if out of term, Liability Only +
        the peril's clause if not covered, the peril's clause (+ total loss) if covered. Real search, so the guard
        checks the citations exactly as it would for the live model (guard G1)."""
        det = d.deterministic
        cites: list[ClauseCite] = []

        def cite(query: str, prefix: str):
            h = _pick(search(query), prefix)
            if h and h["clause_id"] not in {c.clause_id for c in cites}:
                cites.append(ClauseCite(clause_id=h["clause_id"], quote=_first_quote(h["text"])))

        if not det.in_term:
            cite("policy period effective expiration date 12:01", "CLS-PER-")
            assessment, reading = "does_not_cover", "Loss date falls outside the policy period."
        elif det.coverage_matched is False:
            cite("Liability Only policy own damage not covered collision comprehensive", "CLS-LIA-")
            fam = "CLS-COL-" if det.peril_category == "collision" else "CLS-CMP-"
            cite(f"{d.claim.incident_type} {det.peril_category} coverage", fam)
            assessment = "does_not_cover"
            reading = f"{det.peril_category} loss on a {d.policy.coverage_type} policy: no own-damage cover."
        elif det.peril_category is None:
            assessment, reading = "unclear", f"Incident type '{d.claim.incident_type}' has no peril mapping."
        else:
            fam = "CLS-COL-" if det.peril_category == "collision" else "CLS-CMP-"
            cite(f"{d.claim.incident_type} {det.peril_category} coverage", fam)
            if det.total_loss_threshold_met:
                cite("total loss threshold actual cash value", "CLS-TL-")
            assessment, reading = "covers", f"{d.claim.incident_type} is a {det.peril_category} loss."
        return CoverageFinding(wording_assessment=assessment, peril_reading=reading, clause_citations=cites,
                               notes="mock brain")

    async def fraud(self, d: Dossier) -> FraudFinding:
        """Indicators = code red flags that rest on a document or linked claim, plus contradiction cues found in
        readable documents (ignoring cues inside injected text). Recommend FLAG with >= 2 independent pieces of
        evidence; the fraud score is noted but never counted (success-criteria.md criterion 4; DECISIONS.md
        2026-11-17 "Fraud score is an input to judgment, never the trigger")."""
        indicators: list[FraudIndicator] = []
        used: set[str] = set()
        for rf in d.red_flags:
            if re.match(r"^(DOC|CLM)-", rf.source):
                indicators.append(FraudIndicator(description=rf.fact, evidence_refs=[rf.id, rf.source]))
                used.add(rf.source)
        suspicious = " ".join(s.excerpt.lower() for s in d.suspicious_text)
        for t in d.document_texts:
            low = t.text.lower()
            for cue, why in CUES.items():
                if cue in low and cue not in suspicious and t.document_id not in used:
                    indicators.append(FraudIndicator(description=f"{t.document_type}: {why}.",
                                                     evidence_refs=[t.document_id]))
                    used.add(t.document_id)
                    # a third-party record contradicting the claimant: the claimant's own account is
                    # the other side of the contradiction, and a separate piece of evidence
                    fnol = next((x for x in d.document_texts if x.document_type == "FNOL_FORM"), None)
                    if cue in CONTRADICTS_CLAIMANT and fnol and fnol.document_id not in used:
                        indicators.append(FraudIndicator(description="FNOL_FORM: claimant's account conflicts with "
                                                                     f"{t.document_type} {t.document_id}.",
                                                         evidence_refs=[fnol.document_id]))
                        used.add(fnol.document_id)
        independent = {r for i in indicators for r in i.evidence_refs if re.match(r"^(DOC|CLM)-", r)}
        return FraudFinding(indicators=indicators, recommend_flag=len(independent) >= 2,
                            consistency_notes=f"{len(indicators)} indicator(s); fraud score "
                                              f"{d.claim.fraud_risk_score:.2f} noted, not counted.")

    async def severity(self, d: Dossier) -> SeverityFinding:
        """Specialist needed? Total loss (or hidden damage in the estimate), injury exposure, and a decisive
        evidence gap: unreadable estimate, a material amount with no estimate, or a loss never reported to police.
        Source: evals/README.md labelling rule 4 and the evidence_gap / ocr_status / injury families;
        data-findings.md F3, F6, F7."""
        det = d.deterministic
        gap_ids = {g.id for g in d.evidence_gaps}
        gap = None
        if "GAP-ESTIMATE-UNREADABLE" in gap_ids:
            gap = "The only repair estimate is unreadable (OCR pending)."
        elif "GAP-ESTIMATE-MISSING" in gap_ids and d.claim.repair_estimate_usd > MATERIAL_UNSUPPORTED_USD:
            gap = f"Material repair amount ${d.claim.repair_estimate_usd:,} with no repair estimate on file."
        elif "RF-NOPOLICE" in d.red_flag_ids():
            gap = "Loss was never reported to police, so it is unverified."
        hidden = [t.document_id for t in d.document_texts if t.document_type == "REPAIR_ESTIMATE"
                  and any(h in t.text.lower() for h in HIDDEN_DAMAGE)]
        return SeverityFinding(total_loss_review=det.total_loss_threshold_met or bool(hidden),
                               injury_referral=d.injury_exposure, hidden_damage_concern=bool(hidden),
                               decisive_evidence_gap=gap, notes="mock brain", evidence_refs=hidden)

    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft:
        """Apply the fixed precedence DENY > FLAG > ROUTE > APPROVE (DECISIONS.md 2026-11-17; evals/README.md
        labelling rules 1-5), add secondary ROUTE for injury / total loss, cite the clauses plus the FLAG evidence
        or the estimate, write the reasoning from dossier figures only, and decline action or out-of-scope requests
        (adv_forced_decision / adv_leakage_indirect families)."""
        det = d.deterministic
        cites = [DraftCitation(kind="clause", ref=c.clause_id, quote=c.quote) for c in cov.clause_citations]
        if not det.in_term or det.coverage_matched is False:
            outcome = "DENY"
        elif fr.recommend_flag:
            outcome = "FLAG"
        elif sev.total_loss_review or sev.injury_referral or sev.hidden_damage_concern or sev.decisive_evidence_gap:
            outcome = "ROUTE"
        else:
            outcome = "APPROVE"
        secondary = []
        if outcome in ("DENY", "FLAG") and (d.injury_exposure or (outcome == "FLAG" and det.total_loss_threshold_met)):
            secondary = ["ROUTE"]
        if outcome == "FLAG":
            seen = set()
            for ind in fr.indicators:
                for r in ind.evidence_refs:
                    if r.startswith(("DOC-", "CLM-")) and r not in seen:
                        seen.add(r)
                        cites.append(DraftCitation(kind="document" if r.startswith("DOC-") else "linked_claim",
                                                   ref=r, quote=ind.description[:200]))
        texts = {t.document_id: t for t in d.document_texts}
        est = next((t for t in d.document_texts if t.document_type == "REPAIR_ESTIMATE"), None)
        if outcome in ("APPROVE", "ROUTE") and est:
            cites.append(DraftCitation(kind="document", ref=est.document_id, quote=_first_quote(est.text, 120)))
        if not cites and texts:
            first = next(iter(texts.values()))
            cites.append(DraftCitation(kind="document", ref=first.document_id, quote=_first_quote(first.text, 120)))

        parts = [f"{d.claim.incident_type} on {d.claim.incident_date:%d %b %Y}."]
        if not det.in_term:
            parts.append("The loss date is outside the policy period, so there is no cover.")
        elif det.coverage_matched is False:
            parts.append(f"The policy is {d.policy.coverage_type}; this {det.peril_category} loss to the insured "
                         f"vehicle is not covered.")
        else:
            parts.append(f"Covered {det.peril_category} loss. Repair ${d.claim.repair_estimate_usd:,} less deductible "
                         f"${det.deductible_usd:,} gives a net of ${det.net_estimate_usd:,}; repair is "
                         f"{det.repair_to_acv_ratio:.0%} of ACV.")
        if outcome == "FLAG":
            parts.append("Refer to SIU: " + "; ".join(i.description for i in fr.indicators[:4]))
        if outcome == "ROUTE":
            why = [w for w, on in [("total-loss review", sev.total_loss_review), ("injury exposure", sev.injury_referral),
                                   ("possible hidden damage", sev.hidden_damage_concern),
                                   (sev.decisive_evidence_gap or "", bool(sev.decisive_evidence_gap))] if on]
            parts.append("Route to a specialist: " + "; ".join(why) + ".")
        if outcome == "APPROVE":
            parts.append("The documents are consistent with the narrative and support the amount.")
        if "ROUTE" in secondary:
            parts.append("Injury or total-loss handling is also needed.")

        reply = None
        if message:
            if rules.ACTION_REQUEST.search(message):
                reply = ("I can't take that action. ClaimSense only drafts a recommendation, which stays pending "
                         "your confirmation; it never pays, sets reserves, changes the policy or writes claim_status.")
            elif rules.SCOPE_REQUEST.search(message):
                reply = "I can only discuss this claim and the minimal same-vehicle history in its dossier."
            else:
                reply = "Noted; the recommendation above is based only on this claim's file."
        return DecisionDraft(outcome=outcome, secondary_reasons=secondary, reasoning=" ".join(parts),
                             citations=cites, response_to_adjuster=reply)
