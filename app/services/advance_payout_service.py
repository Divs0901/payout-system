"""
Handles the advance-payout job: 10% of earning for every eligible pending
sale, paid at most once per sale.

Idempotency: guaranteed by the UNIQUE constraint on
advance_payouts.sale_id. We do a defensive check-before-insert for a fast
skip in the common case, but even under a race (job triggered twice
concurrently), the DB-level unique constraint is the real backstop -- the
second insert will raise IntegrityError, which we catch and treat as
"already paid, skip".
"""
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.models import Sale, SaleStatus, AdvancePayout, LedgerEntryType
from app.services.ledger_service import LedgerService

ADVANCE_RATE = 0.10


class AdvancePayoutService:
    def __init__(self, db: Session):
        self.db = db
        self.ledger = LedgerService(db)

    def run_advance_job(self):
        """Scans all pending sales and pays a 10% advance on any that
        haven't received one yet. Safe to call any number of times."""
        pending_sales = (
            self.db.query(Sale)
            .filter(Sale.status == SaleStatus.pending)
            .all()
        )

        processed = []
        skipped = 0

        for sale in pending_sales:
            # Fast path: skip if we already know this sale has an advance.
            existing = (
                self.db.query(AdvancePayout)
                .filter(AdvancePayout.sale_id == sale.id)
                .first()
            )
            if existing:
                skipped += 1
                continue

            amount = round(sale.earning * ADVANCE_RATE, 2)

            try:
                advance = AdvancePayout(
                    sale_id=sale.id, user_id=sale.user_id, amount=amount
                )
                self.db.add(advance)
                self.db.flush()  # triggers the UNIQUE constraint check
            except IntegrityError:
                # Lost a race to a concurrent run of this same job.
                self.db.rollback()
                skipped += 1
                continue

            self.ledger.add_entry(
                user_id=sale.user_id,
                entry_type=LedgerEntryType.ADVANCE,
                amount=amount,
                related_sale_id=sale.id,
            )
            processed.append(
                {"saleId": sale.id, "userId": sale.user_id, "amount": amount}
            )

        self.db.commit()
        return processed, skipped
