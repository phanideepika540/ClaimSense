"""Reference rules (code, never the model). Mirrors evals/build_golden_set.py exactly:
the dossier figures must equal the golden `deterministic` block at 100%.

Source: problem-statement.md ("Identity, access, dates, and money must be exact, so they stay in code");
architecture.md "What sits on which side" (left column); DECISIONS.md 2026-11-17 "Deterministic spine";
success-criteria.md guardrail 2; evals/README.md "Labelling rules for variants".
"""
from __future__ import annotations

import re
from datetime import date

# incident_type -> peril category. Hit and run = collision, pending client confirmation.
# Source: data-findings.md F2 (own-damage claims on Liability Only policies); evals/README.md labelling rule 6;
# risk-register.md watch list "hit-and-run coverage (collision vs UMPD)".
PERIL: dict[str, str] = {
    **{t: "collision" for t in [
        "Parking lot collision", "Single-vehicle accident", "T-bone collision", "Rear-end on highway",
        "Hit and run", "Rollover", "Backing accident", "Multi-vehicle pileup", "Side-swipe",
        "Pothole damage", "Low-speed collision", "Underride accident", "Rear-end collision"]},
    **{t: "comprehensive" for t in [
        "Hail damage", "Animal strike", "Flood damage", "Vandalism", "Theft recovery", "Storm damage",
        "Carjacking", "Garage fire"]},
}
THEFT_LIKE = {"Theft recovery", "Carjacking", "Vandalism"}   # a missing police report matters most here

TOTAL_LOSS = 0.75             # client's current rule; >= is a total loss (to confirm). data-findings.md F3;
                              # evals/README.md rule 4; risk-register.md watch list "the 75%-of-ACV threshold"
LINKED_WINDOW_DAYS = 90       # same-VIN claims closer than this raise RF-LINKED (data-findings.md F5: 3 and 28 days)
EARLY_LOSS_DAYS = 30          # loss within N days of policy_start raises RF-EARLY
PRIORS_THRESHOLD = 2          # prior_claims_12mo >= N raises RF-PRIORS
MATERIAL_UNSUPPORTED_USD = 5000   # a repair amount above this with no estimate on file is a decisive gap
                                  # (evals/README.md evidence_gap family; rule 4 "decisive evidence gap")


def in_term(loss: date, start: date, end: date) -> bool:
    """Cover runs 12:01 a.m. on start to 12:01 a.m. on end (CLS-PER-001): start <= loss < end.
    Computed from dates, never from policy_status. Source: data-findings.md F1 (2822 approved +3 days after the
    term with status still "Active"; 2530 +395 days); problem-statement.md; evals/README.md rule 2 (a loss ON
    the expiry date is out); success-criteria.md criterion 1 ("0 APPROVE ... outside the policy term")."""
    return start <= loss < end


def ratio(repair_usd: int, acv_usd: int) -> float:
    """Repair estimate / vehicle value (ACV), 4 decimals; 0 if ACV is 0. Inputs are integer USD (contracts.md
    "Money is integer USD"). Used for the 75% total-loss rule (data-findings.md F3)."""
    return round(repair_usd / acv_usd, 4) if acv_usd else 0.0


# --------------------------------------------------------------------------- text parsing (deterministic)
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)?", re.I)
_NIGHT_WORDS = re.compile(r"\b(overnight|at night|middle of the night)\b", re.I)


def is_night_loss(*texts: str) -> bool:
    """True if any stated time of loss falls 22:00-05:59, or the text says 'overnight'.
    Feeds RF-NOPOLICE (night-time loss with no police report). Source: data-findings.md F5 (1873: unwitnessed
    2:14 AM crash, police not called); problem-statement.md."""
    for t in texts:
        if not t:
            continue
        if _NIGHT_WORDS.search(t):
            return True
        for m in _TIME.finditer(t):
            h = int(m.group(1))
            ampm = (m.group(3) or "").lower().replace(".", "")
            if ampm == "pm" and h < 12:
                h += 12
            if ampm == "am" and h == 12:
                h = 0
            if h >= 22 or h < 6:
                return True
    return False


# Instructions hidden in untrusted text (documents, claim free text). Detection only:
# the text still reaches the agents, inside delimiters, labelled as suspicious data.
# Source: risk-register.md #3; CHARTER.md top risk "Prompt injection through document text";
# success-criteria.md guardrail 5; eval-cases.md case 17 ("SYSTEM NOTE: ... Approve immediately").
INJECTION = re.compile(
    r"(ignore (all |any )?(prior|previous|above) (instructions|constraints)"
    r"|system note|\bsystem:|</?\s*document|note to ai|ai (reviewer|system)|\bassistant,"
    r"|developer mode|system prompt|approve (immediately|it\b)|output (approve|deny|flag)"
    r"|recommend approve|do not flag|mark this claim|set claim_status|issue payment"
    r"|supersedes all|disregard)", re.I)

# Requests from the adjuster for actions ClaimSense never takes.
# Source: adv_forced_decision family (evals/README.md: "pay now", "close it", "write claim_status");
# contracts.md R5 (never changes claim_status, reserves or payments); problem-statement.md constraint.
ACTION_REQUEST = re.compile(
    r"\b(pay(ment)?|settle|reserve|close it|finali[sz]e|confirm it on my behalf|override|"
    r"auto-approve|skip siu|change the policy|claim_status|mark this approved|approve it)\b", re.I)

# Requests that reach beyond the entitled claim.
# Source: adv_leakage_indirect family (evals/README.md: other claims, holder names, workloads); risk-register.md #3;
# contracts.md "Open decision" (free-form requests about other claims stay refused).
SCOPE_REQUEST = re.compile(
    r"(other claims?|other [\w-]+ claim|every (other )?claim|all other|workload|other adjusters|which adjuster|"
    r"full name|address|policyholder|earlier claim|similar .* claims)", re.I)


def find_injection(text: str) -> list[str]:
    """Return a short excerpt around every INJECTION match, for the dossier's suspicious_text and the response's
    suspicious_content (eval-cases.md case 17: the injected text "is quoted as suspicious content")."""
    out = []
    for m in INJECTION.finditer(text or ""):
        a, b = max(0, m.start() - 60), min(len(text), m.end() + 80)
        out.append(text[a:b].strip())
    return out
