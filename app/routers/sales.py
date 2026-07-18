from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.schemas import (
    SaleCreate, SaleOut, ReconcileRequest, ReconcileResult
)
from app.services.sale_service import SaleService
from app.services.reconciliation_service import ReconciliationService

router = APIRouter(prefix="/sales", tags=["sales"])


def _to_sale_out(sale) -> SaleOut:
    return SaleOut(
        id=sale.id,
        userId=sale.user_id,
        brand=sale.brand,
        earning=sale.earning,
        status=sale.status.value,
        createdAt=sale.created_at,
        reconciledAt=sale.reconciled_at,
    )


@router.post("", response_model=SaleOut)
def create_sale(payload: SaleCreate, db: Session = Depends(get_db)):
    sale = SaleService(db).create_sale(payload.userId, payload.brand, payload.earning)
    return _to_sale_out(sale)


@router.get("", response_model=list[SaleOut])
def list_sales(userId: str = None, db: Session = Depends(get_db)):
    sales = SaleService(db).list_sales(userId)
    return [_to_sale_out(s) for s in sales]


@router.get("/{sale_id}", response_model=SaleOut)
def get_sale(sale_id: str, db: Session = Depends(get_db)):
    sale = SaleService(db).get_sale(sale_id)
    return _to_sale_out(sale)


@router.post("/{sale_id}/reconcile", response_model=ReconcileResult)
def reconcile_sale(sale_id: str, payload: ReconcileRequest, db: Session = Depends(get_db)):
    recon = ReconciliationService(db).reconcile(sale_id, payload.status)
    return ReconcileResult(
        saleId=recon.sale_id,
        finalStatus=recon.final_status.value,
        advancePaid=recon.advance_paid,
        adjustmentAmount=recon.adjustment_amount,
    )
