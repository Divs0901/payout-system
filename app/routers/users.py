from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.schemas import (
    UserCreate, UserOut, BalanceOut, LedgerEntryOut,
    WithdrawalRequest, WithdrawalOut, WithdrawalFailRequest,
)
from app.services.sale_service import UserService
from app.services.ledger_service import LedgerService
from app.services.withdrawal_service import WithdrawalService

router = APIRouter(prefix="/users", tags=["users"])


@router.post("", response_model=UserOut)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    user = UserService(db).create_user(payload.name)
    return UserOut(id=user.id, name=user.name)


@router.get("/{user_id}/balance", response_model=BalanceOut)
def get_balance(user_id: str, db: Session = Depends(get_db)):
    balance = LedgerService(db).get_balance(user_id)
    return BalanceOut(userId=user_id, balance=balance)


@router.get("/{user_id}/ledger", response_model=list[LedgerEntryOut])
def get_ledger(user_id: str, db: Session = Depends(get_db)):
    entries = LedgerService(db).get_entries(user_id)
    return [
        LedgerEntryOut(
            id=e.id,
            type=e.type.value,
            amount=e.amount,
            relatedSaleId=e.related_sale_id,
            relatedWithdrawalId=e.related_withdrawal_id,
            createdAt=e.created_at,
        )
        for e in entries
    ]


@router.post("/{user_id}/withdrawals", response_model=WithdrawalOut)
def request_withdrawal(user_id: str, payload: WithdrawalRequest, db: Session = Depends(get_db)):
    w = WithdrawalService(db).request_withdrawal(user_id, payload.amount)
    return _to_withdrawal_out(w)


@router.get("/{user_id}/withdrawals", response_model=list[WithdrawalOut])
def list_withdrawals(user_id: str, db: Session = Depends(get_db)):
    from app.models.models import Withdrawal
    ws = (
        db.query(Withdrawal)
        .filter(Withdrawal.user_id == user_id)
        .order_by(Withdrawal.requested_at.desc())
        .all()
    )
    return [_to_withdrawal_out(w) for w in ws]


def _to_withdrawal_out(w) -> WithdrawalOut:
    return WithdrawalOut(
        id=w.id,
        userId=w.user_id,
        amount=w.amount,
        status=w.status.value,
        requestedAt=w.requested_at,
        completedAt=w.completed_at,
    )
