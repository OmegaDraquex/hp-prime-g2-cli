# 12-digit BCD floating-point real model adapted from
# golba98/hp-prime-emulator (MIT License, Copyright (c) 2024 golba98).
"""12-digit BCD decimal floating-point arithmetic matching HP Prime Home/PPL reals."""

from __future__ import annotations

from decimal import (
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
)
import math

DIGITS = 12
MAX_EXP10 = 499
MIN_EXP10 = -499


def _make_context(rounding: str = ROUND_HALF_EVEN) -> Context:
    ctx = Context(prec=DIGITS, rounding=rounding, Emin=MIN_EXP10, Emax=MAX_EXP10)
    ctx.traps[Overflow] = True
    ctx.traps[DivisionByZero] = True
    ctx.traps[InvalidOperation] = True
    return ctx


def _run_decimal_op(fn, *args) -> Decimal:
    try:
        return fn(*args)
    except Overflow as exc:
        raise OverflowError("numeric overflow") from exc
    except DivisionByZero as exc:
        raise ZeroDivisionError("division by zero") from exc
    except InvalidOperation as exc:
        raise ValueError("invalid operation") from exc


def to_decimal(x: float | int | Decimal | str) -> Decimal:
    """Convert a Python int/float/Decimal/str into a 12-digit BCD Decimal."""
    if isinstance(x, bool):
        x = int(x)
    if isinstance(x, Decimal):
        d = x
    elif isinstance(x, int):
        d = Decimal(x)
    elif isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            raise ValueError(f"non-finite value {x!r} is not a BCD real")
        d = Decimal(str(x))
    else:
        try:
            d = Decimal(str(x))
        except InvalidOperation as exc:
            raise ValueError(f"invalid decimal literal {x!r}") from exc
    return _normalize_decimal(d)


def _normalize_decimal(d: Decimal) -> Decimal:
    ctx = _make_context()
    res = _run_decimal_op(ctx.plus, d)
    if res.is_infinite():
        raise OverflowError("numeric overflow")
    if res.is_zero() or res.adjusted() < MIN_EXP10:
        return Decimal(0)
    if res.adjusted() > MAX_EXP10:
        raise OverflowError("numeric overflow")
    return res


def to_num(d: Decimal) -> float | Decimal:
    """Convert a BCD Decimal back to float when within IEEE-754 range, else Decimal."""
    norm = _normalize_decimal(d)
    if norm.is_zero():
        return 0.0
    adj = norm.adjusted()
    if -307 <= adj <= 307:
        return float(norm)
    return norm


def bcd_quantize(x: float | int | Decimal) -> float | Decimal:
    return to_num(to_decimal(x))


def bcd_neg(x: float | int | Decimal) -> float | Decimal:
    return to_num(-to_decimal(x))


def bcd_abs(x: float | int | Decimal) -> float | Decimal:
    return to_num(abs(to_decimal(x)))


def bcd_add(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.add, to_decimal(a), to_decimal(b)))


def bcd_sub(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.subtract, to_decimal(a), to_decimal(b)))


def bcd_mul(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.multiply, to_decimal(a), to_decimal(b)))


def bcd_div(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    db = to_decimal(b)
    if db.is_zero():
        raise ZeroDivisionError("division by zero")
    return to_num(_run_decimal_op(ctx.divide, to_decimal(a), db))


def bcd_pow(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    da = to_decimal(a)
    db = to_decimal(b)
    if da.is_zero() and db < 0:
        raise ZeroDivisionError("0 raised to a negative power")
    return to_num(_run_decimal_op(ctx.power, da, db))


def bcd_mod(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    """HP Prime floored/Euclidean-sign MOD matching ``x - b * FLOOR(x / b)`` in BCD."""
    da = to_decimal(a)
    db = to_decimal(b)
    if db.is_zero():
        raise ZeroDivisionError("MOD by zero")
    wide = Context(prec=32, rounding=ROUND_HALF_EVEN, Emin=-999, Emax=999)
    q = _run_decimal_op(wide.divide, da, db).to_integral_value(rounding=ROUND_FLOOR)
    rem = _run_decimal_op(wide.subtract, da, _run_decimal_op(wide.multiply, q, db))
    return to_num(rem)


def bcd_int_div(a: float | int | Decimal, b: float | int | Decimal) -> float | Decimal:
    """HP PPL ``DIV`` truncated integer quotient ``IP(a / b)``."""
    da = to_decimal(a)
    db = to_decimal(b)
    if db.is_zero():
        raise ZeroDivisionError("DIV by zero")
    wide = Context(prec=32, rounding=ROUND_HALF_EVEN, Emin=-999, Emax=999)
    q = _run_decimal_op(wide.divide, da, db).to_integral_value(rounding=ROUND_DOWN)
    return to_num(q)


def bcd_sqrt(x: float | int | Decimal) -> float | Decimal:
    dx = to_decimal(x)
    if dx < 0:
        raise ValueError("SQRT of negative number")
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.sqrt, dx))


def bcd_ln(x: float | int | Decimal) -> float | Decimal:
    dx = to_decimal(x)
    if dx <= 0:
        raise ValueError("LN domain error")
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.ln, dx))


def bcd_log10(x: float | int | Decimal) -> float | Decimal:
    dx = to_decimal(x)
    if dx <= 0:
        raise ValueError("LOG domain error")
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.log10, dx))


def bcd_log(x: float | int | Decimal, base: float | int | Decimal | None = None) -> float | Decimal:
    if base is None:
        return bcd_log10(x)
    dx = to_decimal(x)
    db = to_decimal(base)
    if dx <= 0 or db <= 0 or db == 1:
        raise ValueError("LOG domain error")
    wide = Context(prec=24, rounding=ROUND_HALF_EVEN, Emin=-999, Emax=999)
    res = _run_decimal_op(wide.divide, _run_decimal_op(wide.ln, dx), _run_decimal_op(wide.ln, db))
    return to_num(res)


def bcd_exp(x: float | int | Decimal) -> float | Decimal:
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.exp, to_decimal(x)))


def bcd_ip(x: float | int | Decimal) -> float | Decimal:
    return to_num(to_decimal(x).to_integral_value(rounding=ROUND_DOWN))


def bcd_fp(x: float | int | Decimal) -> float | Decimal:
    dx = to_decimal(x)
    ip = dx.to_integral_value(rounding=ROUND_DOWN)
    ctx = _make_context()
    return to_num(_run_decimal_op(ctx.subtract, dx, ip))


def bcd_floor(x: float | int | Decimal) -> float | Decimal:
    return to_num(to_decimal(x).to_integral_value(rounding=ROUND_FLOOR))


def bcd_ceil(x: float | int | Decimal) -> float | Decimal:
    return to_num(to_decimal(x).to_integral_value(rounding=ROUND_CEILING))


def bcd_round(x: float | int | Decimal, n: int = 0) -> float | Decimal:
    """Round ``x`` using HP Prime half-away-from-zero semantics (decimal places if n>=0, sig figs if n<0)."""
    dx = to_decimal(x)
    if dx.is_zero():
        return 0.0
    if n < 0:
        sig = max(1, -n)
        ctx = Context(prec=sig, rounding=ROUND_HALF_UP, Emin=-999, Emax=999)
        return to_num(_run_decimal_op(ctx.plus, dx))
    if n > MAX_EXP10:
        return to_num(dx)
    q = Decimal(1).scaleb(-n)
    wide = Context(prec=64, rounding=ROUND_HALF_UP, Emin=-999, Emax=999)
    return to_num(_run_decimal_op(dx.quantize, q, ROUND_HALF_UP, wide))
