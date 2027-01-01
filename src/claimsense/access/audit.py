"""Append-only audit trail: one AuditRecord per call, granted or denied.

Two sinks, one interface (write / trail):
  - AuditSink: in memory, plus a JSONL file when `path` is set (CLI, tests, evals, compose).
  - DynamoAuditSink: a DynamoDB table (AWS; CLAIMSENSE_AUDIT_TABLE). The boundary's task role may only PutItem
    (and Query, for trail); no UpdateItem or DeleteItem anywhere, and every put is conditional on the key not
    existing, so a row can never be overwritten. If the table can't be written, the call fails (UpstreamError):
    no data access without an audit row.

Exactly one sink exists per deployment, owned by the data access boundary (DECISIONS.md 2026-12-21 "One audit
trail, owned by the boundary service"). The claimsense container writes its own `assess_claim` rows through the
boundary (DataAccessBoundary.record / RemoteBoundary.record), never into a sink of its own.

Source: contracts.md "Audit every call" and "Audit record"; success-criteria.md guardrail 1 ("100% of refusals
present in the audit trail"); CHARTER.md section 8, M4 exit gate "every call audited"; architecture.md flow 13.
"""
from __future__ import annotations

import itertools
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..contracts import AuditRecord
from ..integrations.errors import UpstreamError


def new_record(*, request_id: str, user: str, roles: tuple[str, ...], action: str, resource: str,
               decision: str, reason: str | None = None) -> AuditRecord:
    """Build one AuditRecord (who, what action, on which resource, granted or denied, and why)."""
    return AuditRecord(audit_id="AUD-" + uuid.uuid4().hex[:20], at=datetime.now(timezone.utc),
                       request_id=request_id, user=user, roles=list(roles), action=action,
                       resource=resource, decision=decision, reason=(reason or None) and reason[:200])


def claim_of(resource: str) -> str | None:
    """The claim a resource belongs to ("CLM-2024-1873/recommendations" -> "CLM-2024-1873"), else None."""
    head = resource.split("/", 1)[0]
    return head if head.startswith("CLM-") else None


def trail_by_claim(rows: list[AuditRecord], claim_id: str) -> list[AuditRecord]:
    """Every row of every request that touched the claim (its policy, documents and linked VIN included)."""
    rids = {r.request_id for r in rows if r.resource.startswith(claim_id)}
    return [r for r in rows if r.request_id in rids]


@dataclass
class AuditSink:
    """Holds audit records in memory and, when `path` is set, also appends each one to a JSONL file."""
    path: Path | None = None
    records: list[AuditRecord] = field(default_factory=list)

    def write(self, *, request_id: str, user: str, roles: tuple[str, ...], action: str, resource: str,
              decision: str, reason: str | None = None) -> AuditRecord:
        """Append one AuditRecord. There is no update or delete: append-only, as contracts.md "Audit record"
        requires."""
        rec = new_record(request_id=request_id, user=user, roles=roles, action=action, resource=resource,
                         decision=decision, reason=reason)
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
            rows = trail_by_claim(rows, claim_id)
        return rows

    def dev_reset(self, claim_id: str | None = None) -> int:
        """DEV ONLY, the one exception to append-only: erase the local trail (memory and JSONL), or only the
        requests that touched one claim, so a local demo can be re-recorded from a clean state. Reached only through
        /dev/reset on the in-process fixture setup. DynamoAuditSink has no such method, so the AWS trail can't be
        erased (its task role has no DeleteItem either). Returns the number of rows removed."""
        rows = self.trail()
        drop = {r.audit_id for r in (trail_by_claim(rows, claim_id) if claim_id else rows)}
        kept = [r for r in rows if r.audit_id not in drop]
        self.records[:] = [r for r in self.records if r.audit_id not in drop]
        if self.path and self.path.exists():
            self.path.write_text("".join(r.model_dump_json() + "\n" for r in kept), encoding="utf-8")
        return len(rows) - len(kept)


class DynamoAuditSink:
    """The audit trail in a DynamoDB table (AWS).

    Table: partition key `request_id`, sort key `sk` = "<at ISO>#<seq>#<audit_id>" (write order inside a request;
    a request is handled by one boundary process, whose counter breaks same-microsecond ties), and a
    sparse index `by_claim` (partition key `claim_id`, set only on rows whose resource is a claim) for a claim's
    trail. The infra stack (infra/claimsense_infra/app_stack.py) creates it with the same names."""
    CLAIM_INDEX = "by_claim"

    def __init__(self, table_name: str, table=None):
        if table is None:
            import boto3                                  # only needed on AWS; tests pass a fake table
            table = boto3.resource("dynamodb").Table(table_name)
        self.table = table
        self._seq = itertools.count()

    def write(self, *, request_id: str, user: str, roles: tuple[str, ...], action: str, resource: str,
              decision: str, reason: str | None = None) -> AuditRecord:
        """Put one row; refuse to overwrite. Any failure fails the call (no access without an audit row)."""
        rec = new_record(request_id=request_id, user=user, roles=roles, action=action, resource=resource,
                         decision=decision, reason=reason)
        item = {k: v for k, v in rec.model_dump(mode="json").items() if v is not None}
        item["sk"] = f"{item['at']}#{next(self._seq):09d}#{rec.audit_id}"   # same-microsecond rows keep order
        if claim := claim_of(resource):
            item["claim_id"] = claim
        try:
            self.table.put_item(Item=item,
                                ConditionExpression="attribute_not_exists(request_id) AND attribute_not_exists(sk)")
        except Exception as e:                            # never let a call through unaudited
            raise UpstreamError(f"audit store unavailable ({type(e).__name__})") from e
        return rec

    def _query(self, **kw) -> list[dict]:
        items, start = [], None
        while True:
            page = self.table.query(**kw, **({"ExclusiveStartKey": start} if start else {}))
            items += page.get("Items", [])
            start = page.get("LastEvaluatedKey")
            if not start:
                return items

    def _rows(self, request_id: str) -> list[AuditRecord]:
        items = self._query(KeyConditionExpression="request_id = :r", ExpressionAttributeValues={":r": request_id})
        return [AuditRecord.model_validate({k: v for k, v in i.items() if k not in ("sk", "claim_id")})
                for i in items]

    def trail(self, request_id: str | None = None, claim_id: str | None = None) -> list[AuditRecord]:
        """One request's rows (time order), or every request that touched a claim."""
        if request_id:
            rows = self._rows(request_id)
            return trail_by_claim(rows, claim_id) if claim_id else rows
        if claim_id:
            hits = self._query(IndexName=self.CLAIM_INDEX, KeyConditionExpression="claim_id = :c",
                               ExpressionAttributeValues={":c": claim_id})
            rids = sorted({h["request_id"] for h in hits})
            return [r for rid in rids for r in self._rows(rid)]
        raise ValueError("trail needs request_id or claim_id")
