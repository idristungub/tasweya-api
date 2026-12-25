import csv
from pathlib import Path

from app.models import Account, Role
from app.services import ledger
from scripts.import_legacy import import_rows

SAMPLE = Path(__file__).parent.parent / "data" / "legacy_payments.csv"


def load_sample():
    with SAMPLE.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_good_rows_are_imported_and_bad_rows_explained(db, users):
    result = import_rows(db, load_sample(), users[Role.ADMIN])
    assert (result.imported, result.skipped) == (4, 1)
    assert {row["legacy_id"] for row in result.rejected} == {
        "L-004",
        "L-005",
        "L-006",
        "L-007",
        "L-008",
    }
    # 150.00 + 1,275.50 + 89.95 + 240.25
    assert ledger.trial_balance(db)[Account.SALES] == -175_570


def test_import_can_be_run_again(db, users):
    import_rows(db, load_sample(), users[Role.ADMIN])
    assert import_rows(db, load_sample(), users[Role.ADMIN]).imported == 0
