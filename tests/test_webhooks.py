import time

from sqlalchemy import func, select

from app.models import Account, LedgerTransaction, PaymentStatus
from app.services import ledger


def test_capture_updates_payment_and_ledger(db, create_payment, send_event, get_payment):
    payment = create_payment(10_000)
    assert send_event(payment).json() == {"result": "processed"}
    assert get_payment(payment["id"]).status == PaymentStatus.CAPTURED
    balances = ledger.trial_balance(db)
    assert balances[Account.PROVIDER_CLEARING] == 10_000
    assert balances[Account.SALES] == -10_000


def test_repeated_event_is_only_applied_once(db, create_payment, send_event):
    payment = create_payment()
    send_event(payment, event_id="evt_1")
    assert send_event(payment, event_id="evt_1").json() == {"result": "duplicate"}
    assert db.scalar(select(func.count(LedgerTransaction.id))) == 1


def test_failed_event_posts_nothing_to_ledger(db, create_payment, send_event, get_payment):
    payment = create_payment()
    send_event(payment, type="payment.failed", failure_reason="Insufficient funds")
    saved = get_payment(payment["id"])
    assert saved.status == PaymentStatus.FAILED
    assert saved.failure_reason == "Insufficient funds"
    assert db.scalar(select(func.count(LedgerTransaction.id))) == 0


def test_late_failure_cannot_undo_a_capture(captured_payment, send_event, get_payment):
    payment = captured_payment()
    assert send_event(payment, type="payment.failed").status_code == 200
    assert get_payment(payment["id"]).status == PaymentStatus.CAPTURED


def test_wrong_signature_is_refused(create_payment, send_event, get_payment):
    payment = create_payment()
    assert send_event(payment, secret="attacker").status_code == 401
    assert get_payment(payment["id"]).status == PaymentStatus.PROCESSING


def test_old_signature_is_refused(create_payment, send_event):
    assert send_event(create_payment(), timestamp=int(time.time()) - 301).status_code == 401


def test_malformed_signature_header_is_refused(client):
    response = client.post("/webhooks/provider", content=b"{}", headers={"X-Signature": "junk"})
    assert response.status_code == 401


def test_signed_but_invalid_event_is_refused(create_payment, send_event):
    assert send_event(create_payment(), type="payment.unknown").status_code == 422


def test_event_with_different_amount_is_refused(create_payment, send_event):
    assert send_event(create_payment(10_000), amount_minor=1).status_code == 409


def test_event_for_unknown_payment_is_refused(send_event):
    payment = {"id": "missing", "provider_ref": "ch_x", "amount_minor": 100}
    assert send_event(payment).status_code == 404
