# HP Prime G2 PPL & CLI Engineering Rules

## Zero-to-Testing Quickstart (Fresh Clone)
1. Run `.\scripts\setup_env.ps1` (creates `.venv`, installs `hpprime` + `pillow`, installs `HP.PrimeVirtualCalculator` via `winget` if missing, and runs tests). Pass `-SkipEmulator` in headless/CI environments.
2. Lint & AST-check any PPL file: `.\.venv\Scripts\python.exe tools\test_ppl_syntax.py <file.ppl>`
3. Run offline & syntax regression suite: `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
4. Compile-check and live-test in the Virtual Calculator (`HPPrime.exe`): `.\.venv\Scripts\python.exe tools\emu_driver.py ...` (see `.agents/skills/hp-prime-ppl-dev/SKILL.md`).
5. Flash to physical HP Prime G2 over USB HID (close **HP Connectivity Kit** first): `.\.venv\Scripts\hpprime.exe send <file.ppl> --name <NAME> --verify`

## Inviolable HP PPL + CAS Compiler & Runtime Rules
- **Indexing:** Lists, matrices, and strings are **1-based** and indexed with **parentheses** `L(i)`, NEVER square brackets `L[i]` (`[ ]` is only for matrix literals). Never index a call directly (`F()(i)` -> store in a variable first).
- **Control Flow:** `ELSEIF` and `ELIF` do NOT exist. Use nested `IF ... THEN ... ELSE ... END;` or `CASE ... END;`. Every block terminator must end with `END;`.
- **Variables & Syntax:** All `LOCAL` declarations must appear immediately after `BEGIN`, before any executable code, with `<= 8` variables per `LOCAL` line (prefer `<= 6`). Use `:=` for assignment (`=` is equality only). Source must be strict ASCII (`<= 127`).
- **Home Launch:** Zero-argument `EXPORT` functions run from Home WITHOUT parentheses (`MYPROG`, not `MYPROG()`).
- **CAS String Parsing (`ParseCAS`):** Never call Home `EXPR(str)` on strings containing lowercase CAS variables (`x`, `y`, `t`) — Home mode throws `Error: Syntax Error`. Always parse dynamic CAS formulas via:
  ```ppl
  ParseCAS(s)
  BEGIN
    RETURN EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")");
  END;
  ```
  Assign the result to a variable before passing it to `CAS.int`, `CAS.subst`, or `CAS.fsolve`.
- **String Comparisons:** Never use `!=` or `<>` on strings (`Error: Bad argument type`); use `NOT(a == b)`. Always parenthesize `(a == "x") OR (b == "y")` because `AND`/`OR` bind tighter than `==` in HP PPL.
- **CAS Numerics & Bounds:** `ROUND(x, 6)` and `SQRT(x)` stay unevaluated on exact CAS rationals (`3/5`, `1/25`), and `APPROX(...)` is not a Home function. Always wrap CAS scalars in `CAS.evalf(...)` before `ROUND`, `SQRT`, `MAX`, `MIN`, `ABS`, or `<`/`<=`. Map `"inf"`/`"+inf"`/`"-inf"` to `CAS.infinity`/`-CAS.infinity`, guard `"inf"` before `MIN`/`MAX`/`<=`, and pass an interior scalar guess `x0` to `CAS.fsolve(expr, CAS.x, x0)`.

## Virtual Calculator (`HPPrime.exe`) Automation Rules
- Never wake by clicking `F1 (60, 597)` (if `Program Catalog` restored, `F1` clicks `Edit`). Wake with `Esc` x2 + `Home (60, 797)`, then verify cyan `↑S` at `(23, 187)` before pressing `1 (Program)`.
- Never re-click an already-highlighted row in `Program Catalog` (re-clicking opens the Editor instead of preparing `Run`). Check highlight pixel `(300, 285)` first.
- Never send `VK_HOME` (`0x24`) inside the Program Editor (`HPPrime.exe` binds it to `[Home]` and exits the Editor).
- Navigate `CHOOSE` menus with `Down` (`0x28`) + `OK`, exit `WAIT(0)` with `Esc` (`0x1B`), and click `Info (505, 597)` on runtime error dialogs to capture the exact failing line.
