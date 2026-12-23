"""DynamoDB audit sink (AWS) against a fake table that behaves like DynamoDB where it matters: conditional puts,
key-ordered queries, a keys-only sparse index, and paging. Also the boundary with this sink: refusals audited,
and no data handed out when the audit store is down."""
import pytest

from claimsense.access.audit import DynamoAuditSink, claim_of
from claimsense.access.boundary import DataAccessBoundary
from claimsense.access.identity import resolve_caller
from claimsense.integrations.errors import Forbidden, UpstreamError


class ConditionalCheckFailed(Exception):
    pass


class FakeTable:
    """Just enough DynamoDB: items keyed by (request_id, sk); index by_claim is KEYS_ONLY and sparse."""

    def __init__(self, page_size=2, fail=False):
        self.items, self.page_size, self.fail, self.calls = [], page_size, fail, []

    def put_item(self, Item, ConditionExpression):
        self.calls.append(("put", ConditionExpression))
        if self.fail:
            raise RuntimeError("ResourceNotFoundException")
        if any(i["request_id"] == Item["request_id"] and i["sk"] == Item["sk"] for i in self.items):
            raise ConditionalCheckFailed()
        self.items.append(dict(Item))

    def query(self, KeyConditionExpression, ExpressionAttributeValues, IndexName=None, ExclusiveStartKey=None):
        key = "claim_id" if IndexName else "request_id"
        (val,) = ExpressionAttributeValues.values()
        rows = sorted((i for i in self.items if i.get(key) == val), key=lambda i: i["sk"])
        if IndexName:
            rows = [{"request_id": i["request_id"], "sk": i["sk"], "claim_id": i["claim_id"]} for i in rows]
        start = ExclusiveStartKey["n"] if ExclusiveStartKey else 0
        out = {"Items": rows[start:start + self.page_size]}
        if start + self.page_size < len(rows):
            out["LastEvaluatedKey"] = {"n": start + self.page_size}
        return out

    # deliberately no update_item / delete_item: the sink must never need them


def _write(sink, rid, resource, decision="granted", user="carol", action="read_claim", reason=None):
    return sink.write(request_id=rid, user=user, roles=("adjuster",), action=action, resource=resource,
                      decision=decision, reason=reason)


def test_write_is_conditional_and_shapes_the_item():
    t = FakeTable()
    rec = _write(DynamoAuditSink("t", table=t), "req-1", "CLM-2024-1873/recommendations")
    [(_, cond)] = t.calls
    assert cond == "attribute_not_exists(request_id) AND attribute_not_exists(sk)"
    [item] = t.items
    assert item["request_id"] == "req-1" and item["claim_id"] == "CLM-2024-1873"
    assert item["sk"].startswith(item["at"] + "#") and item["sk"].endswith("#" + rec.audit_id)
    assert "reason" not in item                                                       # None is not stored


def test_rows_without_a_claim_stay_out_of_the_index():
    t = FakeTable()
    _write(DynamoAuditSink("t", table=t), "req-1", "assigned_adjuster=carol", action="list_claims")
    assert "claim_id" not in t.items[0]
    assert claim_of("POL-TXA-88113") is None and claim_of("CLM-2024-1873") == "CLM-2024-1873"


def test_trail_by_request_pages_and_keeps_time_order():
    sink = DynamoAuditSink("t", table=FakeTable(page_size=2))
    ids = [_write(sink, "req-1", f"CLM-2024-1873/doc{i}").audit_id for i in range(5)]
    _write(sink, "req-2", "CLM-2024-2092")
    rows = sink.trail(request_id="req-1")
    assert [r.audit_id for r in rows] == ids and all(r.request_id == "req-1" for r in rows)


def test_trail_by_claim_returns_whole_requests():
    sink = DynamoAuditSink("t", table=FakeTable())
    _write(sink, "req-1", "CLM-2024-1873")
    _write(sink, "req-1", "POL-TXA-88113", action="read_policy")     # same request, not a claim resource
    _write(sink, "req-2", "CLM-2024-2092")
    rows = sink.trail(claim_id="CLM-2024-1873")
    assert {(r.request_id, r.resource) for r in rows} == {("req-1", "CLM-2024-1873"), ("req-1", "POL-TXA-88113")}
    with pytest.raises(ValueError):
        sink.trail()


def test_failed_write_fails_the_call_without_details():
    with pytest.raises(UpstreamError) as e:
        _write(DynamoAuditSink("t", table=FakeTable(fail=True)), "req-1", "CLM-2024-1873")
    assert "audit store unavailable" in e.value.message


def test_boundary_with_dynamo_sink_audits_refusals(systems):
    t = FakeTable()
    b = DataAccessBoundary(systems, DynamoAuditSink("t", table=t), linked_summary_allowed=True)
    with pytest.raises(Forbidden):
        b.read_claim(resolve_caller("alice", request_id="req-x"), "CLM-2024-1873")
    [row] = b.audit.trail(request_id="req-x")
    assert (row.user, row.decision, row.resource) == ("alice", "denied", "CLM-2024-1873")


def test_boundary_hands_out_nothing_when_audit_is_down(systems):
    b = DataAccessBoundary(systems, DynamoAuditSink("t", table=FakeTable(fail=True)), linked_summary_allowed=True)
    with pytest.raises(UpstreamError):
        b.read_claim(resolve_caller("carol"), "CLM-2024-1873")


def test_app_picks_dynamo_when_table_is_set(monkeypatch):
    import dataclasses
    import claimsense.app as app_mod
    monkeypatch.setattr(app_mod, "SETTINGS", dataclasses.replace(app_mod.SETTINGS, audit_table="claimsense-audit",
                                                                 backend="fixture"))
    made = {}
    monkeypatch.setattr(app_mod, "DynamoAuditSink", lambda name: made.setdefault("name", name) and FakeTable())
    app_mod.build_boundary(persist=True)
    assert made == {"name": "claimsense-audit"}
