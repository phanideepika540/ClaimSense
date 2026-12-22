"""Mock POLICY ADMINISTRATION system (read-only).

  GET /policies/{policy_id}  -> raw policy record, INCLUDING holder names and the (untrusted)
                                policy_status, as the source system emits them. ClaimSense's
                                adapter drops the names and renames the status.

Source: contracts.md section 2; data-findings.md F1 (stale status on POL-TXA-89582); contracts.md "Minimise".
"""
from __future__ import annotations

from .common import ApiError, as_json_types, create_app, read_csv

INTS = {"vehicle_year", "vehicle_acv_usd", "collision_deductible_usd", "comprehensive_deductible_usd",
        "medpay_limit_usd"}
POLICIES = {r["policy_id"]: as_json_types(r, INTS) for r in read_csv("claimsense_policies.csv")}

app = create_app("policy-admin")


@app.get("/policies/{policy_id}")
def get_policy(policy_id: str):
    """GET /policies/{policy_id}: the raw policy row, or 404."""
    p =POLICIES.get(policy_id)
    if not p:
        raise ApiError(404, "not_found", "policy not found")
    return p
