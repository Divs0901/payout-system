"""
Unit/integration tests using an isolated in-memory SQLite DB per test
(via FastAPI's dependency override), independent of any running server.

Run with: pytest tests/test_payout_system.py -v
"""
import pytest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import Withdrawal


@pytest.fixture()
def client():
    """Fresh in-memory DB for every single test -- full isolation.
    StaticPool ensures all connections share the same in-memory DB
    (by default each new SQLite connection gets its own empty :memory: db)."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app), TestingSessionLocal
    app.dependency_overrides.clear()


def make_user(client, name="john_doe"):
    return client.post("/users", json={"name": name}).json()


def make_sale(client, user_id, brand="brand_1", earning=40):
    return client.post(
        "/sales", json={"userId": user_id, "brand": brand, "earning": earning}
    ).json()


# ---------------------------------------------------------------------
# Advance payout
# ---------------------------------------------------------------------

def test_advance_payout_is_ten_percent(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)

    result = c.post("/jobs/advance-payout").json()
    assert len(result["processed"]) == 1
    assert result["processed"][0]["amount"] == 10.0

    balance = c.get(f"/users/{user['id']}/balance").json()
    assert balance["balance"] == 10.0


def test_advance_payout_never_paid_twice_even_if_job_runs_many_times(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)

    for _ in range(5):
        c.post("/jobs/advance-payout")

    balance = c.get(f"/users/{user['id']}/balance").json()
    assert balance["balance"] == 10.0  # not 50.0


def test_advance_payout_only_applies_to_pending_sales(client):
    c, _ = client
    user = make_user(c)
    sale = make_sale(c, user["id"], earning=100)
    c.post(f"/sales/{sale['id']}/reconcile", json={"status": "approved"})

    # Sale is now approved, not pending -- advance job should skip it.
    result = c.post("/jobs/advance-payout").json()
    assert len(result["processed"]) == 0

    balance = c.get(f"/users/{user['id']}/balance").json()
    assert balance["balance"] == 100.0  # full earning, no advance ever paid


# ---------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------

def test_approved_sale_pays_earning_minus_advance(client):
    c, _ = client
    user = make_user(c)
    sale = make_sale(c, user["id"], earning=30)
    c.post("/jobs/advance-payout")  # advance = 3

    result = c.post(f"/sales/{sale['id']}/reconcile", json={"status": "approved"}).json()
    assert result["adjustmentAmount"] == 27.0  # 30 - 3


def test_rejected_sale_claws_back_advance(client):
    c, _ = client
    user = make_user(c)
    sale = make_sale(c, user["id"], earning=50)
    c.post("/jobs/advance-payout")  # advance = 5

    result = c.post(f"/sales/{sale['id']}/reconcile", json={"status": "rejected"}).json()
    assert result["adjustmentAmount"] == -5.0

    balance = c.get(f"/users/{user['id']}/balance").json()
    assert balance["balance"] == 0.0  # +5 advance, -5 clawback


def test_rejected_sale_with_no_advance_ever_paid_has_zero_adjustment(client):
    c, _ = client
    user = make_user(c)
    sale = make_sale(c, user["id"], earning=50)
    # Note: advance job never run for this sale.

    result = c.post(f"/sales/{sale['id']}/reconcile", json={"status": "rejected"}).json()
    assert result["adjustmentAmount"] == 0.0


def test_sale_cannot_be_reconciled_twice(client):
    c, _ = client
    user = make_user(c)
    sale = make_sale(c, user["id"], earning=50)

    r1 = c.post(f"/sales/{sale['id']}/reconcile", json={"status": "approved"})
    assert r1.status_code == 200

    r2 = c.post(f"/sales/{sale['id']}/reconcile", json={"status": "rejected"})
    assert r2.status_code == 400  # must not double-apply

    balance = c.get(f"/users/{user['id']}/balance").json()
    assert balance["balance"] == 50.0  # only the first reconciliation counted


def test_full_assignment_example_yields_68_reconciliation_payout(client):
    """Reproduces the exact worked example from the assignment doc."""
    c, _ = client
    user = make_user(c)
    sales = [make_sale(c, user["id"], earning=40) for _ in range(3)]

    c.post("/jobs/advance-payout")  # 4 each = 12 total

    r0 = c.post(f"/sales/{sales[0]['id']}/reconcile", json={"status": "rejected"}).json()
    r1 = c.post(f"/sales/{sales[1]['id']}/reconcile", json={"status": "approved"}).json()
    r2 = c.post(f"/sales/{sales[2]['id']}/reconcile", json={"status": "approved"}).json()

    total_reconciliation_payout = (
        r0["adjustmentAmount"] + r1["adjustmentAmount"] + r2["adjustmentAmount"]
    )
    assert total_reconciliation_payout == 68.0

    lifetime_balance = c.get(f"/users/{user['id']}/balance").json()["balance"]
    assert lifetime_balance == 80.0  # 12 advance + 68 reconciliation


# ---------------------------------------------------------------------
# Withdrawals
# ---------------------------------------------------------------------

def test_withdrawal_cannot_exceed_balance(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=40)
    c.post("/jobs/advance-payout")  # balance = 4

    resp = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 100})
    assert resp.status_code == 400


def test_second_withdrawal_within_24h_is_blocked(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)
    c.post("/jobs/advance-payout")  # balance = 10

    r1 = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 5})
    assert r1.status_code == 200

    r2 = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 5})
    assert r2.status_code == 400
    assert "24h" in r2.json()["detail"]


def test_withdrawal_allowed_after_24h_elapsed(client):
    """Directly manipulates requested_at to simulate time passing,
    since we don't want a real 24h sleep in a test suite."""
    c, TestingSessionLocal = client
    user = make_user(c)
    make_sale(c, user["id"], earning=200)
    c.post("/jobs/advance-payout")  # balance = 20

    r1 = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 5}).json()

    # Simulate 25 hours passing
    db = TestingSessionLocal()
    w = db.query(Withdrawal).filter(Withdrawal.id == r1["id"]).first()
    w.requested_at = datetime.now(timezone.utc) - timedelta(hours=25)
    db.commit()
    db.close()

    r2 = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 5})
    assert r2.status_code == 200


# ---------------------------------------------------------------------
# Failed payout recovery
# ---------------------------------------------------------------------

def test_failed_withdrawal_credits_balance_back(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)
    c.post("/jobs/advance-payout")  # balance = 10

    w = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 10}).json()
    balance_mid = c.get(f"/users/{user['id']}/balance").json()["balance"]
    assert balance_mid == 0.0

    c.post(f"/withdrawals/{w['id']}/fail", json={"reason": "failed"})
    balance_after = c.get(f"/users/{user['id']}/balance").json()["balance"]
    assert balance_after == 10.0


def test_failed_withdrawal_reversal_is_idempotent(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)
    c.post("/jobs/advance-payout")  # balance = 10

    w = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 10}).json()

    c.post(f"/withdrawals/{w['id']}/fail", json={"reason": "failed"})
    c.post(f"/withdrawals/{w['id']}/fail", json={"reason": "failed"})  # duplicate webhook

    balance = c.get(f"/users/{user['id']}/balance").json()["balance"]
    assert balance == 10.0  # not 20.0


def test_cancelled_and_rejected_withdrawals_also_reverse(client):
    c, _ = client
    for reason in ["cancelled", "rejected"]:
        user = make_user(c, name=f"user_{reason}")
        make_sale(c, user["id"], earning=100)
        c.post("/jobs/advance-payout")

        w = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 10}).json()
        c.post(f"/withdrawals/{w['id']}/fail", json={"reason": reason})

        balance = c.get(f"/users/{user['id']}/balance").json()["balance"]
        assert balance == 10.0


def test_completed_withdrawal_cannot_be_marked_failed(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=100)
    c.post("/jobs/advance-payout")

    w = c.post(f"/users/{user['id']}/withdrawals", json={"amount": 10}).json()
    c.post(f"/withdrawals/{w['id']}/complete")

    resp = c.post(f"/withdrawals/{w['id']}/fail", json={"reason": "failed"})
    assert resp.status_code == 400


# ---------------------------------------------------------------------
# Ledger integrity
# ---------------------------------------------------------------------

def test_ledger_sum_always_matches_balance_endpoint(client):
    c, _ = client
    user = make_user(c)
    make_sale(c, user["id"], earning=40)
    make_sale(c, user["id"], earning=60)
    c.post("/jobs/advance-payout")

    ledger = c.get(f"/users/{user['id']}/ledger").json()
    ledger_sum = round(sum(e["amount"] for e in ledger), 2)

    balance = c.get(f"/users/{user['id']}/balance").json()["balance"]
    assert ledger_sum == balance
