import hashlib
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import Conflict, NotFound
from app.models import Payment, PaymentStatus, User, WebhookEvent
from app.schemas import PaymentCreate, ProviderEvent
from app.services import audit, ledger
from app.services.provider import ProviderClient, ProviderRejected


def _hash_request(data: PaymentCreate) -> str:
    return hashlib.sha256(json.dumps(data.model_dump(), sort_keys=True).encode()).hexdigest()


def _find_by_key(db: Session, user: User, key: str) -> Payment | None:
    return db.scalar(
        select(Payment).where(Payment.created_by_id == user.id, Payment.idempotency_key == key)
    )


def _lock(db: Session, payment_id: str) -> Payment | None:
    """Read the newest version of a payment and hold its row until commit."""
    return db.scalar(
        select(Payment)
        .where(Payment.id == payment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def create_payment(
    db: Session, provider: ProviderClient, user: User, data: PaymentCreate, idempotency_key: str
) -> Payment:
    request_hash = _hash_request(data)
    payment = _find_by_key(db, user, idempotency_key)

    if payment is None:
        payment = Payment(
            order_ref=data.order_ref,
            amount_minor=data.amount_minor,
            currency=data.currency,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            created_by_id=user.id,
        )
        db.add(payment)
        try:
            db.flush()
            audit.record(
                db,
                user.username,
                "payment.created",
                "payment",
                payment.id,
                order_ref=payment.order_ref,
                amount_minor=payment.amount_minor,
            )
            # Save before calling the provider, so a crash cannot lose track of a charge.
            db.commit()
        except IntegrityError:
            # An identical request won the race. Use the payment it created.
            db.rollback()
            payment = _find_by_key(db, user, idempotency_key)
            if payment is None:
                raise

    if payment.request_hash != request_hash:
        raise Conflict("This Idempotency-Key was already used with a different request")
    if payment.status != PaymentStatus.CREATED:
        return payment
    return _send_to_provider(db, provider, user, payment)


def _send_to_provider(
    db: Session, provider: ProviderClient, user: User, payment: Payment
) -> Payment:
    payment_id = payment.id
    try:
        result = provider.create_charge(payment_id, payment.amount_minor, payment.currency)
        error = None
    except ProviderRejected as exc:
        result, error = None, str(exc)

    payment = _lock(db, payment_id)
    # The webhook can arrive before this response. Never move a payment backwards.
    if payment.status == PaymentStatus.CREATED:
        if result:
            payment.status = PaymentStatus.PROCESSING
            payment.provider_ref = result.provider_ref
            audit.record(
                db,
                user.username,
                "payment.processing",
                "payment",
                payment.id,
                provider_ref=result.provider_ref,
            )
        else:
            payment.status = PaymentStatus.FAILED
            payment.failure_reason = error
            audit.record(db, user.username, "payment.failed", "payment", payment.id, reason=error)
    db.commit()
    return payment


def handle_provider_event(db: Session, event: ProviderEvent) -> bool:
    """Apply a webhook. Returns False when the event was already handled."""
    payment = _lock(db, event.merchant_reference)
    if payment is None:
        raise NotFound("Payment not found")
    if db.get(WebhookEvent, event.event_id):
        return False
    if payment.amount_minor != event.amount_minor or payment.currency != event.currency:
        raise Conflict("Event amount does not match the payment")
    if payment.provider_ref not in (None, event.provider_ref):
        raise Conflict("Event provider reference does not match the payment")

    db.add(WebhookEvent(event_id=event.event_id, event_type=event.type, payment_id=payment.id))
    if payment.status in (PaymentStatus.CREATED, PaymentStatus.PROCESSING):
        payment.provider_ref = event.provider_ref
        if event.type == "payment.captured":
            payment.status = PaymentStatus.CAPTURED
            payment.captured_at = event.occurred_at
            ledger.post_capture(db, payment)
        else:
            payment.status = PaymentStatus.FAILED
            payment.failure_reason = event.failure_reason or "Declined by provider"
        audit.record(db, "provider", event.type, "payment", payment.id, event_id=event.event_id)
    else:
        # Keep a trace of events that contradict a finished payment, but do not apply them.
        audit.record(
            db,
            "provider",
            "webhook.ignored",
            "payment",
            payment.id,
            event_id=event.event_id,
            event_type=event.type,
            payment_status=payment.status.value,
        )
    db.commit()
    return True
