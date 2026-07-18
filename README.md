# User Payout Management System

A low-level design and working implementation of a payout system for affiliate
sales: advance payouts, admin reconciliation, ledger-based balances, withdrawal
cooldowns, and failed-payout recovery.

Built with **FastAPI + SQLAlchemy (SQLite)** in Python.

---

## 1. Core Design Idea

The entire system rests on one invariant:

> **A user's balance is always the sum of every payout-affecting event that
> ever happened to them, and every event is applied exactly once.**

Rather than storing a mutable `balance` counter on the user (which is prone to
lost-update races and gives no audit trail), the system uses an **append-only
ledger**. Advance payouts, reconciliation settlements/adjustments, withdrawals,
and withdrawal reversals are all just different *types* of ledger entries.

```
balance(user) = SUM(ledger_entries.amount WHERE user_id = user)
```

This single idea is what makes idempotency, auditability, and correctness
fall out naturally instead of needing to be bolted on with special-case checks
everywhere.

---

## 2. Database Schema

```
users
├─ id (PK)
├─ name
└─ created_at

sales
├─ id (PK)
├─ user_id (FK -> users.id)
├─ brand
├─ earning
├─ status (pending | approved | rejected)
├─ created_at
└─ reconciled_at (nullable)

advance_payouts                     <- one row per sale that got an advance
├─ id (PK)
├─ sale_id (FK -> sales.id, UNIQUE)  <- idempotency guarantee
├─ user_id (FK -> users.id)
├─ amount
└─ transferred_at

reconciliations                     <- one row per sale ever reconciled
├─ id (PK)
├─ sale_id (FK -> sales.id, UNIQUE)  <- idempotency guarantee
├─ user_id (FK -> users.id)
├─ final_status (approved | rejected)
├─ advance_paid
├─ adjustment_amount (signed)
└─ reconciled_at

ledger_entries                      <- append-only, source of truth for balance
├─ id (PK)
├─ user_id (FK -> users.id)
├─ type (ADVANCE | SETTLEMENT | ADJUSTMENT | WITHDRAWAL | WITHDRAWAL_REVERSAL)
├─ amount (signed: +credit / -debit)
├─ related_sale_id (nullable FK)
├─ related_withdrawal_id (nullable FK)
└─ created_at

withdrawals
├─ id (PK)
├─ user_id (FK -> users.id)
├─ amount
├─ status (initiated | processing | completed | failed | cancelled | rejected)
├─ requested_at
├─ completed_at (nullable)
└─ reversed (nullable, points at the reversal ledger_entry id)
```

**Relationships:** `User 1─N Sale`, `User 1─N LedgerEntry`, `User 1─N Withdrawal`,
`Sale 1─0/1 AdvancePayout`, `Sale 1─0/1 Reconciliation`.

**Why two UNIQUE constraints carry so much weight:** `advance_payouts.sale_id`
and `reconciliations.sale_id` being UNIQUE means the database itself refuses a
second advance or a second reconciliation for the same sale — even under a
race condition where two requests hit at the same instant. This is a much
stronger guarantee than an application-level "check then insert," which is
vulnerable to a race between the check and the insert.

---

## 3. Class Design

```
LedgerService        - the ONLY writer of ledger_entries. add_entry(), get_balance()
SaleService           - create/list/get sales
UserService           - create/get users
AdvancePayoutService  - run_advance_job(): idempotent 10% sweep over pending sales
ReconciliationService - reconcile(sale_id, status): computes signed adjustment,
                         idempotent via unique constraint
WithdrawalService      - request_withdrawal(): 24h cooldown + balance check
                          mark_failed(): idempotent reversal
                          mark_completed(): terminal success state
```

Every service that moves money depends on `LedgerService` rather than writing
balance changes directly — this keeps the ledger invariant enforced in exactly
one place in the codebase.

---

## 4. API Endpoints

| Method | Path                              | Description |
|--------|-----------------------------------|--------------|
| POST   | `/users`                          | Create a user |
| POST   | `/sales`                          | Create a pending sale |
| GET    | `/sales?userId=`                  | List sales (optionally by user) |
| GET    | `/sales/{id}`                     | Get a sale |
| POST   | `/sales/{id}/reconcile`           | Reconcile a sale (`{status: approved\|rejected}`) |
| POST   | `/jobs/advance-payout`            | Trigger the advance payout sweep (idempotent, safe to re-run) |
| GET    | `/users/{id}/balance`             | Current withdrawable balance |
| GET    | `/users/{id}/ledger`              | Full transaction history (audit trail) |
| POST   | `/users/{id}/withdrawals`         | Request a withdrawal (`{amount}`) |
| GET    | `/users/{id}/withdrawals`         | List a user's withdrawals |
| POST   | `/withdrawals/{id}/fail`          | Mark failed/cancelled/rejected -> credits balance back |
| POST   | `/withdrawals/{id}/complete`      | Mark a withdrawal as completed |

Interactive Swagger docs are auto-generated at `/docs` once the server is running.

---

## 5. Business Rule Reference

### Advance Payout
- Every **pending** sale is eligible for 10% of its earning.
- A sale can receive at most one advance, enforced by a DB-level unique
  constraint — running the job any number of times never double-pays.

### Final Payout at Reconciliation
| Case | Formula |
|------|---------|
| Approved | `adjustment = earning - advance_paid` |
| Rejected | `adjustment = -advance_paid` |

A sale can only be reconciled once — a second attempt (same or different
status) is rejected with HTTP 400, never silently re-applied.

> **Note on the assignment's worked example:** the assignment's "Final Payout
> = ₹68" is the amount moved *at reconciliation time* (see
> `tests/demo_scenario.py`). Since the ₹12 advance was already transferred
> earlier, the user's actual **lifetime balance** after both events is
> ₹12 + ₹68 = **₹80**. The ledger tracks lifetime balance (the number that
> actually matters for what a user can withdraw); the reconciliation
> endpoint separately reports the ₹68 "delta" figure to match the
> assignment's terminology. Both numbers are computed and asserted in the
> tests.

### Withdrawal Restrictions
- One withdrawal request per user per rolling 24 hours.
- Gated on the **most recent withdrawal request timestamp**, not just
  completed ones — this stops a user from spamming requests while one is
  still processing.
- **Important design decision:** if a withdrawal later fails and is
  reversed, the 24h cooldown clock does *not* reset. Otherwise a user could
  deliberately trigger failures to get unlimited withdrawal attempts.
- A withdrawal amount can never exceed the current ledger balance. Balance
  can go negative (e.g. a rejected-sale clawback exceeding remaining pending
  earnings); withdrawals are simply blocked until it's positive again.

### Failed Payout Recovery
- A withdrawal that later becomes `failed` / `cancelled` / `rejected`
  credits the amount back via a `WITHDRAWAL_REVERSAL` ledger entry.
- This is idempotent per withdrawal (`Withdrawal.reversed` tracks whether a
  reversal has already happened) — a duplicate failure webhook cannot
  double-credit the user.
- A `completed` withdrawal can never be marked failed.

---

## 6. Edge Cases Covered (see `tests/test_payout_system.py`)

- Advance payout job run multiple times → paid exactly once per sale
- Advance job only touches `pending` sales, ignores already-reconciled ones
- Approved sale correctly nets `earning - advance`
- Rejected sale correctly claws back the advance
- Rejected sale that **never received an advance** → adjustment is ₹0, not negative
- Sale reconciled twice → second attempt rejected (HTTP 400), balance unaffected
- Full worked example from the assignment reproduces exactly (₹68 / ₹80)
- Withdrawal request exceeding balance → rejected
- Second withdrawal within 24h → rejected with remaining-cooldown message
- Withdrawal allowed again once 24h has elapsed
- Failed withdrawal credits the balance back
- Duplicate failure event (e.g. retried webhook) does not double-credit
- `cancelled` and `rejected` withdrawal outcomes also trigger recovery
- A `completed` withdrawal cannot later be marked failed
- Ledger sum always equals the reported balance (integrity check)

---

## 7. Key Design Decisions & Trade-offs

1. **Ledger-derived balance vs. a stored counter.** A stored, mutable balance
   field would be faster to read but is fragile under concurrent writes and
   gives no audit trail. Summing an append-only ledger is slightly more
   expensive per read but is trivially correct, auditable, and safe under
   concurrency. For a payments system, I'd rather pay a small read-time cost
   than risk a silent balance-drift bug. (A cached/materialized balance
   column could be added later as a read-optimization, updated
   transactionally alongside each ledger write, without changing the model.)

2. **Idempotency enforced at the database layer, not just application
   logic.** Unique constraints on `advance_payouts.sale_id` and
   `reconciliations.sale_id` mean that even a genuine race condition (two
   requests landing at the same instant) cannot double-process a sale — the
   second insert simply fails and is caught as "already done." Relying only
   on an application-level "check then act" is vulnerable to exactly this
   race.

3. **Reconciliation is one-shot, not reversible, in v1.** A sale, once
   reconciled, cannot be reconciled again. Real-world correction workflows
   (e.g. "approved" being corrected to "rejected" after the fact) are
   deliberately out of scope — the schema is append-only and extensible
   enough to add a `ReconciliationCorrection` table later, but building
   full claw-back-of-a-claw-back logic wasn't justified by the spec and
   would meaningfully increase complexity. This is called out explicitly
   rather than silently ignored.

4. **24h withdrawal cooldown gates on request time, not completion time.**
   This was an ambiguous rule in the spec. Gating on "last successful
   withdrawal" would let a user fire off unlimited requests while one is
   stuck processing. Gating on "last request" (regardless of eventual
   outcome) is stricter and safer, and it also does not reset on failure —
   otherwise a user could game the system by intentionally failing
   withdrawals to bypass the cooldown.

5. **SQLite for the working implementation.** Chosen for zero-setup
   portability in a takehome context. All logic is written against the
   SQLAlchemy ORM, so switching to Postgres for production concurrency
   guarantees (row-level locking, `SELECT ... FOR UPDATE` for withdrawal
   balance checks under high concurrency) is a connection-string change,
   not a rewrite.

6. **No distributed locks / message queues.** For a takehome, I intentionally
   kept infrastructure minimal. DB-level unique constraints already give
   correctness under concurrency. In a production system handling very high
   write volume, the advance-payout job would likely be moved to a proper
   background worker/queue (e.g. Celery, SQS) rather than a synchronous
   HTTP endpoint — the current `/jobs/advance-payout` endpoint stands in for
   that job trigger.

---

## 8. Running It

```bash
pip install -r requirements.txt

# Start the API server
uvicorn app.main:app --reload
# -> docs at http://localhost:8000/docs

# Run the automated test suite (isolated in-memory DB, 16 tests)
pytest tests/test_payout_system.py -v

# Run the end-to-end demo reproducing the assignment's exact example
# (requires the server to be running separately)
python tests/demo_scenario.py
```

---

## 9. Project Structure

```
app/
├── main.py                    FastAPI app, exception handlers
├── database.py                SQLAlchemy engine/session setup
├── exceptions.py               Domain exception hierarchy
├── models/models.py            ORM models (schema)
├── schemas/schemas.py          Pydantic request/response contracts
├── services/
│   ├── ledger_service.py       Single source of truth for balance
│   ├── sale_service.py         Sale + User CRUD
│   ├── advance_payout_service.py
│   ├── reconciliation_service.py
│   └── withdrawal_service.py
└── routers/
    ├── sales.py
    ├── jobs.py
    ├── users.py
    └── withdrawals.py
tests/
├── test_payout_system.py       pytest suite, 16 tests, isolated in-memory DB
└── demo_scenario.py            End-to-end script reproducing the assignment example
```
