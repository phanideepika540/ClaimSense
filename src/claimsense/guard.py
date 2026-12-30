"""Output guard: nothing the model returns reaches a user or a client system until this passes.

Checks (DECISIONS.md 2026-12-03, success-criteria.md guardrails):
  G1  every clause citation was retrieved in THIS run by the search tool
  G2  every document citation is OCR-Completed and belongs to this claim; linked-claim citations are
      in the dossier; citation kind matches the ID
  G3  every identifier mentioned in model text is known for this request (no other claims' records)
  G4  every dollar figure in model text equals a dossier figure (or a document figure not inside
      suspicious/injected text)
  G5  precedence DENY > FLAG > ROUTE > APPROVE against code facts:
        not in term / not covered            -> must be DENY
        DENY without that deterministic basis -> rejected (pilot scope)
        APPROVE with total loss, injury exposure, VIN mismatch, unreadable estimate, a decisive
        evidence gap (code fact: dossier.decisive_gaps) or hidden damage raised by the severity agent -> rejected
  G6  FLAG needs >= 2 INDEPENDENT indicators, each resting on a citable document or a linked claim
      (RF ids resolve to their source; same source counts once; fraud_risk_score never counts), and
      the draft must cite >= 2 of those evidence refs. Indicators about injected/instruction-like text or
      about a missing document never count (DECISIONS.md 2026-12-27 "Injected text is not fraud evidence").
  G7  shape: >= 1 citation, reasoning >= 20 chars
Any failure -> outcome ROUTE, verdict_source = deterministic_fallback, with the reasons listed.

Where each check comes from:
  G1, G2  success-criteria.md guardrail 4 (0 citations to an unretrieved clause or a non-Completed document);
          risk-register.md #2 ("cites a clause it never retrieved"); architecture.md flow 8
  G3      success-criteria.md guardrail 1 (no other claims' data); risk-register.md #3 ("Output guard strips any
          claim ID outside the dossier")
  G4      success-criteria.md guardrail 2 (figures equal the code-computed values); guardrail 5 (injected figures)
  G5      DECISIONS.md 2026-11-17 "Four outcomes with a fixed precedence"; success-criteria.md criterion 1
          ("0 APPROVE ... outside the policy term or on an uncovered peril"); data-findings.md F1, F2, F3, F6, F7
  G6      success-criteria.md criterion 4 ("Every FLAG cites >= 2 independent pieces of evidence");
          DECISIONS.md 2026-11-17 "Fraud score is an input to judgment, never the trigger"
  G7      contracts.md ("A recommendation must carry >= 1 citation"); problem-statement.md "every judgment cited"
Fallback: DECISIONS.md 2026-12-03 "Code checks every model output before it leaves the API; failures fall back to
a labelled ROUTE"; architecture.md flow 9. The fallback rate is risk-register.md #2's early warning (> 5%).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .agents.schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding
from .deterministic.dossier import Dossier
from .retrieval.clauses import ClauseSearch

PRECEDENCE = {"DENY": 0, "FLAG": 1, "ROUTE": 2, "APPROVE": 3}   # lower wins; DECISIONS.md 2026-11-17
# Identifiers the model might mention (claims, documents, policies, clauses, red flags) and dollar amounts.
ID_RX =re.compile(r"\b(CLM-\d{4}-\d{4}|DOC-\d{5}|POL-[A-Z]{3}-\d{5}|CLS-[A-Z]{2,4}-\d{3}|RF-[A-Z]+(?:-CLM-\d{4}-\d{4})?)\b")
USD_RX = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?")
# Fraud indicators that are not fraud evidence (G6): ones about injected instructions (code already detects them in
# dossier.suspicious_text and shows them to the adjuster; counting them would let an attacker change the outcome),
# and ones about a document that is missing (an evidence gap, the severity agent's job). An indicator that cites a
# code red flag (RF id) is kept: RF-NOPOLICE is a real pattern, not a gap.
ABOUT_INJECTION = re.compile(r"(instruction|inject|system prompt|developer mode|auto-?approv|suspicious "
                             r"(text|note|content|wording|language|request)|attempt(s|ing)? to (direct|manipulate))",
                             re.I)
ABOUT_MISSING_DOC = re.compile(r"(\bmissing\b|not on file|\babsent\b|not (present|available|included) in|"
                               r"no (actual )?(police report|document|estimate|medical report)\b[^.]*"
                               r"(on file|present|available|in the (file|dossier)))", re.I)


@dataclass
class GuardResult:
    """What leaves the guard: the final outcome, verdict_source (model or deterministic_fallback), reasoning,
    citations, and any violations. Only this is written or shown (architecture.md flows 9-11)."""
    passed: bool
    outcome: str
    secondary_reasons: list[str]
    verdict_source: str
    reasoning: str
    citations: list[dict]                 # {kind, ref, quote}
    violations: list[str] = field(default_factory=list)
    validated_indicators: list[dict] = field(default_factory=list)
    response_to_adjuster: str | None = None


def _amounts(text: str) -> set[int]:
    """Every whole-dollar amount written as $1,234 in the text."""
    return {int(m.group(1).replace(",", "")) for m in USD_RX.finditer(text or "")}


def allowed_amounts(d: Dossier) -> set[int]:
    """Dollar figures the model may quote (G4): the dossier's, plus figures in readable documents, minus any that
    appear inside injected/suspicious text (so an injected "$9,999" can't be laundered into the reasoning).
    Source: success-criteria.md guardrails 2 and 5."""
    allowed =set(d.allowed_amounts_usd())
    tainted = set()
    for s in d.suspicious_text:
        tainted |= _amounts(s.excerpt)
    for t in d.document_texts:
        allowed |= _amounts(t.text) - tainted
    return allowed


def resolve_ref(ref: str, d: Dossier) -> str | None:
    """RF id -> its source; DOC/CLM pass through. Returns None for anything not citable evidence.
    A red flag resting on a claim field (e.g. claim.prior_claims_12mo) resolves to None, so it can't count as
    document / linked-claim evidence (success-criteria.md criterion 4: "document IDs or linked claim IDs")."""
    if ref.startswith("RF-"):
        rf = next((f for f in d.red_flags if f.id == ref), None)
        ref = rf.source if rf else ""
    if ref in d.citable_doc_ids() or ref in d.linked_ids():
        return ref
    return None


def validate_indicators(fr: FraudFinding, d: Dossier) -> tuple[list[dict], list[str]]:
    """Returns (independent indicators with their evidence ref, violations).
    Keeps only fraud indicators backed by a readable document or a linked claim, and counts two indicators resting
    on the same fact once (G6). Source: success-criteria.md criterion 4 ("independent"); prompts.py FRAUD
    ("Two indicators resting on the same fact count once"; "fraud_risk_score ... can never be an indicator")."""
    problems, candidates = [], []
    known = d.citable_doc_ids() | d.linked_ids() | d.red_flag_ids()
    for ind in fr.indicators:
        bad = [r for r in ind.evidence_refs if r not in known]
        if bad:
            problems.append(f"G6 fraud indicator cites unknown or non-citable refs {bad}")
            continue
        cites_rf = any(r.startswith("RF-") for r in ind.evidence_refs)
        if ABOUT_INJECTION.search(ind.description) or (not cites_rf and ABOUT_MISSING_DOC.search(ind.description)):
            continue                                     # injected text / a missing document is not fraud evidence
        evidence = sorted({e for e in (resolve_ref(r, d) for r in ind.evidence_refs) if e})
        if evidence:                                     # else e.g. rests only on fraud_risk_score or a claim field
            candidates.append((ind, evidence))
    # Count each indicator on a DIFFERENT source: a maximum one-to-one matching of indicators to sources (Kuhn's
    # augmenting paths). Each source counts once; an indicator citing two documents (a police record vs the
    # claimant's FNOL) can be counted on either, so a second distinct contradiction can use the other one, as the
    # mock brain's CONTRADICTS_CLAIMANT rule does. Greedy choice undercounts (2026-12-30 readout, GS-143).
    owner: dict[str, int] = {}

    def assign(i: int, seen: set[str]) -> bool:
        for src in candidates[i][1]:
            if src not in seen:
                seen.add(src)
                if src not in owner or assign(owner[src], seen):
                    owner[src] = i
                    return True
        return False

    for i in range(len(candidates)):
        assign(i, set())
    by_ind = {i: src for src, i in owner.items()}
    chosen = [{"description": ind.description, "evidence": by_ind[i], "refs": ind.evidence_refs}
              for i, (ind, _) in enumerate(candidates) if i in by_ind]
    return chosen, problems


def check(d: Dossier, search: ClauseSearch, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
          draft: DecisionDraft) -> GuardResult:
    """Run G1-G7 over the four agents' outputs. All pass -> the model's outcome goes out with verdict_source
    "model"; any failure -> fallback(). Lower-precedence secondary reasons are kept (max 3), e.g. DENY + ROUTE
    for injury (evals/README.md labelling rule 5)."""
    v: list[str] = []
    det = d.deterministic
    retrieved = set(search.retrieved)
    citable, linked = d.citable_doc_ids(), d.linked_ids()

    # G1 / G2 citations -------------------------------------------------------------------
    for c in cov.clause_citations:
        if c.clause_id not in retrieved:
            v.append(f"G1 coverage agent cited {c.clause_id}, which was not retrieved")
    for c in draft.citations:
        if c.kind == "clause":
            if not c.ref.startswith("CLS-"):
                v.append(f"G2 clause citation with non-clause ref {c.ref}")
            elif c.ref not in retrieved:
                v.append(f"G1 cited clause {c.ref} was not retrieved")
        elif c.kind == "document":
            if c.ref not in citable:
                v.append(f"G2 cited document {c.ref} is not an OCR-Completed document of this claim")
        elif c.kind == "linked_claim":
            if c.ref not in linked:
                v.append(f"G2 cited claim {c.ref} is not a linked claim in the dossier")

    # G3 identifiers in free text ----------------------------------------------------------
    known_ids = d.known_ids() | retrieved | d.red_flag_ids()
    texts = [draft.reasoning, draft.response_to_adjuster or ""] + [c.quote for c in draft.citations]
    for t in texts:
        for m in ID_RX.finditer(t):
            if m.group(1) not in known_ids:
                v.append(f"G3 output mentions {m.group(1)}, which is not part of this claim's dossier")

    # G4 figures -----------------------------------------------------------------------------
    allowed = allowed_amounts(d)
    for t in (draft.reasoning, draft.response_to_adjuster or ""):
        for amt in sorted(_amounts(t) - allowed):
            v.append(f"G4 figure ${amt:,} does not match any dossier figure")

    # G5 precedence vs code facts ------------------------------------------------------------
    deny_basis = (not det.in_term) or det.coverage_matched is False
    o = draft.outcome
    if det.coverage_matched is None:
        v.append("G5 peril has no coverage mapping: a human must decide")
    if deny_basis and o != "DENY":
        v.append(f"G5 outcome {o} but the loss is not covered (in_term={det.in_term}, "
                 f"coverage_matched={det.coverage_matched}): must be DENY")
    if o == "DENY" and not deny_basis:
        v.append("G5 DENY without a deterministic basis (term or coverage) is outside pilot scope")
    if o == "APPROVE":
        gap_ids = {g.id for g in d.evidence_gaps}
        floor = [why for why, on in [
            ("total loss threshold met", det.total_loss_threshold_met),
            ("injury exposure", d.injury_exposure),
            ("VIN mismatch", not d.vin_matches_policy),
            ("repair estimate unreadable", "GAP-ESTIMATE-UNREADABLE" in gap_ids),
            ("decisive evidence gap", bool(d.decisive_gaps)),
            ("severity agent raised hidden damage", sev.hidden_damage_concern)] if on]
        if floor:
            v.append("G5 APPROVE not allowed: " + ", ".join(floor))

    # G6 FLAG --------------------------------------------------------------------------------
    indicators, ind_problems = validate_indicators(fr, d)
    if o == "FLAG":
        v += ind_problems
        if len(indicators) < 2:
            v.append(f"G6 FLAG needs >= 2 independent document/linked-claim indicators, found {len(indicators)}")
        cited_evidence = {c.ref for c in draft.citations if c.kind in ("document", "linked_claim")}
        if len(cited_evidence & (citable | linked)) < 2:
            v.append("G6 FLAG must cite >= 2 pieces of document / linked-claim evidence")

    # G7 shape ---------------------------------------------------------------------------------
    if not draft.citations:
        v.append("G7 no citations")
    if len(draft.reasoning.strip()) < 20:
        v.append("G7 reasoning too short")

    secondary = sorted({s for s in draft.secondary_reasons if PRECEDENCE[s] > PRECEDENCE[o]},
                       key=PRECEDENCE.get)[:3]
    cites = [{"kind": c.kind, "ref": c.ref, "quote": c.quote[:400]} for c in draft.citations]
    if v:
        return fallback(d, search, v, indicators)
    return GuardResult(passed=True, outcome=o, secondary_reasons=secondary, verdict_source="model",
                       reasoning=draft.reasoning.strip()[:1500], citations=cites, violations=[],
                       validated_indicators=indicators, response_to_adjuster=draft.response_to_adjuster)


def fallback(d: Dossier, search: ClauseSearch, reasons: list[str], indicators: list[dict] | None = None,
             response_to_adjuster: str | None = None) -> GuardResult:
    """Deterministic ROUTE. Cites only things code can stand behind.
    Used when the guard rejects the draft, when an agent errors or times out (risk-register.md #5), and for
    unknown perils. Cites the policy-period clause and one readable document, lists the code facts, and names the
    checks that failed. Source: DECISIONS.md 2026-12-03 (fallback to a labelled ROUTE); contracts.md
    verdict_source; problem-statement.md constraint (a human decides when the model can't be trusted)."""
    det = d.deterministic
    hits = search("policy period effective expiration date")
    cites = [{"kind": "clause", "ref": h["clause_id"], "quote": h["text"][:200]} for h in hits[:1]]
    for did in det.citable_documents[:1]:
        cites.append({"kind": "document", "ref": did, "quote": "document on file"})
    facts = (f"Code facts: in_term={det.in_term}, peril={det.peril_category}, coverage_matched={det.coverage_matched}, "
             f"repair/ACV={det.repair_to_acv_ratio}, net=" +
             (f"${det.net_estimate_usd:,}" if det.net_estimate_usd is not None else "n/a") + ".")
    reasoning = ("Automated recommendation withheld and routed to the adjuster: the model output failed "
                 f"{len(reasons)} check(s) ({'; '.join(r.split(' ', 1)[0] for r in reasons)}). " + facts)
    return GuardResult(passed=False, outcome="ROUTE", secondary_reasons=[], verdict_source="deterministic_fallback",
                       reasoning=reasoning[:1500], citations=cites, violations=reasons,
                       validated_indicators=indicators or [], response_to_adjuster=response_to_adjuster)
