from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from sqlalchemy import select

from app.dependencies import AnyUser, AppSettings, Db, Operator
from app.errors import InvalidFile, NotFound
from app.models import ExceptionStatus, ExceptionType, ReconciliationException, SettlementBatch
from app.schemas import BatchOut, ExceptionOut, ResolveRequest
from app.services import reconciliation

router = APIRouter(prefix="/reconciliation", tags=["Reconciliation"])


@router.post("/batches", status_code=status.HTTP_201_CREATED, response_model=BatchOut)
def upload_settlement_file(
    file: Annotated[UploadFile, File()],
    settlement_date: Annotated[date, Form()],
    db: Db,
    settings: AppSettings,
    user: Operator,
):
    content = file.file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise InvalidFile("The file is too large")
    return reconciliation.reconcile_file(
        db, settings, user, file.filename or "settlement.csv", content, settlement_date
    )


@router.get("/batches/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: int, db: Db, _: AnyUser):
    batch = db.get(SettlementBatch, batch_id)
    if batch is None:
        raise NotFound("Settlement batch not found")
    return batch


@router.get("/exceptions", response_model=list[ExceptionOut])
def list_exceptions(
    db: Db,
    _: AnyUser,
    status: ExceptionStatus | None = None,
    type: ExceptionType | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    query = select(ReconciliationException).order_by(ReconciliationException.id)
    if status:
        query = query.where(ReconciliationException.status == status)
    if type:
        query = query.where(ReconciliationException.type == type)
    return db.scalars(query.limit(limit).offset(offset)).all()


@router.post("/exceptions/{exception_id}/resolve", response_model=ExceptionOut)
def resolve_exception(exception_id: int, data: ResolveRequest, db: Db, user: Operator):
    return reconciliation.resolve_exception(db, user, exception_id, data.note)
