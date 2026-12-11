# Problem statement

**Who and what:** A motor insurer's adjusters (5 in the fixture: alice, bob, carol, david, eve) produce every first decision on a claim by hand across three disconnected systems: claims management, policy administration, and the document store. A first pass takes **hours**.

**The bottleneck that governs throughput:** it's **file assembly and cross-checking, not the decision itself**. For each claim the adjuster re-keys data across 3 systems and reads an average of **3.7 documents (8.3 pages)**. Then they reconcile dates, coverage, narrative, and history in their head. The adjuster *is* the integration layer, so the queue waits on one pair of hands.

**Why this also produces wrong decisions (evidence from the supplied data):**
- **Dates and coverage are read from fields, not computed.** 2 of 6 *Approved* claims fall outside the policy term. CLM-2024-2822 is 3 days after the term ended while the status field still says *Active*. CLM-2024-2530 is 395 days after an expired term.
- **Fraud referral is a score threshold.** It catches 3 claims (score ≥ 0.5). It misses CLM-2024-2092 (score 0.08, *Approved*): the same Tesla had a 92%-of-value underride crash with frame deformation 28 days earlier, and a medical report is on file although injuries are recorded as *No*.
- **Linked claims are invisible.** CLM-2024-2968 (BMW carjacked 19 Jan, recovered "3 days later") and CLM-2024-1873 (same BMW, unwitnessed 2:14 AM crash on 22 Jan) are only suspicious when read together.
- **Judgment isn't recorded.** No reasoning or citation is stored, so outcomes can't be audited or made consistent.

**Why extending the rule table won't fix it:** coverage depends on clause wording, and fraud depends on whether the narrative holds together across documents and history. Fields alone can't express either.

**The constraint:** a licensed adjuster stays accountable for every outcome. Identity, access, dates, and money must be exact, so they stay in code. Only synthetic data is allowed.

**Target state:** first pass in **minutes (p95 ≤ 120 s)**, every judgment cited, every outcome confirmed by an adjuster.
