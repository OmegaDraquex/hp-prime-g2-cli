# Cross-Platform Support Plan: Windows, macOS & Linux (`hp-prime-g2-cli`)

## Goal Description

Make the **entire** `hp-prime-g2-cli` repository — USB HID CLI/library (`hpprime/`), environment bootstrap (`scripts/`), Virtual Calculator automation (`tools/emu_driver.py`), tests (`tests/`), and agent/user docs — work cleanly across **Windows**, **macOS**, and **Linux**:

- **USB HID CLI & library (`hpprime/`):** Harden interface selection (`usage_page == 0x0081`) so macOS IOKit and Linux `hidraw` reliably pick the right HID interface on composite builds.
- **Virtual Calculator automation (`tools/emu_driver.py`):** Refactor the monolithic Win32 implementation into a pluggable platform-backend package (`tools/emu_backends/`) with normalized skin coordinate scaling and a `calibrate` overlay command:
  - **Windows:** Existing verified Win32 backend (`HPPrime.exe` via `PrintWindow`, `PostMessageW`, `CF_UNICODETEXT` clipboard paste) — zero behavior regression.
  - **macOS:** Native `HP Prime.app` backend (`/Applications/HP Prime.app`, `~/Documents/Calculators/Prime`) using `pyobjc-framework-Quartz` (mouse/keyboard/window bounds), `screencapture -l <wid> -o -x`, `pbcopy`/`pbpaste`, and `Cmd+V` / `osascript` `Edit -> Paste`.
  - **Linux:** Wine + X11/Xvfb backend running the official Windows `HPPrime.exe` under Wine (since HP has **no maintained native Linux build** — only an abandoned 2019 v2.1 AppImage) using `xdotool`, `xclip`/`xsel`, and ImageMagick `import` (or `scrot`).
- **Bootstrap & Docs:** Add `scripts/setup_env.sh` for macOS/Linux alongside `scripts/setup_env.ps1`, add comprehensive offline unit tests covering all 3 backends, and update `README.md`, `AGENTS.md`, and `.agents/skills/hp-prime-ppl-dev/SKILL.md`.

```mermaid
flowchart TD
    CLI["tools/emu_driver.py (CLI + HPPrimeEmulator facade)"] --> GEO["tools/emu_backends/base.py (EmulatorBackend + SkinGeometry)"]
    GEO --> WIN["win32.py (HPPrime.exe via PrintWindow + PostMessageW)"]
    GEO --> MAC["macos.py (HP Prime.app via Quartz + screencapture + pbcopy)"]
    GEO --> LIN["linux.py (Wine HPPrime.exe via xdotool + xclip + import/Xvfb)"]
```

---

## Key Research Findings (macOS & Linux Reality)

1. **macOS has an official native Virtual Calculator (`/Applications/HP Prime.app`):**
   - Stores calculator files at `~/Documents/Calculators/Prime` (with fallback check for `~/Documents/HP Prime/Calculators/Prime`).
   - It is an Intel `.app` bundle (runs via **Rosetta 2** on Apple Silicon).
   - Unlike Windows `PrintWindow`/`PostMessageW` (which works invisibly in the background), macOS UI automation is **foreground-focused** and requires:
     1. **Accessibility** permission for your terminal/IDE (to post Quartz mouse/key events to `HP Prime.app`).
     2. **Screen Recording** permission (`screencapture -l <window_id>`).
     3. Window focus while sending keystrokes/clicks.
   - Retina `@2x` displays double screenshot pixel dimensions, and macOS puts `Edit -> Paste` in the system menu bar rather than inside the window — so hardcoded Windows pixel coordinates must be normalized via `SkinGeometry`.
2. **Linux has NO maintained native Virtual Calculator:**
   - HP never shipped a maintained modern Linux binary (only an abandoned 2019 v2.1 AppImage that breaks on modern distros).
   - The standard working setup on Linux is running the official Windows `HPPrime.exe` under **Wine** (which works both on X11/XWayland desktops and headlessly under **`Xvfb`** via `xvfb-run -a`).

---

## Open Decisions to Confirm Before Implementing

1. **macOS automation dependency:** Add `"pyobjc-framework-Quartz>=10.0; sys_platform == 'darwin'"` under `[project.optional-dependencies] emu` in `pyproject.toml` (lets macOS users run `pip install -e ".[emu]"` with zero extra Homebrew CLI tools like `cliclick`), vs shelling out to external tools.
2. **Linux emulator target:** Target **Wine + X11/Xvfb** (`xdotool`, `xclip`/`xsel`, ImageMagick `import` / `scrot`) for `HPPrime.exe` on Linux (while also allowing a direct `--exe` native binary if provided).

---

## Proposed Changes

### Component 1: Core USB HID Transport & Packaging

#### [MODIFY] `pyproject.toml`
- Add platform-conditional macOS Quartz dependency inside `[project.optional-dependencies] emu` so Windows and Linux installs remain lean while macOS automatically gets native Quartz bindings:
  ```toml
  [project.optional-dependencies]
  emu = [
      "pillow>=10.0",
      "pyobjc-framework-Quartz>=10.0; sys_platform == 'darwin'",
  ]
  ```

#### [MODIFY] `hpprime/protocol.py`
- Add `_select_hid_device(devices: Sequence[dict]) -> dict` helper (tested offline) that prefers `usage_page == 0x0081` (documented in `docs/protocol.md`) and falls back to `devices[0]` if the OS HID backend omits `usage_page` (common on some Linux `hidraw` builds).
- Use `_select_hid_device(devices)["path"]` inside `HPPrimeG2.open()`.

---

### Component 2: Pluggable Cross-Platform Emulator Backends (`tools/emu_backends/`)

#### [NEW] `tools/emu_backends/__init__.py`
- Exports `EmulatorBackend`, `SkinGeometry`, `select_backend(platform: str | None = None)`, and `default_paths_for_platform(platform: str | None = None)`.

#### [NEW] `tools/emu_backends/base.py`
- Defines semantic key names (`KEY_RETURN`, `KEY_ESCAPE`, `KEY_HOME`, `KEY_RIGHT`, `KEY_DOWN`, plus digits `"1"`..`"9"`) so higher-level workflows (`load_and_check`, `run_program`, `choose_menu_row`, `eval_home`) never touch Win32 `VK_*` codes directly.
- Defines `SkinGeometry` (default reference client size `654×1500`, window `676×1556`):
  - `scale_client_point(ref_x, ref_y, client_w, client_h) -> tuple[int, int]`
  - `scale_image_point(ref_x, ref_y, img_w, img_h) -> tuple[int, int]` (handles Retina `@2x` macOS captures and custom-scaled Wine windows cleanly)
  - `lcd_crop_box(img_w, img_h) -> tuple[int, int, int, int]`
  - `draw_calibration_overlay(img) -> PIL.Image.Image` (draws labeled crosshairs for `HOME`, `SHIFT`, `PROG_1`, `OK/RUN`, `EDIT`, `NEW`, `INFO`, `ESC`, `SHIFT_PX`, `ROW2_PX`, and LCD crop rectangle for visual verification on macOS/Linux).
- Defines `EmulatorBackend` abstract base class:
  - `platform_name`, `default_exe_path()`, `default_calc_dir()`
  - `launch(exe_path, startup_wait)`, `close()`
  - `capture_image() -> Image` (returns logical-orientation RGBA `PIL.Image`, normalized so pixel sampling works identically even on macOS Retina `@2x` displays)
  - `get_client_size() -> tuple[int, int]`
  - `click(ref_x, ref_y)`, `send_key(key)`, `send_text(text, delay)`, `paste_text(text) -> bool`

#### [NEW] `tools/emu_backends/win32.py`
- Extracts the exact verified Win32 implementation from `tools/emu_driver.py` (`_win32()`, `SetWindowPos`, `PrintWindow`, `PostMessageW`, `SendMessageW`, `WM_CHAR`, 64-bit `CF_UNICODETEXT` clipboard save/restore + `QWindowPopup` `Edit -> Paste`).
- Maps semantic keys (`KEY_RETURN` → `0x0D`, `KEY_ESCAPE` → `0x1B`, `KEY_HOME` → `0x24`, `KEY_RIGHT` → `0x27`, `KEY_DOWN` → `0x28`, `"1"`..`"9"` → `0x31`..`0x39`).
- Preserves exact `1:1` coordinates when running on default `676×1556` skin so Windows behavior is 100% unchanged.

#### [NEW] `tools/emu_backends/macos.py`
- **Default paths:**
  - `exe_path`: `/Applications/HP Prime.app` (resolving bundle executable via `Contents/MacOS/` binary or `open -W -n -a`, with clear `FileNotFoundError` telling user how to install).
  - `calc_dir`: detects `~/Documents/Calculators/Prime` (standard macOS HP Prime path) and falls back to `~/Documents/HP Prime/Calculators/Prime` if present.
- **Window discovery & capture:**
  - Uses `Quartz.CGWindowListCopyWindowInfo` filtered by owner PID / `"HP Prime"` owner name to find the main window ID (`kCGWindowNumber`) and logical bounds (`kCGWindowBounds`).
  - Captures cleanly via `screencapture -l <window_id> -o -x <tmp_png>`, loads with Pillow, and downscales Retina `@2x` backing pixels back to logical window size if `img.width == 2 * bounds_w` so pixel coordinates and `has_error_icon` match identically.
- **Input & Clipboard Paste:**
  - Focuses app via `NSRunningApplication` / `osascript` `tell application "HP Prime" to activate`.
  - Clicks at `(bounds_x + scaled_x, bounds_y + scaled_y)` via `Quartz.CGEventCreateMouseEvent` (`kCGEventLeftMouseDown` / `kCGEventLeftMouseUp`).
  - Sends macOS virtual keycodes (`Return=36`, `Escape=53`, `Home=115`, `Right=124`, `Down=125`, digits `1..9`) and Unicode strings via `Quartz.CGEventCreateKeyboardEvent` + `CGEventKeyboardSetUnicodeString`.
  - **Fast clipboard paste:** Saves original clipboard via `pbpaste`, writes text via `pbcopy`, triggers `Edit -> Paste` via `Cmd+V` (`kCGEventFlagMaskCommand` + keycode `9`) or `osascript` menu click, waits for LCD change, and restores original clipboard in `finally`.

#### [NEW] `tools/emu_backends/linux.py`
- **Default paths (Wine):**
  - Respects `WINEPREFIX` env var (default `~/.wine`).
  - `exe_path`: `<WINEPREFIX>/drive_c/Program Files/HP/HP Prime Virtual Calculator/HPPrime.exe` (also checks `Program Files (x86)`).
  - `calc_dir`: `<WINEPREFIX>/drive_c/users/<USER>/Documents/HP Prime/Calculators/Prime`.
  - Checks `shutil.which("wine")`, `xdotool`, `xclip`/`xsel`, and `import` (ImageMagick) or `scrot` upfront, raising a clear `RuntimeError` with the exact package install command (`apt`/`dnf`/`pacman`) if any tool is missing, plus checking `DISPLAY` (suggesting `xvfb-run -a` on headless Linux).
- **Window discovery, capture & input:**
  - Launches `wine <exe_path>` (or directly executes `exe_path` if it is a native Linux binary/AppImage rather than `.exe`).
  - Finds window ID via `xdotool search --sync --onlyvisible --name "HP Prime"` (or `--pid`), queries geometry via `xdotool getwindowgeometry --shell <wid>`, repositions to `(100, 0)` via `xdotool windowmove <wid> 100 0`.
  - Captures window via `import -window <wid> png:-` (ImageMagick) or `scrot` fallback.
  - Sends clicks (`xdotool mousemove --window <wid> <x> <y> click 1`), keys (`xdotool key --window <wid> Return/Escape/Down/Right/1..9`), and text (`xdotool type --window <wid> --delay <ms> -- <text>`).
  - **Fast clipboard paste:** Saves/restores clipboard via `xclip -o -selection clipboard` / `xclip -i -selection clipboard` (or `xsel`), clicks `Edit` menu (or sends `Ctrl+V`), waits for LCD change, and restores clipboard in `finally`.

#### [MODIFY] `tools/emu_driver.py`
- Keep **all** existing public constants, pure helper functions (`compact_ppl_lines`, `format_numeric_input`, `resolve_eval_out_path`, `is_shift_active_pixel`, `is_row_highlighted_pixel`, `has_error_icon`, `find_program_row_y`), and `HPPrimeEmulator` methods intact so existing scripts/tests keep working without any breaking changes.
- Delegate OS-specific operations in `HPPrimeEmulator` to `self._backend` (auto-selected via `select_backend()`, or injectable via `backend=...` for unit testing).
- Default `--exe` and `--calc-dir` dynamically to the active platform's defaults (`default_paths_for_platform()`).
- Add a new CLI subcommand **`calibrate`**:
  ```bash
  python tools/emu_driver.py calibrate --out _emu_out/calibrate.png
  ```
  which launches the emulator, saves both raw capture (`calibrate_raw.png`) and an annotated crosshair overlay (`calibrate.png`), and prints window dimensions + detected paths — making first-time macOS/Linux verification effortless.

---

### Component 3: Cross-Platform Bootstrap & Tests

#### [NEW] `scripts/setup_env.sh`
- Bash bootstrap script for **macOS and Linux** (supporting `--skip-emulator`):
  1. Verifies `python3 >= 3.10`.
  2. Creates `.venv`, upgrades `pip`, installs `-e ".[emu]"`.
  3. **macOS:** checks `/Applications/HP Prime.app` (prints `brew install --cask hp-prime` hint or HP download link if absent, and reminds about Accessibility / Screen Recording / Input Monitoring permissions).
  4. **Linux:** checks `/etc/udev/rules.d/99-hp-prime.rules` (prints exact `tee` + `udevadm` commands if missing), and unless `--skip-emulator`, checks `wine`, `xdotool`, `xclip`/`xsel`, `import`, and `HPPrime.exe` inside `$WINEPREFIX`.
  5. Runs `.venv/bin/python -m unittest discover -s tests -v`.

#### [NEW] `tests/test_emu_backends.py`
- Offline cross-platform regression tests (run on Windows, macOS, and Linux in CI without launching any GUI):
  - `select_backend()` dispatch for `"win32"`, `"darwin"`, `"linux"`, and unsupported platforms.
  - `default_paths_for_platform()` checks (`HPPrime.exe`, `/Applications/HP Prime.app`, `~/Documents/Calculators/Prime`, `$WINEPREFIX` override).
  - `SkinGeometry` coordinate scaling at `1x` (`676×1556`), Retina `2x`, and arbitrary resized dimensions + `draw_calibration_overlay` smoke test (when Pillow is installed).
  - Mocked `MacOSBackend` command construction (`screencapture -l`, `pbcopy`/`pbpaste`, Retina `@2x` downscaling, bundle executable discovery inside `.app/Contents/MacOS/`).
  - Mocked `LinuxWineBackend` command construction (`wine` vs native binary dispatch, `xdotool`, `xclip`, `import`, missing-tool error message clarity, `WINEPREFIX` path resolution).
  - Mocked `HPPrimeEmulator` end-to-end flow (`load_and_check`, `choose_menu_row`, `edit_field_num`, `eval_home`) against a fake in-memory `EmulatorBackend` verifying every method delegates cleanly without calling Win32.

#### [MODIFY] `tests/test_protocol_offline.py`
- Add unit tests for `_select_hid_device()` (prefers `usage_page == 0x0081`, falls back safely to `devices[0]` when `usage_page` is absent).

---

### Component 4: Documentation Updates

#### [MODIFY] `README.md`
- Update **Requirements**, **Zero-to-Testing Quickstart**, and **Installation** to document Windows (`scripts/setup_env.ps1`), macOS (`scripts/setup_env.sh` + `/Applications/HP Prime.app` + Accessibility/Screen Recording/Input Monitoring), and Linux (`scripts/setup_env.sh` + `udev` rule + Wine/X11/Xvfb for `HPPrime.exe`).
- Document `tools/emu_driver.py calibrate` for first-time macOS/Linux verification.
- Update Repository Structure table with `scripts/setup_env.sh`, `tools/emu_backends/`, and `tests/test_emu_backends.py`.

#### [MODIFY] `AGENTS.md` & `.agents/skills/hp-prime-ppl-dev/SKILL.md`
- Replace "Windows-only `emu_driver.py`" statements with accurate cross-platform backend guidance (Windows native, macOS `HP Prime.app` via Quartz, Linux `HPPrime.exe` via Wine + X11/Xvfb, and `calibrate` subcommand).

#### [MODIFY] `.github/workflows/ci.yml` *(if present locally)*
- Add `bash -n scripts/setup_env.sh` syntax check on Linux/macOS jobs.

---

## Verification Plan

### Automated Tests (Run Locally on Windows)
```powershell
Set-Location C:\Users\MonsterPC\301final\hp-prime-g2-cli
.\.venv\Scripts\python.exe -m pip install -e ".[emu]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools\test_ppl_syntax.py examples\clitest.ppl
.\.venv\Scripts\python.exe tools\test_ppl_syntax.py examples\clitest_big.ppl
```
- All offline unit tests (protocol, PPL syntax, `emu_driver` helpers, and all 3 mocked platform backends in `tests/test_emu_backends.py`) must pass with `0` failures.
- Verify `scripts/setup_env.sh` syntax via `bash -n` (if Git Bash is available on `PATH`).

### Live Windows Emulator Regression Test
```powershell
.\.venv\Scripts\python.exe tools\emu_driver.py calibrate --out _emu_out\calibrate.png
.\.venv\Scripts\python.exe tools\emu_driver.py load examples\clitest.ppl --name CLITEST --fresh --out _emu_out
.\.venv\Scripts\python.exe tools\emu_driver.py eval "1+1" --out _emu_out\home_eval.png
```
- Visually inspect `_emu_out\calibrate.png` (confirm crosshairs land accurately on `HOME`, `SHIFT`, `1/Program`, `OK`, `EDIT`, `NEW`, `INFO`, `ESC`, and LCD crop box), `_emu_out\check.png` (`No errors in the program`), and `_emu_out\home_eval.png` (`2`), then remove `_emu_out\` before committing.

### Manual Verification (Later on Real Mac / Linux Hardware)
- **On macOS:** Run `./scripts/setup_env.sh`, grant Terminal Accessibility + Screen Recording permissions, and run `.venv/bin/python tools/emu_driver.py calibrate --out _emu_out/calibrate.png` to verify button crosshairs on `HP Prime.app`, followed by `load examples/clitest.ppl --name CLITEST --fresh`.
- **On Linux:** Run `./scripts/setup_env.sh`, install `HPPrime.exe` into Wine, and run `.venv/bin/python tools/emu_driver.py calibrate --out _emu_out/calibrate.png` (or under `xvfb-run -a`) to verify Wine window capture and clicks.
