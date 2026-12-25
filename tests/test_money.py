import pytest

from app.money import expected_fee, to_major, to_minor


@pytest.mark.parametrize(
    ("text", "minor"), [("125.50", 12550), ("1", 100), ("0.29", 29), ("-3.10", -310)]
)
def test_to_minor(text, minor):
    assert to_minor(text) == minor


@pytest.mark.parametrize("text", ["", "abc", "1.005", "NaN", "Infinity"])
def test_to_minor_rejects_bad_amounts(text):
    with pytest.raises(ValueError):
        to_minor(text)


def test_to_major():
    assert to_major(12550) == "125.50"


@pytest.mark.parametrize(("amount", "fee"), [(10_000, 300), (125, 103), (124, 102)])
def test_expected_fee_rounds_half_up(amount, fee):
    assert expected_fee(amount, basis_points=200, fixed_minor=100) == fee
