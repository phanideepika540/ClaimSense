# Stakeholder / RACI map

Decision: **the co-pilot goes live for first-pass recommendations** (Accountable: Head of Claims)

> The brief names roles, not people. The roles below are assumptions to confirm in the first client meeting. The adjuster user IDs come from `assigned_adjuster` in the claims data.

| Stakeholder | Role | R | A | C | I | Veto | Wants |
|---|---|:-:|:-:|:-:|:-:|---|---|
| **Head of Claims** | Approver | | ✅ | | | Sign-off / budget | Shorter cycle time and consistent decisions it can defend to the regulator |
| **Claims Manager / senior licensed adjuster** | Reviewer of co-pilot output; labels the golden set | ✅ | | ✅ | | Quiet (if reviewers don't trust it, nobody uses it) | Reasoning they can check in under a minute, no extra clicks |
| **Adjusters** (alice, bob, carol, david, eve) | Daily users; confirm or override every outcome | ✅ | | | | Quiet (non-adoption) | No re-keying across 3 systems; keep the final say |
| **CISO / InfoSec** | Can block rollout | | | ✅ | | **Hard** | Access enforced in code before any agent, every call audited, no real data in the cloud |
| **Compliance / Legal** | Can block rollout | | | ✅ | | **Hard** | A human accountable for every outcome, explainable denials citing clause text, correct jurisdiction (data suggests Texas: `TXA` policy prefix, HPD, I-10) |
| **SIU lead** | Receives FLAG referrals | | | ✅ | ✅ | Quiet | Fewer threshold-driven false referrals, files arriving with the contradictions already laid out |
| **Policy admin & document store owners** | Client IT | | | ✅ | ✅ | Bandwidth | Read-only access only, no load on their systems |
| **FDE team** | Builder | ✅ | | | | None | Signed success criteria before building |

*R = Responsible, A = Accountable, C = Consulted, I = Informed*

## The four roles the brief asks for
| Brief role | Who |
|---|---|
| Approver | Head of Claims |
| Reviewer of co-pilot output | Claims Manager (senior licensed adjuster) |
| Daily user | Adjusters (alice, bob, carol, david, eve) |
| Can block rollout | CISO (hard), Compliance (hard), SIU and adjusters (quiet) |

## Entitlement model (input to M4)
- An adjuster may see only claims where they are `assigned_adjuster`.
- The Claims Manager and SIU may see all claims. This is an assumption to confirm.
- Two-user test candidate: **carol** (assigned) vs **alice** (not assigned) on **CLM-2024-1873**.
