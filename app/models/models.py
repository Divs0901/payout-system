"""
ORM models.

Design notes (see README for full rationale):

- `AdvancePayout` and `Reconciliation` each have a UNIQUE constraint on
  `sale_id`. This is what makes the advance-payout job and the
  reconciliation endpoint idempotent at the DATABASE level, not just in
  application code -- so even concurrent/duplicate calls can't double-pay.

- `LedgerEntry` is an APPEND-ONLY ledger. A user's balance is never stored
  as a mutable counter; it is always `SUM(ledger_entries.amount)` for that
  user. This avoids lost-update race conditions and gives a free audit
  trail of every rupee that ever moved.

- `Withdrawal.status` transitions are the only place money can leave the
  ledger permanently (via a WITHDRAWAL entry) and the only place a reversal
  can bring it back (via a WITHDRAWAL_REVERSAL entry).
"""
import enum
import uuid

from sqlalchemy import (
    Column, String, Float, Enum, ForeignKey, DateTime, UniqueConstraint
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


def gen_id() -> str:
    return str(uuid.uuid4())


class SaleStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class LedgerEntryType(str, enum.Enum):
    ADVANCE = "ADVANCE"                        # +ve, advance payout given
    SETTLEMENT = "SETTLEMENT"                   # +ve/0, approved sale remainder
    ADJUSTMENT = "ADJUSTMENT"                    # -ve, rejected sale clawback
    WITHDRAWAL = "WITHDRAWAL"                    # -ve, user cashes out
    WITHDRAWAL_REVERSAL = "WITHDRAWAL_REVERSAL"  # +ve, failed withdrawal credited back


class WithdrawalStatus(str, enum.Enum):
    initiated = "initiated"
    processing = "processing"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    rejected = "rejected"


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=gen_id)
    name = Column(String, unique=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    sales = relationship("Sale", back_populates="user")
    ledger_entries = relationship("LedgerEntry", back_populates="user")
    withdrawals = relationship("Withdrawal", back_populates="user")


class Sale(Base):
    __tablename__ = "sales"

    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    brand = Column(String, nullable=False)
    earning = Column(Float, nullable=False)
    status = Column(Enum(SaleStatus), default=SaleStatus.pending, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    reconciled_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="sales")
    advance_payout = relationship(
        "AdvancePayout", back_populates="sale", uselist=False
    )
    reconciliation = relationship(
        "Reconciliation", back_populates="sale", uselist=False
    )


class AdvancePayout(Base):
    """One row per sale that has ever received an advance. sale_id is
    UNIQUE, so a second attempt to advance-pay the same sale fails at the
    DB layer -- this is the idempotency guarantee for advance payouts."""
    __tablename__ = "advance_payouts"
    __table_args__ = (UniqueConstraint("sale_id", name="uq_advance_sale"),)

    id = Column(String, primary_key=True, default=gen_id)
    sale_id = Column(String, ForeignKey("sales.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    transferred_at = Column(DateTime(timezone=True), server_default=func.now())

    sale = relationship("Sale", back_populates="advance_payout")


class Reconciliation(Base):
    """One row per sale that has ever been reconciled. sale_id is UNIQUE,
    so re-submitting the same (or a different) reconciliation for a sale
    that's already reconciled is rejected -- idempotency for reconciliation."""
    __tablename__ = "reconciliations"
    __table_args__ = (UniqueConstraint("sale_id", name="uq_reconciliation_sale"),)

    id = Column(String, primary_key=True, default=gen_id)
    sale_id = Column(String, ForeignKey("sales.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    final_status = Column(Enum(SaleStatus), nullable=False)
    advance_paid = Column(Float, nullable=False, default=0.0)
    adjustment_amount = Column(Float, nullable=False)  # signed
    reconciled_at = Column(DateTime(timezone=True), server_default=func.now())

    sale = relationship("Sale", back_populates="reconciliation")


class LedgerEntry(Base):
    """Append-only. Never updated, never deleted. Balance = SUM(amount)."""
    __tablename__ = "ledger_entries"

    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    type = Column(Enum(LedgerEntryType), nullable=False)
    amount = Column(Float, nullable=False)  # signed: +credit, -debit
    related_sale_id = Column(String, ForeignKey("sales.id"), nullable=True)
    related_withdrawal_id = Column(String, ForeignKey("withdrawals.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="ledger_entries")


class Withdrawal(Base):
    __tablename__ = "withdrawals"

    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(Enum(WithdrawalStatus), default=WithdrawalStatus.initiated, nullable=False)
    requested_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="withdrawals")
    reversal = relationship("WithdrawalReversal", back_populates="withdrawal", uselist=False)


class WithdrawalReversal(Base):
    """One row per withdrawal that has ever been reversed (failed/cancelled/
    rejected). withdrawal_id is UNIQUE, so this is the DB-level idempotency
    guarantee for failure recovery -- same pattern as AdvancePayout and
    Reconciliation."""
    __tablename__ = "withdrawal_reversals"
    __table_args__ = (UniqueConstraint("withdrawal_id", name="uq_reversal_withdrawal"),)

    id = Column(String, primary_key=True, default=gen_id)
    withdrawal_id = Column(String, ForeignKey("withdrawals.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    withdrawal = relationship("Withdrawal", back_populates="reversal")