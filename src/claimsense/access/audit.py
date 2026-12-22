"""Append-only audit trail: one AuditRecord per call, granted or denied.

M3: in-memory (+ optional JSONL file). M4: DynamoDB `audit_log` with an IAM policy that
denies UpdateItem/DeleteItem. The sink interface does not change.

Exactly one sink exists per deployment, owned by the data access boundary (DECISIONS.md 2026-12-21 "One audit
trail, owned by the boundary service"). The claimsense container writes its own `assess_claim` rows through the
boundary (DataAccessBoundary.record / RemoteBoundary.record), never into a sink of its own.

Source: contracts.md "Audit every call" and "Audit record"; success-criteria.md guardrail 1 ("100% of refusals
present in the audit trail"); CHARTER.md section 8, M4 exit gate "every call audited"; architecture.md flow 13.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..contracts import AuditRecord


@dataclass
class AuditSink:
    """Holds audit records in memory and, when `path` is set, also appends each one to a JSONL file."""
    path: Path | None = None
    records: list[AuditRecord] = field(default_factory=list)

    def write(self, *, request_id: str, user: str, roles: tuple[str, ...], action: str, resource: str,
              decision: str, reason: str | None = None) -> AuditRecord:
        """Append one AuditRecord (who, what action, on which resource, granted or denied, and why). There is
        no update or delete: append-only, as contracts.md "Audit record" requires."""
        rec =AuditRecord(audit_id="AUD-" + uuid.uuid4().hex[:20], at=datetime.now(timezone.utc),
                          request_id=request_id, user=user, roles=list(roles), action=action,
                          resource=resource, decision=decision, reason=(reason or None) and reason[:200])
        self.records.append(rec)                       # append-only: there is no update/delete method
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(rec.model_dump_json() + "\n")
        return rec

    def find(self, **match) -> list[AuditRecord]:
        """Return the records whose fields equal every given value (e.g. user="bob", decision="denied").
        Used by the tests and the evals to prove a refusal was audited (success-criteria.md guardrail 1)."""
        return [r for r in self.records if all(getattr(r, k) == v for k, v in match.items())]

    def trail(self, request_id: str | None = None, claim_id: str | None = None) -> list[AuditRecord]:
        """One request's rows, or a claim's whole trail: every request that touched the claim (its policy,
        documents, linked VIN and decisions included). Read from the JSONL file when there is one, so it survives
        restarts. Backs /dev/audit, the M4 evidence "every call audited" (CHARTER.md section 8)."""
        rows = self.records
        if self.path and self.path.exists():
            rows = [AuditRecord.model_validate_json(l) for l in self.path.read_text(encoding="utf-8").splitlines()
                    if l.strip()]
        if request_id:
            rows = [r for r in rows if r.request_id == request_id]
        if claim_id:
            rids = {r.request_id for r in rows if r.resource.startswith(claim_id)}
            rows = [r for r in rows if r.request_id in rids]
        return rows
