"""
Reproduces the exact example from the assignment:

  3 pending sales of ₹40 each (brand_1, john_doe)
  -> advance payout = 10% of ₹120 = ₹12 total (₹4 per sale)
  -> reconciliation: 1 rejected, 2 approved
  -> expected final payout = -4 + 36 + 36 = ₹68

Run with the server already up on localhost:8000.
"""
import requests

BASE = "http://localhost:8000"


def main():
    # 1. Create user
    user = requests.post(f"{BASE}/users", json={"name": "john_doe"}).json()
    user_id = user["id"]
    print(f"Created user: {user_id}")

    # 2. Create 3 pending sales of ₹40 each
    sale_ids = []
    for _ in range(3):
        sale = requests.post(
            f"{BASE}/sales",
            json={"userId": user_id, "brand": "brand_1", "earning": 40},
        ).json()
        sale_ids.append(sale["id"])
    print(f"Created sales: {sale_ids}")

    # 3. Run advance payout job
    job_result = requests.post(f"{BASE}/jobs/advance-payout").json()
    print(f"Advance job result: {job_result}")
    assert len(job_result["processed"]) == 3
    for p in job_result["processed"]:
        assert p["amount"] == 4.0, f"expected 4.0 advance, got {p['amount']}"

    balance_after_advance = requests.get(f"{BASE}/users/{user_id}/balance").json()
    print(f"Balance after advance: {balance_after_advance}")
    assert balance_after_advance["balance"] == 12.0

    # 3b. Run the job AGAIN to prove idempotency -- no double payment
    job_result_2 = requests.post(f"{BASE}/jobs/advance-payout").json()
    print(f"Advance job re-run result (should skip all 3): {job_result_2}")
    assert len(job_result_2["processed"]) == 0
    assert job_result_2["skipped_count"] == 3

    balance_unchanged = requests.get(f"{BASE}/users/{user_id}/balance").json()
    assert balance_unchanged["balance"] == 12.0, "Balance must not change on re-run!"

    # 4. Reconcile: sale 0 -> rejected, sale 1 & 2 -> approved
    r0 = requests.post(f"{BASE}/sales/{sale_ids[0]}/reconcile", json={"status": "rejected"}).json()
    r1 = requests.post(f"{BASE}/sales/{sale_ids[1]}/reconcile", json={"status": "approved"}).json()
    r2 = requests.post(f"{BASE}/sales/{sale_ids[2]}/reconcile", json={"status": "approved"}).json()

    print(f"Reconciliation 0 (rejected): {r0}")
    print(f"Reconciliation 1 (approved): {r1}")
    print(f"Reconciliation 2 (approved): {r2}")

    assert r0["adjustmentAmount"] == -4.0
    assert r1["adjustmentAmount"] == 36.0
    assert r2["adjustmentAmount"] == 36.0

    # This matches the assignment's "Final Payout = 68" -- the amount moved
    # AT reconciliation time (on top of the 12 advance already paid earlier).
    reconciliation_time_payout = r0["adjustmentAmount"] + r1["adjustmentAmount"] + r2["adjustmentAmount"]
    print(f"Reconciliation-time payout (assignment's 'Final Payout'): {reconciliation_time_payout}")
    assert reconciliation_time_payout == 68.0

    # 4b. Try reconciling sale 0 again -- must be rejected (idempotency)
    resp = requests.post(f"{BASE}/sales/{sale_ids[0]}/reconcile", json={"status": "approved"})
    print(f"Re-reconcile attempt status={resp.status_code}, body={resp.json()}")
    assert resp.status_code == 400

    # 5. Total lifetime balance = advance already paid (12) + reconciliation
    # payout (68) = 80. This is the actual withdrawable balance -- the
    # ledger correctly tracks EVERYTHING ever paid to the user, not just
    # the reconciliation-time delta.
    final_balance = requests.get(f"{BASE}/users/{user_id}/balance").json()
    print(f"TOTAL LIFETIME BALANCE (advance + reconciliation): {final_balance}")
    assert final_balance["balance"] == 80.0, f"Expected 80.0, got {final_balance['balance']}"

    # 6. Ledger audit trail
    ledger = requests.get(f"{BASE}/users/{user_id}/ledger").json()
    print(f"\nLedger has {len(ledger)} entries:")
    for e in ledger:
        print(f"  {e['type']:20s} {e['amount']:+.2f}")

    # 7. Withdrawal flow
    w = requests.post(f"{BASE}/users/{user_id}/withdrawals", json={"amount": 80}).json()
    print(f"\nWithdrawal initiated: {w}")
    assert w["status"] == "initiated"

    balance_after_withdrawal = requests.get(f"{BASE}/users/{user_id}/balance").json()
    print(f"Balance after withdrawal: {balance_after_withdrawal}")
    assert balance_after_withdrawal["balance"] == 0.0

    # 8. Try withdrawing again immediately -> should hit 24h cooldown
    resp2 = requests.post(f"{BASE}/users/{user_id}/withdrawals", json={"amount": 1})
    print(f"Immediate re-withdrawal attempt: status={resp2.status_code}, body={resp2.json()}")
    assert resp2.status_code == 400

    # 9. Simulate the withdrawal FAILING -> money credited back
    fail_result = requests.post(f"{BASE}/withdrawals/{w['id']}/fail", json={"reason": "failed"}).json()
    print(f"\nWithdrawal marked failed: {fail_result}")

    balance_after_failure = requests.get(f"{BASE}/users/{user_id}/balance").json()
    print(f"Balance after failure recovery: {balance_after_failure}")
    assert balance_after_failure["balance"] == 80.0, "Failed withdrawal must credit balance back"

    # 9b. Fail it again -- must be idempotent, no double credit
    fail_result_2 = requests.post(f"{BASE}/withdrawals/{w['id']}/fail", json={"reason": "failed"}).json()
    balance_after_double_fail = requests.get(f"{BASE}/users/{user_id}/balance").json()
    print(f"Balance after double-fail attempt (should still be 80): {balance_after_double_fail}")
    assert balance_after_double_fail["balance"] == 80.0, "Double-fail must not double-credit!"

    print("\n✅ ALL ASSERTIONS PASSED — reconciliation payout matches assignment's ₹68 exactly;"
          " total lifetime balance is ₹80 (₹12 advance + ₹68 reconciliation).")


if __name__ == "__main__":
    main()
