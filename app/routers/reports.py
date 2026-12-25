from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.dependencies import AnyUser, Auditor, Db
from app.models import AuditLog
from app.schemas import AuditCheck, AuditOut, TrialBalance
from app.services import audit, ledger

router = APIRouter(tags=["Ledger and audit"])


@router.get("/ledger/trial-balance")
def trial_balance(db: Db, _: AnyUser) -> TrialBalance:
    balances = ledger.trial_balance(db)
    return TrialBalance(balances=balances, is_balanced=sum(balances.values()) == 0)


@router.get("/audit", response_model=list[AuditOut])
def list_audit_log(
    db: Db,
    _: Auditor,
    entity_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    query = select(AuditLog).order_by(AuditLog.id.desc())
    if entity_id:
        query = query.where(AuditLog.entity_id == entity_id)
    return db.scalars(query.limit(limit).offset(offset)).all()


@router.get("/audit/verify")
def verify_audit_log(db: Db, _: Auditor) -> AuditCheck:
    broken_id = audit.find_broken_entry(db)
    return AuditCheck(intact=broken_id is None, first_broken_id=broken_id)
