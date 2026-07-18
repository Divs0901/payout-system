"""
Reconciliation: admin marks a sale approved/rejected, and we compute the
final payout adjustment considering any advance already paid.

  Approved: adjustment = earning - advance_paid   (usually positive)
  Rejected: adjustment = -advance_paid             (clawback; 0 if no advance)

Idempotency: guaranteed by the UNIQUE constraint on
reconciliations.sale_id -- a sale can only ever be reconciled once. A
second attempt (even with a different status) is rejected with a clear
error rather than silently applying a second adjustment.
"""
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.exceptions import (
    NotFoundError, AlreadyReconciledError, InvalidSaleStatusError
)
from app.models.models import (
    Sale, SaleStatus, AdvancePayout, Reconciliation, LedgerEntryType
)
from app.services.ledger_service import LedgerService


class ReconciliationService:
    def __init__(self, db: Session):
        self.db = db
        self.ledger = LedgerService(db)

    def reconcile(self, sale_id: str, new_status: str):
        if new_status not in (SaleStatus.approved.value, SaleStatus.rejected.value):
            raise InvalidSaleStatusError(
                "status must be 'approved' or 'rejected'"
            )

        sale = self.db.query(Sale).filter(Sale.id == sale_id).first()
        if not sale:
            raise NotFoundError(f"Sale {sale_id} not found")

        existing = (
            self.db.query(Reconciliation)
            .filter(Reconciliation.sale_id == sale_id)
            .first()
        )
        if existing:
            raise AlreadyReconciledError(
                f"Sale {sale_id} was already reconciled as "
                f"{existing.final_status.value}"
            )

        advance = (
            self.db.query(AdvancePayout)
            .filter(AdvancePayout.sale_id == sale_id)
            .first()
        )
        advance_paid = advance.amount if advance else 0.0

        if new_status == SaleStatus.approved.value:
            adjustment = round(sale.earning - advance_paid, 2)
            entry_type = LedgerEntryType.SETTLEMENT
        else:  # rejected
            adjustment = round(-advance_paid, 2)
            entry_type = LedgerEntryType.ADJUSTMENT

        try:
            recon = Reconciliation(
                sale_id=sale_id,
                user_id=sale.user_id,
                final_status=SaleStatus(new_status),
                advance_paid=advance_paid,
                adjustment_amount=adjustment,
            )
            self.db.add(recon)
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            raise AlreadyReconciledError(
                f"Sale {sale_id} was already reconciled (concurrent request)"
            )

        # Only write a ledger entry if there's a non-zero amount to move.
        if adjustment != 0:
            self.ledger.add_entry(
                user_id=sale.user_id,
                entry_type=entry_type,
                amount=adjustment,
                related_sale_id=sale_id,
            )

        sale.status = SaleStatus(new_status)
        sale.reconciled_at = datetime.now(timezone.utc)

        self.db.commit()
        return recon
