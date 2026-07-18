from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.database import Base, engine
from app.exceptions import DomainError, NotFoundError
from app.routers import sales, jobs, users, withdrawals

# Create tables on startup (fine for SQLite/dev; use Alembic migrations in prod).
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="User Payout Management System",
    description="LLD implementation: advance payouts, reconciliation, "
                "ledger-based balances, and failed-payout recovery.",
    version="1.0.0",
)

app.include_router(sales.router)
app.include_router(jobs.router)
app.include_router(users.router)
app.include_router(withdrawals.router)


@app.exception_handler(NotFoundError)
def not_found_handler(request: Request, exc: NotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(DomainError)
def domain_error_handler(request: Request, exc: DomainError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/")
def root():
    return {"status": "ok", "service": "payout-system"}
