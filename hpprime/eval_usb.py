"""Closed-loop USB HID expression/function evaluation on a physical HP Prime G2."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
import re
import time
from typing import TYPE_CHECKING

from hpprime import numbers
from hpprime.files import TYPE_MATRIX, TYPE_PROGRAM, PrimeObject

if TYPE_CHECKING:
    from hpprime.protocol import HPPrimeG2

DEFAULT_EVAL_NAME = "HPQEVAL"

TYPE_NAMES: dict[int, str] = {
    0: "real",
    1: "integer",
    2: "string",
    3: "complex",
    4: "matrix",
    5: "error",
    6: "list",
    8: "symbolic",
    9: "unit",
}


@dataclass(slots=True)
class EvalResult:
    """Typed result returned from closed-loop USB evaluation on an HP Prime G2."""

    ok: bool
    expr: str
    type_code: int
    type_name: str
    value: object
    raw_text: str
    nonce: int

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "expr": self.expr,
            "type_code": self.type_code,
            "type": self.type_name,
            "value": self.value,
            "raw_text": self.raw_text,
            "nonce": self.nonce,
        }


def build_eval_wrapper(
    expr: str,
    *,
    name: str = DEFAULT_EVAL_NAME,
    mat: int = 9,
    nonce: int = 123456,
) -> str:
    """Build a strict-PPL one-shot wrapper storing ``expr``'s typed result into ``M<mat>``."""
    if not 0 <= mat <= 9:
        raise ValueError(f"Matrix register must be 0..9, got {mat}")
    clean_expr = expr.strip().rstrip(";").strip()
    if not clean_expr:
        raise ValueError("Expression to evaluate must not be empty")
    if not name or not name[0].isalpha() or not all(c.isalnum() or c == "_" for c in name):
        raise ValueError(f"Invalid PPL wrapper name: {name!r}")

    mat_name = f"M{mat}"
    return (
        f"EXPORT {name}()\n"
        "BEGIN\n"
        "  LOCAL hpqok, hpqt, hpqs, hpqn, hpqk, hpqr;\n"
        "  IFERR\n"
        f"    hpqr := {clean_expr};\n"
        "    hpqok := 1;\n"
        "    hpqt := TYPE(hpqr);\n"
        "    IF hpqt == 2 THEN\n"
        "      hpqs := hpqr;\n"
        "    ELSE\n"
        "      hpqs := STRING(hpqr);\n"
        "    END;\n"
        "  THEN\n"
        "    hpqok := 0;\n"
        "    hpqt := 5;\n"
        '    hpqs := "Runtime Error";\n'
        "  END;\n"
        "  hpqn := SIZE(hpqs);\n"
        f"  {mat_name} := MAKEMAT(0, 1, hpqn + 3);\n"
        f"  {mat_name}(1, 1) := {int(nonce)};\n"
        f"  {mat_name}(1, 2) := hpqok;\n"
        f"  {mat_name}(1, 3) := hpqt;\n"
        "  FOR hpqk FROM 1 TO hpqn DO\n"
        f"    {mat_name}(1, hpqk + 3) := hpqs(hpqk);\n"
        "  END;\n"
        "  RETURN hpqr;\n"
        "END;\n"
    )


def _normalize_prime_num_text(text: str) -> str:
    return (
        text.strip()
        .replace("\u2212", "-")
        .replace("\u221e", "inf")
        .replace("\u200b", "")
    )


def _split_top_level(text: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = False
    for ch in text:
        if ch == '"':
            in_str = not in_str
            cur.append(ch)
            continue
        if not in_str:
            if ch in "({[":
                depth += 1
            elif ch in ")}]":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _parse_scalar_token(token: str) -> object:
    t = _normalize_prime_num_text(token)
    if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
        return t[1:-1]
    if t.startswith("{") and t.endswith("}"):
        inner = t[1:-1].strip()
        return [_parse_scalar_token(x) for x in _split_top_level(inner)] if inner else []
    if t.startswith("[") and t.endswith("]"):
        inner = t[1:-1].strip()
        return [_parse_scalar_token(x) for x in _split_top_level(inner)] if inner else []
    if t.startswith("(") and t.endswith(")"):
        parts = _split_top_level(t[1:-1])
        if len(parts) == 2:
            try:
                return {
                    "real": float(_normalize_prime_num_text(parts[0])),
                    "imag": float(_normalize_prime_num_text(parts[1])),
                }
            except ValueError:
                pass
    try:
        v = float(t)
        if math.isfinite(v):
            return v
    except ValueError:
        pass
    return t


def _parse_complex_text(raw_text: str) -> object:
    t = _normalize_prime_num_text(raw_text)
    if t.startswith("(") and t.endswith(")"):
        parts = _split_top_level(t[1:-1])
        if len(parts) == 2:
            try:
                return {"real": float(parts[0]), "imag": float(parts[1])}
            except ValueError:
                pass
    m = re.fullmatch(
        r"\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([+-]\s*\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*\*?\s*i\s*",
        t,
    )
    if m:
        return {
            "real": float(m.group(1)),
            "imag": float(m.group(2).replace(" ", "")),
        }
    return raw_text


def parse_typed_result(type_code: int, raw_text: str) -> tuple[str, object]:
    """Parse ``STRING(result)`` according to HP Prime ``TYPE()`` code."""
    type_name = TYPE_NAMES.get(type_code, f"type_{type_code}")
    norm = _normalize_prime_num_text(raw_text)

    if type_code == 0:
        try:
            v = float(norm)
            return type_name, (v if math.isfinite(v) else norm)
        except ValueError:
            return type_name, raw_text
    if type_code == 1:
        try:
            return type_name, int(norm)
        except ValueError:
            return type_name, raw_text
    if type_code == 2:
        return type_name, raw_text
    if type_code == 3:
        return type_name, _parse_complex_text(raw_text)
    if type_code == 4:
        if norm.startswith("[") and norm.endswith("]"):
            parsed = _parse_scalar_token(norm)
            if isinstance(parsed, list):
                if parsed and not isinstance(parsed[0], list):
                    return type_name, [parsed]
                return type_name, parsed
        return type_name, raw_text
    if type_code == 5:
        return type_name, raw_text
    if type_code == 6:
        if norm.startswith("{") and norm.endswith("}"):
            parsed = _parse_scalar_token(norm)
            return type_name, parsed
        return type_name, raw_text
    return type_name, raw_text


def decode_eval_matrix(
    matrix: list[list[float | None]],
    *,
    expected_nonce: int,
    expr: str = "",
) -> EvalResult | None:
    """Decode ``M<mat>`` row `[nonce, ok, type_code, ord(c1), ...]` if ``expected_nonce`` matches."""
    if not matrix or not matrix[0] or len(matrix[0]) < 3:
        return None
    row = matrix[0]
    if row[0] is None:
        return None
    if int(round(row[0])) != expected_nonce:
        return None

    ok = bool(int(round(row[1] or 0)))
    type_code = int(round(row[2] or 0))
    chars: list[str] = []
    for code in row[3:]:
        if code is None:
            continue
        iv = int(round(code))
        if iv > 0:
            chars.append(chr(iv))
    raw_text = "".join(chars)
    type_name, value = parse_typed_result(type_code, raw_text)
    return EvalResult(
        ok=ok,
        expr=expr,
        type_code=type_code,
        type_name=type_name,
        value=value,
        raw_text=raw_text,
        nonce=expected_nonce,
    )


def eval_on_device(
    calc: HPPrimeG2,
    expr: str,
    *,
    name: str = DEFAULT_EVAL_NAME,
    mat: int = 9,
    timeout_s: float = 8.0,
    poll_interval: float = 0.35,
    keep_temp: bool = False,
    nonce: int | None = None,
) -> EvalResult:
    """Execute ``expr`` on a connected HP Prime G2 and return the decoded typed result."""
    chosen_nonce = nonce if nonce is not None else random.randint(100000, 999999)
    wrapper_src = build_eval_wrapper(expr, name=name, mat=mat, nonce=chosen_nonce)
    mat_name = f"M{mat}"

    calc.connect()
    initial_objs = calc.list_objects()
    prev_mat: PrimeObject | None = next(
        (o for o in initial_objs if o.file_type == TYPE_MATRIX and o.name == mat_name),
        None,
    )

    try:
        calc.send_ppl(name, wrapper_src)
        calc.press_keys(["esc", "home"])
        calc.type_text(name, press_enter=True)

        deadline = time.monotonic() + timeout_s
        while True:
            calc.connect()
            objs = calc.list_objects()
            mat_obj = next(
                (o for o in objs if o.file_type == TYPE_MATRIX and o.name == mat_name),
                None,
            )
            if mat_obj is not None:
                try:
                    decoded_mat = numbers.read_hpmat(mat_obj.body)
                    res = decode_eval_matrix(
                        decoded_mat, expected_nonce=chosen_nonce, expr=expr
                    )
                    if res is not None:
                        return res
                except numbers.UnexpectedFormat:
                    pass
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out after {timeout_s:.1f} s waiting for {mat_name} result from {name}"
                )
            time.sleep(poll_interval)
    finally:
        if not keep_temp:
            try:
                calc.connect()
                calc.delete_ppl(name)
                if prev_mat is not None:
                    calc.send_object(TYPE_MATRIX, mat_name, prev_mat.body)
                else:
                    calc.delete_object(mat_name, file_type=TYPE_MATRIX)
            except Exception:
                pass
