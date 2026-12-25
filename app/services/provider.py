import hashlib
import hmac
import time
from dataclasses import dataclass

import httpx

from app.config import Settings, get_settings
from app.errors import ProviderUnavailable


class ProviderRejected(Exception):
    """The provider understood the request and refused it, so retrying will not help."""


@dataclass
class ChargeResult:
    provider_ref: str
    status: str


class ProviderClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self._settings = settings
        self._transport = transport

    def create_charge(self, payment_id: str, amount_minor: int, currency: str) -> ChargeResult:
        # merchant_reference is our payment id. The provider uses it to ignore repeats,
        # so calling this twice for one payment never charges the customer twice.
        try:
            with httpx.Client(
                base_url=self._settings.provider_base_url,
                timeout=self._settings.provider_timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(
                    "/v1/charges",
                    headers={"X-Api-Key": self._settings.provider_api_key},
                    json={
                        "merchant_reference": payment_id,
                        "amount_minor": amount_minor,
                        "currency": currency,
                    },
                )
        except httpx.TransportError as exc:
            raise ProviderUnavailable("Payment provider could not be reached") from exc

        if response.status_code in (400, 402, 422):
            raise ProviderRejected(f"Provider rejected the charge ({response.status_code})")
        if response.status_code >= 300:
            raise ProviderUnavailable(f"Payment provider returned {response.status_code}")
        try:
            body = response.json()
            return ChargeResult(provider_ref=body["provider_ref"], status=body["status"])
        except (ValueError, KeyError) as exc:
            raise ProviderUnavailable("Payment provider sent an unreadable response") from exc


def get_provider() -> ProviderClient:
    return ProviderClient(get_settings())


def sign(secret: str, timestamp: int, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signature_is_valid(
    secret: str, header: str, body: bytes, tolerance_seconds: int, now: float | None = None
) -> bool:
    """Check a header of the form 't=<unix time>,v1=<hex signature>'."""
    try:
        parts = dict(item.split("=", 1) for item in header.split(","))
        timestamp, received = int(parts["t"]), parts["v1"]
    except (ValueError, KeyError):
        return False
    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance_seconds:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body).encode(), received.encode())
