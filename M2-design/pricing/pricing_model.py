"""ClaimSense pilot pricing calculator. Same method as the reference notebook (T-shirt sizes,
per-risk-class buffers, three pricing models, margin check). Stdlib only.

Usage: python pricing/pricing_model.py            (prints the worksheet)
       python pricing/pricing_model.py --json     (machine-readable, used to fill the .docx)

Where this comes from (traceability):
  - CHARTER.md section 8, week 2 milestone "SoW, pricing, architecture" (exit gate: SoW signed).
  - MILESTONES mirror CHARTER.md section 8 (M1-M5) plus the client's controls-review gate.
  - CRITERIA / bonus: success-criteria.md "The four required criteria" (part of the fee is paid
    per criterion met at the week-5 readout).
  - ACCESS_SLIP_WEEKS / access buffer: risk-register.md #1 (controls review and access approval slip).
  - CLOUD_CAP: risk-register.md #5 (latency or cost overrun); AWS + OpenAI usage is passed through.
"""
import json
import sys
from dataclasses import dataclass

# ---- Assumptions (every number used below is set here) ---------------------
TSHIRT = {"S": (3, 5), "M": (8, 12), "L": (15, 25), "XL": (30, 50)}
RISK_BUFFER = {"low": 1.10, "integration": 1.35, "access_politics": 1.80, "novel": 1.50}
BLENDED_DAY_RATE = 1600        # USD per person-day, blended FDE cost rate
TOOLING_OVERHEAD = 6000        # eval/labelling tooling, CI minutes, PM; excludes cloud + model usage
TEAM_FTE = 2.4                 # 2 FDEs full-time + engagement lead 2 days/week
WEEKS = 5
ACCESS_SLIP_WEEKS = 1.0        # expected controls-review slip
IDLE_SHARE_DURING_SLIP = 0.5   # we keep building on fixtures, so only half the team is blocked
TM_MARKUP, TM_CAP_MULTIPLE = 1.35, 1.25
FIXED_MARGIN, FLOOR_MARGIN, OUTCOME_FLOOR_MARGIN = 0.30, 0.20, 0.10
CRITERIA = 4                   # acceptance criteria that carry a bonus
BONUS_PER_CRITERION = 6250     # recommended model
OUTCOME_BONUS_PER_CRITERION = 10000  # pure outcome model (thinner floor, bigger bonus)
EXPECTED_CRITERIA_MET = 3      # planning assumption, not a promise
CLOUD_CAP = 2500               # AWS + OpenAI API, pass-through at cost


@dataclass
class Milestone:
    """One line of the estimate: a T-shirt size (person-day range) and a risk class (buffer)."""
    name: str
    size: str
    risk: str


MILESTONES = [
    Milestone("M1 Discovery and scoping", "S", "low"),
    Milestone("M2 SoW, architecture, contracts, synthetic data, AWS", "M", "low"),
    Milestone("M3 Production agents, retrieval, CI eval gate", "L", "novel"),
    Milestone("M4 Integration, access control, audit", "M", "integration"),
    Milestone("Controls review + clause sign-off (client gate)", "S", "access_politics"),
    Milestone("M5 150-case evals, dashboard, drill, runbook", "M", "novel"),
]


def compute():
    """Work out effort, cost, the three pricing models plus the recommended one, and the margins.

    Steps: person-days per milestone (low / expected / buffered high) -> cost at the day rate plus
    tooling -> T&M with cap, fixed price, pure outcome, and the recommended floor + per-criterion
    bonus -> margin after the access-slip buffer (risk-register.md #1).
    """
    rows, lo = [], 0.0
    exp = hi = 0.0
    for m in MILESTONES:
        a, b = TSHIRT[m.size]
        buf = RISK_BUFFER[m.risk]
        e, h = (a + b) / 2, b * buf
        rows.append({"milestone": m.name, "size": m.size, "range": f"{a}-{b}", "risk": m.risk,
                     "buffer": buf, "low": a, "exp": e, "high": round(h, 1)})
        lo, exp, hi = lo + a, exp + e, hi + h
    cost = {k: d * BLENDED_DAY_RATE + TOOLING_OVERHEAD for k, d in (("low", lo), ("exp", exp), ("high", hi))}
    capacity = TEAM_FTE * 5 * WEEKS
    buffer = ACCESS_SLIP_WEEKS * TEAM_FTE * 5 * IDLE_SHARE_DURING_SLIP * BLENDED_DAY_RATE

    c = cost["exp"]
    tm_exp = c * TM_MARKUP
    fixed = c / (1 - FIXED_MARGIN)
    out_floor = c / (1 - OUTCOME_FLOOR_MARGIN)
    floor = c / (1 - FLOOR_MARGIN)
    floor_r = round(floor / 500) * 500
    bonus_max = CRITERIA * BONUS_PER_CRITERION
    rec_exp = floor_r + EXPECTED_CRITERIA_MET * BONUS_PER_CRITERION
    models = {
        "tm_cap": {"expected": tm_exp, "cap": tm_exp * TM_CAP_MULTIPLE},
        "fixed": {"price": fixed, "margin_if_25pct_overrun": fixed - c * 1.25},
        "outcome": {"floor": out_floor, "bonus_per_criterion": OUTCOME_BONUS_PER_CRITERION,
                    "expected": out_floor + EXPECTED_CRITERIA_MET * OUTCOME_BONUS_PER_CRITERION,
                    "max": out_floor + CRITERIA * OUTCOME_BONUS_PER_CRITERION},
        "recommended": {"floor": floor_r, "bonus_per_criterion": BONUS_PER_CRITERION, "bonus_max": bonus_max,
                        "expected": rec_exp, "max": floor_r + bonus_max},
    }
    margin = {
        "floor_only": floor_r - c - buffer,
        "floor_only_pct": (floor_r - c - buffer) / floor_r,
        "expected": rec_exp - c - buffer,
        "expected_pct": (rec_exp - c - buffer) / rec_exp,
        "high_cost_case": floor_r + bonus_max - cost["high"],
        "annualised_revenue_per_fte": rec_exp / (TEAM_FTE * WEEKS) * 46,
    }
    return {"rows": rows, "days": {"low": lo, "exp": exp, "high": round(hi, 1)}, "capacity_days": capacity,
            "cost": cost, "access_buffer": buffer, "models": models, "margin": margin, "cloud_cap": CLOUD_CAP,
            "rate": BLENDED_DAY_RATE, "overhead": TOOLING_OVERHEAD}


def money(v):
    """Format a number as whole US dollars for the printed worksheet."""
    return f"${v:,.0f}"


if __name__ == "__main__":
    r = compute()
    if "--json" in sys.argv:
        print(json.dumps(r, indent=2))
        sys.exit()
    print(f"{'Milestone':55} Sz  range  risk             buf   low   exp   high")
    for x in r["rows"]:
        print(f"{x['milestone']:55} {x['size']:3} {x['range']:6} {x['risk']:16} {x['buffer']:.2f} {x['low']:5} {x['exp']:5.0f} {x['high']:6.1f}")
    d = r["days"]
    print(f"TOTAL person-days  low {d['low']:.0f} / expected {d['exp']:.0f} / high {d['high']:.0f}   "
          f"(team capacity {r['capacity_days']:.0f})")
    print("Cost  " + " / ".join(money(r["cost"][k]) for k in ("low", "exp", "high")))
    print("Access buffer", money(r["access_buffer"]))
    m = r["models"]
    print("T&M-cap  expected", money(m["tm_cap"]["expected"]), "cap", money(m["tm_cap"]["cap"]))
    print("Fixed    ", money(m["fixed"]["price"]), " margin if +25% overrun", money(m["fixed"]["margin_if_25pct_overrun"]))
    print("Outcome   floor", money(m["outcome"]["floor"]), "+", money(m["outcome"]["bonus_per_criterion"]), "/criterion; expected",
          money(m["outcome"]["expected"]), "max", money(m["outcome"]["max"]))
    print("RECOMMENDED floor", money(m["recommended"]["floor"]), "+", money(m["recommended"]["bonus_per_criterion"]),
          "/criterion (max", money(m["recommended"]["bonus_max"]), "); expected", money(m["recommended"]["expected"]),
          "max", money(m["recommended"]["max"]))
    g = r["margin"]
    print(f"Margin  floor-only {money(g['floor_only'])} ({g['floor_only_pct']:.1%})  expected {money(g['expected'])} "
          f"({g['expected_pct']:.1%})  high-cost case {money(g['high_cost_case'])}")
    print("Annualised revenue per FTE", money(g["annualised_revenue_per_fte"]))
