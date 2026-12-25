import httpx
import pytest

from app.models import PaymentStatus


def test_create_payment_calls_provider(create_payment, provider):
    payment = create_payment(12_550)
    assert payment["status"] == "processing"
    assert provider.calls == [
        {"merchant_reference": payment["id"], "amount_minor": 12_550, "currency": "QAR"}
    ]


def test_same_key_does_not_charge_twice(create_payment, provider):
    first = create_payment(key="retry-key-1")
    second = create_payment(key="retry-key-1")
    assert first["id"] == second["id"]
    assert len(provider.calls) == 1


def test_same_key_with_different_amount_is_refused(create_payment):
    create_payment(10_000, key="retry-key-1")
    create_payment(20_000, key="retry-key-1", expected_status=409)


def test_payment_can_be_retried_after_provider_timeout(create_payment, provider):
    provider.fail_with = httpx.ReadTimeout("too slow")
    create_payment(key="retry-key-1", expected_status=503)

    provider.fail_with = None
    payment = create_payment(key="retry-key-1")

    assert payment["status"] == "processing"
    # Both calls carry the same reference, so the provider can spot the repeat.
    assert provider.calls[0]["merchant_reference"] == provider.calls[1]["merchant_reference"]


def test_provider_server_error_leaves_payment_retryable(create_payment, provider):
    provider.status_code = 500
    create_payment(key="retry-key-1", expected_status=503)
    provider.status_code = 200
    assert create_payment(key="retry-key-1")["status"] == "processing"


def test_provider_rejection_fails_the_payment(create_payment, provider):
    provider.status_code = 402
    assert create_payment()["status"] == "failed"


@pytest.mark.parametrize("amount", [0, -5, 10.5, "100", 3_000_000_000])
def test_invalid_amounts_are_refused(create_payment, amount):
    create_payment(amount, expected_status=422)


def test_idempotency_key_is_required(client, headers):
    response = client.post(
        "/payments", json={"order_ref": "A", "amount_minor": 100}, headers=headers["operator"]
    )
    assert response.status_code == 422


def test_list_can_be_filtered(client, headers, create_payment, captured_payment):
    captured_payment()
    waiting = create_payment()
    response = client.get("/payments?status=processing", headers=headers["auditor"])
    assert [payment["id"] for payment in response.json()] == [waiting["id"]]


def test_unknown_payment_returns_404(client, headers):
    assert client.get("/payments/missing", headers=headers["auditor"]).status_code == 404


def test_webhook_that_beats_the_response_is_not_overwritten(
    create_payment, send_event, provider, get_payment
):
    """The capture webhook can arrive while we are still waiting for the provider."""
    original = provider.handle

    def capture_first(request):
        response = original(request)
        call = provider.calls[-1]
        event = {
            "id": call["merchant_reference"],
            "provider_ref": response.json()["provider_ref"],
            "amount_minor": call["amount_minor"],
        }
        assert send_event(event).status_code == 200
        return response

    provider.handle = capture_first
    payment = create_payment()
    assert payment["status"] == "captured"
    assert get_payment(payment["id"]).status == PaymentStatus.CAPTURED
