# HP PPL + CAS Syntax & Runtime Rules (Firmware 2.4.2+)

- **Indexing & assignment:** 1-based parentheses `L(i)` (never `L[i]`, never `F()(i)`). Assign with `:=` (`=` is equality).
- **Control flow:** No `ELSEIF`/`ELIF`/`ENDIF`/`ENDFOR`. Use nested `IF..THEN..ELSE..END;` or `CASE..END;`. Every block ends with `END;`.
- **Variables & limits:** All `LOCAL` declarations immediately after `BEGIN`; `<= 8` vars per `LOCAL`/`EXPORT` line (prefer `<= 6`), `<= 32` total locals/fn. Never export `A`/`Y`/`Z`; no `_` prefix; no `EXPR("")`; strict ASCII (`<= 127`); pixel graphics use `_P` variants (`RECT_P`, `TEXTOUT_P`, `LINE_P`).
- **Home launch & UI:** Zero-arg `EXPORT` runs without `()` from Home. Call `WAIT(0.15)` between `CHOOSE` and `PRINT(...)`. Drain `GETKEY` before waiting; check `TYPE(ev) == 0` on `WAIT(-1)` before numeric compare; `WAIT`/`FREEZE` after drawing.
- **Dynamic CAS parsing:** Never pass lowercase `x`/`y`/`t` to Home `EXPR(s)`. Define:
  ```ppl
  ParseCAS(s) BEGIN RETURN EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")"); END;
  ```
  Chain native CAS objects (`CAS.simplify`, `CAS.subst`, `CAS.diff`, `CAS.int`, `CAS.fsolve`, `CAS.exp2trig`, `CAS.numer`, `CAS.denom`); never re-parse `STRING(casObj)`.
- **Strings:** Never use `!=`/`<>` on strings — use `NOT(a == b)`. Always parenthesize `(a == "x") OR (b == "y")` (`AND`/`OR` bind tighter than `==`).
- **CAS numerics & bounds:** Wrap CAS scalars in `CAS.evalf(...)` before `ROUND`, `SQRT`, `MAX`, `MIN`, `ABS`, `<`/`<=`. Never pass `-infinity` as a lower `int()` bound — fold via `subst(f, v, -v)` (`0..+infinity` or `-b..+infinity`). Pass an interior float guess to `CAS.fsolve(expr, CAS.x, x0)`. Use `quo`/`rem` before `ilaplace` for proper rational fractions.
