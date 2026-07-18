from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.schemas import AdvanceJobResponse, AdvancePayoutResult
from app.services.advance_payout_service import AdvancePayoutService

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("/advance-payout", response_model=AdvanceJobResponse)
def run_advance_payout_job(db: Session = Depends(get_db)):
    """Triggers the advance-payout sweep. Safe to call repeatedly --
    sales that already received an advance are skipped, never double-paid."""
    processed, skipped = AdvancePayoutService(db).run_advance_job()
    return AdvanceJobResponse(
        processed=[AdvancePayoutResult(**p) for p in processed],
        skipped_count=skipped,
    )
