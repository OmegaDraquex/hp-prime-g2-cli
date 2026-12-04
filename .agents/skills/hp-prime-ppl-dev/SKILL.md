---
name: hp-prime-ppl-dev
description: >-
  Write, lint, compile-check, live-test in the HP Prime Virtual Calculator,
  and flash HP PPL programs to the physical HP Prime G2 over USB HID. Use when
  authoring, debugging, or testing any .ppl program or running tools/emu_driver.py.
---

# HP Prime G2 PPL Development & Testing Workflow

Follow this end-to-end workflow to go from zero to a verified `.ppl` program on both the HP Prime Virtual Calculator (`HPPrime.exe`) and physical HP Prime G2 hardware.

## 1. Environment Bootstrap (First Time on a Fresh Clone)

Run the bootstrap script from the repo root:

```powershell
.\scripts\setup_env.ps1
```

This creates `.venv`, installs `hpprime` and `pillow`, installs `HP.PrimeVirtualCalculator` via `winget` if not present, and runs the offline `unittest` suite.

## 2. Write Compliant PPL Code

Follow all rules in [AGENTS.md](../../../AGENTS.md) and [docs/HP_PRIME_PPL_AGENT_GUIDE.md](../../../docs/HP_PRIME_PPL_AGENT_GUIDE.md), especially:
- 1-based `L(i)` indexing, `:=` assignment, no `ELSEIF`, `END;`, `LOCAL` at top of `BEGIN` (`<= 6` vars/line), pure ASCII.
- Use `ParseCAS(s)` (`EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")")`) for CAS strings, `NOT(a == b)` for string inequality, parenthesized `(a == "x") OR (b == "y")`, and `CAS.evalf(...)` before `ROUND`/`SQRT`/`MIN`/`MAX`.

## 3. Static Lint & Wire Encoding Check

Run the static linter and AST parser on your `.ppl` file before touching the emulator:

```powershell
.\.venv\Scripts\python.exe tools\test_ppl_syntax.py path\to\MYPROG.ppl
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Fix any errors or warnings until `test_ppl_syntax.py` reports `0 errors, 0 warnings`.

## 4. Emulator Compile-Check & Live Runtime Verification

Use [tools/emu_driver.py](../../../tools/emu_driver.py) to test against real HP Prime firmware (`HPPrime.exe`) headlessly (DPI-aware `PrintWindow` captures, no foreground focus needed):

1. **Fresh load + compile check (`Check`):**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py load path\to\MYPROG.ppl --name MYPROG --fresh --out _emu_out
   ```
   - `emu_driver.py` deletes any stale `MYPROG.hpprgm`, creates a fresh `MYPROG`, clears the default stub (`Shift+Clear -> OK`), streams compacted non-comment lines via `WM_CHAR`, and clicks `Check`.
   - If `Check` shows `Syntax Error`, `emu_driver.py` automatically presses `Esc` (which jumps the cursor to the exact offending line) and saves `check_error_line.png` so you can inspect the exact line and fix it.
   - Re-run until `check.png` shows `No errors in the program`.

2. **Live execution & runtime error capture:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py run MYPROG --menus 4,1 --confirm-input --wait 5.0 --out _emu_out
   ```
   - `emu_driver.py` opens `Program Catalog`, checks whether `MYPROG` is already highlighted before tapping `Run` (avoiding the double-tap-opens-Editor bug), navigates `CHOOSE` menus via `Down` arrow + `OK`, and captures Terminal screenshots.
   - If a runtime error dialog appears, pass `--capture-info` (or inspect `run_error_info.png` captured when `Info (505, 597)` is clicked) to see the exact failing PPL statement.

3. **Quick Home-screen CAS/PPL expression probe:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py eval "CAS.int(CAS(\"12*x^2*(1-x)\"),CAS.x,0,1)" --out _emu_out
   ```

4. Remove temporary `_emu_out/` screenshots when finished.

## 5. Flash to Physical HP Prime G2 (Optional / Final Deploy)

Close **HP Connectivity Kit** first, connect the HP Prime G2 over USB, and run:

```powershell
.\.venv\Scripts\hpprime.exe info
.\.venv\Scripts\hpprime.exe send path\to\MYPROG.ppl --name MYPROG --verify
```
