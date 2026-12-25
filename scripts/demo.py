"""Run the whole story against the running API and mock provider."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.money import to_major

API = "http://127.0.0.1:8000"


class DemoSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    provider_base_url: str = "http://127.0.0.1:9000"
    provider_api_key: str
    seed_admin_password: str


def main() -> None:
    settings = DemoSettings()
    api = httpx.Client(base_url=API, timeout=30)
    login = api.post(
        "/auth/token", data={"username": "admin", "password": settings.seed_admin_password}
    )
    login.raise_for_status()
    api.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

    print("1. Creating six payments (the one ending in .99 will be declined)")
    ids = []
    for number, amount in enumerate([12550, 80000, 4500, 23075, 150000, 9999], start=1):
        response = api.post(
            "/payments",
            json={"order_ref": f"ORD-{number:04}", "amount_minor": amount},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        response.raise_for_status()
        ids.append(response.json()["id"])

    print("2. Waiting for the provider's webhooks")
    payments = []
    for _ in range(40):
        payments = [api.get(f"/payments/{payment_id}").json() for payment_id in ids]
        if all(payment["status"] in ("captured", "failed") for payment in payments):
            break
        time.sleep(0.5)
    for payment in payments:
        amount = to_major(payment["amount_minor"])
        print(f"   {payment['order_ref']}  QAR {amount:>8}  {payment['status']}")

    print("3. Downloading the settlement file and uploading it for reconciliation")
    file = httpx.get(
        f"{settings.provider_base_url}/v1/settlement-file",
        params={"with_errors": True},
        headers={"X-Api-Key": settings.provider_api_key},
    )
    file.raise_for_status()
    batch = api.post(
        "/reconciliation/batches",
        files={"file": ("settlement.csv", file.content, "text/csv")},
        data={"settlement_date": (datetime.now(UTC).date() + timedelta(days=2)).isoformat()},
    )
    batch.raise_for_status()
    result = batch.json()
    print(f"   {result['settled_count']} payments settled")
    for item in result["exceptions"]:
        expected, actual = item["expected_minor"], item["actual_minor"]
        print(
            f"   {item['type']:<20} expected "
            f"{'-' if expected is None else to_major(expected):>8}  "
            f"actual {to_major(actual):>8}"
        )

    print("4. Checking the books")
    trial = api.get("/ledger/trial-balance").json()
    for account, balance in trial["balances"].items():
        print(f"   {account:<20} {to_major(balance):>10}")
    print(f"   Balanced: {trial['is_balanced']}")
    print(f"   Audit log intact: {api.get('/audit/verify').json()['intact']}")


if __name__ == "__main__":
    main()
