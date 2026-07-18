from datetime import datetime
from typing import Optional, List

from pydantic import BaseModel, Field


# ---------- Sales ----------

class SaleCreate(BaseModel):
    userId: str
    brand: str
    earning: float = Field(gt=0)


class SaleOut(BaseModel):
    id: str
    userId: str
    brand: str
    earning: float
    status: str
    createdAt: datetime
    reconciledAt: Optional[datetime] = None

    class Config:
        from_attributes = True


class ReconcileRequest(BaseModel):
    status: str  # "approved" | "rejected"


class ReconcileResult(BaseModel):
    saleId: str
    finalStatus: str
    advancePaid: float
    adjustmentAmount: float


# ---------- Advance payout job ----------

class AdvancePayoutResult(BaseModel):
    saleId: str
    userId: str
    amount: float


class AdvanceJobResponse(BaseModel):
    processed: List[AdvancePayoutResult]
    skipped_count: int


# ---------- Ledger / Balance ----------

class LedgerEntryOut(BaseModel):
    id: str
    type: str
    amount: float
    relatedSaleId: Optional[str] = None
    relatedWithdrawalId: Optional[str] = None
    createdAt: datetime

    class Config:
        from_attributes = True


class BalanceOut(BaseModel):
    userId: str
    balance: float


# ---------- Withdrawals ----------

class WithdrawalRequest(BaseModel):
    amount: float = Field(gt=0)


class WithdrawalOut(BaseModel):
    id: str
    userId: str
    amount: float
    status: str
    requestedAt: datetime
    completedAt: Optional[datetime] = None

    class Config:
        from_attributes = True


class WithdrawalFailRequest(BaseModel):
    reason: str = "failed"  # failed | cancelled | rejected


# ---------- Users ----------

class UserCreate(BaseModel):
    name: str


class UserOut(BaseModel):
    id: str
    name: str

    class Config:
        from_attributes = True
