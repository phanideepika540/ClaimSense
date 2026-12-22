"""ClaimSense AI: claims-assessment co-pilot.

Fixed orchestration (code), in this order:
  identity -> entitlement (boundary) -> typed reads -> frozen dossier (deterministic)
  -> agents (model judgment) -> output guard (code) -> idempotent recommendation write.

Comments across the code base cite where each behaviour was asked for. Those names refer to:
  problem-statement.md, success-criteria.md (criteria 1-4, guardrails 1-5), data-findings.md (F1-F9),
  eval-cases.md, integrations.md, stakeholders.md, CHARTER.md (section 8 = milestone exit gates M1-M5)
                                                                              -> M1-discovery/
  contracts.md (rules R1-R12), architecture.md (data flows 1-14), risk-register.md (#1-#5) -> M2-design/
  DECISIONS.md (dated decisions), BUILD.md                                    -> repository root
  evals/README.md (golden-set families and labelling rules)                   -> evals/
The M3, M4 and M5 folders have no documents yet, so their requirements are cited from CHARTER.md section 8.
"""
PIPELINE_VERSION = "0.1.0"   # part of every recommendation's idempotency key (contracts.md R1)
