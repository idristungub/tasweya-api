"""Move captured payments from an old system's CSV export into Tasweya.

Good rows are imported. Bad rows are written to a second file with the reason, so
someone can correct them and run the import again. Repeated rows are skipped.

    python -m scripts.import_legacy data/legacy_payments.csv
"""

import csv
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Payment, PaymentStatus, Role, User
from app.money import to_minor
from app.schemas import MAX_AMOUNT_MINOR
from app.services import audit, ledger

QATAR_TIME = timezone(timedelta(hours=3))  # Qatar does not use daylight saving.
COLUMNS = ["legacy_id", "order_no", "amount_qar", "paid_on", "gateway_ref"]


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    rejected: list[dict] = field(default_factory=list)


def convert_row(row: dict, user_id: int) -> Payment:
    values = {name: (row.get(name) or "").strip() for name in COLUMNS}
    for name, value in values.items():
        if not value:
            raise ValueError(f"{name} is empty")
        if len(value) > 64:
            raise ValueError(f"{name} is too long")

    amount = to_minor(values["amount_qar"].replace(",", ""))
    if not 0 < amount <= MAX_AMOUNT_MINOR:
        raise ValueError("amount_qar is out of range")
    # A bad date raises ValueError, which rejects the row like any other problem.
    paid_at = datetime.strptime(values["paid_on"], "%d/%m/%Y").replace(tzinfo=QATAR_TIME)

    return Payment(
        order_ref=values["order_no"],
        amount_minor=amount,
        currency="QAR",
        status=PaymentStatus.CAPTURED,
        provider_ref=values["gateway_ref"],
        idempotency_key=f"legacy-{values['legacy_id']}",
        request_hash="legacy-import",
        created_by_id=user_id,
        created_at=paid_at,
        captured_at=paid_at,
    )


def import_rows(db: Session, rows: list[dict], user: User) -> ImportResult:
    result = ImportResult()
    for row in rows:
        try:
            payment = convert_row(row, user.id)
        except ValueError as exc:
            result.rejected.append({**row, "reason": str(exc)})
            continue

        same_id = db.scalar(
            select(Payment).where(
                Payment.created_by_id == user.id,
                Payment.idempotency_key == payment.idempotency_key,
            )
        )
        if same_id:
            result.skipped += 1
            continue
        if db.scalar(select(Payment).where(Payment.provider_ref == payment.provider_ref)):
            result.rejected.append({**row, "reason": "gateway_ref is already used"})
            continue

        db.add(payment)
        db.flush()
        ledger.post_capture(db, payment)
        result.imported += 1

    audit.record(
        db,
        user.username,
        "legacy.imported",
        "import",
        "payments",
        imported=result.imported,
        skipped=result.skipped,
        rejected=len(result.rejected),
    )
    db.commit()
    return result


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.import_legacy <file.csv>")
    source = Path(sys.argv[1])
    with source.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.role == Role.ADMIN).order_by(User.id))
        if user is None:
            sys.exit("Run 'python -m scripts.seed' first")
        result = import_rows(db, rows, user)

    print(f"Imported {result.imported}, skipped {result.skipped}, rejected {len(result.rejected)}")
    if result.rejected:
        target = source.with_name("rejected_rows.csv")
        with target.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, [*COLUMNS, "reason"], extrasaction="ignore")
            writer.writeheader()
            writer.writerows(result.rejected)
        print(f"Rejected rows written to {target}")


if __name__ == "__main__":
    main()
