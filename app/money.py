"""Money is held as whole dirhams (QAR 1.00 = 100), never as a float."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def to_minor(text: str) -> int:
    try:
        value = Decimal(text.strip())
    except InvalidOperation as exc:
        raise ValueError(f"'{text}' is not a valid amount") from exc
    if not value.is_finite():
        raise ValueError(f"'{text}' is not a valid amount")
    minor = value * 100
    if minor != minor.to_integral_value():
        raise ValueError(f"'{text}' has more than two decimal places")
    return int(minor)


def to_major(minor: int) -> str:
    return f"{Decimal(minor) / 100:.2f}"


def expected_fee(amount_minor: int, basis_points: int, fixed_minor: int) -> int:
    percentage = Decimal(amount_minor) * basis_points / 10_000
    return int(percentage.quantize(Decimal(1), rounding=ROUND_HALF_UP)) + fixed_minor
