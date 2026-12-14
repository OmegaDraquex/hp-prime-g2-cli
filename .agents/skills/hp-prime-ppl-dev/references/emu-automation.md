# HP Prime Virtual Calculator (`HPPrime.exe`) Automation Reference

Applies to Windows-only automation via `tools/emu_driver.py` against `HPPrime.exe` (default skin: `654x1500` client, `676x1556` window repositioned to `(100, 0)`).

## 1. Environment & Fast Clipboard Loading
- **Python environment:** Always invoke `.\.venv\Scripts\python.exe` (provides `hidapi` and `pillow`; system Python lacks them).
- **Clipboard paste (~1s vs ~240s):** `tools\emu_driver.py load` defaults to Qt `Edit -> Paste` (`CF_UNICODETEXT` via 64-bit-safe `ctypes.c_void_p` clipboard save/restore) and automatically falls back to `WM_CHAR` streaming (pass `--no-paste` to force streaming).
- **Mailbox installs:** `tools\emu_driver.py install <file-or-.hpappdir>` and `pull-mat M9 -o M9.hpmat` interact directly with the calculator mailbox directory (`HPPRIME_EMU_ROOT` or `~/Documents/HP Prime/Calculators/Prime`).

## 2. Pixel Coordinates & UI Waking Rules
| Target / Indicator | Client / Capture Coordinates | Notes |
|---|---|---|
| Softkeys `F1..F6` | `y = 597`, `x = (60, 175, 290, 405, 520, 595)` | `F1` = Edit/Cmds, `F2` = New, `F5` = Info, `F6` = Check/Run/OK |
| `Info` button | `(505, 597)` | Automatically clicked on runtime errors (`--no-capture-info` to skip) |
| `Esc` / `Clear` | `(595, 702)` | Also bound to `VK_ESCAPE` (`0x1B`) |
| `Home` button | `(60, 797)` | Safe wake target |
| `Shift` / `1 (Program)` | `(60, 1360)` / `(175, 1360)` | Requires cyan `↑S` indicator verified first |
| `Shift` indicator pixel | `(23, 187)` (captured PNG) | Check cyan `↑S` before pressing `1` or `Clear` |
| Catalog row 2 highlight | `(300, 285)` (captured PNG) | Check before clicking row 2 (`(200, 240)`) |
| `Edit` menu | `(270, 15)` | Opens Qt `Edit -> Paste` popup |

- **Never wake by clicking `F1 (60, 597)`:** If `Program Catalog` was restored on launch, `F1` clicks `Edit`. Wake cleanly via `reset_home()` (`Esc` + `Home (60, 797)` + `Clear`), then verify cyan `↑S` at `(23, 187)` before pressing `1 (Program)` or `Clear`.
- **Never re-click an already-highlighted row** in `Program Catalog` (check `(300, 285)` first; double-clicking opens the Editor instead of running).
- **Never send `VK_HOME` (`0x24`) inside the Program Editor:** `HPPrime.exe` binds it to `[Home]` and exits the editor.

## 3. `CHOOSE`, `INPUT` & Error Capture Quirks
- **Menu launch timing:** Pressing `Enter` on a program name from Home scrolls the command into Home history (~50 ms) *before* the first `CHOOSE` dialog renders. Always wait past the scroll via `launch_program_from_home()` (~1.4 s + `wait_until_stable`).
- **`CHOOSE` selection:** Select items `1..9` with direct digit keys (`0x31..0x39`), falling back to `Down` (`0x28`) + `OK` for row `>= 10`.
- **`INPUT` negative numbers (`0-x`):** Typing leading `'-'` into an empty numeric `INPUT` field triggers `Ans-`. Always format negative numeric strings via `format_numeric_input` (`"-1"` -> `"0-1"`, handled automatically by `edit_field_num()`).
- **1-field vs multi-field `INPUT`:** In **1-field** `INPUT` dialogs, clicking `OK` inside `edit_field_str`/`edit_field_num` submits the dialog immediately; in **multi-field** `INPUT` dialogs, it advances to the next field and requires one final `confirm_dialog()`.
- **Clean exit & error capture:** Dismiss `WAIT(0)` with `Esc` (`0x1B`), exit loops cleanly via `exit_module_to_home()` (`Esc` -> option `2`), and capture runtime `Info (505, 597)` automatically on error (`run_error_info.png`; compile syntax errors jump cursor via `Esc` and save `check_error_line.png`).

## 4. Fast Testing Strategy
- Validate pure CAS/math expressions via batch Home `eval` (`tools\emu_driver.py eval "..." --out _emu_out\home_eval.png`) or a small companion PPL test runner (`<5s`), reserving multi-step GUI clicking strictly for `CHOOSE`/`INPUT`/`MSGBOX` UX smoke tests.
