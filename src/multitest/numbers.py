"""Finite computational budget, never modular arithmetic or silent saturation."""

from decimal import Decimal

MAX_BITS = 65_536


class ArithmeticLimit(MemoryError):
    """One concrete integer exceeded the per-value storage budget."""


def checked(x: int) -> int:
    if x.bit_length() > MAX_BITS:
        raise ArithmeticLimit(f"整数超过 {MAX_BITS} 位二进制计算预算")
    return x


def decimal(x: int | float) -> str:
    # Decimal(int) is exact and does not depend on context precision or the
    # process-wide CPython decimal-conversion threshold.
    if type(x) is int and x.bit_length() > 2000:
        return str(Decimal(checked(x)))
    return str(x)


def parse_integer(text: str) -> int:
    if len(text) <= 600:
        return int(text)
    if len(text) > 20_000:
        raise ArithmeticLimit("十进制整数超出计算预算")
    return checked(int(Decimal(text)))
