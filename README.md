# hpprime — HP Prime G2 USB HID CLI & MCP Server

[![CI](https://github.com/OmegaDraquex/hp-prime-g2-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/OmegaDraquex/hp-prime-g2-cli/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/hp-prime-g2-cli)](https://pypi.org/project/hp-prime-g2-cli/)
[![Release](https://img.shields.io/github/v/release/OmegaDraquex/hp-prime-g2-cli)](https://github.com/OmegaDraquex/hp-prime-g2-cli/releases)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.12%20%7C%203.13-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Cross-platform CLI, Python library, 12-digit BCD PPL runner/linter, and zero-dependency **stdio MCP server** for the **HP Prime G2** (`VID=0x03F0`, `PID=0x2441`) over **USB HID Protocol V3**—no **HP Connectivity Kit** required.

<p align="center"><img src="docs/demo.webp" alt="hpprime CLI check, lint, and 12-digit BCD runner terminal demo" width="720" /></p>

Works on **Windows, Linux, and macOS** via `hidapi` for USB transfers, and runs completely offline (without `hidapi`) for linting, local 12-digit BCD execution, binary container tooling, and RGB565 screen diffing.

---

## Quickstart (macOS / Linux / Windows)

```bash
# 1. Lint, parse-check, and run locally on the 12-digit BCD interpreter
hpprime check examples/clitest_big.ppl --call "CLITEST_BIG()"

# 2. Flash to a connected HP Prime G2, verify via 0xF9 read-back, and eval on hardware
hpprime send examples/clitest_big.ppl --name CLITEST_BIG --lint --verify --eval "CLITEST_BIG()"

# 3. Back up programs, apps, matrices, lists, and notes to a SHA-256 verified ZIP
hpprime backup -o g2_backup.zip
```

Example output from `hpprime check`:

```text
CLITEST_BIG() -> 55.0
Checked 1 file(s): 0 error(s), 0 warning(s).
```

> [!NOTE]
> **Firmware & OS Compatibility:** Verified on physical HP Prime G2 firmware **`V2.060.650` (build `15751`)** on Windows. Testing on build `15515`, other G2 builds, Linux (`udev`), and macOS (`Input Monitoring`)? Please share your `hpprime doctor --json` / `hpprime info --json` output on the [Firmware & OS Compatibility Matrix (#1)](https://github.com/OmegaDraquex/hp-prime-g2-cli/issues/1).

---

## Installation

### Recommended (`pipx` / `uvx` / `pip`)

```bash
pipx install hp-prime-g2-cli
# or run without installing:
uvx --from hp-prime-g2-cli hpprime --help
# or install with pip:
pip install hp-prime-g2-cli
```

### From Source (Development / Optional `[emu]` Extra)

```bash
git clone https://github.com/OmegaDraquex/hp-prime-g2-cli.git
cd hp-prime-g2-cli

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .        # add ".[emu]" on Windows for Pillow/emu_driver.py
```

On Windows PowerShell, use `python -m venv .venv` and `.\.venv\Scripts\python.exe -m pip install -e ".[emu]"`.

### Linux & macOS USB HID Permissions

- **Linux (`udev` rule):** Non-root users typically need `hidraw` access for `VID=03f0` / `PID=2441`. Create `/etc/udev/rules.d/99-hp-prime.rules`:
  ```udev
  SUBSYSTEM=="hidraw", ATTRS{idVendor}=="03f0", ATTRS{idProduct}=="2441", MODE="0666"
  ```
  Reload rules and replug the calculator:
  ```bash
  sudo udevadm control --reload-rules && sudo udevadm trigger
  ```
- **macOS (`Input Monitoring`):** Grant **Input Monitoring** permission to your terminal or IDE under **System Settings → Privacy & Security → Input Monitoring**.

> [!IMPORTANT]
> Close **HP Connectivity Kit** before running USB commands. Exclusive HID handles are not shared cleanly across processes, and concurrent access will drop packets.

---

## Features

- **Direct USB HID Protocol V3 (`0xFA`/`0xEC`/`0xFD`/`0xF7`/`0xF9`/`0xEB`):** 1024-byte HID interrupt framing, multi-chunk transfers (> 1,015 bytes), `0xFE 0x01` ACKs (tolerating stray ACKs between chunks), `0xFE 0x01 0xFF` heartbeat filtering, CRC-16/XMODEM checksums, and recovery-mode (`PID=0x2541`) detection.
- **Safe transfers & full backups (`hpprime send --verify`, `hpprime backup`/`restore`):** Automatic pre-overwrite local backups (`backup.py`), `0xF9` read-back CRC/source verification, and SHA-256 verified full-calculator ZIP backup/restore archives.
- **Extended `0xF7` object support (`0x00..0x0B`):** Send, pull, list, and delete PPL programs, `.hpapp`/`.hpappdir` apps, `.hpmat` matrices, `.hplist` lists, and `.hpnote` notes.
- **Closed-loop hardware evaluation (`hpprime eval`, `hpprime send --eval`):** Runs expressions on a connected G2 via `HPQEVAL` + scratch matrix `M0..M9` nonce polling, returning typed results—and automatically captures LCD OCR text on timeout.
- **Remote control & deterministic LCD OCR (`hpprime screen --text`, `press`, `type`):** Capture the `320x240` LCD as an 8-bit RGB PNG, extract text/softkeys/Syntax Error dialogs with a clean-room 5×7 bitmap matcher, press keys (`0..50`), and type ASCII letters/digits over `0xEC`.
- **12-digit BCD PPL engine & static analyzer (`hpprime check`, `lint`, `run`, `compare`):** Models HP Prime Home/PPL reals using `Decimal(prec=12, Emin=-499, Emax=499)`, checks firmware-specific PPL/CAS/UI rules (multi-line & string-literal aware), generates `HPKCMP` harnesses, and performs `320x240` RGB565 pixel diffing.
- **Binary containers offline (`hpprime prgm`, `app`, `matrix`):** Read/write/verify `.hpprgm` TLV containers, build/check `.hpappdir` Python or PPL app folders, convert CSV ↔ `.hpmat` (8-byte BCD floats), and inspect compiled `.hpprgm` symbol blocks.
- **Agent-ready CLI & built-in MCP server (`hpprime mcp`):** Consistent `--json` output, standardized exit codes `0..3`, lazy `hidapi` loading (all offline commands work without USB drivers), and a zero-dependency JSON-RPC 2.0 stdio MCP server.

---

## CLI Usage

Every command accepts `--json` for single-object JSON output on `stdout` (diagnostics on `stderr`, ANSI colors auto-disabled when non-TTY or `NO_COLOR` is set).

**Exit codes:** `0` success · `1` general/runtime error · `2` lint/syntax/usage error · `3` USB device not found, `hidapi` missing, locked by Connectivity Kit, or in update/recovery mode (`PID=0x2541`).

### Unified Check, Lint & Local 12-Digit BCD Runner

```bash
# Single call: static lint + AST parse + optional BCD interpreter calls
hpprime check examples/clitest_big.ppl --call "CLITEST_BIG()" --json

# Standalone lint (omits warning strings when errors > 0 unless --all-warnings is passed)
hpprime lint examples/clitest.ppl examples/clitest_big.ppl

# Local PC interpreter (12-digit BCD by default; --no-bcd uses IEEE-754 float)
hpprime run examples/clitest_big.ppl --call "CLITEST_BIG()"
```

### Diagnostics, Info & Object Management

```bash
# Check Python >= 3.10, templates, hidapi, USB G2 status, and optional emulator
hpprime doctor

# Query hardware/firmware/build/serial via 0xFA without altering device state
hpprime info

# List PPL programs (or all stored objects with --all)
hpprime list
hpprime list --all

# Send a program, .hpappdir, .hpmat, .hplist, or note
hpprime send examples/clitest.ppl --name CLITEST --lint --verify
hpprime send examples/clitest_big.ppl --name CLITEST_BIG --lint --verify --eval "CLITEST_BIG()"
hpprime send examples/clitest_big.ppl --name CLITEST_BIG --compress --verify   # or --no-compress
hpprime send MYAPP.hpappdir --verify

# Pull (case-sensitive name match) or delete via 0xEB
hpprime pull CLITEST -o clitest_backup.ppl
hpprime pull MYAPP --type app -o pulled_apps/
hpprime delete CLITEST --verify
```

Key `send` options: `--name NAME`, `--type TYPE`, `--compress/--no-compress`, `--verify`, `--lint`, `--backup/--no-backup` (default: enabled), `--backup-dir DIR`, `--eval EXPR`, `--eval-mat 0..9`, `--eval-timeout SEC`.

### Closed-Loop Hardware `eval` & Full Backups

```bash
# Evaluate an expression directly on a connected HP Prime G2
hpprime eval "1/3*3" --json

# Full SHA-256 verified ZIP backup & selective restore
hpprime backup -o g2_backup.zip
hpprime restore g2_backup.zip --dry-run
hpprime restore g2_backup.zip --name CLITEST
```

### USB Remote Control, LCD OCR & Comparison

```bash
# Capture LCD as 8-bit RGB PNG and extract text/softkeys/Syntax Error dialog
hpprime screen -o now.png --text --json
hpprime screen --from-file now.png --text --json   # offline PNG inspection

# Press keys (0..50) or type ASCII text
hpprime press --list
hpprime press 2 + 2 enter
hpprime type CLITEST --enter

# Differential HPKCMP harness or 320x240 RGB565 screen diffing
hpprime compare myprog.ppl --call "F(2)" --generate-harness -o HPKCMP.ppl
hpprime compare myprog.ppl --call "F(2)" --mat-file M9.hpmat
hpprime compare --ref-screen expected.png --screen actual.png --diff-out diff.png
```

### Offline Binary Formats (`prgm`, `app`, `matrix`)

```bash
hpprime prgm write examples/clitest.ppl -o clitest.hpprgm
hpprime prgm read clitest.hpprgm
hpprime prgm verify clitest.hpprgm

hpprime app build MYAPP src/main.py
hpprime app build MYPPLAPP examples/clitest.ppl --ppl
hpprime app check MYPPLAPP.hpappdir examples/clitest.ppl

hpprime matrix write data.csv -o M1.hpmat
hpprime matrix read M1.hpmat
hpprime matrix nums prog_from_calc.hpprgm
```

---

## Built-in MCP Server (`hpprime mcp`)

`hpprime` ships a zero-dependency **stdio JSON-RPC 2.0 MCP server** with **direct USB HID Protocol V3**—no HP Connectivity Kit required, closed-loop hardware `eval`, and deterministic LCD OCR enabled by default (`extract_text=True`).

Exposed tools (8): `check`, `lint`, `run`, `send` (with optional `eval`), `pull`, `list`, `eval`, `screen`.

Add to your MCP client configuration:

```json
{
  "mcpServers": {
    "hpprime": {
      "command": "hpprime",
      "args": ["mcp"]
    }
  }
}
```

*(Or use `"command": "uvx", "args": ["--from", "hp-prime-g2-cli", "hpprime", "mcp"]` to run without a global install.)*

---

## Windows Virtual Calculator (`HPPrime.exe`) Automation

On Windows, the repo also includes a headless driver for the official **HP Prime Virtual Calculator (`HPPrime.exe`)** with deterministic LCD OCR JSON output (`--json`):

```powershell
# Bootstrap .venv, install hpprime[emu] + HP Prime Virtual Calculator (winget), and run tests
.\scripts\setup_env.ps1          # pass -SkipEmulator in headless/CI environments

# Check + load (~1s clipboard paste) + run + Home CAS probe with OCR JSON
.\.venv\Scripts\python.exe tools\emu_driver.py load examples\clitest.ppl --name CLITEST --fresh --out _emu_out --json
.\.venv\Scripts\python.exe tools\emu_driver.py run CLITEST --out _emu_out --json
.\.venv\Scripts\python.exe tools\emu_driver.py eval "CAS.int(CAS(\"12*x^2*(1-x)\"),CAS.x,0,1)" --out _emu_out\home_eval.png --json
```

See [.agents/skills/hp-prime-ppl-dev/references/emu-automation.md](.agents/skills/hp-prime-ppl-dev/references/emu-automation.md) for UI coordinates, mailbox `install`/`pull-mat` helpers, and firmware 2.4.2 automation quirks.

---

## Python Library API

```python
from hpprime.protocol import HPPrimeG2
from hpprime.files import TYPE_PROGRAM, decode_ppl_source

with HPPrimeG2() as calc:
    info = calc.connect()
    print(f"Connected to {info.firmware_version} (build {info.build_number})")

    calc.send_ppl(
        "HELLO",
        'EXPORT HELLO()\nBEGIN\n  MSGBOX("Hello from Python!");\nEND;\n',
    )

    for obj in calc.list_objects():
        if obj.file_type == TYPE_PROGRAM and obj.name == "HELLO":
            print(decode_ppl_source(obj))
```

---

## Repository Structure

| Path | Purpose |
|---|---|
| [pyproject.toml](pyproject.toml) | Package metadata and `hpprime` CLI script entrypoint |
| [LICENSE](LICENSE) | MIT license |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | Third-party MIT attributions (`hp-prime-kit`, `hp-prime-emulator`, `PrimeDev`) |
| [hpprime/protocol.py](hpprime/protocol.py) | `HPPrimeG2` USB HID V3 transport, lazy `hidapi` loading, chunking, ACKs, handshake, and legacy `0xFC`/`0xEC` remote framing |
| [hpprime/files.py](hpprime/files.py) | `0xF7`/`0xEB` object codecs (`0x00..0x0B`), `.hpapp`/`.hpappdir` section parser & safe writer |
| [hpprime/crc.py](hpprime/crc.py) | `crc16_xmodem`, `compute_v3_object_crc`, `compute_f7_crc`, and `verify_f7_raw` |
| [hpprime/errors.py](hpprime/errors.py) | Exit codes (`0..3`) and `USBDeviceError` hierarchy (`USBHIDMissingError`, `USBUpdateModeError`, etc.) |
| [hpprime/backup.py](hpprime/backup.py) | Pre-overwrite backups and SHA-256 verified full-calculator `.zip` backup/restore |
| [hpprime/eval_usb.py](hpprime/eval_usb.py) | Closed-loop hardware `eval` via `HPQEVAL` + `M0..M9` nonce polling and timeout OCR |
| [hpprime/remote.py](hpprime/remote.py) | Key map (`0..50`), text-to-key sequence builder, and 16-bit-to-RGB PNG conversion |
| [hpprime/screen_text.py](hpprime/screen_text.py) | Clean-room 5×7 bitmap matcher for LCD text, softkeys, and Syntax Error dialogs |
| [hpprime/hpprgm.py](hpprime/hpprgm.py) | `.hpprgm` TLV container reader/writer and default template loader |
| [hpprime/numbers.py](hpprime/numbers.py) | 8-byte HP Prime BCD float codec, `.hpmat` reader/writer, and compiled symbol parser |
| [hpprime/appdir.py](hpprime/appdir.py) | `.hpappdir` app builder/checker and Prime MicroPython static checks |
| [hpprime/bcd.py](hpprime/bcd.py) | 12-digit BCD `Decimal` (`Emin=-499`, `Emax=499`) math engine |
| [hpprime/interp.py](hpprime/interp.py) | Zero-dependency PC-side HP PPL interpreter with Pratt parser & BCD parity |
| [hpprime/compare.py](hpprime/compare.py) | `HPKCMP` harness generator, `.hpmat` comparator, and `320x240` RGB565 pixel diffing |
| [hpprime/lint.py](hpprime/lint.py) | Multi-line and string-literal aware G2 PPL/CAS/UI static linter |
| [hpprime/doctor.py](hpprime/doctor.py) | Environment, template, `hidapi`, USB G2, and emulator diagnostics |
| [hpprime/mcp_server.py](hpprime/mcp_server.py) | Zero-dependency stdio JSON-RPC 2.0 MCP server (8 tools) |
| [hpprime/cli.py](hpprime/cli.py) | Main Click CLI (`_cli_common.py`, `_cli_formats.py`, `_cli_remote.py`, `_utils.py`) |
| [hpprime/templates/](hpprime/templates/) | Binary `.hpprgm` and `.hpappdir` templates bundled as package data |
| [tools/emu_driver.py](tools/emu_driver.py) | Headless Windows `HPPrime.exe` automation CLI with LCD OCR `--json` output |
| [tools/decode_pcap.py](tools/decode_pcap.py) | Standalone USBPcap HID interrupt parser and `zlib` inspector |
| [scripts/setup_env.ps1](scripts/setup_env.ps1) | Windows bootstrap script (`.venv`, `hpprime[emu]`, `HP.PrimeVirtualCalculator`) |
| [scripts/sync_skills.py](scripts/sync_skills.py) | Mirror sync and check for `.agents/skills/` → `.claude/skills/` |
| [docs/](docs/) | Protocol spec (`protocol.md`), PPL agent guide, hardware guide, `llms.txt` |
| [AGENTS.md](AGENTS.md) / [.agents/skills/](.agents/skills/) | Coding-agent rules and progressive-disclosure `hp-prime-ppl-dev` skill |
| [tests/](tests/) | 11 offline `unittest` suites (protocol, formats, BCD/interp, eval, lint, CLI JSON, MCP, OCR/diff, backups, agent readiness) |
| [examples/](examples/) | Sample PPL programs (`clitest.ppl`, `clitest_big.ppl`) |

---

## Protocol Overview

The full wire specification is documented in [docs/protocol.md](docs/protocol.md). Key findings from USBPcap analysis:

1. **HID Reports:** Interrupt OUT (`0x02`) and IN (`0x81`) use fixed **1024-byte** reports with no Report ID byte on the USB wire. Across Windows, Linux, and macOS via `hidapi`, `write()` expects a leading `0x00` Report ID byte (1025 bytes passed to `hid.device.write()`), which the OS/HID layer strips before transmitting.
2. **Handshake:** `0xFA` (device info) → `0xEC` (transport reset, `host_seq = 0`) → `0xFD` (`fd 01 00 00 00 01 03`, repeated once if needed until calculator replies `fd 03 ...`).
3. **V3 Framing:**
   - First chunk (`0x01`): `01 <seq:u32le> <msg_len:u32le> <payload[:1015]>`
   - Continuation chunks (`0x02..0xFD`): `<chunk_id:u8> <payload[off:off+1023]>`
   - Transport ACKs (`0xFE 0x01`) include `<num_chunks:u16le>`, `<capacity:u32le>`, `<acked_seq:u32le>`, and `<last_own_seq:u32le>`. Unsolicited `0xFE 0x01 0xFF` keepalive heartbeats arrive roughly every 500 ms and are ignored during reads.
4. **`0xF7` Program Format & CRC-16:**
   - Uncompressed `raw`: `<type=0x06:u8> <name_len_bytes:u8> <crc16:u16le> <name_utf16le> <source_utf16le> 00 00`
   - Outer wire frame: `f7 03 <payload_len:u32be> <raw>` (or `<u32le len(raw)> + zlib.compress(raw, level=1)` when compressed)
   - Checksum: **CRC-16/XMODEM** (`poly=0x1021`, `init=0x0000`, `xorout=0x0000`) computed over:
     ```python
     b"\xf7\x03" + struct.pack(">I", len(raw)) + raw[:2] + b"\x00\x00" + raw[4:]
     ```

---

## Extending to New Object Types

`hpprime` already implements encoding and decoding for PPL programs (`0x06`), apps (`.hpapp`/`.hpappdir`, `0x02`), lists (`0x03`), matrices (`0x04`), and notes (`0x05`), and inspects all `0xF7` types (`0x00..0x0B`). To reverse-engineer an additional firmware object type:

1. Capture a USBPcap trace of **HP Connectivity Kit** sending two minimal examples differing by one character:
   ```powershell
   & "C:\Program Files\USBPcap\USBPcapCMD.exe" -d \\.\USBPcap1 -o captures\my_type.pcap --devices <addr> --inject-descriptors
   ```
2. Dissect the capture with [tools/decode_pcap.py](tools/decode_pcap.py):
   ```bash
   python tools/decode_pcap.py captures/my_type.pcap
   ```
3. Add an encoder in [hpprime/files.py](hpprime/files.py) and a byte-for-byte wire vector test in [tests/test_protocol_offline.py](tests/test_protocol_offline.py).

---

## Running Tests

All 11 test suites run offline without live calculator hardware or `hidapi` (optional local `captures/*.pcap` tests skip automatically when absent):

```bash
python -m unittest discover -s tests -v
```

---

## Troubleshooting

- **`Unable to open HP Prime G2 HID device`:**
  - **Windows:** Close **HP Connectivity Kit** (and any background updater holding the HID handle) and unplug/replug if needed.
  - **Linux:** Ensure no other process is claiming the device and add the `/etc/udev/rules.d/99-hp-prime.rules` rule from [Linux & macOS USB HID Permissions](#linux--macos-usb-hid-permissions).
  - **macOS:** Close **HP Connectivity Kit** and grant **Input Monitoring** permission to your terminal/IDE in System Settings → Privacy & Security → Input Monitoring.
- **`HP Prime G2 (VID=0x03F0, PID=0x2441) not found`:** Confirm the calculator is powered on and awake; older G1 hardware revisions use different PIDs (`0x0441` / `0x1541`) and 64-byte packet framing, which this tool does not target.
- **Recovery / update mode (`PID=0x2541`):** `hpprime doctor` flags recovery mode explicitly; reboot the calculator into normal OS mode or complete recovery in HP Connectivity Kit.
- **Case-sensitive `pull`:** `hpprime send myprog.ppl` creates `myprog` on the calculator unless `--name MYPROG` is passed, and `hpprime pull` matches the exact name shown in `hpprime list`.

---

## License

MIT — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

*Unofficial community project — not affiliated with, endorsed by, or supported by HP Inc. HP and HP Prime are trademarks of HP Inc.*
