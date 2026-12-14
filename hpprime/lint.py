# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""Strict HP Prime G2 static PPL linter.

Enforces compiler limits and runtime rules measured on HP Prime G2
(firmware 2.4.15515 / 2.4.2+) and the HP Prime Virtual Calculator.
"""

from __future__ import annotations

import re

from hpprime._utils import split_top_level

BANNED_KEYWORDS = {
    "ELSEIF",
    "ELIF",
    "ENDIF",
    "ENDFOR",
    "ENDWHILE",
    "ENDCASE",
    "ENDFUNC",
    "ENDPROC",
}

KNOWN_PPL_BUILTINS = {
    "RGB",
    "RECT_P",
    "RECT",
    "LINE_P",
    "LINE",
    "ARC_P",
    "ARC",
    "PIXON_P",
    "PIXON",
    "TEXTOUT_P",
    "TEXTOUT",
    "BLIT_P",
    "BLIT",
    "DIMGROB_P",
    "DIMGROB",
    "RANDINT",
    "RANDOM",
    "SIZE",
    "TYPE",
    "STRING",
    "CONCAT",
    "IFTE",
    "MIN",
    "MAX",
    "WAIT",
    "GETKEY",
    "MOUSE",
    "MSGBOX",
    "INPUT",
    "CHOOSE",
    "PRINT",
    "EXPR",
    "CAS",
    "MID",
    "LEFT",
    "RIGHT",
    "POS",
    "INSTRING",
    "MEMBER",
    "CHAR",
    "ASC",
    "DIM",
    "FILLPOLY_P",
    "INVERT_P",
    "DRAWMENU",
    "STARTAPP",
    "STARTVIEW",
    "ROUND",
    "TRUNCATE",
    "FLOOR",
    "CEILING",
    "IP",
    "FP",
    "ABS",
    "SIGN",
    "SQRT",
    "EXP",
    "LN",
    "LOG",
    "ALOG",
    "EXPM1",
    "LNP1",
    "SIN",
    "COS",
    "TAN",
    "ASIN",
    "ACOS",
    "ATAN",
    "SINH",
    "COSH",
    "TANH",
    "COMB",
    "PERM",
    "FACTORIAL",
    "BINOMIAL",
    "BINOMIAL_CDF",
    "BINOMIAL_ICDF",
    "POISSON",
    "POISSON_CDF",
    "POISSON_ICDF",
    "NORMALD",
    "NORMALD_CDF",
    "NORMALD_ICDF",
    "UTPN",
    "STUDENT",
    "STUDENT_CDF",
    "STUDENT_ICDF",
    "CHISQUARE",
    "CHISQUARE_CDF",
    "CHISQUARE_ICDF",
    "FISHER",
    "FISHER_CDF",
    "FISHER_ICDF",
    "MAKEMAT",
    "MAKELIST",
    "SORT",
    "REVERSE",
    "SUM",
    "MEAN",
    "STDDEV",
    "VARIANCE",
}

KEYWORDS = {
    "IF",
    "THEN",
    "ELSE",
    "END",
    "FOR",
    "FROM",
    "TO",
    "DOWNTO",
    "STEP",
    "DO",
    "WHILE",
    "REPEAT",
    "UNTIL",
    "CASE",
    "DEFAULT",
    "BREAK",
    "CONTINUE",
    "RETURN",
    "LOCAL",
    "EXPORT",
    "BEGIN",
    "AND",
    "OR",
    "NOT",
    "IFTE",
    "MOD",
    "XOR",
}

# Arrow/triangle glyphs that TEXTOUT_P font 3 renders as empty boxes -> replacements.
BOX_GLYPHS = {
    "\u25c4": "\u25c0",
    "\u25c2": "\u25c0",
    "\u25b8": "\u25b6",
    "\u2bc7": "\u25c0",
    "\u2bc8": "\u25b6",
}

DRAWS = (
    "TEXTOUT_P",
    "TEXTOUT",
    "RECT_P",
    "RECT",
    "LINE_P",
    "LINE",
    "ARC_P",
    "ARC",
    "BLIT_P",
    "BLIT",
    "FILLPOLY_P",
    "FILLPOLY",
    "PIXON_P",
    "PIXON",
    "INVERT_P",
    "INVERT",
    "DRAWMENU",
)

WAITS = (
    "WAIT",
    "GETKEY",
    "MOUSE",
    "ISKEYDOWN",
    "FREEZE",
    "MSGBOX",
    "INPUT",
    "CHOOSE",
)

HOOKS = {
    "START",
    "NUM",
    "PLOT",
    "SYMB",
    "VIEW",
    "INFO",
    "RESET",
    "NUMSETUP",
    "PLOTSETUP",
    "SYMBSETUP",
}


def _mask_string_literals(line: str, placeholder: str = "") -> str:
    """Replace contents of double-quoted string literals (handling \\\" and \"\")."""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != '"':
            out.append(line[i])
            i += 1
            continue
        i += 1
        while i < n:
            if line[i] == "\\" and i + 1 < n:
                i += 2
                continue
            if line[i] == '"':
                if i + 1 < n and line[i + 1] == '"':
                    i += 2
                    continue
                i += 1
                break
            i += 1
        out.append(f'"{placeholder}"')
    return "".join(out)


def _extract_call_args(line: str, open_paren_idx: int) -> str | None:
    depth = 0
    for i in range(open_paren_idx, len(line)):
        c = line[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return line[open_paren_idx + 1 : i]
    return None


def _strip_line_comment(raw: str) -> str:
    in_str = False
    i = 0
    while i < len(raw) - 1:
        if raw[i] == '"':
            in_str = not in_str
        elif not in_str and raw[i : i + 2] == "//":
            return raw[:i]
        i += 1
    return raw


def _key_loops(text: str) -> list[tuple[int, str]]:
    """Classify GETKEY REPEAT/WHILE loops in ``text`` as ``('wait'|'drain')``."""
    out: list[tuple[int, str]] = []
    getkey = r"\bGETKEY(?:\s*\(\s*\))?\b"

    for m in re.finditer(r"\bREPEAT\b(.*?)\bUNTIL\b([^;]+)", text, re.I | re.S):
        body, cond = m.group(1), m.group(2)
        names: list[str] = []
        if re.search(getkey, cond, re.I):
            names.append(getkey)
        for v in re.findall(r"\b([A-Za-z_]\w*)\s*:=\s*GETKEY\b", body, re.I):
            names.append(r"\b" + re.escape(v) + r"\b")
        for n in names:
            if re.search(
                n + r"\s*(?:>=|\u2265)\s*0\b|" + n + r"\s*(?:<>|!=|\u2260)\s*-\s*1\b",
                cond,
                re.I,
            ):
                out.append((m.start(), "wait"))
                break
            if re.search(
                n + r"\s*<\s*0\b|"
                + n
                + r"\s*(?:==|=)\s*-\s*1\b|"
                + n
                + r"\s*(?:<=|\u2264)\s*-\s*1\b",
                cond,
                re.I,
            ):
                out.append((m.start(), "drain"))
                break

    for m in re.finditer(r"\bWHILE\b([^;]*?)\bDO\b", text, re.I | re.S):
        cond = m.group(1)
        if re.search(
            getkey + r"\s*<\s*0\b|" + getkey + r"\s*(?:==|=)\s*-\s*1\b", cond, re.I
        ):
            out.append((m.start(), "wait"))
        elif re.search(
            getkey
            + r"\s*(?:>=|\u2265)\s*0\b|"
            + getkey
            + r"\s*(?:<>|!=|\u2260)\s*-\s*1\b",
            cond,
            re.I,
        ):
            out.append((m.start(), "drain"))

    return sorted(out)


def _function_ui_findings(
    func_spans: list[tuple[str, bool, bool, int, int, str]],
    warnings: list[str],
) -> None:
    """Run function-level G2 UI/runtime checks (draw-then-return, wait-undrained, wait-touch)."""
    if not func_spans:
        return

    body_map = {name: body for name, _, _, _, _, body in func_spans}
    called_map: dict[str, set[str]] = {}
    for name, _, _, _, _, body in func_spans:
        calls = set(re.findall(r"(?<![A-Za-z0-9_\.])\b([A-Za-z_]\w*)\s*\(", body))
        calls.discard(name)
        called_map[name] = calls

    def closure(fname: str) -> set[str]:
        seen: set[str] = set()
        stack = [fname]
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in body_map:
                continue
            seen.add(cur)
            stack.extend(called_map[cur])
        return seen

    def uses(names: set[str], words: tuple[str, ...]) -> bool:
        pat = r"(?<![A-Za-z0-9_\.])\b(?:" + "|".join(words) + r")\b(?!_)"
        return any(re.search(pat, body_map[n], re.I) for n in names)

    drains = {
        name
        for name in body_map
        if any(kind == "drain" for _, kind in _key_loops(body_map[name]))
    }

    for name, exported, no_args, first_line, _last_line, text in func_spans:
        reach = closure(name)
        strangers = {
            c
            for n in reach
            for c in called_map[n]
            if c not in body_map
            and c.upper() not in KNOWN_PPL_BUILTINS
            and c.upper() not in KEYWORDS
        }

        # 1. [draw-then-return]
        if (
            exported
            and no_args
            and name.upper() not in HOOKS
            and not strangers
            and uses(reach, DRAWS)
            and not uses(reach, WAITS)
        ):
            warnings.append(
                f"Line {first_line}: [draw-then-return] {name}() draws and returns without "
                "waiting; wait for a key (WAIT/GETKEY/FREEZE) so Home does not erase the screen "
                "[interface.draw-then-return, G2]"
            )

        # 2. [wait-undrained]
        loops = _key_loops(text)
        waits = [offset for offset, kind in loops if kind == "wait"]
        if waits:
            before = text[: waits[0]]
            drained = any(
                kind == "drain" and offset < waits[0] for offset, kind in loops
            ) or any(
                re.search(r"(?<![A-Za-z0-9_\.])\b" + re.escape(d) + r"\s*\(", before)
                for d in drains
            )
            if not drained:
                warn_line = first_line + before.count("\n")
                warnings.append(
                    f"Line {warn_line}: [wait-undrained] Loop waits for GETKEY without draining "
                    "pending keys first (read GETKEY until -1) [interface.drain-then-wait, G2]"
                )

        # 3. [wait-touch]
        if not re.search(r"\bTYPE\s*\(", text, re.I):
            wait_vars = set(
                re.findall(r"\b([A-Za-z_]\w*)\s*:=\s*WAIT\s*\(\s*-1\s*\)", text, re.I)
            )
            targets = [re.escape(v) for v in sorted(wait_vars)] + [r"WAIT\s*\(\s*-1\s*\)"]
            for pat in targets:
                cmp_m = re.search(
                    rf"(?:{pat})\s*(?:==|<>|!=|<=|>=|<|>|=)\s*-?\d+(?:\.\d+)?"
                    rf"|-?\d+(?:\.\d+)?\s*(?:==|<>|!=|<=|>=|<|>|=)\s*(?:{pat})",
                    text,
                    re.I,
                )
                if cmp_m:
                    warn_line = first_line + text[: cmp_m.start()].count("\n")
                    warnings.append(
                        f"Line {warn_line}: [wait-touch] WAIT(-1) returns a list on touch events, "
                        "not a number; check TYPE(...) before numeric comparison [interface.wait-events, G2]"
                    )
                    break


def validate_ppl(source_code: str) -> tuple[list[str], list[str]]:
    """Run static HP Prime G2 PPL & CAS lint checks -> ``(errors, warnings)``."""
    lines = source_code.splitlines()
    errors: list[str] = []
    warnings: list[str] = []

    block_stack: list[tuple[str, int]] = []
    delim_stack: list[tuple[str, int]] = []
    defined_funcs: set[str] = set()
    declared_forwards: dict[str, int] = {}
    defined_globals: set[str] = set()

    # Check non-ASCII characters in source
    for line_num, raw_line in enumerate(lines, 1):
        for ch in raw_line:
            if ord(ch) > 127:
                errors.append(
                    f"Line {line_num}: [non-ascii] Non-ASCII character {ch!r} (U+{ord(ch):04X}) found"
                )

    has_cas_namespace = bool(re.search(r"\bCAS\.", source_code))
    raw_no_comment_lines: list[str] = []
    clean_lines: list[str] = []
    str_masked_lines: list[str] = []
    for line in lines:
        no_comment = _strip_line_comment(line)
        raw_no_comment_lines.append(no_comment)
        clean_lines.append(_mask_string_literals(no_comment, ""))
        str_masked_lines.append(_mask_string_literals(no_comment, "__STR__"))

    in_func = False
    seen_code_in_func = False
    current_locals: set[str] = set()
    pending_fn: tuple[str, bool, bool, int] | None = None
    active_fn: tuple[str, bool, bool, int] | None = None
    active_fn_lines: list[str] = []
    func_spans: list[tuple[str, bool, bool, int, int, str]] = []

    for line_num, (raw_nc, line, str_line) in enumerate(
        zip(raw_no_comment_lines, clean_lines, str_masked_lines), 1
    ):
        stripped = line.strip()
        str_stripped = str_line.strip()

        # Check font-glyphs inside string literals even if line has other constructs
        for str_m in re.finditer(r'"([^"]*)"', raw_nc):
            lit = str_m.group(1)
            for glyph, replacement in BOX_GLYPHS.items():
                if glyph in lit:
                    warnings.append(
                        f"Line {line_num}: [font-glyph] U+{ord(glyph):04X} renders as an empty "
                        f"box in TEXTOUT_P font 3; use U+{ord(replacement):04X} instead "
                        "[interface.font-glyphs, emulator]"
                    )

        if active_fn is not None:
            active_fn_lines.append(line)

        if not stripped:
            continue

        # 0. Firmware 2.4.2 CAS & String Runtime Checks
        if re.search(r'(?<!\.)\bEXPR\s*\(\s*""\s*\)', raw_nc, re.I):
            errors.append(
                f'Line {line_num}: [expr-empty] EXPR("") fails at runtime on empty string [ppl.expr-empty, G2]'
            )

        if re.search(r'"__STR__"\s*(?:!=|<>)|(?:!=|<>)\s*"__STR__"', str_stripped):
            errors.append(
                f"Line {line_num}: [string-neq] '!=' / '<>' fails on strings in HP PPL (Error: Bad argument type); use NOT(a == b)."
            )

        str_cmp = (
            r'(?:[A-Za-z_]\w*\s*(?:==|=)\s*"__STR__"|"__STR__"\s*(?:==|=)\s*[A-Za-z_]\w*)'
        )
        if re.search(
            rf"{str_cmp}\s+(?:AND|OR|XOR)\b|\b(?:AND|OR|XOR)\s+{str_cmp}",
            str_stripped,
            re.I,
        ):
            errors.append(
                f"Line {line_num}: [unparenthesized-string-logic] Wrap string '==' in parentheses before AND/OR/XOR (AND/OR bind tighter than ==)."
            )

        if re.search(r"\bAPPROX\s*\(", str_stripped, re.I):
            errors.append(
                f"Line {line_num}: [approx-typo] APPROX() is not a Home function (parses as A*P*P*R*O*X*); use CAS.evalf(...)."
            )

        for m_cas in re.finditer(r"(?<!\.)\bCAS\s*\(([^)]+)\)", str_stripped):
            arg = m_cas.group(1).strip()
            if arg != '"__STR__"':
                errors.append(
                    f'Line {line_num}: [cas-literal-only] CAS(s) only accepts a string literal; use EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")") for variables.'
                )

        if has_cas_namespace:
            for _m_ex in re.finditer(r"(?<!\.)\bEXPR\s*\(([^)]+)\)", str_stripped, re.I):
                if "CHAR(34)" not in str_stripped.upper():
                    warnings.append(
                        f'Line {line_num}: [cas-expr-home] EXPR() uses Home syntax and rejects lowercase CAS x/y/t; prefer ParseCAS via EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")").'
                    )

        # 1. Check banned keywords (ELSEIF, ENDIF, etc.)
        words = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", stripped)
        for w in words:
            if w.upper() in BANNED_KEYWORDS:
                errors.append(
                    f"Line {line_num}: [invalid-keyword] '{w}' does not exist in HP PPL! Use IF..THEN..ELSE..END; or CASE."
                )

        # 2. Forbid square-bracket indexing var[...]
        for m_sq in re.finditer(r"([A-Za-z0-9_)\]])\s*\[", stripped):
            errors.append(
                f"Line {line_num}: [square-bracket-index] Invalid '[' after '{m_sq.group(1)}': HP PPL uses parentheses L(i) for list/matrix indexing, NOT square brackets L[i]!"
            )

        # 3. Check function definitions and forward declarations at top level
        if not block_stack:
            m_exp_var = re.match(r"^EXPORT\s+([A-Za-z_]\w*)\s*(?::=|,|;)", stripped, re.I)
            if m_exp_var:
                export_body = re.sub(r"^EXPORT\s+", "", stripped, flags=re.I)
                if ";" in export_body:
                    export_body = export_body.split(";", 1)[0]
                export_items = [
                    it for it in split_top_level(export_body, keep_empty_tail=True) if it
                ]
                if len(export_items) >= 9:
                    errors.append(
                        f"Line {line_num}: [export-limit] {len(export_items)} variables in one EXPORT (max 8) [ppl.export-initialised, G2]"
                    )
                for item in export_items:
                    vname = item.split(":=")[0].strip()
                    if not vname:
                        continue
                    defined_globals.add(vname)
                    if vname in ("A", "Y", "Z"):
                        errors.append(
                            f"Line {line_num}: [export-home-variable] Cannot export Home variable '{vname}' [ppl.export-home-variable, G2]"
                        )
                    elif re.match(r"^([A-Z]|[LMGZ][0-9])$", vname):
                        warnings.append(
                            f"Line {line_num}: [export-home-variable] Exporting calculator variable '{vname}' is unverified outside A/Y/Z [ppl.export-home-variable, unverified]"
                        )
                if stripped.count(":=") > 1 and len(export_items) <= 8:
                    warnings.append(
                        f"Line {line_num}: [export-initialised] Prefer 1 initialised EXPORT per line"
                    )
                continue

            m_fwd = re.match(r"^([A-Za-z_]\w*)\s*\(([^)]*)\)\s*;$", stripped)
            if m_fwd:
                fname = m_fwd.group(1)
                if fname.upper() not in KEYWORDS and fname.upper() not in KNOWN_PPL_BUILTINS:
                    declared_forwards[fname] = line_num
                continue

            m_fn = re.match(
                r"^(EXPORT\s+)?([A-Za-z_]\w*)\s*\(([^)]*)\)\s*$", stripped, re.I
            )
            if m_fn:
                is_exported = bool(m_fn.group(1))
                fname = m_fn.group(2)
                params = [p.strip() for p in m_fn.group(3).split(",") if p.strip()]
                defined_funcs.add(fname)
                current_locals = set(params)
                pending_fn = (fname, is_exported, len(params) == 0, line_num)
                continue

        # 4. Check LOCAL rules (ppl.locals-at-top & ppl.local-limit)
        if re.match(r"^LOCAL\b", stripped, re.I):
            if not in_func:
                errors.append(f"Line {line_num}: [local-outside-func] LOCAL outside BEGIN..END")
            elif seen_code_in_func:
                errors.append(
                    f"Line {line_num}: [local-first] LOCAL declared after executable statements [ppl.locals-at-top, G2]"
                )
            local_body = re.sub(r"^LOCAL\s+", "", stripped, flags=re.I).rstrip(";")
            local_body_no_lists = re.sub(r"\{[^}]*\}", "{}", local_body)
            local_vars = [v.strip() for v in local_body_no_lists.split(",") if v.strip()]
            if len(local_vars) >= 9:
                errors.append(
                    f"Line {line_num}: [local-limit] {len(local_vars)} variables in one LOCAL (max 8, safe <=6) [ppl.local-limit, G2]"
                )
            elif len(local_vars) >= 7:
                warnings.append(
                    f"Line {line_num}: [local-limit] {len(local_vars)} variables in one LOCAL (prefer <=6) [ppl.local-limit, G2]"
                )
            for lv in local_vars:
                vname = lv.split(":=")[0].strip()
                current_locals.add(vname)
            continue

        # 5. Check index-call: e.g. FUNC(...)(...)
        if re.search(r"\)\s*\(", _mask_string_literals(stripped)):
            errors.append(
                f"Line {line_num}: [index-call] Cannot index the result of a call directly [ppl.index-call, G2]"
            )

        # 6. Check equality-statement: single '=' used for assignment at start of statement
        if re.match(r"^[A-Za-z_]\w*(?:\([^)]+\))?\s*=\s*[^=]", stripped):
            errors.append(
                f"Line {line_num}: [equality-statement] Single '=' assigns nothing; use ':=' [ppl.equality-operators, G2]"
            )

        # 7. Check TEXTOUT_P arguments (font != 0 and width provided)
        if "TEXTOUT_P" in stripped.upper():
            m_to = re.search(r"TEXTOUT_P\s*\((.*)\)\s*;", stripped, re.I)
            if m_to:
                args = split_top_level(m_to.group(1), keep_empty_tail=True)
                if len(args) < 6:
                    warnings.append(
                        f"Line {line_num}: [textout-width] TEXTOUT_P has {len(args)} args; pass explicit width [interface.textout-width, G2]"
                    )
                font_arg = args[4] if len(args) >= 7 else (args[3] if len(args) >= 4 else "")
                if font_arg == "0":
                    errors.append(
                        f"Line {line_num}: [textout-font] TEXTOUT_P font is 0; HP PPL fonts are 1 (small), 2 (normal), 3 (large)"
                    )

        # 7b. Check 1-based indexing (MID(..., 0) error and var(0) warning)
        for m_mid in re.finditer(r"(?<![A-Za-z0-9_\.])\bMID\s*\(", stripped, re.I):
            args_str = _extract_call_args(stripped, m_mid.end() - 1)
            if args_str is not None:
                mid_args = split_top_level(args_str, keep_empty_tail=True)
                if len(mid_args) >= 2 and mid_args[1].strip() == "0":
                    errors.append(
                        f"Line {line_num}: [one-based] MID start index 0 fails (strings are 1-based) [ppl.one-based, G2]"
                    )

        for m_zero in re.finditer(
            r"(?<![A-Za-z0-9_\.])\b([A-Za-z_]\w*)\s*\(\s*0\s*\)", stripped
        ):
            cname = m_zero.group(1)
            cu = cname.upper()
            if (
                cu not in KNOWN_PPL_BUILTINS
                and cu not in KEYWORDS
                and cname not in defined_funcs
                and cname not in declared_forwards
                and (cname in current_locals or cname in defined_globals)
            ):
                warnings.append(
                    f"Line {line_num}: [one-based] '{cname}(0)' indexes at 0 (lists are 1-based; L(0) returns last element) [ppl.one-based, G2]"
                )

        # 7c. Check non-_P drawing commands for pixel-scale coordinates
        for m_draw in re.finditer(
            r"(?<![A-Za-z0-9_\.])\b(LINE|RECT|ARC|TEXTOUT|PIXON|BLIT|DIMGROB)\s*\(",
            stripped,
            re.I,
        ):
            cmd_u = m_draw.group(1).upper()
            args_str = _extract_call_args(stripped, m_draw.end() - 1)
            if args_str is None:
                continue
            dargs = split_top_level(args_str, keep_empty_tail=True)
            coord_args = [
                a
                for a in dargs
                if not re.match(r"^G[0-9]$", a, re.I)
                and a != '""'
                and not a.upper().startswith("RGB(")
            ]
            max_coords = {
                "DIMGROB": 2,
                "TEXTOUT": 2,
                "PIXON": 2,
                "ARC": 3,
                "RECT": 4,
                "LINE": 4,
                "BLIT": 4,
            }[cmd_u]
            limit = 32 if cmd_u == "DIMGROB" else 16
            for ca in coord_args[:max_coords]:
                if re.fullmatch(r"-?\d+(?:\.\d+)?", ca) and abs(float(ca)) > limit:
                    warnings.append(
                        f"Line {line_num}: [draw-units] {cmd_u}() uses plot-window units (~-16..16); pass pixel coords to {cmd_u}_P() [interface.draw-units, G2]"
                    )
                    break

        # 7d. Check EXPR() inside loops
        if any(b[0] in ("FOR", "WHILE", "REPEAT") for b in block_stack):
            if re.search(r"(?<!\.)\bEXPR\s*\(", stripped, re.I):
                warnings.append(
                    f"Line {line_num}: [expr-in-loop] EXPR() inside a loop resolves names on every iteration; resolve once before the loop [ppl.expr-dynamic-access, G2]"
                )

        # 8. Check unknown function/list calls (ignore CAS.<fn>(...) namespace invocations)
        for m_call in re.finditer(r"(?<![A-Za-z0-9_])\b([A-Za-z_]\w*)\s*\(", stripped):
            if m_call.start() >= 4 and stripped[m_call.start() - 4 : m_call.start()].upper() == "CAS.":
                continue
            cname = m_call.group(1)
            cu = cname.upper()
            if (
                cu not in KNOWN_PPL_BUILTINS
                and cu not in KEYWORDS
                and not re.fullmatch(r"[MLGZ][0-9]", cu)
                and cname not in defined_funcs
                and cname not in declared_forwards
                and cname not in current_locals
                and cname not in defined_globals
            ):
                errors.append(
                    f"Line {line_num}: [unknown-name] Call/index on unknown identifier '{cname}'"
                )

        # 9. Block tracking
        tokens = re.findall(r"\b[A-Za-z_]\w*\b|;", stripped)
        i = 0
        while i < len(tokens):
            tu = tokens[i].upper()
            if tu == "BEGIN":
                block_stack.append(("BEGIN", line_num))
                in_func = True
                seen_code_in_func = False
                if pending_fn is not None:
                    active_fn = pending_fn
                    active_fn_lines = [line]
                    pending_fn = None
            elif tu in ("IF", "IFERR", "FOR", "WHILE", "CASE"):
                block_stack.append((tu, line_num))
                if in_func:
                    seen_code_in_func = True
            elif tu == "REPEAT":
                block_stack.append(("REPEAT", line_num))
                if in_func:
                    seen_code_in_func = True
            elif tu == "UNTIL":
                if not block_stack or block_stack[-1][0] != "REPEAT":
                    errors.append(
                        f"Line {line_num}: [unbalanced] UNTIL without matching REPEAT"
                    )
                else:
                    block_stack.pop()
            elif tu == "END":
                if i + 1 >= len(tokens) or tokens[i + 1] != ";":
                    errors.append(
                        f"Line {line_num}: [end-semicolon] END without ';' [ppl.end-semicolon, G2]"
                    )
                if not block_stack:
                    errors.append(
                        f"Line {line_num}: [unbalanced] END without matching block"
                    )
                else:
                    top_type, _ = block_stack.pop()
                    if top_type == "BEGIN" and not block_stack:
                        in_func = False
                        seen_code_in_func = False
                        if active_fn is not None:
                            fname, is_exp, no_args, fn_start = active_fn
                            func_spans.append(
                                (
                                    fname,
                                    is_exp,
                                    no_args,
                                    fn_start,
                                    line_num,
                                    "\n".join(active_fn_lines),
                                )
                            )
                            active_fn = None
                            active_fn_lines = []
            else:
                if in_func and tu not in ("LOCAL", ";"):
                    seen_code_in_func = True
            i += 1

        # 10. Balanced delimiters across lines (string literals already masked)
        _delim_pairs = {"(": ")", "[": "]", "{": "}"}
        _delim_names = {
            "(": "parentheses",
            ")": "parentheses",
            "[": "brackets",
            "]": "brackets",
            "{": "braces",
            "}": "braces",
        }
        for ch in _mask_string_literals(stripped):
            if ch in _delim_pairs:
                delim_stack.append((ch, line_num))
            elif ch in (")", "]", "}"):
                if not delim_stack or _delim_pairs[delim_stack[-1][0]] != ch:
                    errors.append(f"Line {line_num}: Unbalanced {_delim_names[ch]}")
                else:
                    delim_stack.pop()

    _unclosed_names = {"(": "parentheses", "[": "brackets", "{": "braces"}
    for opener, open_line in delim_stack:
        errors.append(f"Line {open_line}: Unbalanced {_unclosed_names[opener]}")

    for fwd_name, fwd_line in declared_forwards.items():
        if fwd_name not in defined_funcs:
            errors.append(
                f"Line {fwd_line}: [undefined-forward] Forward-declared function '{fwd_name}()' is never defined!"
            )

    if block_stack:
        errors.append(f"[unbalanced] Unclosed blocks at end of file: {block_stack}")

    _function_ui_findings(func_spans, warnings)
    return errors, warnings
