# HP Prime G2 PPL & CLI Engineering Rules

## Exact Commands (Cross-Platform First)
- **Install (`Python >= 3.10`):** `pip install -e .` (or `pip install -e ".[emu]"` for emulator Pillow support)
- **Unified check (lint + parse + optional calls):** `hpprime check <file.ppl> [--call EXPR] [--json]`
- **Lint / Local PC BCD run:** `hpprime lint <file.ppl> [--json]`, `hpprime run <file.ppl> --call "MYFUNC(1)" [--no-bcd] [--json]`
- **Environment & USB check:** `hpprime doctor [--json]`
- **Full test suite (offline):** `python -m unittest discover -s tests -v`
- **Single test file:** `python -m unittest tests.<module> -v` (e.g., `python -m unittest tests.test_protocol_offline -v`)
- **USB deploy, eval, screen & backup:** `hpprime send <path> --lint --verify [--eval "<expr>"]`, `hpprime eval "<expr>"`, `hpprime screen --text`, `hpprime compare --ref-screen <a.png> --screen <b.png>`, `hpprime backup -o <file.zip>`, `hpprime restore <file.zip>`
- **MCP server (stdio):** `hpprime mcp`
- **Windows-only emulator & bootstrap:** `.\scripts\setup_env.ps1` (`-SkipEmulator` in headless/CI) and `.\.venv\Scripts\python.exe tools\emu_driver.py ... --json` (see `.agents/skills/hp-prime-ppl-dev/references/emu-automation.md`)

## Repository Map
- `hpprime/`: Core CLI (`cli.py`, `_cli_common.py`, `_cli_formats.py`, `_cli_remote.py`, `_utils.py`), MCP stdio server (`mcp_server.py`), USB HID V3 transport (`protocol.py`), typed object/appdir codecs (`files.py`, `hpprgm.py`, `appdir.py`, `numbers.py`, `crc.py`), safe backups (`backup.py`), 12-digit BCD interpreter (`bcd.py`, `interp.py`), USB `eval` (`eval_usb.py`), screen diffing & LCD text extraction (`compare.py`, `remote.py`, `screen_text.py`), diagnostics (`doctor.py`, `errors.py`), and static linter (`lint.py`).
- `tools/`: Windows `HPPrime.exe` automation with OCR (`emu_driver.py`) and USBPcap decoder (`decode_pcap.py`).
- `scripts/`: Windows venv/emulator bootstrap (`setup_env.ps1`) and `.agents/skills` -> `.claude/skills` mirror sync (`sync_skills.py`).
- `tests/`: Offline `unittest` regression suites (protocol wire vectors, BCD/interpreter, screen diff/OCR, JSON CLI, MCP server, agent-readiness).
- `docs/`: Protocol specification (`protocol.md`), PPL agent guide (`HP_PRIME_PPL_AGENT_GUIDE.md`), hardware reference, and quick reference (`llms.txt`).
- `.agents/skills/` & `.claude/skills/`: Progressive-disclosure `hp-prime-ppl-dev` skill and `references/` (`ppl-cas-rules.md`, `emu-automation.md`).

## CLI Output & Exit-Code Contract
- Pass `--json` on any command for clean single-JSON `stdout`, diagnostics/warnings on `stderr`, and zero ANSI escapes (also disabled automatically when non-TTY or `NO_COLOR` is set).
- **Exit codes:** `0` success, `1` general/runtime error, `2` lint/syntax/usage error, `3` USB device not found, `hidapi` missing, locked by Connectivity Kit, or in update/recovery mode (`PID=0x2541`).

## Non-Obvious Guardrails & Protected Boundaries
- **USB exclusivity:** Close **HP Connectivity Kit** before running USB commands; `doctor` flags recovery mode (`VID=0x03F0, PID=0x2541`).
- **Offline testability:** Every test in `tests/` must run offline without live calculator hardware, `hidapi`, or external network access (optional local `captures/*.pcap` tests must stay `@unittest.skipUnless`).
- **License & attribution:** Only adapt MIT-compatible code with attribution in `THIRD_PARTY_NOTICES.md`; never bundle proprietary HP firmware, ROMs, or fonts.
- **No doc bloat / keep skills synced:** Keep detailed PPL/CAS compiler rules and `HPPrime.exe` pixel coordinates in `.agents/skills/hp-prime-ppl-dev/references/`, and run `python scripts/sync_skills.py` after any skill edit (`--check` in tests).
