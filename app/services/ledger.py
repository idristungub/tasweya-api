from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Account, LedgerEntry, LedgerTransaction, Payment


def post(db: Session, payment: Payment, kind: str, amounts: dict[Account, int]) -> None:
    """Write one balanced transaction. Debits are positive and credits are negative."""
    if sum(amounts.values()) != 0:
        raise ValueError(f"Unbalanced ledger transaction: {amounts}")
    entries = [
        LedgerEntry(account=account, amount_minor=amount)
        for account, amount in amounts.items()
        if amount != 0
    ]
    db.add(LedgerTransaction(payment_id=payment.id, kind=kind, entries=entries))
    db.flush()


def post_capture(db: Session, payment: Payment) -> None:
    """The customer paid. The provider now owes us the full amount."""
    post(
        db,
        payment,
        "capture",
        {
            Account.PROVIDER_CLEARING: payment.amount_minor,
            Account.SALES: -payment.amount_minor,
        },
    )


def post_settlement(db: Session, payment: Payment, fee_minor: int) -> None:
    """The provider paid us, less its fee, which clears what it owed."""
    post(
        db,
        payment,
        "settlement",
        {
            Account.BANK: payment.amount_minor - fee_minor,
            Account.PROVIDER_FEES: fee_minor,
            Account.PROVIDER_CLEARING: -payment.amount_minor,
        },
    )


def trial_balance(db: Session) -> dict[Account, int]:
    rows = db.execute(
        select(LedgerEntry.account, func.sum(LedgerEntry.amount_minor)).group_by(
            LedgerEntry.account
        )
    )
    balances = dict.fromkeys(Account, 0)
    balances.update({account: int(total) for account, total in rows})
    return balances
