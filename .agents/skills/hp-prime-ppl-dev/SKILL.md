---
name: hp-prime-ppl-dev
description: >-
  Write, lint, locally run, compile-check in the HP Prime Virtual Calculator,
  and flash/eval/inspect HP PPL programs on a physical HP Prime G2 over USB HID.
  Use when authoring, debugging, or testing .ppl/.hpprgm/.hpappdir code, running
  tools/emu_driver.py, or invoking hpprime CLI/MCP commands. Do not use for
  unrelated non-HP-Prime tasks.
---

# HP Prime G2 PPL Development & Testing Workflow

Follow this 5-step workflow to develop, verify, and deploy HP PPL programs.

## 1. Bootstrap Environment
- **Cross-platform (`Python >= 3.10`):** Run `pip install -e .` (or `pip install -e ".[emu]"` for emulator Pillow support).
- **Windows:** Run `.\scripts\setup_env.ps1` (pass `-SkipEmulator` in headless/CI environments) to create `.venv`, install `hpprime[emu]`, and run `unittest`.

## 2. Author Compliant PPL Code
Read [references/ppl-cas-rules.md](references/ppl-cas-rules.md) before writing or modifying `.ppl` code (1-based `L(i)` indexing, `LOCAL` placement/limits, `ParseCAS(s)`, native CAS chaining, string comparisons, and `-infinity` bound folding).

## 3. Static Lint, Local BCD Run & Offline Tests
Run static checks and local 12-digit BCD interpreter execution before touching the emulator or hardware:

```bash
hpprime lint path/to/MYPROG.ppl --json
python tools/test_ppl_syntax.py path/to/MYPROG.ppl
hpprime run path/to/MYPROG.ppl --call "MYFUNC(1)" --json
python -m unittest discover -s tests -v
```

Fix any findings until `hpprime lint` and `tools/test_ppl_syntax.py` report `0` errors and `0` warnings.

## 4. Emulator Compile-Check & Live Runtime Verification (Windows Only)
Read [references/emu-automation.md](references/emu-automation.md) before scripting custom UI interactions against `HPPrime.exe`:

1. **Compile-check (`Check`):**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py load path\to\MYPROG.ppl --name MYPROG --fresh --out _emu_out
   ```
   Inspect `check.png` (or `check_error_line.png` on syntax error) until it shows `No errors in the program`.
2. **Live execution & Home CAS probes:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py run MYPROG --menus 4,1 --confirm-input --wait 5.0 --out _emu_out
   .\.venv\Scripts\python.exe tools\emu_driver.py eval "CAS.int(CAS(\"12*x^2*(1-x)\"),CAS.x,0,1)" --out _emu_out\home_eval.png
   ```
   Remove temporary `_emu_out/` screenshots when finished.

## 5. Physical HP Prime G2 USB Workflow
Close **HP Connectivity Kit** first, connect the G2 over USB, and verify or deploy:

```bash
hpprime doctor --json
hpprime send path/to/MYPROG.ppl --name MYPROG --lint --verify --json
hpprime eval "MYFUNC(1)" --json
hpprime screen -o screen.png --text --json
hpprime backup -o calc_backup.zip --json
```
