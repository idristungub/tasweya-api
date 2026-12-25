import pytest

from app.models import Account, PaymentStatus
from app.money import to_major
from app.services import ledger

HEADER = "provider_ref,gross_amount,fee,net_amount,currency"


def line(reference, gross, fee):
    return f"{reference},{to_major(gross)},{to_major(fee)},{to_major(gross - fee)},QAR"


@pytest.fixture
def upload(client, headers):
    def send(*lines, day="2026-01-12", role="operator", header=HEADER):
        return client.post(
            "/reconciliation/batches",
            files={"file": ("settlement.csv", "\n".join([header, *lines]), "text/csv")},
            data={"settlement_date": day},
            headers=headers[role],
        )

    return send


def exception_types(response):
    return [item["type"] for item in response.json()["exceptions"]]


def test_matching_payment_is_settled(db, upload, captured_payment, get_payment):
    payment = captured_payment(10_000)
    response = upload(line(payment["provider_ref"], 10_000, 300))
    assert response.status_code == 201
    assert response.json()["settled_net_minor"] == 9_700
    assert response.json()["exceptions"] == []
    assert get_payment(payment["id"]).status == PaymentStatus.SETTLED
    assert ledger.trial_balance(db) == {
        Account.PROVIDER_CLEARING: 0,
        Account.SALES: -10_000,
        Account.BANK: 9_700,
        Account.PROVIDER_FEES: 300,
    }


def test_underpayment_is_flagged_and_not_settled(upload, captured_payment, get_payment):
    payment = captured_payment(10_000)
    response = upload(line(payment["provider_ref"], 9_500, 290))
    [item] = response.json()["exceptions"]
    assert (item["type"], item["expected_minor"], item["actual_minor"]) == (
        "amount_mismatch",
        10_000,
        9_500,
    )
    assert get_payment(payment["id"]).status == PaymentStatus.CAPTURED


def test_overcharged_fee_is_flagged_but_settled(upload, captured_payment, get_payment):
    payment = captured_payment(10_000)
    response = upload(line(payment["provider_ref"], 10_000, 600))
    assert exception_types(response) == ["fee_mismatch"]
    assert get_payment(payment["id"]).status == PaymentStatus.SETTLED


def test_fee_within_tolerance_is_accepted(upload, captured_payment):
    payment = captured_payment(10_000)
    assert exception_types(upload(line(payment["provider_ref"], 10_000, 301))) == []


def test_duplicate_in_same_file(upload, captured_payment):
    row = line(captured_payment()["provider_ref"], 10_000, 300)
    response = upload(row, row)
    assert response.json()["settled_count"] == 1
    assert exception_types(response) == ["duplicate"]


def test_duplicate_in_later_file(upload, captured_payment):
    row = line(captured_payment()["provider_ref"], 10_000, 300)
    upload(row)
    response = upload(row, line("ch_other", 5_000, 200))
    assert exception_types(response) == ["duplicate", "unknown_reference"]


def test_uncaptured_payment_is_flagged(upload, create_payment):
    payment = create_payment(10_000)
    response = upload(line(payment["provider_ref"], 10_000, 300))
    assert exception_types(response) == ["status_mismatch"]


# The test event captures payments on 10 January and the provider has two days to pay.
@pytest.mark.parametrize(("day", "expected"), [("2026-01-11", 0), ("2026-01-12", 1)])
def test_missing_payment_is_flagged_once_due(upload, captured_payment, day, expected):
    captured_payment()
    response = upload(line("ch_other", 5_000, 200), day=day)
    assert exception_types(response).count("missing_settlement") == expected


def test_missing_payment_is_not_reported_twice_and_closes_when_paid(
    client, headers, upload, captured_payment
):
    payment = captured_payment(10_000)
    upload(line("ch_a", 100, 1))
    assert "missing_settlement" not in exception_types(upload(line("ch_b", 100, 1)))

    upload(line(payment["provider_ref"], 10_000, 300))
    missing = client.get(
        "/reconciliation/exceptions?type=missing_settlement", headers=headers["auditor"]
    ).json()
    assert [item["status"] for item in missing] == ["resolved"]


def test_same_file_cannot_be_processed_twice(upload):
    assert upload(line("ch_a", 100, 1)).status_code == 201
    assert upload(line("ch_a", 100, 1)).status_code == 409


def test_one_bad_row_rejects_the_whole_file(upload, captured_payment, get_payment):
    payment = captured_payment(10_000)
    response = upload(
        line(payment["provider_ref"], 10_000, 300),
        "ch_x,100.00,3.00,99.00,QAR",
        "ch_y,abc,3.00,97.00,QAR",
        "ch_z,100.00",
    )
    assert response.status_code == 422
    assert [error["line"] for error in response.json()["errors"]] == [3, 4, 5]
    assert get_payment(payment["id"]).status == PaymentStatus.CAPTURED


def test_missing_column_is_reported(upload):
    response = upload("ch_a,1.00", header="provider_ref,gross_amount")
    assert response.status_code == 422
    assert "currency, fee, net_amount" in response.json()["detail"]


def test_auditor_cannot_upload(upload):
    assert upload(line("ch_a", 100, 1), role="auditor").status_code == 403


def test_exception_can_be_resolved_once(client, headers, upload):
    [item] = upload(line("ch_a", 100, 1)).json()["exceptions"]
    path = f"/reconciliation/exceptions/{item['id']}/resolve"
    data = {"note": "Provider confirmed it belongs to another merchant"}
    response = client.post(path, json=data, headers=headers["operator"])
    assert response.json()["status"] == "resolved"
    assert client.post(path, json=data, headers=headers["operator"]).status_code == 409
