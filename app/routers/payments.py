from typing import Annotated

from fastapi import APIRouter, Header, Query, status
from sqlalchemy import select

from app.dependencies import AnyUser, Db, Operator, Provider
from app.errors import NotFound
from app.models import Payment, PaymentStatus
from app.schemas import PaymentCreate, PaymentOut
from app.services import payments

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=PaymentOut)
def create_payment(
    data: PaymentCreate,
    db: Db,
    provider: Provider,
    user: Operator,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
):
    """Create a payment. Repeat the same Idempotency-Key to retry safely after an error."""
    return payments.create_payment(db, provider, user, data, idempotency_key)


@router.get("", response_model=list[PaymentOut])
def list_payments(
    db: Db,
    _: AnyUser,
    status: PaymentStatus | None = None,
    order_ref: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    query = select(Payment).order_by(Payment.created_at.desc(), Payment.id)
    if status:
        query = query.where(Payment.status == status)
    if order_ref:
        query = query.where(Payment.order_ref == order_ref)
    return db.scalars(query.limit(limit).offset(offset)).all()


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: str, db: Db, _: AnyUser):
    payment = db.get(Payment, payment_id)
    if payment is None:
        raise NotFound("Payment not found")
    return payment
