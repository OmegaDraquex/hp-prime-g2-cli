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
- **Windows:** Run `.\scripts\setup_env.ps1` (pass `-SkipEmulator` in headless/CI environments) to create `.venv` and install `hpprime[emu]`.

## 2. Author Compliant PPL Code
Read [references/ppl-cas-rules.md](references/ppl-cas-rules.md) before writing or modifying `.ppl` code.

## 3. Single-Call Static Check & Local BCD Execution
Run lint, AST parse verification, and local 12-digit BCD interpreter calls in one command:

```bash
hpprime check path/to/MYPROG.ppl --call "MYFUNC(1)" --json
```

Fix any findings until `hpprime check` reports `"ok": true` with `0` errors and `0` warnings.

## 4. Emulator Compile-Check & Live Runtime Verification (Windows Only)
Read [references/emu-automation.md](references/emu-automation.md) before scripting custom UI interactions against `HPPrime.exe`:

1. **Compile-check (`Check`) with OCR JSON:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py load path\to\MYPROG.ppl --name MYPROG --fresh --out _emu_out --json
   ```
   Inspect the JSON `text` field (`dialog` / `syntax_error`) first; only open `check.png` or `check_error_line.png` if OCR is ambiguous.
2. **Live execution & Home CAS probes with OCR JSON:**
   ```powershell
   .\.venv\Scripts\python.exe tools\emu_driver.py run MYPROG --menus 4,1 --confirm-input --wait 5.0 --out _emu_out --json
   .\.venv\Scripts\python.exe tools\emu_driver.py eval "CAS.int(CAS(\"12*x^2*(1-x)\"),CAS.x,0,1)" --out _emu_out\home_eval.png --json
   ```
   Remove temporary `_emu_out/` screenshots when finished.

## 5. Physical HP Prime G2 USB Workflow
Close **HP Connectivity Kit** first, connect the G2 over USB, and verify or deploy:

```bash
hpprime doctor --json
hpprime send path/to/MYPROG.ppl --name MYPROG --lint --verify --eval "MYFUNC(1)" --json
hpprime screen -o screen.png --text --json
hpprime backup -o calc_backup.zip --json
```
