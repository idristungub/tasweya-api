"""A stand-in for a real payment provider. For local development only.

It keeps charges in memory. An amount ending in 99 is declined.
"""

import csv
import io
import logging
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel

from app.money import expected_fee, to_major
from app.services.provider import sign

API_KEY = os.getenv("PROVIDER_API_KEY", "local-provider-key")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "local-webhook-secret")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "http://127.0.0.1:8000/webhooks/provider")

logger = logging.getLogger("uvicorn.error")
app = FastAPI(title="Mock payment provider")
charges: dict[str, dict] = {}
charge_status: dict[str, str] = {}


class ChargeRequest(BaseModel):
    merchant_reference: str
    amount_minor: int
    currency: str


def check_key(key: str) -> None:
    if key != API_KEY:
        raise HTTPException(401, "Invalid API key")


def send_webhook(charge: dict) -> None:
    time.sleep(0.5)
    declined = charge["amount_minor"] % 100 == 99
    event = {
        "event_id": f"evt_{uuid.uuid4().hex}",
        "type": "payment.failed" if declined else "payment.captured",
        "occurred_at": datetime.now(UTC).isoformat(),
        "failure_reason": "Insufficient funds" if declined else None,
        **charge,
    }
    charge_status[charge["merchant_reference"]] = event["type"]
    request = httpx.Request("POST", WEBHOOK_URL, json=event)
    timestamp = int(time.time())
    signature = sign(WEBHOOK_SECRET, timestamp, request.content)
    request.headers["X-Signature"] = f"t={timestamp},v1={signature}"
    for attempt in range(3):
        try:
            with httpx.Client(timeout=5) as client:
                if client.send(request).status_code < 300:
                    return
        except httpx.TransportError:
            pass
        time.sleep(2**attempt)
    logger.warning("Webhook delivery failed for %s", charge["merchant_reference"])


@app.post("/v1/charges")
def create_charge(
    data: ChargeRequest, tasks: BackgroundTasks, x_api_key: Annotated[str, Header()]
) -> dict:
    check_key(x_api_key)
    charge = charges.get(data.merchant_reference)
    if charge is None:
        charge = {**data.model_dump(), "provider_ref": f"ch_{uuid.uuid4().hex[:20]}"}
        charges[data.merchant_reference] = charge
        tasks.add_task(send_webhook, charge)
    return {"provider_ref": charge["provider_ref"], "status": "processing"}


@app.get("/v1/settlement-file")
def settlement_file(x_api_key: Annotated[str, Header()], with_errors: bool = False) -> Response:
    """Return the settlement CSV. with_errors adds one of each common mistake."""
    check_key(x_api_key)
    rows = [
        [
            charge["provider_ref"],
            charge["amount_minor"],
            expected_fee(charge["amount_minor"], 200, 100),
        ]
        for reference, charge in charges.items()
        if charge_status.get(reference) == "payment.captured"
    ]
    if with_errors:
        if len(rows) < 4:
            raise HTTPException(409, "Create at least 4 successful payments first")
        rows[0][1] -= 500  # paid QAR 5.00 too little
        rows[1][2] += 300  # charged QAR 3.00 too much
        rows.pop(2)  # not paid at all
        rows.append(list(rows[-1]))  # listed twice
        rows.append(["ch_unknown_to_us", 7500, 250])  # not our payment

    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["provider_ref", "gross_amount", "fee", "net_amount", "currency"])
    for reference, gross, fee in rows:
        writer.writerow([reference, to_major(gross), to_major(fee), to_major(gross - fee), "QAR"])
    return Response(output.getvalue(), media_type="text/csv")
