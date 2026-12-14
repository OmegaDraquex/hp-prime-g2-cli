# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
# 12-digit BCD semantics and Pratt-parser edge cases adapted from
# golba98/hp-prime-emulator (MIT License, Copyright (c) 2024 golba98).
"""Zero-dependency PC-side HP PPL interpreter for testing .ppl and .hpprgm files."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
import re

from hpprime import bcd, hpprgm

_NUM_TYPES = (int, float, Decimal)


def _is_num(v: object) -> bool:
    return isinstance(v, _NUM_TYPES) and not isinstance(v, bool)


class PPLError(Exception):
    """A run-time or compile-time error of the kind the calculator itself would raise."""


class Unsupported(Exception):
    """A construct outside the supported subset (fails loudly, never guesses)."""


KEYWORDS = set(
    """BEGIN END LOCAL EXPORT IF THEN ELSE CASE DEFAULT FOR FROM TO
DOWNTO STEP DO WHILE REPEAT UNTIL BREAK CONTINUE RETURN IFERR AND OR NOT
XOR""".split()
)

OPERATORS = [
    ":=",
    "==",
    "<>",
    "!=",
    "\u2260",
    "<=",
    "\u2264",
    ">=",
    "\u2265",
    "=>",
    "\u25b6",
    "&&",
    "||",
    "+",
    "-",
    "\u2212",
    "*",
    "\u00d7",
    "/",
    "\u00f7",
    "^",
    "<",
    ">",
    "(",
    ")",
    "{",
    "}",
    "[",
    "]",
    ",",
    ";",
    "=",
    "!",
    "\u00b2",
    "\u00b3",
    "\u221a",
]

_OP_NORMALIZE = {
    "\u2212": "-",
    "\u00d7": "*",
    "\u00f7": "/",
    "\u2260": "!=",
    "\u2264": "<=",
    "\u2265": ">=",
}

CLOSERS = ("END", "ELSE", "UNTIL", "THEN", "DEFAULT")

INFIX_WORDS = ("MOD", "DIV", "NTHROOT")
INFIX_EXAMPLE = {"MOD": "9 MOD 4", "DIV": "9 DIV 4", "NTHROOT": "3 NTHROOT 8"}

HOME_VARIABLE = re.compile(r"^([A-Z]|\u03b8|[LMGZ][0-9])$")
EXPORT_REFUSED = ("A", "Y", "Z")

BARE_BUILTINS = {"GETKEY"}

# Curated subset of unimplemented HP PPL commands/system vars (kept independent of HP help).
KNOWN_UNIMPLEMENTED = {
    "arc",
    "arc_p",
    "acos",
    "acosh",
    "asin",
    "asinh",
    "atan",
    "atanh",
    "blit",
    "blit_p",
    "cas",
    "char",
    "asc",
    "cos",
    "cosh",
    "dimgrob",
    "dimgrob_p",
    "drawmenu",
    "expm1",
    "fillpoly",
    "fillpoly_p",
    "getpix",
    "getpix_p",
    "invert",
    "invert_p",
    "iskeydown",
    "line",
    "line_p",
    "lnp1",
    "mouse",
    "pi",
    "pixoff",
    "pixoff_p",
    "pixon",
    "pixon_p",
    "pos",
    "randint",
    "random",
    "reverse",
    "sin",
    "sinh",
    "startapp",
    "startview",
    "tan",
    "tanh",
    "ticks",
    "type",
    "xmin",
    "xmax",
    "ymin",
    "ymax",
}

LOOP_LIMIT = 1_000_000

PYTHON_FAILURES = (
    TypeError,
    ValueError,
    IndexError,
    KeyError,
    AttributeError,
    ZeroDivisionError,
    OverflowError,
)


class Tok:
    __slots__ = ("kind", "val", "line")

    def __init__(self, kind: str, val: object, line: int) -> None:
        self.kind = kind
        self.val = val
        self.line = line

    def __repr__(self) -> str:
        return f"{self.kind}({self.val!r})@{self.line}"


def lex(text: str) -> list[Tok]:
    """Tokenize PPL source into a list of ``Tok``."""
    toks: list[Tok] = []
    i = 0
    n = len(text)
    line = 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r":
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise PPLError(f"line {line}: unterminated /* comment")
            line += text.count("\n", i, j)
            i = j + 2
            continue
        if c == '"':
            j = i + 1
            buf: list[str] = []
            while j < n and text[j] != '"':
                buf.append(text[j])
                j += 1
            if j >= n:
                raise PPLError(f"line {line}: unterminated string")
            toks.append(Tok("STR", "".join(buf), line))
            i = j + 1
            continue
        if ("0" <= c <= "9") or (c == "." and i + 1 < n and ("0" <= text[i + 1] <= "9")):
            m = re.match(r"[0-9]*\.?[0-9]*(?:[eE][+-]?[0-9]+)?", text[i:])
            raw = m.group(0) if m else ""
            try:
                d_val = Decimal(raw)
            except InvalidOperation as exc:
                raise PPLError(f"line {line}: invalid numeric literal {raw!r}") from exc
            if d_val == 0:
                num_val: float | Decimal = 0.0
            elif -307 <= d_val.adjusted() <= 307:
                num_val = float(raw)
            else:
                num_val = d_val
            toks.append(Tok("NUM", num_val, line))
            i += len(raw)
            continue
        if c.isalpha() or c == "_":
            q = re.match(r"[^\W\d]\w*\.[^\W\d]\w*", text[i:])
            if q and q.group(0).split(".")[0].upper() not in KEYWORDS:
                toks.append(Tok("QID", q.group(0), line))
                i += len(q.group(0))
                continue
            m = re.match(r"[^\W\d]\w*", text[i:])
            word = m.group(0) if m else c
            kind = "KW" if word.upper() in KEYWORDS else "ID"
            toks.append(Tok(kind, word.upper() if kind == "KW" else word, line))
            i += len(word)
            continue
        for op in OPERATORS:
            if text.startswith(op, i):
                toks.append(Tok("OP", _OP_NORMALIZE.get(op, op), line))
                i += len(op)
                break
        else:
            raise PPLError(f"line {line}: unexpected character {c!r}")
    toks.append(Tok("EOF", None, line))
    return toks


class Parser:
    """Recursive-descent parser for HP PPL programs and expressions."""

    def __init__(self, toks: list[Tok], filename: str = "<ppl>") -> None:
        self.t = toks
        self.i = 0
        self.filename = filename
        self.trailing: str | None = None
        self.scopes: list[set[str]] = [set()]
        self.params: set[str] = set()
        self.gone: dict[str, int] = {}
        self.after_block: list[tuple[str, int, int]] = []

    def peek(self, k: int = 0) -> Tok:
        return self.t[min(self.i + k, len(self.t) - 1)]

    def take(self, kind: str | None = None, val: object = None) -> Tok:
        tk = self.peek()
        if kind and tk.kind != kind:
            self._error(f"expected {kind}, found {tk.kind} {tk.val!r}")
        if val is not None and tk.val != val:
            self._error(f"expected {val!r}, found {tk.val!r}")
        self.i += 1
        return tk

    def at(self, kind: str, val: object = None) -> bool:
        tk = self.peek()
        return tk.kind == kind and (val is None or tk.val == val)

    def accept(self, kind: str, val: object = None) -> bool:
        if self.at(kind, val):
            self.i += 1
            return True
        return False

    def _error(self, msg: str) -> None:
        tk = self.peek()
        raise PPLError(f"{self.filename}:{tk.line}: {msg}")

    def semicolon(self) -> None:
        while self.accept("OP", ";"):
            pass

    def end_statement(self) -> None:
        if self.at("OP", ";"):
            self.semicolon()
            return
        tk = self.peek()
        if tk.kind == "EOF" or (tk.kind == "KW" and tk.val in CLOSERS):
            return
        self.trailing = (
            f"{self.filename}:{tk.line}: {tk.val!r} after a complete statement is not "
            "covered: a statement ends at ; or at the keyword that closes its block"
        )
        depth = 0
        while not self.at("EOF"):
            t = self.peek()
            if t.kind == "OP" and t.val in ("(", "{", "["):
                depth += 1
            elif t.kind == "OP" and t.val in (")", "}", "]"):
                depth -= 1
            elif depth <= 0 and t.kind == "OP" and t.val == ";":
                self.semicolon()
                return
            elif depth <= 0 and t.kind == "KW" and t.val in CLOSERS:
                return
            self.i += 1

    def at_end(self) -> bool:
        tk = self.peek()
        return (
            tk.kind == "EOF"
            or (tk.kind == "OP" and tk.val == ";")
            or (tk.kind == "KW" and tk.val in CLOSERS)
        )

    def program(self) -> tuple[dict[str, tuple[list[str], list]], list[tuple[str, object]]]:
        funcs: dict[str, tuple[list[str], list]] = {}
        globs: list[tuple[str, object]] = []
        while not self.at("EOF"):
            self.semicolon()
            if self.at("EOF"):
                break
            exported = self.accept("KW", "EXPORT")
            if not self.at("ID"):
                self._error("expected a name after EXPORT")
            name = str(self.take("ID").val)
            if self.at("OP", "("):
                params = self.param_list()
                if self.at("OP", ";"):
                    continue
                body = self.block(params)
                funcs[name] = (params, body)
            else:
                line = self.peek().line
                valued = 0
                count = 0
                while True:
                    if exported:
                        self.check_exported(name, line)
                    count += 1
                    init = None
                    if self.accept("OP", ":="):
                        init = self.expr()
                        valued += 1
                    globs.append((name, init))
                    if not self.accept("OP", ","):
                        break
                    name = str(self.take("ID").val)
                if exported and count >= 9:
                    if valued not in (0, count):
                        raise Unsupported(
                            f"{self.filename}:{line}: 9 or more variables in one "
                            "EXPORT, some with values and some without, have not been measured"
                        )
                    raise PPLError(
                        f"{self.filename}:{line}: {count} variables in one EXPORT: 9 and "
                        "more do not compile on the calculator"
                    )
                self.semicolon()
        return funcs, globs

    def check_exported(self, name: str, line: int) -> None:
        if name in EXPORT_REFUSED:
            raise PPLError(
                f"{self.filename}:{line}: {name} is one of Home's variables, and exporting "
                "it does not compile on the calculator"
            )
        if HOME_VARIABLE.match(name):
            raise Unsupported(
                f"{self.filename}:{line}: {name} is one of the calculator's own "
                "variables, and exporting one has not been measured beyond A, Y and Z, "
                "which do not compile. Prefix it"
            )

    def param_list(self) -> list[str]:
        self.take("OP", "(")
        ps: list[str] = []
        if not self.at("OP", ")"):
            while True:
                ps.append(str(self.take("ID").val))
                if not self.accept("OP", ","):
                    break
        self.take("OP", ")")
        return ps

    def block(self, params: tuple[str, ...] | list[str] = ()) -> list:
        self.scopes = [set(params)]
        self.gone = {}
        self.params = set(params)
        self.take("KW", "BEGIN")
        body = self.statements(("END",))
        self.take("KW", "END")
        if not self.at("OP", ";"):
            self._error(
                "the END that closes a function needs its ';': the calculator does not compile it without"
            )
        self.semicolon()
        return body

    def statements(self, enders: tuple[str, ...]) -> list:
        out: list = []
        while True:
            self.semicolon()
            tk = self.peek()
            if tk.kind == "EOF":
                break
            if tk.kind == "KW" and tk.val in enders:
                break
            s = self.statement()
            if self.trailing is not None:
                s = ("uncovered", self.trailing)
                self.trailing = None
            out.append(s)
        return out

    def statement(self):
        tk = self.peek()
        if tk.kind == "KW":
            method = getattr(self, "_s_" + str(tk.val).lower(), None)
            if method:
                return method()
            if tk.val in CLOSERS:
                self._error(f"unexpected {tk.val}")
            raise Unsupported(f"{self.filename}:{tk.line}: {tk.val} is not supported")
        e = self.expr()
        if self.accept("OP", ":="):
            value = self.expr()
            self.end_statement()
            return e if e[0] == "uncovered" else ("assign", e, value)
        if self.peek().val in ("\u25b6", "=>") and self.peek().kind == "OP":
            self.i += 1
            target = self.expr()
            self.end_statement()
            return target if target[0] == "uncovered" else ("assign", target, e)
        self.end_statement()
        return ("expr", e)

    def _s_local(self):
        line = self.take("KW", "LOCAL").line
        decls: list[tuple[str, object]] = []
        while True:
            name = str(self.take("ID").val)
            init = self.expr() if self.accept("OP", ":=") else None
            decls.append((name, init))
            if not self.accept("OP", ","):
                break
        if len(decls) >= 9:
            self._error(
                f"{len(decls)} variables in one LOCAL: 9 and more do not compile on the calculator"
            )
        self.end_statement()
        shadows: list[str] = []
        for name, _ in decls:
            if len(self.scopes) > 1 and name in self.params:
                return (
                    "uncovered",
                    f"{self.filename}:{line}: a LOCAL in a block that repeats the "
                    f"parameter {name} has not been measured",
                )
            if len(self.scopes) > 1 and any(name in s for s in self.scopes[:-1]):
                shadows.append(name)
            self.gone.pop(name, None)
            self.scopes[-1].add(name)
        return ("local", decls, shadows)

    def open_block(self) -> None:
        self.scopes.append(set())

    def end_block(self, line: int) -> set[str]:
        names = self.scopes.pop()
        for name in names:
            if not any(name in s for s in self.scopes):
                self.gone[name] = line
        return names

    def close_block(self, statement):
        names = self.end_block(self.t[self.i - 1].line)
        return ("scoped", statement, names) if names else statement

    def _s_if(self):
        self.take("KW", "IF")
        cond = self.expr()
        self.take("KW", "THEN")
        self.open_block()
        then_ = self.statements(("ELSE", "END"))
        names = self.end_block(self.peek().line)
        else_: list = []
        if self.accept("KW", "ELSE"):
            self.open_block()
            else_ = self.statements(("END",))
            names = names | self.end_block(self.peek().line)
        self.take("KW", "END")
        self.end_statement()
        statement = ("if", cond, then_, else_)
        return ("scoped", statement, names) if names else statement

    def _s_case(self):
        self.take("KW", "CASE")
        self.open_block()
        branches: list[tuple[object, list]] = []
        default_: list | None = None
        while True:
            self.semicolon()
            if self.accept("KW", "IF"):
                cond = self.expr()
                self.take("KW", "THEN")
                body = self.statements(("END",))
                self.take("KW", "END")
                self.semicolon()
                branches.append((cond, body))
            elif self.accept("KW", "DEFAULT"):
                default_ = self.statements(("END",))
            else:
                break
        self.take("KW", "END")
        self.end_statement()
        return self.close_block(("case", branches, default_))

    def _s_for(self):
        self.take("KW", "FOR")
        self.used(self.peek())
        var = str(self.take("ID").val)
        self.take("KW", "FROM")
        init = self.expr()
        if self.accept("KW", "TO"):
            direction = 1
        elif self.accept("KW", "DOWNTO"):
            direction = -1
        else:
            self._error("expected TO or DOWNTO")
            raise AssertionError("unreachable")
        enders = self.expr()
        step = self.expr() if self.accept("KW", "STEP") else None
        self.take("KW", "DO")
        self.open_block()
        body = self.statements(("END",))
        self.take("KW", "END")
        self.end_statement()
        return self.close_block(("for", var, init, enders, step, direction, body))

    def _s_while(self):
        self.take("KW", "WHILE")
        cond = self.expr()
        self.take("KW", "DO")
        self.open_block()
        body = self.statements(("END",))
        self.take("KW", "END")
        self.end_statement()
        return self.close_block(("while", cond, body))

    def _s_repeat(self):
        self.take("KW", "REPEAT")
        self.open_block()
        body = self.statements(("UNTIL",))
        names = self.end_block(self.take("KW", "UNTIL").line)
        cond = self.expr()
        self.end_statement()
        statement = ("repeat", body, cond)
        return ("scoped", statement, names) if names else statement

    def _s_iferr(self):
        self.take("KW", "IFERR")
        self.open_block()
        attempt = self.statements(("THEN",))
        names = self.end_block(self.take("KW", "THEN").line)
        self.open_block()
        on_error = self.statements(("ELSE", "END"))
        else_: list = []
        if self.accept("KW", "ELSE"):
            else_ = self.statements(("END",))
        names = names | self.end_block(self.peek().line)
        self.take("KW", "END")
        self.end_statement()
        statement = ("iferr", attempt, on_error, else_)
        return ("scoped", statement, names) if names else statement

    def _s_break(self):
        self.take("KW", "BREAK")
        levels = None
        if not self.at_end():
            levels = self.expr()
        self.end_statement()
        return ("break", levels)

    def _s_continue(self):
        self.take("KW", "CONTINUE")
        self.end_statement()
        return ("continue",)

    def _s_return(self):
        self.take("KW", "RETURN")
        e = None
        if not self.at_end():
            e = self.expr()
        self.end_statement()
        return ("return", e)

    def _s_begin(self):
        self._error(
            "BEGIN opens a function body; a BEGIN block inside one does not compile on the calculator"
        )

    def expr(self):
        return self._or_expr()

    def _or_expr(self):
        n = self._and_expr()
        while self.at("KW", "OR") or self.at("KW", "XOR") or self.at("OP", "||"):
            tk = self.t[self.i]
            self.i += 1
            op = "XOR" if tk.kind == "KW" and tk.val == "XOR" else "OR"
            n = ("bin", op, n, self._and_expr())
        return n

    def _and_expr(self):
        n = self._not_expr()
        while self.at("KW", "AND") or self.at("OP", "&&"):
            self.i += 1
            n = ("bin", "AND", n, self._not_expr())
        return n

    def _not_expr(self):
        if self.accept("KW", "NOT"):
            return ("un", "NOT", self._not_expr())
        return self._cmp()

    def _cmp(self):
        n = self._add()
        while self.at("OP") and self.peek().val in (
            "==",
            "<>",
            "!=",
            "<",
            "<=",
            ">",
            ">=",
            "=",
        ):
            op = str(self.take("OP").val)
            if op == "=":
                op = "=="
            n = ("bin", op, n, self._add())
        return n

    def _add(self):
        n = self._mul()
        while self.at("OP") and self.peek().val in ("+", "-"):
            op = str(self.take("OP").val)
            n = ("bin", op, n, self._mul())
        return n

    def _mul(self):
        n = self._unary()
        while True:
            if self.at("OP") and self.peek().val in ("*", "/"):
                op = str(self.take("OP").val)
            elif self.at("ID") and self.peek().val in ("MOD", "DIV"):
                op = str(self.take("ID").val)
            else:
                break
            n = ("bin", op, n, self._unary())
        return n

    def _unary(self):
        if self.at("OP", "-"):
            self.i += 1
            return ("un", "-", self._unary())
        if self.at("OP", "+"):
            self.i += 1
            return self._unary()
        return self._power()

    def _power(self):
        n = self._root()
        if self.at("OP", "^"):
            self.i += 1
            return ("bin", "^", n, self._unary())
        return n

    def _root(self):
        n = self._postfix()
        while self.at("ID") and self.peek().val == "NTHROOT":
            self.take("ID")
            n = ("bin", "NTHROOT", n, self._postfix())
        return n

    def _postfix(self):
        n = self._primary()
        while True:
            if self.at("OP", "("):
                self.take("OP", "(")
                args = []
                if not self.at("OP", ")"):
                    while True:
                        args.append(self.expr())
                        if not self.accept("OP", ","):
                            break
                self.take("OP", ")")
                n = n if n[0] == "uncovered" else ("call", n, args)
            elif self.accept("OP", "!"):
                n = n if n[0] == "uncovered" else ("un", "!", n)
            elif self.accept("OP", "\u00b2"):
                n = n if n[0] == "uncovered" else ("bin", "^", n, ("num", 2.0))
            elif self.accept("OP", "\u00b3"):
                n = n if n[0] == "uncovered" else ("bin", "^", n, ("num", 3.0))
            else:
                break
        return n

    def used(self, tk: Tok) -> None:
        if tk.kind == "ID" and str(tk.val) in self.gone:
            self.after_block.append((str(tk.val), tk.line, self.gone[str(tk.val)]))

    def _primary(self):
        tk = self.peek()
        if self.accept("OP", "\u221a"):
            return ("call", ("var", "SQRT"), [self._postfix()])
        if tk.kind == "NUM":
            self.i += 1
            return ("num", tk.val)
        if tk.kind == "STR":
            self.i += 1
            return ("str", tk.val)
        if tk.kind == "ID":
            self.i += 1
            self.used(tk)
            return ("var", tk.val)
        if tk.kind == "QID":
            self.i += 1
            return (
                "uncovered",
                f"{self.filename}:{tk.line}: {tk.val}, a name with its app's name in front, is not covered",
            )
        if self.at("OP", "("):
            self.i += 1
            e = self.expr()
            self.take("OP", ")")
            return e
        if self.at("OP", "{"):
            self.i += 1
            elems = []
            if not self.at("OP", "}"):
                while True:
                    elems.append(self.expr())
                    if not self.accept("OP", ","):
                        break
            self.take("OP", "}")
            return ("seq", elems)
        if self.at("OP", "["):
            return self._matrix_literal()
        self._error(f"unexpected expression: {tk.kind} {tk.val!r}")

    def _matrix_literal(self):
        self.take("OP", "[")
        rows = []
        if self.at("OP", "["):
            while True:
                self.take("OP", "[")
                row = []
                if not self.at("OP", "]"):
                    while True:
                        row.append(self.expr())
                        if not self.accept("OP", ","):
                            break
                self.take("OP", "]")
                rows.append(row)
                if not self.accept("OP", ","):
                    break
            self.take("OP", "]")
            return ("mat", rows)
        row = []
        if not self.at("OP", "]"):
            while True:
                row.append(self.expr())
                if not self.accept("OP", ","):
                    break
        self.take("OP", "]")
        return ("mat", [row])


class Matrix:
    """A 1-based HP PPL matrix."""

    __slots__ = ("rows",)

    def __init__(self, rows: list[list[float]]) -> None:
        self.rows = rows

    def dim(self) -> tuple[int, int]:
        return (len(self.rows), len(self.rows[0]) if self.rows else 0)

    def copy(self) -> Matrix:
        return Matrix([list(r) for r in self.rows])

    def __repr__(self) -> str:
        r, c = self.dim()
        return f"<Matrix {r}x{c}>"


def _copy(v):
    if isinstance(v, Matrix):
        return v.copy()
    if isinstance(v, list):
        return list(v)
    return v


def _endless(word: str) -> str:
    return (
        f"a {word} has run {LOOP_LIMIT} times without finishing. If it is waiting for a "
        'key it never will here: GETKEY always reports "no key pressed" '
        "on the PC, which is what makes a wait loop endless."
    )


def _kind(v: object) -> str:
    if isinstance(v, bool) or _is_num(v):
        return "a number"
    if isinstance(v, str):
        return "a string"
    if isinstance(v, list):
        return "a list"
    if isinstance(v, Matrix):
        return "a matrix"
    return f"a {type(v).__name__}"


def _nthroot(n: object, x: object, *, use_bcd: bool = False):
    if not (_is_num(n) and _is_num(x)):
        raise Unsupported(f"NTHROOT between {_kind(n)} and {_kind(x)} is not covered")
    if n <= 0 or (x < 0 and n != int(n)):
        raise Unsupported(f"{n!r} NTHROOT {x!r} has not been measured")
    if x < 0:
        if int(n) % 2 == 0:
            raise PPLError("an even root of a negative number is refused while HComplex is 0")
        if use_bcd:
            return bcd.bcd_neg(bcd.bcd_pow(bcd.bcd_neg(x), bcd.bcd_div(1, n)))
        return -((-float(x)) ** (1.0 / float(n)))
    if use_bcd:
        return bcd.bcd_pow(x, bcd.bcd_div(1, n))
    return float(x) ** (1.0 / float(n))


def _truth(v: object) -> bool:
    if isinstance(v, bool):
        return v
    if _is_num(v):
        return v != 0
    if isinstance(v, (list, str)):
        return len(v) > 0
    return v is not None


def _listed(name: str) -> bool:
    return name.lower() in KNOWN_UNIMPLEMENTED


class _Break(Exception):
    def __init__(self, levels: int = 1) -> None:
        super().__init__(levels)
        self.levels = levels


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value: object) -> None:
        self.value = value


class Machine:
    """In-memory HP PPL virtual machine for testing programs on a PC."""

    def __init__(self, *, bcd: bool = True) -> None:
        self.bcd = bcd
        self.funcs: dict[str, tuple[list[str], list]] = {}
        self.globals_: dict[str, object] = {}
        self.io: list[tuple[str, list[object]]] = []
        self.last_line = None
        self.shadowed: list[dict[str, object]] = []
        self.block_locals: list[set[str]] = []

    def load(self, text: str, filename: str = "<ppl>") -> None:
        parser = Parser(lex(text), filename)
        funcs, globs = parser.program()
        known = (
            set(funcs)
            | {n for n, _ in globs}
            | set(self.funcs)
            | set(self.globals_)
        )
        for name, line, ended in parser.after_block:
            if name not in known and not HOME_VARIABLE.match(name) and not _listed(name):
                raise PPLError(
                    f"{filename}:{line}: {name} was declared in a block that ended on "
                    f"line {ended}, and a LOCAL lasts until the end of its block. "
                    "Used after that, it does not compile on the calculator"
                )
        self.funcs.update(funcs)
        for name, init in globs:
            self.globals_[name] = self.evaluate(init, {}) if init is not None else 0.0

    def load_file(self, path: str | Path) -> None:
        p = Path(path)
        if p.suffix.lower() == ".hpprgm":
            text, _, _, _ = hpprgm.read(p.read_bytes())
        else:
            raw = p.read_bytes()
            if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = raw.decode("utf-16").lstrip("\ufeff")
            else:
                text = raw.decode("utf-8-sig")
        self.load(text, p.name)

    def call(self, name: str, *args: object) -> object:
        if name not in self.funcs:
            raise PPLError(f"no such function: {name}")
        params, body = self.funcs[name]
        if len(args) != len(params):
            raise PPLError(f"{name} takes {len(params)} arguments, got {len(args)}")
        frame = dict(zip(params, [_copy(a) for a in args]))
        try:
            last = self.run(body, frame)
        except _Return as ret:
            return ret.value
        return last if last is not None else 0.0

    def run(self, statements: list, frame: dict[str, object]) -> object:
        last = None
        for s in statements:
            v = self._stmt(s, frame)
            if v is not None:
                last = v
        return last

    def _stmt(self, s, frame: dict[str, object]) -> object:
        kind = s[0]
        if kind == "uncovered":
            raise Unsupported(s[1])
        if kind == "scoped":
            mark = len(self.shadowed)
            self.block_locals.append(set())
            try:
                return self._stmt(s[1], frame)
            finally:
                for name in self.block_locals.pop():
                    frame.pop(name, None)
                while len(self.shadowed) > mark:
                    frame.update(self.shadowed.pop())
        if kind == "local":
            if s[2]:
                self.shadowed.append({n: frame[n] for n in s[2] if n in frame})
            for name, init in s[1]:
                if self.block_locals:
                    self.block_locals[-1].add(name)
                frame[name] = self.evaluate(init, frame) if init is not None else 0.0
            return None
        if kind == "assign":
            value = self.evaluate(s[2], frame)
            self._assign(s[1], value, frame)
            return value
        if kind == "expr":
            return self.evaluate(s[1], frame)
        if kind == "if":
            if _truth(self.evaluate(s[1], frame)):
                return self.run(s[2], frame)
            return self.run(s[3], frame)
        if kind == "case":
            for cond, body in s[1]:
                if _truth(self.evaluate(cond, frame)):
                    return self.run(body, frame)
            if s[2]:
                return self.run(s[2], frame)
            return None
        if kind == "for":
            _, var, init, enders, step, direction, body = s
            turns = 0
            i = self.evaluate(init, frame)
            limit = self.evaluate(enders, frame)
            inc = self.evaluate(step, frame) if step is not None else 1.0
            inc = abs(inc) * direction
            last = None
            while (inc > 0 and i <= limit) or (inc < 0 and i >= limit):
                turns += 1
                if turns > LOOP_LIMIT:
                    raise Unsupported(_endless("FOR"))
                frame[var] = i
                try:
                    v = self.run(body, frame)
                    if v is not None:
                        last = v
                except _Break as exc:
                    if exc.levels > 1:
                        raise _Break(exc.levels - 1)
                    break
                except _Continue:
                    pass
                i = frame[var] + inc
            return last
        if kind == "while":
            last, turns = None, 0
            while _truth(self.evaluate(s[1], frame)):
                turns += 1
                if turns > LOOP_LIMIT:
                    raise Unsupported(_endless("WHILE"))
                try:
                    v = self.run(s[2], frame)
                    if v is not None:
                        last = v
                except _Break as exc:
                    if exc.levels > 1:
                        raise _Break(exc.levels - 1)
                    break
                except _Continue:
                    continue
            return last
        if kind == "repeat":
            last, turns = None, 0
            while True:
                turns += 1
                if turns > LOOP_LIMIT:
                    raise Unsupported(_endless("REPEAT"))
                try:
                    v = self.run(s[1], frame)
                    if v is not None:
                        last = v
                except _Break as exc:
                    if exc.levels > 1:
                        raise _Break(exc.levels - 1)
                    break
                except _Continue:
                    pass
                if _truth(self.evaluate(s[2], frame)):
                    break
            return last
        if kind == "iferr":
            try:
                self.run(s[1], frame)
            except (PPLError, ZeroDivisionError, ValueError, IndexError):
                self.run(s[2], frame)
            else:
                self.run(s[3], frame)
            return None
        if kind == "break":
            levels = 1 if s[1] is None else int(self.evaluate(s[1], frame))
            raise _Break(max(1, levels))
        if kind == "continue":
            raise _Continue()
        if kind == "return":
            raise _Return(self.evaluate(s[1], frame) if s[1] is not None else 0.0)
        if kind == "block":
            return self.run(s[1], frame)
        raise Unsupported(f"statement {kind}")

    def _assign(self, target, value: object, frame: dict[str, object]) -> None:
        if target[0] == "var":
            name = target[1]
            if name in frame:
                frame[name] = value
            else:
                self.globals_[name] = value
            return
        if target[0] == "call":
            base, args = target[1], target[2]
            if base[0] != "var":
                raise Unsupported("assignment target too complex")
            name = base[1]
            container = frame[name] if name in frame else self.globals_.get(name)
            idx = [int(self.evaluate(a, frame)) for a in args]
            if isinstance(container, Matrix):
                if len(idx) != 2:
                    raise PPLError("a matrix is indexed with two indices")
                f, c = idx
                if 0 in idx:
                    raise Unsupported(
                        f"{name}({f},{c}) := ...: assigning to a matrix with index 0 has not been measured"
                    )
                self._check_range(f, 1, len(container.rows), name)
                self._check_range(c, 1, len(container.rows[0]), name)
                container.rows[f - 1][c - 1] = value
                return
            if isinstance(container, list):
                i = idx[0]
                if i == len(container) + 1 or i == 0:
                    container.append(value)
                    return
                self._check_range(i, 1, len(container), name)
                container[i - 1] = value
                return
            raise PPLError(f"{name} is neither a list nor a matrix")
        raise Unsupported(f"assignment target {target[0]}")

    @staticmethod
    def _check_range(i: int, lo: int, hi: int, name: str) -> None:
        if not (lo <= i <= hi):
            raise PPLError(f"index {i} out of range in {name} (1..{hi})")

    def evaluate(self, e, frame: dict[str, object]) -> object:
        kind = e[0]
        if kind == "num":
            if self.bcd:
                try:
                    return bcd.bcd_quantize(e[1])
                except (OverflowError, ValueError) as exc:
                    raise PPLError(str(exc)) from exc
            return float(e[1])
        if kind == "str":
            return e[1]
        if kind == "var":
            name = e[1]
            if name in frame:
                return frame[name]
            if name in self.globals_:
                return self.globals_[name]
            if name in self.funcs:
                return self.call(name)
            if name.upper() in BARE_BUILTINS:
                return self._builtin(name.upper(), [])
            if _listed(name):
                raise Unsupported(f"{name} is a system identifier and is not covered")
            raise PPLError(f"undefined variable: {name}")
        if kind == "seq":
            return [self.evaluate(x, frame) for x in e[1]]
        if kind == "mat":
            return Matrix([[self.evaluate(x, frame) for x in row] for row in e[1]])
        if kind == "un":
            v = self.evaluate(e[2], frame)
            if e[1] == "-":
                if self.bcd and _is_num(v):
                    try:
                        return bcd.bcd_neg(v)
                    except OverflowError as exc:
                        raise PPLError(str(exc)) from exc
                try:
                    return -v
                except PYTHON_FAILURES:
                    raise Unsupported(f"a minus sign before {_kind(v)} is not covered")
            if e[1] == "!":
                if not _is_num(v) or v < 0 or v != int(v):
                    raise PPLError("factorial requires a non-negative integer")
                n_int = int(v)
                if n_int > (253 if self.bcd else 170):
                    raise PPLError("numeric overflow")
                fact = math.factorial(n_int)
                return bcd.bcd_quantize(fact) if self.bcd else float(fact)
            return 0.0 if _truth(v) else 1.0
        if kind == "bin":
            return self._bin(e[1], e[2], e[3], frame)
        if kind == "uncovered":
            raise Unsupported(e[1])
        if kind == "call":
            return self._call_node(e, frame)
        raise Unsupported(f"expression {kind}")

    def _bin(self, op: str, ia, ib, frame: dict[str, object]) -> object:
        if op == "AND":
            return (
                1.0
                if (_truth(self.evaluate(ia, frame)) and _truth(self.evaluate(ib, frame)))
                else 0.0
            )
        if op == "OR":
            return (
                1.0
                if (_truth(self.evaluate(ia, frame)) or _truth(self.evaluate(ib, frame)))
                else 0.0
            )
        if op == "XOR":
            return (
                1.0
                if (_truth(self.evaluate(ia, frame)) != _truth(self.evaluate(ib, frame)))
                else 0.0
            )
        a, b = self.evaluate(ia, frame), self.evaluate(ib, frame)
        try:
            return self._arith(op, a, b)
        except PYTHON_FAILURES:
            raise Unsupported(f"{op} between {_kind(a)} and {_kind(b)} is not covered")

    def _arith(self, op: str, a, b):
        if op == "MOD":
            return self._builtin("MOD", [a, b])
        if op == "DIV":
            if not (_is_num(a) and _is_num(b)):
                raise Unsupported(f"DIV between {_kind(a)} and {_kind(b)} is not covered")
            if b == 0:
                raise PPLError("division by zero")
            if self.bcd:
                try:
                    return bcd.bcd_int_div(a, b)
                except (OverflowError, ZeroDivisionError, ValueError) as exc:
                    raise PPLError(str(exc)) from exc
            return float(int(float(a) / float(b)))
        if op == "NTHROOT":
            return _nthroot(a, b, use_bcd=self.bcd)
        if op == "+":
            if isinstance(a, str) or isinstance(b, str):
                return _as_text(a) + _as_text(b)
            if isinstance(a, list) and isinstance(b, list):
                return a + b
            if self.bcd and _is_num(a) and _is_num(b):
                try:
                    return bcd.bcd_add(a, b)
                except OverflowError as exc:
                    raise PPLError(str(exc)) from exc
            return a + b
        if op == "-":
            if self.bcd and _is_num(a) and _is_num(b):
                try:
                    return bcd.bcd_sub(a, b)
                except OverflowError as exc:
                    raise PPLError(str(exc)) from exc
            return a - b
        if op == "*":
            if self.bcd and _is_num(a) and _is_num(b):
                try:
                    return bcd.bcd_mul(a, b)
                except OverflowError as exc:
                    raise PPLError(str(exc)) from exc
            return a * b
        if op == "/":
            if b == 0:
                raise PPLError("division by zero")
            if self.bcd and _is_num(a) and _is_num(b):
                try:
                    return bcd.bcd_div(a, b)
                except (OverflowError, ZeroDivisionError) as exc:
                    raise PPLError(str(exc)) from exc
            return a / b
        if op == "^":
            if self.bcd and _is_num(a) and _is_num(b):
                try:
                    return bcd.bcd_pow(a, b)
                except (OverflowError, ZeroDivisionError, ValueError) as exc:
                    raise PPLError(str(exc)) from exc
            return a ** b
        if op in ("==", "="):
            if _is_num(a) and _is_num(b):
                if self.bcd:
                    return 1.0 if bcd.to_decimal(a) == bcd.to_decimal(b) else 0.0
                return 1.0 if a == b else 0.0
            return 1.0 if a == b else 0.0
        if op in ("<>", "!="):
            if _is_num(a) and _is_num(b):
                if self.bcd:
                    return 1.0 if bcd.to_decimal(a) != bcd.to_decimal(b) else 0.0
                return 1.0 if a != b else 0.0
            return 1.0 if a != b else 0.0
        if op == "<":
            if _is_num(a) and _is_num(b) and self.bcd:
                return 1.0 if bcd.to_decimal(a) < bcd.to_decimal(b) else 0.0
            return 1.0 if a < b else 0.0
        if op == "<=":
            if _is_num(a) and _is_num(b) and self.bcd:
                return 1.0 if bcd.to_decimal(a) <= bcd.to_decimal(b) else 0.0
            return 1.0 if a <= b else 0.0
        if op == ">":
            if _is_num(a) and _is_num(b) and self.bcd:
                return 1.0 if bcd.to_decimal(a) > bcd.to_decimal(b) else 0.0
            return 1.0 if a > b else 0.0
        if op == ">=":
            if _is_num(a) and _is_num(b) and self.bcd:
                return 1.0 if bcd.to_decimal(a) >= bcd.to_decimal(b) else 0.0
            return 1.0 if a >= b else 0.0
        raise Unsupported(f"operator {op}")

    def _call_node(self, e, frame: dict[str, object]) -> object:
        base, arg_nodes = e[1], e[2]
        if base[0] == "var" and base[1].upper() == "IFTE" and len(arg_nodes) == 3:
            cond = self.evaluate(arg_nodes[0], frame)
            return self.evaluate(arg_nodes[1] if _truth(cond) else arg_nodes[2], frame)

        if base[0] == "var" and base[1].upper() in ("MAKEMAT", "MAKELIST"):
            return self._build(base[1].upper(), arg_nodes, frame)

        if base[0] == "var":
            name = base[1]
            container = frame.get(name, self.globals_.get(name))
            if isinstance(container, (list, Matrix, str)):
                idx = [self.evaluate(a, frame) for a in arg_nodes]
                return self._index(container, idx, name)
            if name in self.funcs:
                return self.call(name, *(self.evaluate(a, frame) for a in arg_nodes))
            if name.upper() in INFIX_WORDS:
                if name in INFIX_WORDS:
                    raise PPLError(
                        f"{name} is written between its operands, as in {INFIX_EXAMPLE[name]}: "
                        f"the calculator refuses {name}(...) when it compiles"
                    )
                raise Unsupported(f"{name} is a CAS name: not covered")
            if name.upper() in BUILTINS:
                return self._builtin(
                    name.upper(), [self.evaluate(a, frame) for a in arg_nodes]
                )
            if _listed(name):
                raise Unsupported(f"{name} is a system command and is not covered")
            raise PPLError(
                f"no such {name} (not a variable, not a function, not a supported command)"
            )

        if base[0] == "call" and self._is_container(base, frame):
            container = self.evaluate(base, frame)
            if isinstance(container, (list, Matrix, str)):
                return self._index(
                    container, [self.evaluate(a, frame) for a in arg_nodes], "(nested)"
                )
        raise Unsupported("a call on an expression")

    def _builtin(self, name: str, args: list[object]) -> object:
        try:
            return BUILTINS[name](self, args)
        except PYTHON_FAILURES:
            kinds = ", ".join(_kind(a) for a in args) or "nothing"
            raise Unsupported(f"{name} given {kinds} is not covered")

    def _is_container(self, e, frame: dict[str, object]) -> bool:
        while e[0] == "call":
            e = e[1]
        if e[0] != "var":
            return False
        v = frame.get(e[1], self.globals_.get(e[1]))
        return isinstance(v, (list, Matrix, str))

    def _build(self, which: str, arg_nodes: list, frame: dict[str, object]):
        if which == "MAKEMAT":
            if len(arg_nodes) not in (2, 3):
                raise PPLError("MAKEMAT takes (template, rows [, cols])")
            nrows = int(round(self.evaluate(arg_nodes[1], frame)))
            ncols = (
                int(round(self.evaluate(arg_nodes[2], frame)))
                if len(arg_nodes) == 3
                else nrows
            )
            if nrows < 1 or ncols < 1:
                raise PPLError(f"MAKEMAT with {nrows}x{ncols} dimensions")
            scope = dict(frame)
            rows: list[list[float]] = []
            for i in range(1, nrows + 1):
                row: list[float] = []
                for j in range(1, ncols + 1):
                    scope["I"], scope["J"] = float(i), float(j)
                    row.append(self.evaluate(arg_nodes[0], scope))
                rows.append(row)
            return Matrix(rows)

        if len(arg_nodes) < 4:
            raise PPLError("MAKELIST takes (template, var, first, last [, step])")
        if arg_nodes[1][0] != "var":
            raise PPLError("the 2nd argument of MAKELIST is the loop variable name")
        name = arg_nodes[1][1]
        de = self.evaluate(arg_nodes[2], frame)
        a = self.evaluate(arg_nodes[3], frame)
        step = self.evaluate(arg_nodes[4], frame) if len(arg_nodes) > 4 else 1.0
        if step == 0:
            raise PPLError("MAKELIST with a step of 0")
        scope = dict(frame)
        out_items: list[object] = []
        x = de
        n = 0
        while (x <= a + 1e-12) if step > 0 else (x >= a - 1e-12):
            scope[name] = x
            out_items.append(self.evaluate(arg_nodes[0], scope))
            n += 1
            if n > LOOP_LIMIT:
                raise PPLError("MAKELIST does not terminate")
            x = de + n * step
        return out_items

    def _index(self, container, idx: list[float], name: str):
        ie = [int(round(x)) for x in idx]
        if isinstance(container, Matrix):
            if len(ie) == 2:
                f, c = ie
                self._check_range(f, 1, len(container.rows), name)
                self._check_range(c, 1, len(container.rows[0]), name)
                return container.rows[f - 1][c - 1]
            if len(ie) == 1:
                self._check_range(ie[0], 1, len(container.rows), name)
                return list(container.rows[ie[0] - 1])
            raise PPLError(f"too many indices for {name}")
        if len(ie) != 1:
            raise PPLError(f"{name} is indexed with a single index")
        if ie[0] == 0 and isinstance(container, list) and container:
            return container[-1]
        self._check_range(ie[0], 1, len(container), name)
        if isinstance(container, str):
            return float(ord(container[ie[0] - 1]))
        return container[ie[0] - 1]


def _as_text(v: object) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, Decimal) and v == int(v) and abs(v) < Decimal("1e15"):
        return str(int(v))
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    if isinstance(v, list):
        return "{%s}" % ",".join(_as_text(x) for x in v)
    return str(v)


def _b_size(m: Machine, a: list[object]):
    v = a[0]
    if isinstance(v, Matrix):
        r, c = v.dim()
        return [float(r), float(c)]
    return float(len(v))


def _b_dim(m: Machine, a: list[object]):
    v = a[0]
    if isinstance(v, Matrix):
        r, c = v.dim()
        return [float(r), float(c)]
    return float(len(v))


def _b_expr(m: Machine, a: list[object]):
    text = a[0]
    if not isinstance(text, str) or not text:
        raise PPLError("EXPR on an empty string")
    p = Parser(lex(text), "<EXPR>")
    tree = p.expr()
    if not p.at("EOF"):
        raise Unsupported(f"EXPR: {p.peek().val!r} after the expression is not covered")
    return m.evaluate(tree, {})


def _b_string(m: Machine, a: list[object]):
    v = a[0]
    if isinstance(v, str):
        return f'"{v}"'
    return _as_text(v)


def _b_round(m: Machine, a: list[object]):
    x = a[0]
    n = int(a[1]) if len(a) > 1 else 0
    if not _is_num(x):
        raise Unsupported("ROUND of anything but a number is not covered")
    if m.bcd:
        try:
            return bcd.bcd_round(x, n)
        except (OverflowError, ValueError) as exc:
            raise PPLError(str(exc)) from exc
    xf = float(x)
    if n < 0:
        if xf == 0.0:
            return 0.0
        digits = -n
        shift = digits - 1 - int(math.floor(math.log10(abs(xf))))
        f = 10.0 ** shift
        return math.floor(abs(xf) * f + 0.5) / f * (1 if xf >= 0 else -1)
    f = 10.0 ** n
    return math.floor(abs(xf) * f + 0.5) / f * (1 if xf >= 0 else -1)


def _as_matrix(v: object, who: str) -> Matrix:
    if not isinstance(v, Matrix):
        raise PPLError(f"{who} needs a matrix")
    return v


def _as_string(v: object, who: str) -> str:
    if not isinstance(v, str):
        raise PPLError(f"{who} needs a string")
    return v


def _b_left(m: Machine, a: list[object]) -> str:
    s = _as_string(a[0], "LEFT")
    n = int(round(a[1]))
    if n < 0:
        raise PPLError("LEFT with a negative count")
    if n == 0 or n >= len(s):
        return s
    return s[:n]


def _b_right(m: Machine, a: list[object]) -> str:
    s = _as_string(a[0], "RIGHT")
    n = int(round(a[1]))
    if n < 0:
        raise PPLError("RIGHT with a negative count")
    if n == 0 or n >= len(s):
        return s
    return s[-n:]


def _b_mid(m: Machine, a: list[object]) -> str:
    if len(a) not in (2, 3):
        raise Unsupported(f"MID with {len(a)} arguments is not measured")
    s = _as_string(a[0], "MID")
    start = int(round(a[1]))
    if start < 1:
        raise PPLError("MID with a start below 1")
    if len(a) == 2:
        return s[start - 1 :]
    count = int(round(a[2]))
    if count <= 0 or start > len(s):
        return ""
    return s[start - 1 : start - 1 + count]


def _b_instring(m: Machine, a: list[object]) -> float:
    s = _as_string(a[0], "INSTRING")
    sub = _as_string(a[1], "INSTRING")
    if not sub:
        return 1.0
    return float(s.find(sub) + 1)


def _b_sort(m: Machine, a: list[object]) -> list:
    if len(a) > 1:
        raise Unsupported("SORT with a second argument is not covered")
    v = a[0]
    if isinstance(v, str):
        raise PPLError("SORT of a string")
    if not isinstance(v, list):
        raise Unsupported("SORT of anything but a list is not measured")
    if not v:
        return []
    if all(isinstance(x, str) for x in v):
        return sorted(v)
    if all(_is_num(x) for x in v):
        return sorted(v)
    raise PPLError("SORT of a list mixing numbers and strings")


def _b_rref(m: Machine, a: list[object]) -> Matrix:
    M = _as_matrix(a[0], "RREF").copy()
    rows, cols = M.dim()
    row = 0
    for col in range(cols):
        if row >= rows:
            break
        p = max(range(row, rows), key=lambda r: abs(M.rows[r][col]))
        if abs(M.rows[p][col]) < 1e-12:
            continue
        M.rows[row], M.rows[p] = M.rows[p], M.rows[row]
        pivot = M.rows[row][col]
        M.rows[row] = [x / pivot for x in M.rows[row]]
        for r in range(rows):
            if r != row and M.rows[r][col] != 0:
                f = M.rows[r][col]
                M.rows[r] = [x - f * y for x, y in zip(M.rows[r], M.rows[row])]
        row += 1
    return M


def _b_trn(m: Machine, a: list[object]) -> Matrix:
    M = _as_matrix(a[0], "TRN")
    r, c = M.dim()
    return Matrix([[M.rows[i][j] for i in range(r)] for j in range(c)])


def _b_idenmat(m: Machine, a: list[object]) -> Matrix:
    n = int(round(a[0]))
    if n < 1:
        raise PPLError(f"IDENMAT({n})")
    return Matrix([[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)])


def _lu(M: Matrix, who: str) -> tuple[list[list[float]], float, int]:
    r, c = M.dim()
    if r != c:
        raise PPLError(f"{who} needs a square matrix")
    A = [list(x) for x in M.rows]
    sign = 1.0
    for k in range(r):
        p = max(range(k, r), key=lambda row: abs(A[row][k]))
        if abs(A[p][k]) < 1e-14:
            return A, 0.0, r
        if p != k:
            A[k], A[p] = A[p], A[k]
            sign = -sign
        for row in range(k + 1, r):
            factor = A[row][k] / A[k][k]
            A[row] = [x - factor * y for x, y in zip(A[row], A[k])]
    return A, sign, r


def _b_det(m: Machine, a: list[object]) -> float:
    A, sign, n = _lu(_as_matrix(a[0], "DET"), "DET")
    if sign == 0.0:
        return 0.0
    d = sign
    for k in range(n):
        d *= A[k][k]
    return d


def _b_inverse(m: Machine, a: list[object]) -> Matrix:
    M = _as_matrix(a[0], "INVERSE")
    r, c = M.dim()
    if r != c:
        raise PPLError("INVERSE needs a square matrix")
    augmented = Matrix(
        [list(M.rows[i]) + [1.0 if i == j else 0.0 for j in range(r)] for i in range(r)]
    )
    R = _b_rref(m, [augmented])
    for i in range(r):
        if abs(R.rows[i][i] - 1.0) > 1e-9:
            raise PPLError("singular matrix: it has no inverse")
    return Matrix([row[r:] for row in R.rows])


def _record(name: str, ret: float = 0.0):
    def fn(m: Machine, a: list[object]) -> float:
        m.io.append((name, a))
        return ret

    return fn


def _minmax(which: str):
    pick = max if which == "MAX" else min

    def fn(m: Machine, a: list[object]):
        if len(a) == 1:
            v = a[0]
            if not isinstance(v, list):
                raise Unsupported(f"{which} of a single value is not covered")
            if not v:
                raise PPLError(f"{which} of an empty list")
            if not all(_is_num(x) for x in v):
                raise Unsupported(f"{which} over a list that is not all numbers is not covered")
            return pick(v)
        if len(a) == 2 and all(isinstance(x, list) for x in a):
            if len(a[0]) != len(a[1]):
                raise PPLError(f"{which} over two lists of different sizes")
            if not all(_is_num(x) for x in a[0] + a[1]):
                raise Unsupported(f"{which} over lists that is not all numbers is not covered")
            return [pick(p, q) for p, q in zip(a[0], a[1])]
        if all(_is_num(x) for x in a):
            return pick(a)
        raise Unsupported(f"{which} over these argument types is not covered")

    return fn


def _b_log(m: Machine, a: list[object]):
    if len(a) == 1:
        if m.bcd:
            try:
                return bcd.bcd_log10(a[0])
            except (OverflowError, ValueError) as exc:
                raise PPLError(str(exc)) from exc
        return math.log10(a[0])
    if len(a) == 2:
        if m.bcd:
            try:
                return bcd.bcd_log(a[0], a[1])
            except (OverflowError, ValueError) as exc:
                raise PPLError(str(exc)) from exc
        return math.log(a[0]) / math.log(a[1])
    raise Unsupported(f"LOG with {len(a)} arguments is not covered")


def _b_mod(m: Machine, a: list[object]):
    x, b = a[0], a[1]
    if b == 0:
        raise PPLError("MOD by zero")
    if m.bcd:
        try:
            return bcd.bcd_mod(x, b)
        except (OverflowError, ZeroDivisionError, ValueError) as exc:
            raise PPLError(str(exc)) from exc
    r = math.fmod(x, b)
    if r != 0 and (r < 0) != (b < 0):
        r += b
    return r


def _b_bcd_math(fn_bcd, fn_float):
    def wrapper(m: Machine, a: list[object]):
        if m.bcd:
            try:
                return fn_bcd(a[0])
            except (OverflowError, ValueError) as exc:
                raise PPLError(str(exc)) from exc
        return fn_float(a[0])

    return wrapper


BUILTINS = {
    "SIZE": _b_size,
    "DIM": _b_dim,
    "EXPR": _b_expr,
    "STRING": _b_string,
    "ROUND": _b_round,
    "ABS": _b_bcd_math(bcd.bcd_abs, abs),
    "MIN": _minmax("MIN"),
    "MAX": _minmax("MAX"),
    "IP": _b_bcd_math(bcd.bcd_ip, lambda x: float(int(x))),
    "FP": _b_bcd_math(bcd.bcd_fp, lambda x: x - float(int(x))),
    "FLOOR": _b_bcd_math(bcd.bcd_floor, lambda x: float(math.floor(x))),
    "CEILING": _b_bcd_math(bcd.bcd_ceil, lambda x: float(math.ceil(x))),
    "SIGN": lambda m, a: float((a[0] > 0) - (a[0] < 0)),
    "SQRT": _b_bcd_math(bcd.bcd_sqrt, math.sqrt),
    "LOG": _b_log,
    "LN": _b_bcd_math(bcd.bcd_ln, math.log),
    "EXP": _b_bcd_math(bcd.bcd_exp, math.exp),
    "MOD": _b_mod,
    "RGB": lambda m, a: float(int(a[0]) * 65536 + int(a[1]) * 256 + int(a[2])),
    "CONCAT": lambda m, a: list(a[0]) + list(a[1]),
    "LEFT": _b_left,
    "RIGHT": _b_right,
    "MID": _b_mid,
    "INSTRING": _b_instring,
    "SORT": _b_sort,
    "RREF": _b_rref,
    "TRN": _b_trn,
    "IDENMAT": _b_idenmat,
    "DET": _b_det,
    "INVERSE": _b_inverse,
    "TEXTOUT_P": _record("TEXTOUT_P"),
    "TEXTOUT": _record("TEXTOUT"),
    "RECT": _record("RECT"),
    "RECT_P": _record("RECT_P"),
    "PRINT": _record("PRINT"),
    "MSGBOX": _record("MSGBOX"),
    "FREEZE": _record("FREEZE"),
    "WAIT": _record("WAIT", 30.0),
    "GETKEY": _record("GETKEY", -1.0),
    "INPUT": _record("INPUT", 1.0),
    "CHOOSE": _record("CHOOSE", 1.0),
}


def format_value(v: object) -> str:
    """Format an interpreted PPL value for display."""
    if isinstance(v, Matrix):
        rows = ", ".join(
            "[" + ", ".join(format_value(x) for x in r) + "]" for r in v.rows
        )
        return "[" + rows + "]"
    if isinstance(v, list):
        return "{" + ", ".join(format_value(x) for x in v) + "}"
    if isinstance(v, Decimal):
        return str(v.normalize() if v != 0 else "0")
    if isinstance(v, float):
        return repr(round(v, 10))
    return repr(v)


def evaluate_expression(machine: Machine, expr: str) -> object:
    """Parse and evaluate a single PPL call/expression against ``machine``."""
    p = Parser(lex(expr), "<--call>")
    tree = p.expr()
    if not p.at("EOF"):
        raise Unsupported(f"{p.peek().val!r} after the expression is not covered")
    return machine.evaluate(tree, {})
