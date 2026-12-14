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

- **Windows:** Run the bootstrap script from the repo root (creates `.venv`, installs `hpprime[emu]`, installs `HP.PrimeVirtualCalculator` via `winget` if not present, and runs the offline `unittest` suite; note `scripts/setup_env.ps1` and `tools/emu_driver.py` are Windows-only):
  ```powershell
  .\scripts\setup_env.ps1
  ```
- **Linux / macOS (`Python >= 3.10`):** Create a venv and run `pip install -e .` to use `hpprime`, `tools/test_ppl_syntax.py`, and the offline `unittest` suite cross-platform.

## 2. Write Compliant PPL Code

Follow all rules in [AGENTS.md](../../../AGENTS.md) and [docs/HP_PRIME_PPL_AGENT_GUIDE.md](../../../docs/HP_PRIME_PPL_AGENT_GUIDE.md), especially:
- 1-based `L(i)` indexing, `:=` assignment, no `ELSEIF`, `END;`, `LOCAL` at top of `BEGIN` (`<= 6-8` vars/line, `<= 32` total/function), no `IFERR`, no leading `_`, `WAIT(0.15)` before first `PRINT` after `CHOOSE`, pure ASCII.
- Use `ParseCAS(s)` (`EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")")`) for dynamic CAS formulas; **never pass `STRING(casObj)` back into `ParseCAS(...)`** (keep CAS objects native with `CAS.simplify`, `CAS.subst`, `CAS.diff`, `CAS.exp2trig`).
- Use `NOT(a == b)` for string inequality, parenthesized `(a == "x") OR (b == "y")`, `CAS.evalf(...)` before `ROUND`/`SQRT`/`MIN`/`MAX`, and fold `-infinity` integration bounds onto `+infinity` via `subst(f, v, -v)` (`0..+infinity` for `(-inf, +inf)`).

## 3. Static Lint, PC Runner & Wire Encoding Check

Always use `.\.venv\Scripts\python.exe` (it provides both `hid` and `pillow`):

```powershell
.\.venv\Scripts\hpprime.exe lint path\to\MYPROG.ppl
.\.venv\Scripts\python.exe tools\test_ppl_syntax.py path\to\MYPROG.ppl
.\.venv\Scripts\hpprime.exe run path\to\MYPROG.ppl --call "MYFUNC(1)"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Fix any errors or warnings until `hpprime lint` / `test_ppl_syntax.py` reports `0 errors, 0 warnings`.

## 4. Emulator Compile-Check & Live Runtime Verification (Windows Only)

On Windows, use [tools/emu_driver.py](../../../tools/emu_driver.py) to test against real HP Prime firmware (`HPPrime.exe`) headlessly (DPI-aware `PrintWindow` captures, no foreground focus needed):

1. **Fast load + compile check (`Check`):**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py load path\to\MYPROG.ppl --name MYPROG --fresh --out _emu_out
   ```
   - `emu_driver.py` deletes any stale `MYPROG.hpprgm`, clears the editor stub (`Shift+Clear -> OK`), loads compacted non-comment lines in **~1s via Qt `Edit -> Paste`** (saving/restoring your Windows clipboard cleanly, with automatic `WM_CHAR` streaming fallback or `--no-paste` override), and clicks `Check`.
   - If `Check` shows `Syntax Error`, `emu_driver.py` automatically presses `Esc` (which jumps the cursor to the exact failing line) and saves `check_error_line.png` so you can inspect and fix it.
   - Re-run until `check.png` shows `No errors in the program`.

2. **Live execution & runtime error capture:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py run MYPROG --menus 4,1 --confirm-input --wait 5.0 --out _emu_out
   ```
   - `emu_driver.py` opens `Program Catalog`, checks whether `MYPROG` is already highlighted before tapping `Run` (avoiding the double-tap-opens-Editor bug), selects `CHOOSE` rows `1..9` via direct digit keys (with `Down` + `OK` fallback for `>= 10`), and captures Terminal screenshots.
   - On runtime error dialogs, `emu_driver.py` automatically clicks `Info (505, 597)` and saves `run_error_info.png` showing the exact failing statement (pass `--no-capture-info` to skip).

3. **Fast Testing Strategy & Batch Home CAS Probes:**
   - Validate pure CAS/math expressions in `<5s` via Home-screen `eval` batches or a small companion PPL test script, reserving multi-step GUI driving strictly for `CHOOSE`/`INPUT`/`MSGBOX` UX smoke tests:
     ```powershell
     .\.venv\Scripts\python.exe tools\emu_driver.py eval "CAS.int(CAS(\"12*x^2*(1-x)\"),CAS.x,0,1)" --out _emu_out\home_eval.png
     ```
     *(Passing a directory like `--out _emu_out` also resolves cleanly to `_emu_out\home_eval.png`.)*
   - When scripting custom `INPUT` / `CHOOSE` flows with `HPPrimeEmulator`:
     - Use `launch_program_from_home()` so the driver waits past the ~50ms Home history scroll before sending keys to `CHOOSE`.
     - Format negative numbers via `edit_field_num()` (`0-x` prefix so HP Prime never converts leading `'-'` into `Ans-`).
     - Remember **1-field** `INPUT` dialogs submit immediately on `edit_field_*`'s own `OK`, whereas **multi-field** `INPUT` dialogs advance to the next field and need one final `confirm_dialog()`.
     - Exit modules cleanly via `exit_module_to_home()`.

4. Remove temporary `_emu_out/` screenshots when finished.

## 5. Flash & Remote Control on Physical HP Prime G2 (Optional / Final Deploy)

Close **HP Connectivity Kit** first, connect the HP Prime G2 over USB, and run:

```powershell
.\.venv\Scripts\hpprime.exe doctor
.\.venv\Scripts\hpprime.exe info
.\.venv\Scripts\hpprime.exe send path\to\MYPROG.ppl --name MYPROG --verify --lint
.\.venv\Scripts\hpprime.exe screen -o screen.png
```
