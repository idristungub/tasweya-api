import hashlib
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AuditLog, utcnow

GENESIS_HASH = "0" * 64
AUDIT_LOCK_ID = 7_260_001


def _calculate_hash(entry: AuditLog) -> str:
    content = json.dumps(
        [
            entry.prev_hash,
            entry.occurred_at,
            entry.actor,
            entry.action,
            entry.entity_type,
            entry.entity_id,
            entry.details,
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(content.encode()).hexdigest()


def record(
    db: Session, actor: str, action: str, entity_type: str, entity_id: object, **details
) -> AuditLog:
    """Add an audit row to the caller's transaction. The caller commits."""
    if db.get_bind().dialect.name == "postgresql":
        # Two requests must not both link to the same previous row.
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": AUDIT_LOCK_ID})

    previous = db.scalar(select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1))
    entry = AuditLog(
        occurred_at=utcnow().isoformat(),
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details=details,
        prev_hash=previous or GENESIS_HASH,
    )
    entry.hash = _calculate_hash(entry)
    db.add(entry)
    db.flush()
    return entry


def find_broken_entry(db: Session) -> int | None:
    """Return the id of the first row that fails the check, or None if the chain is intact."""
    previous = GENESIS_HASH
    for entry in db.scalars(select(AuditLog).order_by(AuditLog.id)):
        if entry.prev_hash != previous or entry.hash != _calculate_hash(entry):
            return entry.id
        previous = entry.hash
    return None
