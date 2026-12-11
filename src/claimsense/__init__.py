"""ClaimSense AI: claims-assessment co-pilot.

Fixed orchestration (code), in this order:
  identity -> entitlement (boundary) -> typed reads -> frozen dossier (deterministic)
  -> agents (model judgment) -> output guard (code) -> idempotent recommendation write.
"""
PIPELINE_VERSION = "0.1.0"
