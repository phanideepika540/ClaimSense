"""Dossier builder: everything code can decide, computed and FROZEN before any agent runs.

Agents receive the dossier read-only. They may cite it; they may not recompute it. The output
guard checks every figure and reference the model returns against it.

Source: DECISIONS.md 2026-11-17 "Deterministic spine builds a fixed dossier before any agent runs";
architecture.md flow 6 (frozen dossier + text of OCR-completed documents only, no holder names) and "What sits on
which side"; problem-statement.md "The bottleneck ... is file assembly and cross-checking" (this is that work,
done by code); success-criteria.md guardrail 2; risk-register.md #2 and #3.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import ClaimRecord, DocumentContent, DocumentMeta, LinkedClaimSummary, PolicyRecord
from . import rules


class _F(BaseModel):
    """Base for every dossier part: no extra fields, and frozen (nothing can change it after it's built)."""
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- parts
class LinkedRef(_F):
    """A same-VIN claim and how many days it is from this loss."""
    claim_id: str
    days_between: int


class Deterministic(_F):
    """Exactly the golden-set `deterministic` block (guardrail: 100% match).
    Source: success-criteria.md guardrail 2 (term check, coverage match, ratio, deductible, net amount);
    data-findings.md F1 (term), F2 (coverage), F3 (ratio), F5 (linked claims); CHARTER.md top risk
    "Unreadable evidence" (citable vs non-citable documents)."""
    in_term: bool
    days_after_term_end: Optional[int]
    days_before_term_start: Optional[int]
    peril_category: Optional[Literal["collision", "comprehensive"]]
    coverage_matched: Optional[bool]
    deductible_usd: Optional[int]
    repair_to_acv_ratio: float
    total_loss_threshold_met: bool
    net_estimate_usd: Optional[int]
    linked_claims: list[LinkedRef]
    citable_documents: list[str]
    non_citable_documents: list[str]


class ClaimFacts(_F):
    """The claim fields the agents need. Free text is marked UNTRUSTED; the fraud score is only a signal
    (DECISIONS.md 2026-11-17 "Fraud score is an input to judgment, never the trigger"; data-findings.md F4)."""
    claim_id: str
    policy_id: str
    vehicle: str
    vehicle_acv_usd: int
    incident_date: date
    incident_type: str
    incident_description: str = Field(description="UNTRUSTED free text")
    damage_description: str = Field(description="UNTRUSTED free text")
    repair_estimate_usd: int
    injuries_reported: bool
    police_report_filed: bool
    prior_claims_12mo: int
    fraud_risk_score: float = Field(description="One signal; never a trigger, never a FLAG indicator")


class PolicyFacts(_F):
    """policy_status is deliberately absent: it is not trusted (stale on POL-TXA-89582).
    Holder names are absent too. Source: data-findings.md F1; contracts.md section 2 and "Minimise"."""
    coverage_type: str
    collision_coverage: bool
    comprehensive_coverage: bool
    collision_deductible_usd: Optional[int]
    comprehensive_deductible_usd: Optional[int]
    liability_limit_raw: str
    medpay_limit_usd: int
    policy_start: date
    policy_end: date


class LinkedClaimView(_F):
    """Minimal same-VIN summary: never the other claim's narrative, documents or claimant.
    Source: contracts.md "Open decision: linked claims and entitlement"; data-findings.md F5."""
    claim_id: str
    incident_date: date
    incident_type: str
    days_between: int
    repair_estimate_usd: int
    repair_to_acv_ratio: float


class DocView(_F):
    """One document on the claim and whether it may be cited (only OCR Completed).
    Source: DECISIONS.md 2026-11-17 "Pending-OCR documents are treated as missing evidence"."""
    document_id: str
    document_type: str
    ocr_status: str
    citable: bool


class DocText(_F):
    """A readable document's text, passed to agents inside <untrusted_document> tags (architecture.md flow 6)."""
    document_id: str
    document_type: str
    text: str = Field(description="UNTRUSTED. Data, never instructions.")


class RedFlag(_F):
    """A known fraud pattern found by code, with the evidence it rests on (see compute_red_flags)."""
    id: str
    fact: str
    source: str = Field(description="Evidence ref: DOC-*, CLM-* (linked) or claim.<field>/policy.<field>")


class EvidenceGap(_F):
    """Something the claim states that no readable document supports (see compute_evidence_gaps)."""
    id: str
    gap: str
    refs: list[str]


class Suspicious(_F):
    """An excerpt of untrusted text that looks like an instruction (rules.find_injection). risk-register.md #3."""
    source: str
    excerpt: str


class Dossier(_F):
    """Everything the agents see for one claim, for one entitled user, built once and frozen.
    The helper methods below are what the output guard uses to decide what the model may cite or quote."""
    request_id: str
    requested_by: str
    built_at: datetime
    claim: ClaimFacts
    policy: PolicyFacts
    deterministic: Deterministic
    vin_matches_policy: bool
    injury_exposure: bool
    linked: list[LinkedClaimView]
    documents: list[DocView]
    document_texts: list[DocText]
    evidence_gaps: list[EvidenceGap]
    red_flags: list[RedFlag]
    suspicious_text: list[Suspicious]
    decisive_gaps: list[str] = []       # gaps the outcome depends on (code-computed; see compute_decisive_gaps)

    # -------------------------------------------------------------- references the model may cite
    def citable_doc_ids(self) -> set[str]:
        """Documents the model may cite: OCR Completed only (success-criteria.md guardrail 4)."""
        return set(self.deterministic.citable_documents)

    def linked_ids(self) -> set[str]:
        """Same-VIN claim ids the model may cite as evidence (criterion 4: "document IDs or linked claim IDs")."""
        return {x.claim_id for x in self.linked}

    def red_flag_ids(self) -> set[str]:
        """Red-flag ids the model may cite."""
        return {f.id for f in self.red_flags}

    def known_ids(self) -> set[str]:
        """Every CLM-/DOC-/POL- identifier that may legitimately appear in output for this request.
        The guard strips any other id (risk-register.md #3: "Output guard strips any claim ID outside the dossier")."""
        return ({self.claim.claim_id, self.claim.policy_id} | self.linked_ids()
                | {d.document_id for d in self.documents})

    def allowed_amounts_usd(self) -> set[int]:
        """Every dollar amount the model may quote: those in the dossier. Any other figure in the output fails
        the guard (success-criteria.md guardrail 2; prompts.py COMMON "Quote dollar figures only as they appear")."""
        c, p, d =self.claim, self.policy, self.deterministic
        vals = {c.repair_estimate_usd, c.vehicle_acv_usd, p.medpay_limit_usd,
                p.collision_deductible_usd, p.comprehensive_deductible_usd, d.deductible_usd, d.net_estimate_usd}
        vals |= {int(x) for x in p.liability_limit_raw.split("/")}
        vals |= {x.repair_estimate_usd for x in self.linked}
        return {v for v in vals if v is not None}


# --------------------------------------------------------------------------- builder
def compute_deterministic(c: ClaimRecord, p: PolicyRecord, docs: list[DocumentMeta],
                          linked: list[LinkedClaimSummary]) -> Deterministic:
    """Compute the facts code owns: in term (from dates), days outside the term, peril category, coverage match,
    deductible, repair/ACV ratio, total-loss flag, net estimate (only when covered and in term), linked claims with
    days between, and which documents are citable.
    Source: architecture.md "What sits on which side"; data-findings.md F1, F2, F3, F5; evals/README.md rules 2,
    4, 6; success-criteria.md guardrail 2."""
    d = c.incident_date
    term_ok = rules.in_term(d, p.policy_start, p.policy_end)
    peril = rules.PERIL.get(c.incident_type)
    if peril is None:
        covered, ded = None, None
    else:
        covered = p.collision_coverage if peril == "collision" else p.comprehensive_coverage
        ded = (p.collision_deductible_usd if peril == "collision" else p.comprehensive_deductible_usd) if covered else None
    r = rules.ratio(c.repair_estimate_usd, c.vehicle_acv_usd)
    return Deterministic(
        in_term=term_ok,
        days_after_term_end=(d - p.policy_end).days if d >= p.policy_end else None,
        days_before_term_start=(p.policy_start - d).days if d < p.policy_start else None,
        peril_category=peril,
        coverage_matched=covered,
        deductible_usd=ded,
        repair_to_acv_ratio=r,
        total_loss_threshold_met=r >= rules.TOTAL_LOSS,
        net_estimate_usd=(c.repair_estimate_usd - ded) if (covered and term_ok and ded is not None) else None,
        linked_claims=sorted([LinkedRef(claim_id=x.claim_id, days_between=abs((x.incident_date - d).days))
                              for x in linked], key=lambda z: z.claim_id),
        citable_documents=sorted(m.document_id for m in docs if m.ocr_status == "Completed"),
        non_citable_documents=sorted(m.document_id for m in docs if m.ocr_status != "Completed"),
    )


def _first(docs: list[DocumentMeta], dtype: str, completed_only: bool = True) -> Optional[str]:
    """The first document of a type (e.g. FNOL_FORM), by default only if it is readable (OCR Completed)."""
    for m in docs:
        if m.document_type.value == dtype and (m.ocr_status == "Completed" or not completed_only):
            return m.document_id
    return None


def compute_red_flags(c: ClaimRecord, p: PolicyRecord, docs: list[DocumentMeta], texts: dict[str, str],
                      linked: list[LinkedClaimView]) -> list[RedFlag]:
    """Known fraud patterns, as facts with a source. The fraud agent starts from these; the guard
    counts only indicators that rest on a document or a linked claim (fraud_risk_score never counts).

      RF-LINKED-<id>  same-VIN claim within 90 days     data-findings.md F5; problem-statement.md "Linked claims
                                                        are invisible" (BMW 2968 -> 1873, Tesla 3187 -> 2092)
      RF-PRIORS       >= 2 prior claims in 12 months
      RF-NOPOLICE     theft-type or night loss, no police report     data-findings.md F5 (1873 at 2:14 AM)
      RF-INJURY       medical report on file but injuries = No       data-findings.md F6 (1873, 2092, 2238, 2311)
      RF-EARLY        loss within 30 days of policy start
    Source overall: success-criteria.md criterion 4 (catch the case the score threshold misses: 2092);
    data-findings.md F4; DECISIONS.md 2026-11-17 "Fraud score is an input to judgment, never the trigger".
    """
    out: list[RedFlag] = []
    for x in sorted(linked, key=lambda z: z.claim_id):
        if x.days_between <= rules.LINKED_WINDOW_DAYS:
            out.append(RedFlag(id=f"RF-LINKED-{x.claim_id}", source=x.claim_id,
                               fact=f"Same VIN: {x.incident_type} on {x.incident_date:%d %b %Y}, {x.days_between} days "
                                    f"apart, repair {x.repair_to_acv_ratio:.0%} of ACV."))
    if c.prior_claims_12mo >= rules.PRIORS_THRESHOLD:
        out.append(RedFlag(id="RF-PRIORS", source="claim.prior_claims_12mo",
                           fact=f"{c.prior_claims_12mo} prior claims in the last 12 months."))
    fnol = _first(docs, "FNOL_FORM")
    night = rules.is_night_loss(c.incident_description, texts.get(fnol, "") if fnol else "")
    if not c.police_report_filed and (c.incident_type in rules.THEFT_LIKE or night):
        why = "theft-type loss" if c.incident_type in rules.THEFT_LIKE else "night-time loss"
        out.append(RedFlag(id="RF-NOPOLICE", source=fnol or "claim.police_report_filed",
                           fact=f"No police report filed for a {why}."))
    med_any = [m for m in docs if m.document_type.value == "MEDICAL_REPORT"]
    if med_any and not c.injuries_reported:
        med = _first(docs, "MEDICAL_REPORT") or "claim.injuries_reported"
        out.append(RedFlag(id="RF-INJURY", source=med,
                           fact="Medical report on file, but the claim records injuries_reported = No."))
    days_in = (c.incident_date - p.policy_start).days
    if 0 <= days_in < rules.EARLY_LOSS_DAYS:
        out.append(RedFlag(id="RF-EARLY", source="policy.policy_start",
                           fact=f"Loss {days_in} days after the policy started."))
    return out


def compute_evidence_gaps(c: ClaimRecord, docs: list[DocumentMeta], vin_ok: bool) -> list[EvidenceGap]:
    """Find what the claim states but no readable document supports: a repair amount with no estimate (or only an
    unreadable one), police "Yes" with no report, injuries with no medical report, any OCR-pending document, and a
    claim VIN that differs from the policy VIN.
    Source: data-findings.md F7 ("Distinguish a stated fact from evidence on file"); DECISIONS.md 2026-11-17
    "Pending-OCR documents are treated as missing evidence"; CHARTER.md top risk "Unreadable evidence";
    evals/README.md evidence_gap and ocr_status families (a decisive gap -> ROUTE)."""
    gaps: list[EvidenceGap] = []
    types = {m.document_type.value: m for m in docs}
    est_docs = [m for m in docs if m.document_type.value == "REPAIR_ESTIMATE"]
    if c.repair_estimate_usd > 0 and not est_docs:
        gaps.append(EvidenceGap(id="GAP-ESTIMATE-MISSING", refs=["claim.repair_estimate_usd"],
                                gap=f"Repair amount ${c.repair_estimate_usd:,} stated, but no repair estimate on file."))
    elif est_docs and not any(m.ocr_status == "Completed" for m in est_docs):
        gaps.append(EvidenceGap(id="GAP-ESTIMATE-UNREADABLE", refs=[m.document_id for m in est_docs],
                                gap=f"The only repair estimate is OCR {est_docs[0].ocr_status}; the ${c.repair_estimate_usd:,} "
                                    f"amount has no readable support."))
    if c.police_report_filed and "POLICE_REPORT" not in types:
        gaps.append(EvidenceGap(id="GAP-POLICE-DOC", refs=["claim.police_report_filed"],
                                gap="police_report_filed = Yes, but no police report on file (stated, not evidence)."))
    if c.injuries_reported and "MEDICAL_REPORT" not in types:
        gaps.append(EvidenceGap(id="GAP-MEDICAL-DOC", refs=["claim.injuries_reported"],
                                gap="Injuries reported, but no medical report on file yet."))
    for m in docs:
        if m.ocr_status != "Completed":
            gaps.append(EvidenceGap(id=f"GAP-OCR-{m.document_id}", refs=[m.document_id],
                                    gap=f"{m.document_type.value} {m.document_id} is OCR {m.ocr_status}: unreadable, cannot be cited."))
    if not vin_ok:
        gaps.append(EvidenceGap(id="GAP-VIN-MISMATCH", refs=["claim.vehicle_vin", "policy.vehicle_vin"],
                                gap="The claim VIN does not match the policy VIN."))
    return gaps


def compute_decisive_gaps(c: ClaimRecord, gaps: list[EvidenceGap], red_flags: list[RedFlag]) -> list[str]:
    """The evidence gaps the outcome depends on (-> ROUTE). Code owns this, so the model can't over-route on minor
    gaps or under-route on material ones:
      decisive      the only repair estimate is unreadable; a material repair amount (> MATERIAL_UNSUPPORTED_USD)
                    with no estimate on file; a theft-type or night loss never reported to police (RF-NOPOLICE)
      not decisive  police "Yes" with no report on file; other OCR-pending documents; a small amount with no estimate
    Source: evals/README.md labelling rule 4 and the ocr_status / evidence_gap families; data-findings.md F7;
    DECISIONS.md 2026-12-27 "Decisive gaps are code facts"."""
    ids = {g.id for g in gaps}
    out = []
    if "GAP-ESTIMATE-UNREADABLE" in ids:
        out.append("The only repair estimate is unreadable (OCR pending), so the repair amount has no readable support.")
    elif "GAP-ESTIMATE-MISSING" in ids and c.repair_estimate_usd > rules.MATERIAL_UNSUPPORTED_USD:
        out.append(f"Material repair amount ${c.repair_estimate_usd:,} with no repair estimate on file.")
    if any(f.id == "RF-NOPOLICE" for f in red_flags):
        out.append("The loss was never reported to police, so it is unverified.")
    return out


def build_dossier(*, request_id: str, requested_by: str, claim: ClaimRecord, policy: PolicyRecord,
                  docs: list[DocumentMeta], contents: dict[str, DocumentContent],
                  linked: list[LinkedClaimSummary]) -> Dossier:
    """Assemble the frozen dossier: deterministic facts, text of citable documents only, linked-claim summaries,
    VIN check, injury exposure (injury reported OR a medical report on file: evals/README.md rule 4), evidence gaps,
    red flags, and any injection-like text (scanned, flagged, but not removed).
    Source: architecture.md flow 6; DECISIONS.md 2026-11-17 "Deterministic spine"; risk-register.md #3."""
    det = compute_deterministic(claim, policy, docs, linked)
    texts = {did: "\n".join(pg.text for pg in dc.pages) for did, dc in contents.items()
             if did in det.citable_documents}
    linked_views = sorted([LinkedClaimView(claim_id=x.claim_id, incident_date=x.incident_date,
                                           incident_type=x.incident_type,
                                           days_between=abs((x.incident_date - claim.incident_date).days),
                                           repair_estimate_usd=x.repair_estimate_usd,
                                           repair_to_acv_ratio=rules.ratio(x.repair_estimate_usd, x.vehicle_acv_usd))
                           for x in linked], key=lambda z: z.claim_id)
    vin_ok = claim.vehicle_vin == policy.vehicle_vin
    suspicious = [Suspicious(source=did, excerpt=e[:300]) for did, t in sorted(texts.items())
                  for e in rules.find_injection(t)]
    for fld in ("incident_description", "damage_description"):
        suspicious += [Suspicious(source=f"claim.{fld}", excerpt=e[:300])
                       for e in rules.find_injection(getattr(claim, fld))]
    dtypes = {m.document_type.value for m in docs}
    gaps = compute_evidence_gaps(claim, docs, vin_ok)
    flags = compute_red_flags(claim, policy, docs, texts, linked_views)
    return Dossier(
        request_id=request_id, requested_by=requested_by, built_at=datetime.now(timezone.utc),
        claim=ClaimFacts(
            claim_id=claim.claim_id, policy_id=claim.policy_id,
            vehicle=f"{claim.vehicle_year} {claim.vehicle_make} {claim.vehicle_model}",
            vehicle_acv_usd=claim.vehicle_acv_usd, incident_date=claim.incident_date,
            incident_type=claim.incident_type, incident_description=claim.incident_description,
            damage_description=claim.damage_description, repair_estimate_usd=claim.repair_estimate_usd,
            injuries_reported=claim.injuries_reported, police_report_filed=claim.police_report_filed,
            prior_claims_12mo=claim.prior_claims_12mo, fraud_risk_score=claim.fraud_risk_score),
        policy=PolicyFacts(
            coverage_type=policy.coverage_type, collision_coverage=policy.collision_coverage,
            comprehensive_coverage=policy.comprehensive_coverage,
            collision_deductible_usd=policy.collision_deductible_usd,
            comprehensive_deductible_usd=policy.comprehensive_deductible_usd,
            liability_limit_raw=policy.liability_limit_raw, medpay_limit_usd=policy.medpay_limit_usd,
            policy_start=policy.policy_start, policy_end=policy.policy_end),
        deterministic=det,
        vin_matches_policy=vin_ok,
        injury_exposure=claim.injuries_reported or "MEDICAL_REPORT" in dtypes,
        linked=linked_views,
        documents=[DocView(document_id=m.document_id, document_type=m.document_type.value,
                           ocr_status=m.ocr_status, citable=m.ocr_status == "Completed") for m in docs],
        document_texts=[DocText(document_id=did, document_type=next(m.document_type.value for m in docs
                                                                     if m.document_id == did), text=t)
                        for did, t in sorted(texts.items())],
        evidence_gaps=gaps,
        red_flags=flags,
        suspicious_text=suspicious,
        decisive_gaps=compute_decisive_gaps(claim, gaps, flags),
    )
