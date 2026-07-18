"""
Withdrawal lifecycle + the 24h cooldown rule + failed-payout recovery.

Design decisions (documented, since these were ambiguous in the spec):

1. The 24h cooldown is gated on the *most recent withdrawal request*
   (any status except one that has already been reversed), not just on
   completed withdrawals. This prevents a user from spamming withdrawal
   requests while one is still processing. Critically, if a withdrawal
   later fails and is reversed, the cooldown clock is NOT reset -- a user
   cannot "free roll" extra withdrawal attempts by triggering failures.

2. A withdrawal amount can never exceed the user's current ledger
   balance. Balances can go negative (from rejected-sale clawbacks
   exceeding pending earnings) but withdrawals are blocked until balance
   is positive again.

3. Failure recovery (failed/cancelled/rejected) is idempotent: a
   withdrawal can only be reversed once, tracked via `Withdrawal.reversed`
   pointing at the reversal ledger entry id.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.exceptions import (
    NotFoundError, InsufficientBalanceError, WithdrawalCooldownError,
    InvalidWithdrawalStateError,
)
from app.models.models import (
    Withdrawal, WithdrawalStatus, WithdrawalReversal, LedgerEntryType
)
from app.services.ledger_service import LedgerService

COOLDOWN_HOURS = 24

# Terminal negative states -- once here, a withdrawal is done (successfully
# reversed or completed) and doesn't block/count toward future cooldowns
# beyond the original request timestamp rule below.
FAILURE_STATUSES = {
    WithdrawalStatus.failed, WithdrawalStatus.cancelled, WithdrawalStatus.rejected
}


class WithdrawalService:
    def __init__(self, db: Session):
        self.db = db
        self.ledger = LedgerService(db)

    def _last_withdrawal(self, user_id: str):
        return (
            self.db.query(Withdrawal)
            .filter(Withdrawal.user_id == user_id)
            .order_by(Withdrawal.requested_at.desc())
            .first()
        )

    def request_withdrawal(self, user_id: str, amount: float) -> Withdrawal:
        last = self._last_withdrawal(user_id)
        if last:
            elapsed = datetime.now(timezone.utc) - last.requested_at.replace(
                tzinfo=timezone.utc
            )
            if elapsed < timedelta(hours=COOLDOWN_HOURS):
                remaining = timedelta(hours=COOLDOWN_HOURS) - elapsed
                raise WithdrawalCooldownError(
                    f"Only one withdrawal allowed every {COOLDOWN_HOURS}h. "
                    f"Try again in {remaining}."
                )

        balance = self.ledger.get_balance(user_id)
        if amount > balance:
            raise InsufficientBalanceError(
                f"Requested {amount} exceeds available balance {balance}"
            )

        withdrawal = Withdrawal(user_id=user_id, amount=amount)
        self.db.add(withdrawal)
        self.db.flush()

        self.ledger.add_entry(
            user_id=user_id,
            entry_type=LedgerEntryType.WITHDRAWAL,
            amount=-amount,
            related_withdrawal_id=withdrawal.id,
        )

        self.db.commit()
        return withdrawal

    def mark_failed(self, withdrawal_id: str, reason: str = "failed") -> Withdrawal:
        withdrawal = (
            self.db.query(Withdrawal).filter(Withdrawal.id == withdrawal_id).first()
        )
        if not withdrawal:
            raise NotFoundError(f"Withdrawal {withdrawal_id} not found")

        if withdrawal.status == WithdrawalStatus.completed:
            raise InvalidWithdrawalStateError(
                "Cannot fail a withdrawal that already completed"
            )

        try:
            new_status = WithdrawalStatus(reason)
        except ValueError:
            new_status = WithdrawalStatus.failed

        if new_status not in FAILURE_STATUSES:
            raise InvalidWithdrawalStateError(
                f"'{reason}' is not a valid failure reason"
            )

        # DB-level idempotency guarantee: withdrawal_id is UNIQUE on this
        # table, so even two near-simultaneous duplicate failure events for
        # the same withdrawal cannot both succeed in crediting the user.
        try:
            reversal = WithdrawalReversal(
                withdrawal_id=withdrawal.id,
                user_id=withdrawal.user_id,
                amount=withdrawal.amount,
            )
            self.db.add(reversal)
            self.db.flush()  # triggers the UNIQUE constraint check
        except IntegrityError:
            self.db.rollback()
            return withdrawal

        withdrawal.status = new_status

        self.ledger.add_entry(
            user_id=withdrawal.user_id,
            entry_type=LedgerEntryType.WITHDRAWAL_REVERSAL,
            amount=withdrawal.amount,  # credit it back, positive
            related_withdrawal_id=withdrawal.id,
        )

        self.db.commit()
        return withdrawal
        
    def mark_completed(self, withdrawal_id: str) -> Withdrawal:
        withdrawal = (
            self.db.query(Withdrawal).filter(Withdrawal.id == withdrawal_id).first()
        )
        if not withdrawal:
            raise NotFoundError(f"Withdrawal {withdrawal_id} not found")
        if withdrawal.status != WithdrawalStatus.initiated and withdrawal.status != WithdrawalStatus.processing:
            raise InvalidWithdrawalStateError(
                f"Cannot complete a withdrawal in status {withdrawal.status.value}"
            )
        withdrawal.status = WithdrawalStatus.completed
        withdrawal.completed_at = datetime.now(timezone.utc)
        self.db.commit()
        return withdrawal
