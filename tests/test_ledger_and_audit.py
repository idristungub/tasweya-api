import pytest
from sqlalchemy import select

from app.models import Account, AuditLog, Payment
from app.services import audit, ledger


def test_unbalanced_transaction_is_refused(db):
    with pytest.raises(ValueError):
        ledger.post(db, Payment(id="p1"), "capture", {Account.BANK: 100, Account.SALES: -99})


def test_trial_balance_endpoint(client, headers, captured_payment):
    captured_payment(10_000)
    body = client.get("/ledger/trial-balance", headers=headers["auditor"]).json()
    assert body["is_balanced"] is True
    assert body["balances"]["sales"] == -10_000


def test_actions_are_audited(client, headers, captured_payment):
    payment = captured_payment()
    entries = client.get(f"/audit?entity_id={payment['id']}", headers=headers["auditor"]).json()
    assert [(entry["actor"], entry["action"]) for entry in entries] == [
        ("provider", "payment.captured"),
        ("operator", "payment.processing"),
        ("operator", "payment.created"),
    ]


def test_changed_audit_row_is_detected(client, headers, db, captured_payment):
    captured_payment()
    check = client.get("/audit/verify", headers=headers["auditor"]).json()
    assert check == {"intact": True, "first_broken_id": None}

    entry = db.scalar(select(AuditLog).where(AuditLog.action == "payment.created"))
    entry.details = {**entry.details, "amount_minor": 1}
    db.commit()
    assert audit.find_broken_entry(db) == entry.id


def test_deleted_audit_row_is_detected(db):
    entries = [audit.record(db, "a", "test", "thing", number) for number in range(3)]
    db.delete(entries[1])
    db.commit()
    assert audit.find_broken_entry(db) == entries[2].id
