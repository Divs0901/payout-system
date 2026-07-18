from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.schemas import WithdrawalOut, WithdrawalFailRequest
from app.services.withdrawal_service import WithdrawalService

router = APIRouter(prefix="/withdrawals", tags=["withdrawals"])


def _to_out(w) -> WithdrawalOut:
    return WithdrawalOut(
        id=w.id,
        userId=w.user_id,
        amount=w.amount,
        status=w.status.value,
        requestedAt=w.requested_at,
        completedAt=w.completed_at,
    )


@router.post("/{withdrawal_id}/fail", response_model=WithdrawalOut)
def fail_withdrawal(withdrawal_id: str, payload: WithdrawalFailRequest, db: Session = Depends(get_db)):
    """Marks a withdrawal failed/cancelled/rejected and credits the amount
    back to the user's withdrawable balance. Idempotent -- calling this
    twice on the same withdrawal only reverses it once."""
    w = WithdrawalService(db).mark_failed(withdrawal_id, payload.reason)
    return _to_out(w)


@router.post("/{withdrawal_id}/complete", response_model=WithdrawalOut)
def complete_withdrawal(withdrawal_id: str, db: Session = Depends(get_db)):
    w = WithdrawalService(db).mark_completed(withdrawal_id)
    return _to_out(w)
