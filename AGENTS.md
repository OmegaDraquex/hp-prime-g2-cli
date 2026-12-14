# HP Prime G2 PPL & CLI Engineering Rules

## Zero-to-Testing Quickstart (Fresh Clone)
1. **Cross-platform (`Python >= 3.10`):** `hpprime`, `tools/test_ppl_syntax.py`, and the offline `unittest` suite work on Windows, Linux, and macOS (`pip install -e .`). On Windows, run `.\scripts\setup_env.ps1` (creates `.venv`, installs `hpprime[emu]`, installs `HP.PrimeVirtualCalculator` via `winget` if missing, and runs tests; pass `-SkipEmulator` in headless/CI environments). `scripts/setup_env.ps1` and `tools/emu_driver.py` are Windows-only (`HPPrime.exe`).
2. Lint & AST-check any PPL file: `.\.venv\Scripts\hpprime.exe lint <file.ppl>` (or `.\.venv\Scripts\python.exe tools\test_ppl_syntax.py <file.ppl>`)
3. Run pure-PPL code locally on the PC interpreter: `.\.venv\Scripts\hpprime.exe run <file.ppl> --call "MYFUNC(1)"`
4. Check environment & USB G2 readiness: `.\.venv\Scripts\hpprime.exe doctor`
5. Run offline & syntax regression suite: `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
6. Compile-check and live-test in the Virtual Calculator (`HPPrime.exe`): `.\.venv\Scripts\python.exe tools\emu_driver.py ...` (also supports `install <file-or-.hpappdir>` and `pull-mat M9 -o M9.hpmat`; see `.agents/skills/hp-prime-ppl-dev/SKILL.md` and `docs/llms.txt`).
7. Flash to physical HP Prime G2 over USB HID (close **HP Connectivity Kit** first): `.\.venv\Scripts\hpprime.exe send <file.ppl> --name <NAME> --verify --lint` (or capture LCD / send keys via `hpprime screen`, `hpprime press`, `hpprime type`).

## Inviolable HP PPL + CAS Compiler & Runtime Rules (Firmware 2.4.2+)
- **Indexing:** Lists, matrices, and strings are **1-based** and indexed with **parentheses** `L(i)`, NEVER square brackets `L[i]` (`[ ]` is only for matrix literals). Never index a call directly (`F()(i)` -> store in a variable first).
- **Control Flow:** `ELSEIF` and `ELIF` do NOT exist. Use nested `IF ... THEN ... ELSE ... END;` or `CASE ... END;`. Every block terminator must end with `END;`. `IFERR` is disallowed in strict AST checks (`tools\test_ppl_syntax.py`); validate inputs upfront instead.
- **Variables, Naming & Limits:** All `LOCAL` declarations must appear immediately after `BEGIN` before any executable code (`tools\test_ppl_syntax.py` enforces `[local-first]`, though G2 `2.4.15515` allows block-scoped `LOCAL`), with `<= 8` variables per `LOCAL` or `EXPORT` line (prefer `<= 6`) and **`<= 32` total locals per function**. Never export Home variables `A`/`Y`/`Z`, never start identifiers with `_`, never pass `""` to `EXPR()`, and use `_P` drawing variants for pixel coordinates (`RECT_P`, `TEXTOUT_P`, etc.). Use `:=` for assignment (`=` is equality only). Source must be strict ASCII (`<= 127`).
- **Home Launch & Terminal Timing:** Zero-argument `EXPORT` functions run from Home WITHOUT parentheses (`MYPROG`, not `MYPROG()`). When transitioning directly from `CHOOSE` to `PRINT(...)` (no intermediate `INPUT`), call `WAIT(0.15)` before the first `PRINT` so Terminal output isn't clipped/dropped.
- **CAS String Parsing (`ParseCAS`):** Never call Home `EXPR(str)` on strings containing lowercase CAS variables (`x`, `y`, `t`) — Home mode throws `Error: Syntax Error`. Always parse dynamic CAS formulas via:
  ```ppl
  ParseCAS(s)
  BEGIN
    RETURN EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")");
  END;
  ```
  Assign the result to a variable before passing it to `CAS.int`, `CAS.subst`, or `CAS.fsolve`.
- **Keep CAS Objects Native (Never Re-Parse `STRING(casObj)`):** `STRING(casObj)` formats negative signs as Unicode unary minus (`−`) and emits `π` / `i`, which fails if passed back into `ParseCAS(...)`. Chain symbolic ops natively (`CAS.simplify`, `CAS.subst`, `CAS.diff`, `CAS.exp2trig`, `CAS.numer`, `CAS.denom`).
- **String Comparisons:** Never use `!=` or `<>` on strings (`Error: Bad argument type`); use `NOT(a == b)`. Always parenthesize `(a == "x") OR (b == "y")` because `AND`/`OR` bind tighter than `==` in HP PPL.
- **CAS Numerics & Bounds (`-infinity` Trap):** `ROUND(x, 6)` and `SQRT(x)` stay unevaluated on exact CAS rationals (`3/5`, `1/25`), and `APPROX(...)` is not a Home function. Wrap CAS scalars in `CAS.evalf(...)` before `ROUND`, `SQRT`, `MAX`, `MIN`, `ABS`, or `<`/`<=`. Map `"inf"`/`"+inf"`/`"-inf"` to `+infinity`/`-infinity`, guard `"inf"` before `MIN`/`MAX`/`<=`, and **never pass `-infinity` as a lower integration bound** (`int(..., -infinity, 0)` returns `undef` on `abs(sinc(t))^2`); fold negative intervals onto `+infinity` via `subst(f, v, -v)` (`0..+infinity` for `(-inf, +inf)`, `-b..+infinity` for `(-inf, b)`). Pass an interior float guess `x0` to `CAS.fsolve(expr, CAS.x, x0)`.
- **Verified CAS Algebra Patterns:** Extract true uncancelled poles from `denom(simplify(H(u)))` and count repeated-pole multiplicity via a derivative loop in `CAS.z`; keep Laplace inversions split cleanly per partial-fraction term (avoid forcing a common denominator before `ilaplace`); use `quo`/`rem` polynomial long division so feedthrough `delta(t)` terms stay outside `(...)*u(t)`; use `CAS.exp2trig` to simplify complex exponentials.

## Virtual Calculator (`HPPrime.exe`) Automation Rules
- **Always use `.\.venv\Scripts\python.exe`** for every repo command (it provides `hid` and `pillow`; system Python lacks `hid`).
- **Fast Clipboard Loading (`~1s` vs `~240s`):** `tools\emu_driver.py load` defaults to Qt `Edit -> Paste` (`CF_UNICODETEXT` via 64-bit-safe `ctypes.c_void_p` clipboard save/restore) and automatically falls back to `WM_CHAR` streaming (pass `--no-paste` to force streaming).
- **Waking & Program Catalog:** Never wake by clicking `F1 (60, 597)` (if `Program Catalog` restored, `F1` clicks `Edit`). Wake cleanly via `reset_home()` (`Esc` + `Home (60, 797)` + `Clear`), then verify cyan `↑S` at `(23, 187)` before pressing `1 (Program)` or `Clear`. Never re-click an already-highlighted row in `Program Catalog` (check highlight pixel `(300, 285)` first). Never send `VK_HOME` (`0x24`) inside the Program Editor (`HPPrime.exe` binds it to `[Home]` and exits).
- **Menu Launch Timing & `CHOOSE`:** Pressing `Enter` on a program name from Home scrolls the command into Home history (~50ms) *before* the first `CHOOSE` dialog renders — wait past the scroll (`launch_program_from_home()`, ~1.4s + `wait_until_stable`) instead of acting on the first pixel change. Select `CHOOSE` items `1..9` with direct digit keys (`0x31..0x39`), falling back to `Down` (`0x28`) + `OK` for row `>= 10`.
- **`INPUT` Dialog Quirks (`0-x` Negatives & 1-Field vs Multi-Field):** Typing leading `'-'` into an empty numeric `INPUT` field triggers `Ans-`; always format negative numeric strings as `0-x` (`format_numeric_input`, e.g. `"-1"` -> `"0-1"`). In **1-field** `INPUT` dialogs, clicking `OK` inside `edit_field_str`/`edit_field_num` submits the dialog immediately; in **multi-field** `INPUT` dialogs, it advances to the next field and requires one final `confirm_dialog()`.
- **Clean Exit & Error Capture:** Dismiss `WAIT(0)` with `Esc` (`0x1B`), exit loops cleanly via `exit_module_to_home()` (`Esc` -> option `2`), and capture runtime `Info (505, 597)` automatically on error (disable with `--no-capture-info`).

## Fast Testing Strategy
- Validate pure CAS/math expressions via batch Home `eval` (`tools\emu_driver.py eval ...`) or a small companion PPL test runner (`<5s`), reserving slow multi-step GUI clicking strictly for `CHOOSE`/`INPUT`/`MSGBOX` UX smoke tests.
