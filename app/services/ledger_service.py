"""
LedgerService is the ONLY component allowed to write LedgerEntry rows.
Every other service (advance payout, reconciliation, withdrawal) goes
through this to move money. This keeps the "balance = sum of ledger" 
invariant enforced in exactly one place.
"""
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import LedgerEntry, LedgerEntryType


class LedgerService:
    def __init__(self, db: Session):
        self.db = db

    def add_entry(
        self,
        user_id: str,
        entry_type: LedgerEntryType,
        amount: float,
        related_sale_id: Optional[str] = None,
        related_withdrawal_id: Optional[str] = None,
    ) -> LedgerEntry:
        entry = LedgerEntry(
            user_id=user_id,
            type=entry_type,
            amount=amount,
            related_sale_id=related_sale_id,
            related_withdrawal_id=related_withdrawal_id,
        )
        self.db.add(entry)
        self.db.flush()  # get it committed within the caller's transaction
        return entry

    def get_balance(self, user_id: str) -> float:
        total = (
            self.db.query(func.coalesce(func.sum(LedgerEntry.amount), 0.0))
            .filter(LedgerEntry.user_id == user_id)
            .scalar()
        )
        return round(float(total), 2)

    def get_entries(self, user_id: str):
        return (
            self.db.query(LedgerEntry)
            .filter(LedgerEntry.user_id == user_id)
            .order_by(LedgerEntry.created_at.asc())
            .all()
        )
