import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import Conflict, InvalidFile, NotFound
from app.models import (
    ExceptionStatus,
    ExceptionType,
    Payment,
    PaymentStatus,
    ReconciliationException,
    SettlementBatch,
    User,
    utcnow,
)
from app.money import expected_fee, to_minor
from app.services import audit, ledger

REQUIRED_COLUMNS = {"provider_ref", "gross_amount", "fee", "net_amount", "currency"}


@dataclass(frozen=True)
class SettlementRow:
    provider_ref: str
    gross_minor: int
    fee_minor: int


def parse_settlement_file(content: bytes) -> list[SettlementRow]:
    """Read the whole file before touching the database. One bad row rejects the file."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidFile("The file is not UTF-8 text") from exc

    reader = csv.DictReader(io.StringIO(text))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise InvalidFile(f"Missing columns: {', '.join(sorted(missing))}")

    rows, errors = [], []
    for raw in reader:
        try:
            rows.append(_parse_row(raw))
        except ValueError as exc:
            errors.append({"line": reader.line_num, "error": str(exc)})
    if errors:
        raise InvalidFile("The file contains invalid rows", errors)
    if not rows:
        raise InvalidFile("The file has no rows")
    return rows


def _parse_row(raw: dict) -> SettlementRow:
    if any(raw[column] is None for column in REQUIRED_COLUMNS):
        raise ValueError("Row has too few columns")
    provider_ref = raw["provider_ref"].strip()
    if not provider_ref or len(provider_ref) > 64:
        raise ValueError("provider_ref must be 1 to 64 characters")
    if raw["currency"].strip() != "QAR":
        raise ValueError(f"Unsupported currency '{raw['currency']}'")
    gross, fee, net = (to_minor(raw[c]) for c in ("gross_amount", "fee", "net_amount"))
    if gross <= 0 or fee < 0:
        raise ValueError("gross_amount must be positive and fee cannot be negative")
    if gross - fee != net:
        raise ValueError("net_amount does not equal gross_amount minus fee")
    return SettlementRow(provider_ref, gross, fee)


def reconcile_file(
    db: Session,
    settings: Settings,
    user: User,
    filename: str,
    content: bytes,
    settlement_date: date,
) -> SettlementBatch:
    """Compare a settlement file with our payments, all in one database transaction."""
    rows = parse_settlement_file(content)
    batch = SettlementBatch(
        filename=filename[:255],
        file_sha256=hashlib.sha256(content).hexdigest(),
        settlement_date=settlement_date,
        row_count=len(rows),
        settled_count=0,
        settled_net_minor=0,
        uploaded_by_id=user.id,
    )
    db.add(batch)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise Conflict("This settlement file has already been processed") from exc

    # Load and lock every payment in one query instead of one query per row.
    references = {row.provider_ref for row in rows}
    payments = {
        payment.provider_ref: payment
        for payment in db.scalars(
            select(Payment)
            .where(Payment.provider_ref.in_(references))
            .order_by(Payment.id)
            .with_for_update()
        )
    }

    seen: set[str] = set()
    for row in rows:
        _reconcile_row(db, settings, batch, row, payments.get(row.provider_ref), seen)
        seen.add(row.provider_ref)
    db.flush()
    _flag_missing_payments(db, settings, batch, references)
    db.flush()
    db.refresh(batch, ["exceptions"])

    audit.record(
        db,
        user.username,
        "settlement.reconciled",
        "settlement_batch",
        batch.id,
        rows=batch.row_count,
        settled=batch.settled_count,
        exceptions=len(batch.exceptions),
    )
    db.commit()
    return batch


def _reconcile_row(
    db: Session,
    settings: Settings,
    batch: SettlementBatch,
    row: SettlementRow,
    payment: Payment | None,
    seen: set[str],
) -> None:
    def flag(kind: ExceptionType, expected: int | None, actual: int | None) -> None:
        db.add(
            ReconciliationException(
                batch_id=batch.id,
                payment_id=payment.id if payment else None,
                provider_ref=row.provider_ref,
                type=kind,
                expected_minor=expected,
                actual_minor=actual,
            )
        )

    if payment is None:
        flag(ExceptionType.UNKNOWN_REFERENCE, None, row.gross_minor)
        return
    if row.provider_ref in seen or payment.status == PaymentStatus.SETTLED:
        flag(ExceptionType.DUPLICATE, 0, row.gross_minor)
        return
    if payment.status != PaymentStatus.CAPTURED:
        flag(ExceptionType.STATUS_MISMATCH, 0, row.gross_minor)
        return
    if row.gross_minor != payment.amount_minor:
        flag(ExceptionType.AMOUNT_MISMATCH, payment.amount_minor, row.gross_minor)
        return

    # A wrong fee still means the money arrived, so settle it and flag the overcharge.
    fee = expected_fee(payment.amount_minor, settings.fee_basis_points, settings.fee_fixed_minor)
    if abs(row.fee_minor - fee) > settings.fee_tolerance_minor:
        flag(ExceptionType.FEE_MISMATCH, fee, row.fee_minor)

    payment.status = PaymentStatus.SETTLED
    payment.settled_at = utcnow()
    ledger.post_settlement(db, payment, row.fee_minor)
    batch.settled_count += 1
    batch.settled_net_minor += row.gross_minor - row.fee_minor
    _close_missing_exceptions(db, payment, batch)


def _close_missing_exceptions(db: Session, payment: Payment, batch: SettlementBatch) -> None:
    """A payment reported missing earlier has now been paid."""
    open_items = db.scalars(
        select(ReconciliationException).where(
            ReconciliationException.payment_id == payment.id,
            ReconciliationException.type == ExceptionType.MISSING_SETTLEMENT,
            ReconciliationException.status == ExceptionStatus.OPEN,
        )
    )
    for item in open_items:
        item.status = ExceptionStatus.RESOLVED
        item.resolved_at = utcnow()
        item.resolution_note = f"Settled later in batch {batch.id}"


def _flag_missing_payments(
    db: Session, settings: Settings, batch: SettlementBatch, references: set[str]
) -> None:
    """Find captured payments the provider should have paid by now."""
    last_due_day = batch.settlement_date - timedelta(days=settings.settlement_lag_days)
    cutoff = datetime.combine(last_due_day + timedelta(days=1), time.min, tzinfo=UTC)
    already_open = select(ReconciliationException.payment_id).where(
        ReconciliationException.status == ExceptionStatus.OPEN,
        ReconciliationException.payment_id.is_not(None),
    )
    overdue = db.scalars(
        select(Payment).where(
            Payment.status == PaymentStatus.CAPTURED,
            Payment.captured_at < cutoff,
            Payment.id.not_in(already_open),
        )
    )
    for payment in overdue:
        if payment.provider_ref in references:
            continue
        db.add(
            ReconciliationException(
                batch_id=batch.id,
                payment_id=payment.id,
                provider_ref=payment.provider_ref,
                type=ExceptionType.MISSING_SETTLEMENT,
                expected_minor=payment.amount_minor,
                actual_minor=0,
            )
        )


def resolve_exception(
    db: Session, user: User, exception_id: int, note: str
) -> ReconciliationException:
    item = db.scalar(
        select(ReconciliationException)
        .where(ReconciliationException.id == exception_id)
        .with_for_update()
    )
    if item is None:
        raise NotFound("Exception not found")
    if item.status == ExceptionStatus.RESOLVED:
        raise Conflict("Exception is already resolved")
    item.status = ExceptionStatus.RESOLVED
    item.resolution_note = note
    item.resolved_by_id = user.id
    item.resolved_at = utcnow()
    audit.record(
        db, user.username, "exception.resolved", "reconciliation_exception", item.id, note=note
    )
    db.commit()
    return item
