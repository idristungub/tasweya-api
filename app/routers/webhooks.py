from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.dependencies import AppSettings, Db
from app.schemas import ProviderEvent, WebhookResult
from app.services import payments
from app.services.provider import signature_is_valid

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


async def verified_event(
    request: Request, settings: AppSettings, x_signature: Annotated[str, Header()]
) -> ProviderEvent:
    # The signature covers the exact bytes sent, so check it before parsing the JSON.
    body = await request.body()
    if not signature_is_valid(
        settings.webhook_secret, x_signature, body, settings.webhook_tolerance_seconds
    ):
        raise HTTPException(401, "Invalid webhook signature")
    try:
        return ProviderEvent.model_validate_json(body)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_context=False)) from exc


@router.post("/provider")
def receive_provider_event(
    event: Annotated[ProviderEvent, Depends(verified_event)], db: Db
) -> WebhookResult:
    processed = payments.handle_provider_event(db, event)
    return WebhookResult(result="processed" if processed else "duplicate")
