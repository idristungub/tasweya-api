import json
import os
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.database import Base, build_engine, get_db
from app.main import app
from app.models import Payment, Role, User
from app.security import create_access_token, password_hasher
from app.services.provider import ProviderClient, get_provider, sign

PASSWORD = "Test-password-123"
PASSWORD_HASH = password_hasher.hash(PASSWORD)  # Hashing is slow on purpose, so do it once.
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "sqlite://")


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        jwt_secret="test-secret-that-is-long-enough-for-hs256",
        webhook_secret="test-webhook-secret",
    )


@pytest.fixture
def engine():
    options = {"poolclass": StaticPool} if TEST_DATABASE_URL == "sqlite://" else {}
    engine = build_engine(TEST_DATABASE_URL, **options)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db(engine):
    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        yield session


class FakeProvider:
    """Plays the provider's side of the HTTP call. Tests choose how it behaves."""

    def __init__(self):
        self.calls = []
        self.status_code = 200
        self.fail_with = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append(body)
        if self.fail_with:
            raise self.fail_with
        if self.status_code != 200:
            return httpx.Response(self.status_code)
        reference = f"ch_{body['merchant_reference'][:12]}"
        return httpx.Response(200, json={"provider_ref": reference, "status": "processing"})


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def client(engine, settings, provider):
    make_session = sessionmaker(bind=engine, expire_on_commit=False)

    def test_db():
        with make_session() as session:
            yield session

    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_provider] = lambda: ProviderClient(
        settings, transport=httpx.MockTransport(provider.handle)
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def users(db):
    created = {
        role: User(username=role.value, password_hash=PASSWORD_HASH, role=role) for role in Role
    }
    db.add_all(created.values())
    db.commit()
    return created


@pytest.fixture
def headers(users, settings):
    """headers["operator"] is the login header for the operator user, and so on."""
    return {
        role.value: {"Authorization": f"Bearer {create_access_token(user, settings)}"}
        for role, user in users.items()
    }


@pytest.fixture
def create_payment(client, headers):
    def create(amount=10_000, key=None, order_ref="ORD-1", expected_status=201):
        response = client.post(
            "/payments",
            json={"order_ref": order_ref, "amount_minor": amount},
            headers={**headers["operator"], "Idempotency-Key": key or str(uuid.uuid4())},
        )
        assert response.status_code == expected_status, response.text
        return response.json()

    return create


@pytest.fixture
def send_event(client, settings):
    def send(payment, type="payment.captured", secret=None, timestamp=None, **changes):
        event = {
            "event_id": f"evt_{uuid.uuid4().hex}",
            "type": type,
            "merchant_reference": payment["id"],
            "provider_ref": payment["provider_ref"],
            "amount_minor": payment["amount_minor"],
            "currency": "QAR",
            "occurred_at": "2026-01-10T09:00:00Z",
            **changes,
        }
        body = json.dumps(event).encode()
        timestamp = timestamp or int(time.time())
        signature = sign(secret or settings.webhook_secret, timestamp, body)
        return client.post(
            "/webhooks/provider",
            content=body,
            headers={"X-Signature": f"t={timestamp},v1={signature}"},
        )

    return send


@pytest.fixture
def captured_payment(create_payment, send_event):
    def create(amount=10_000):
        payment = create_payment(amount)
        assert send_event(payment).status_code == 200
        return payment

    return create


@pytest.fixture
def get_payment(engine):
    def get(payment_id) -> Payment:
        with sessionmaker(bind=engine)() as session:
            return session.scalar(select(Payment).where(Payment.id == payment_id))

    return get
