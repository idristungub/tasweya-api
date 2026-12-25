import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.dependencies import Db
from app.errors import AppError
from app.logging_config import configure_logging, request_id
from app.routers import auth, payments, reconciliation, reports, webhooks

configure_logging()
logger = logging.getLogger("tasweya")

app = FastAPI(
    title="Tasweya API",
    description="Takes payments through a provider and checks that the provider pays us correctly.",
    version="0.1.0",
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    current_id = str(uuid.uuid4())
    token = request_id.set(current_id)
    started = time.perf_counter()
    try:
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error")
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
        response.headers["X-Request-ID"] = current_id
        logger.info(
            "request",
            extra={
                "fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            },
        )
        return response
    finally:
        request_id.reset(token)


@app.exception_handler(AppError)
def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
    content = {"detail": exc.message}
    if exc.details:
        content["errors"] = exc.details
    return JSONResponse(content, status_code=exc.status_code)


@app.get("/health/live", tags=["Health"])
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["Health"])
def ready(db: Db) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


for module in (auth, payments, webhooks, reconciliation, reports):
    app.include_router(module.router)
