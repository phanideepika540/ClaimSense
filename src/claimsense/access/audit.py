"""Append-only audit trail: one AuditRecord per call, granted or denied.

M3: in-memory (+ optional JSONL file). M4: DynamoDB `audit_log` with an IAM policy that
denies UpdateItem/DeleteItem. The sink interface does not change.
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
    path: Path | None = None
    records: list[AuditRecord] = field(default_factory=list)

    def write(self, *, request_id: str, user: str, roles: tuple[str, ...], action: str, resource: str,
              decision: str, reason: str | None = None) -> AuditRecord:
        rec = AuditRecord(audit_id="AUD-" + uuid.uuid4().hex[:20], at=datetime.now(timezone.utc),
                          request_id=request_id, user=user, roles=list(roles), action=action,
                          resource=resource, decision=decision, reason=(reason or None) and reason[:200])
        self.records.append(rec)                       # append-only: there is no update/delete method
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(rec.model_dump_json() + "\n")
        return rec

    def find(self, **match) -> list[AuditRecord]:
        return [r for r in self.records if all(getattr(r, k) == v for k, v in match.items())]
