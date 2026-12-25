from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models import (
    Account,
    ExceptionStatus,
    ExceptionType,
    PaymentStatus,
    Role,
)

# Largest value that fits the INTEGER column.
MAX_AMOUNT_MINOR = 2_000_000_000


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=128)
    role: Role


class UserOut(ORMModel):
    id: int
    username: str
    role: Role
    is_active: bool


class PaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_ref: str = Field(min_length=1, max_length=64, examples=["ORD-1001"])
    amount_minor: int = Field(
        gt=0, le=MAX_AMOUNT_MINOR, strict=True, description="Dirhams: 12550 is QAR 125.50"
    )
    currency: Literal["QAR"] = "QAR"


class PaymentOut(ORMModel):
    id: str
    order_ref: str
    amount_minor: int
    currency: str
    status: PaymentStatus
    provider_ref: str | None
    failure_reason: str | None
    created_at: datetime
    captured_at: datetime | None
    settled_at: datetime | None


class ProviderEvent(BaseModel):
    event_id: str = Field(min_length=1, max_length=64)
    type: Literal["payment.captured", "payment.failed"]
    merchant_reference: str
    provider_ref: str = Field(min_length=1, max_length=64)
    amount_minor: int
    currency: str
    occurred_at: AwareDatetime
    failure_reason: str | None = Field(default=None, max_length=255)


class WebhookResult(BaseModel):
    result: Literal["processed", "duplicate"]


class ExceptionOut(ORMModel):
    id: int
    batch_id: int
    payment_id: str | None
    provider_ref: str | None
    type: ExceptionType
    status: ExceptionStatus
    expected_minor: int | None
    actual_minor: int | None
    resolution_note: str | None
    resolved_at: datetime | None


class BatchOut(ORMModel):
    id: int
    filename: str
    settlement_date: date
    row_count: int
    settled_count: int
    settled_net_minor: int
    exceptions: list[ExceptionOut]


class ResolveRequest(BaseModel):
    note: str = Field(min_length=5, max_length=500)


class TrialBalance(BaseModel):
    balances: dict[Account, int]
    is_balanced: bool


class AuditOut(ORMModel):
    id: int
    occurred_at: str
    actor: str
    action: str
    entity_type: str
    entity_id: str
    details: dict


class AuditCheck(BaseModel):
    intact: bool
    first_broken_id: int | None
