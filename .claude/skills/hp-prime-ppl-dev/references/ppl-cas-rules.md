# HP PPL + CAS Compiler & Runtime Rules (Firmware 2.4.2+)

Verified against physical HP Prime G2 (`2.4.15515`) and HP Prime Virtual Calculator (`HPPrime.exe`).

## 1. Indexing, Operators & Control Flow
- **1-based indexing with parentheses:** Lists, matrices, and strings are **1-based** and indexed with parentheses `L(i)`, NEVER square brackets `L[i]` (`[ ]` is only for matrix literals). Never index a call directly (`F()(i)` -> assign to a variable first).
- **Assignment vs equality:** Use `:=` for assignment (`=` is equality only in PPL).
- **Control flow:** `ELSEIF` and `ELIF` do NOT exist. Use nested `IF ... THEN ... ELSE ... END;` or `CASE ... END;`. Every block terminator must end with `END;`.
- **`IFERR` ban in strict checks:** `tools/test_ppl_syntax.py` disallows `IFERR` in strict AST mode; validate inputs upfront instead.

## 2. Variables, Naming & Limits
- **`LOCAL` placement & limits:** All `LOCAL` declarations must appear immediately after `BEGIN` before any executable statement (`tools/test_ppl_syntax.py` enforces `[local-first]`), with `<= 8` variables per `LOCAL` or `EXPORT` line (prefer `<= 6`) and **`<= 32` total locals per function**.
- **Reserved & banned identifiers:** Never export Home variables `A`/`Y`/`Z`, never start identifiers with `_`, and never pass `""` to `EXPR()`.
- **Graphics & encoding:** Use `_P` drawing variants for pixel coordinates (`RECT_P`, `TEXTOUT_P`, `LINE_P`, etc.). Source files must be strict ASCII (`<= 127`).

## 3. Home Launch & Terminal Timing
- **Zero-argument functions:** Zero-argument `EXPORT` functions run from Home WITHOUT parentheses (`MYPROG`, not `MYPROG()`).
- **`CHOOSE` -> `PRINT` timing:** When transitioning directly from `CHOOSE` to `PRINT(...)` without an intermediate `INPUT`, call `WAIT(0.15)` before the first `PRINT` so Terminal output is not clipped or dropped.

## 4. CAS String Parsing & Native CAS Objects
- **`ParseCAS(s)` pattern:** Never call Home `EXPR(str)` on strings containing lowercase CAS variables (`x`, `y`, `t`) — Home mode throws `Error: Syntax Error`. Parse dynamic CAS formulas via:
  ```ppl
  ParseCAS(s)
  BEGIN
    RETURN EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")");
  END;
  ```
  Assign the returned object to a variable before passing it to `CAS.int`, `CAS.subst`, or `CAS.fsolve`.
- **Keep CAS objects native:** Never re-parse `STRING(casObj)` back through `ParseCAS(...)` — `STRING(casObj)` formats negative signs as Unicode unary minus (`−`) and emits `π` / `i`, which fails on re-parse. Chain symbolic operations natively (`CAS.simplify`, `CAS.subst`, `CAS.diff`, `CAS.exp2trig`, `CAS.numer`, `CAS.denom`).

## 5. String Comparisons
- **No `!=` or `<>` on strings:** Using `!=` or `<>` on strings raises `Error: Bad argument type`; use `NOT(a == b)`.
- **Precedence:** Always parenthesize `(a == "x") OR (b == "y")` because `AND`/`OR` bind tighter than `==` in HP PPL.

## 6. CAS Numerics & `-infinity` Bound Trap
- **Float conversion:** `ROUND(x, 6)` and `SQRT(x)` stay unevaluated on exact CAS rationals (`3/5`, `1/25`), and `APPROX(...)` is not a Home function. Wrap CAS scalars in `CAS.evalf(...)` before `ROUND`, `SQRT`, `MAX`, `MIN`, `ABS`, or `<`/`<=`.
- **Infinity bounds:** Map `"inf"`/`"+inf"`/`"-inf"` to `+infinity`/`-infinity`, and guard `"inf"` before `MIN`/`MAX`/`<=`.
- **Never pass `-infinity` as a lower integration bound:** `int(..., -infinity, 0)` returns `undef` on expressions such as `abs(sinc(t))^2`. Fold negative intervals onto `+infinity` via `subst(f, v, -v)` (`0..+infinity` for `(-inf, +inf)`, `-b..+infinity` for `(-inf, b)`).
- **`CAS.fsolve`:** Always pass an interior float initial guess `x0` to `CAS.fsolve(expr, CAS.x, x0)`.

## 7. Verified CAS Algebra Patterns
- **Poles & multiplicity:** Extract true uncancelled poles from `denom(simplify(H(u)))` and count repeated-pole multiplicity via a derivative loop in `CAS.z`.
- **Laplace inversions:** Keep inversions split cleanly per partial-fraction term (avoid forcing a common denominator before `ilaplace`).
- **Proper rational division & trig:** Use `quo`/`rem` polynomial long division so feedthrough `delta(t)` terms stay outside `(...)*u(t)`, and use `CAS.exp2trig` to simplify complex exponentials.
