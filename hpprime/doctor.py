"""Environment, template, and USB HID diagnostics for hpprime."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
import os
from pathlib import Path
import sys

from hpprime import __version__, appdir, hpprgm


@dataclass(slots=True)
class CheckResult:
    """Single environment diagnostic result."""

    name: str
    status: str  # "OK", "WARN", or "FAIL"
    detail: str


def _check_templates() -> CheckResult:
    try:
        tpl_len = len(hpprgm.default_template_bytes())
        app_files = ("blank.hpapp", "python.hpapp", "note.hpappnote", "program.hpappprgm")
        app_root = resources.files("hpprime") / "templates" / "app"
        missing = [f for f in app_files if not (app_root / f).is_file()]
        if missing:
            return CheckResult(
                "Templates", "FAIL", f"Missing app template(s): {', '.join(missing)}"
            )
        return CheckResult(
            "Templates",
            "OK",
            f"code.hpprgm ({tpl_len} B) and {len(app_files)} app templates present",
        )
    except Exception as exc:
        return CheckResult("Templates", "FAIL", str(exc))


def _check_usb(check_usb: bool) -> tuple[list[CheckResult], str]:
    results: list[CheckResult] = []
    try:
        import hid  # noqa: PLC0415
    except ImportError as exc:
        results.append(CheckResult("hidapi", "FAIL", f"Cannot import hid: {exc}"))
        return results, "error"

    results.append(CheckResult("hidapi", "OK", "hid module loaded"))
    if not check_usb:
        return results, "skipped"

    from hpprime.protocol import HPPrimeG2, _hid_open_hint  # noqa: PLC0415

    devices = hid.enumerate(HPPrimeG2.VID, HPPrimeG2.PID)
    if not devices:
        update_devices = hid.enumerate(HPPrimeG2.VID, HPPrimeG2.PID_UPDATE)
        if update_devices:
            results.append(
                CheckResult(
                    "HP Prime G2 USB",
                    "WARN",
                    f"Connected in firmware-update/recovery mode (VID=0x{HPPrimeG2.VID:04X}, "
                    f"PID=0x{HPPrimeG2.PID_UPDATE:04X}); normal OS mode "
                    f"(PID=0x{HPPrimeG2.PID:04X}) required. Reboot calculator or complete update "
                    "in HP Connectivity Kit.",
                )
            )
            return results, "update"

        results.append(
            CheckResult(
                "HP Prime G2 USB",
                "WARN",
                f"Not connected (VID=0x{HPPrimeG2.VID:04X}, PID=0x{HPPrimeG2.PID:04X}); "
                "plug in USB cable and wake calculator",
            )
        )
        return results, "none"

    try:
        with HPPrimeG2() as calc:
            info = calc.get_info()
        results.append(
            CheckResult(
                "HP Prime G2 USB",
                "OK",
                f"Connected: {info.firmware_version} (build {info.build_number}, "
                f"proto v{info.protocol_version})",
            )
        )
        return results, "os"
    except Exception as exc:
        results.append(
            CheckResult(
                "HP Prime G2 USB",
                "WARN",
                f"Device found but could not probe ({exc}). {_hid_open_hint()}",
            )
        )
        return results, "locked"


def _check_windows_emulator() -> CheckResult | None:
    if not sys.platform.startswith("win"):
        return None
    exe_env = os.environ.get("HPPRIME_EMU_EXE")
    exe_candidates = [
        Path(exe_env) if exe_env else None,
        Path(r"C:\Program Files\HP\HP Prime Virtual Calculator\HPPrime.exe"),
        Path(r"C:\Program Files (x86)\HP\HP Prime Virtual Calculator\HPPrime.exe"),
    ]
    found_exe = next((p for p in exe_candidates if p and p.is_file()), None)

    calc_env = os.environ.get("HPPRIME_EMU_ROOT")
    calc_dir = (
        Path(calc_env)
        if calc_env
        else Path.home() / "Documents" / "HP Prime" / "Calculators"
    )
    has_calc_dir = calc_dir.is_dir()

    try:
        import PIL  # noqa: F401, PLC0415

        has_pil = True
    except ImportError:
        has_pil = False

    if found_exe and has_calc_dir and has_pil:
        return CheckResult(
            "Virtual Calculator (optional)",
            "OK",
            f"HPPrime.exe, {calc_dir}, and pillow available",
        )
    missing = []
    if not found_exe:
        missing.append("HPPrime.exe")
    if not has_calc_dir:
        missing.append(str(calc_dir))
    if not has_pil:
        missing.append("pillow (pip install -e .[emu])")
    return CheckResult(
        "Virtual Calculator (optional)",
        "WARN",
        f"Optional emulator automation incomplete: missing {', '.join(missing)}",
    )


def _run_checks_with_usb_mode(*, check_usb: bool = True) -> tuple[list[CheckResult], str]:
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_status = "OK" if sys.version_info >= (3, 10) else "FAIL"
    results: list[CheckResult] = [
        CheckResult("Python", py_status, f"{py_ver} (hpprime {__version__})"),
        _check_templates(),
    ]
    usb_results, usb_mode = _check_usb(check_usb=check_usb)
    results.extend(usb_results)
    emu = _check_windows_emulator()
    if emu is not None:
        results.append(emu)
    # Touch appdir so packaging sanity is verified too
    _ = appdir.DESCRIPTORS
    return results, usb_mode


def run_checks(*, check_usb: bool = True) -> list[CheckResult]:
    """Run all environment and USB diagnostics."""
    results, _ = _run_checks_with_usb_mode(check_usb=check_usb)
    return results


def run_checks_structured(*, check_usb: bool = True) -> dict[str, object]:
    """Return structured diagnostic results including ``usb_mode`` for JSON output."""
    results, usb_mode = _run_checks_with_usb_mode(check_usb=check_usb)
    has_failure = any(r.status == "FAIL" for r in results)
    return {
        "checks": [
            {"name": r.name, "status": r.status, "detail": r.detail}
            for r in results
        ],
        "has_failure": has_failure,
        "usb_mode": usb_mode,
    }


def format_report(results: list[CheckResult]) -> tuple[str, bool]:
    """Format diagnostic results -> ``(text, has_failure)``."""
    width = max(len(r.name) for r in results)
    lines = [f"[{r.status:<4}] {r.name:<{width}}  {r.detail}" for r in results]
    has_failure = any(r.status == "FAIL" for r in results)
    return "\n".join(lines), has_failure
