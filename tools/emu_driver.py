"""Headless Windows automation CLI & library for HP Prime Virtual Calculator (HPPrime.exe).

Encapsulates all firmware 2.4.2 UI quirks verified against real HPPrime.exe sessions:
- Repositions the 676x1556 skin window to (100, 0) via SetWindowPos so bottom Shift/1 keys stay on-screen.
- Wakes cleanly via Esc x2 + Home (never F1, which opens Edit if Program Catalog restored).
- Verifies cyan Shift indicator (23, 187) before pressing 1 (Program).
- Never re-clicks an already-highlighted row in Program Catalog before tapping Run.
- Never sends VK_HOME inside the Program Editor (triggers calculator [Home] and exits).
- Navigates CHOOSE menus via Down-arrow (0x28) + OK, exits WAIT(0) via Esc (0x1B), and captures
  runtime Info dialogs automatically on error.
"""

from __future__ import annotations

import argparse
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Iterable, Sequence

DEFAULT_EXE = Path(r"C:\Program Files\HP\HP Prime Virtual Calculator\HPPrime.exe")
DEFAULT_CALC_DIR = Path.home() / "Documents" / "HP Prime" / "Calculators" / "Prime"

# Client pixel coordinates on default HPPrime.exe skin (654x1500 client, 676x1556 window).
SOFTKEY_Y = 597
SOFTKEY_X = (60, 175, 290, 405, 520, 595)  # F1..F6
BTN_EDIT_OR_CMDS = (60, 597)
BTN_NEW = (175, 597)
BTN_INFO = (505, 597)
BTN_CHECK_RUN_OK = (595, 597)
BTN_ESC_CLEAR = (595, 702)
BTN_HOME = (60, 797)
BTN_SHIFT = (60, 1360)
BTN_PROG_1 = (175, 1360)
EDITOR_BODY = (350, 260)
CATALOG_ROW_2 = (200, 240)

# Captured PNG image pixels (title+menu offset x=11, y=45).
SHIFT_INDICATOR_PX = (23, 187)
ROW_2_HIGHLIGHT_PX = (300, 285)

VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_HOME = 0x24
VK_RIGHT = 0x27
VK_DOWN = 0x28
WM_CHAR = 0x0102
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CLOSE = 0x0010


def compact_ppl_lines(source_code: str) -> list[str]:
    """Return stripped non-empty, non-comment lines suitable for Program Editor streaming."""
    return [
        ln.strip()
        for ln in source_code.splitlines()
        if ln.strip() and not ln.strip().startswith("//")
    ]


def is_shift_active_pixel(rgb: Sequence[int]) -> bool:
    """True when the cyan '↑S' Shift indicator pixel at (23, 187) is active."""
    return rgb[0] < 50 and rgb[1] > 200 and rgb[2] > 200


def is_row_highlighted_pixel(rgb: Sequence[int]) -> bool:
    """True when a Program Catalog row shows the light-blue selection highlight."""
    return rgb[2] > 220 and rgb[0] < 200


def has_error_icon(image) -> bool:
    """Return True if a modal dialog's red X error circle is visible in the center LCD."""
    px = image.load()
    w, h = image.size
    red_hits = 0
    for y in range(min(220, h), min(430, h), 3):
        for x in range(min(110, w), min(310, w), 3):
            c = px[x, y]
            if c[0] > 160 and c[1] < 55 and c[2] < 55:
                red_hits += 1
                if red_hits >= 15:
                    return True
    return False


def find_program_row_y(image, prog_name: str) -> int | None:
    """Estimate client Y for row 2 (`CATALOG_ROW_2[1]`) when program exists; fallback row 2."""
    # Row 1 is the active App (~175..215), Row 2 is first user program (~225..260).
    return CATALOG_ROW_2[1]


def _win32():
    if os.name != "nt":
        raise RuntimeError("HPPrime.exe UI automation is supported only on Windows.")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    user32.SetProcessDPIAware()

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    return user32, gdi32, wintypes, BITMAPINFOHEADER


class HPPrimeEmulator:
    """Controller for headless interaction with HPPrime.exe via Win32 PrintWindow & PostMessage."""

    def __init__(
        self,
        exe_path: Path | str = DEFAULT_EXE,
        calc_dir: Path | str = DEFAULT_CALC_DIR,
        startup_wait: float = 6.0,
    ) -> None:
        self.exe_path = Path(exe_path)
        self.calc_dir = Path(calc_dir)
        self.startup_wait = startup_wait
        self.proc: subprocess.Popen | None = None
        self.hwnd: int | None = None
        self._u32, self._g32, self._wintypes, self._bih = _win32()

    def __enter__(self) -> "HPPrimeEmulator":
        self.launch()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def launch(self) -> int:
        if not self.exe_path.exists():
            raise FileNotFoundError(
                f"HPPrime.exe not found at {self.exe_path}. Run scripts\\setup_env.ps1 first."
            )
        self.proc = subprocess.Popen([str(self.exe_path)])
        time.sleep(self.startup_wait)
        hwnd = self._find_main_win(self.proc.pid)
        if not hwnd:
            raise RuntimeError("Could not locate HPPrime.exe main window.")
        self.hwnd = hwnd
        # Move to y=0 so bottom Shift and 1 (Program) keys are visible on 1080p/1440p monitors.
        self._u32.SetWindowPos(hwnd, 0, 100, 0, 0, 0, 0x0001 | 0x0004)
        time.sleep(0.5)
        return hwnd

    def close(self) -> None:
        if self.hwnd:
            self._u32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self.proc:
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(timeout=4)
        self.proc = None
        self.hwnd = None

    def _find_main_win(self, pid_target: int) -> int | None:
        res: list[int] = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, self._wintypes.HWND, self._wintypes.LPARAM)

        def cb(hwnd, _lp):
            pid = self._wintypes.DWORD()
            self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == pid_target and self._u32.IsWindowVisible(hwnd):
                r = self._wintypes.RECT()
                self._u32.GetWindowRect(hwnd, ctypes.byref(r))
                if (r.right - r.left) > 150 and (r.bottom - r.top) > 150:
                    res.append(hwnd)
            return True

        self._u32.EnumWindows(EnumProc(cb), 0)
        return res[0] if res else None

    def capture(self, out_path: Path | str | None = None):
        from PIL import Image

        assert self.hwnd is not None
        r = self._wintypes.RECT()
        self._u32.GetWindowRect(self.hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        hdc = self._u32.GetWindowDC(self.hwnd)
        mfc_dc = self._g32.CreateCompatibleDC(hdc)
        bmp = self._g32.CreateCompatibleBitmap(hdc, w, h)
        old = self._g32.SelectObject(mfc_dc, bmp)
        self._u32.PrintWindow(self.hwnd, mfc_dc, 2)
        bmi = self._bih()
        bmi.biSize = ctypes.sizeof(self._bih)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        self._g32.GetDIBits(mfc_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
        if out_path is not None:
            out = Path(out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            img.save(out)
        self._g32.SelectObject(mfc_dc, old)
        self._g32.DeleteObject(bmp)
        self._g32.DeleteDC(mfc_dc)
        self._u32.ReleaseDC(self.hwnd, hdc)
        return img

    def click(self, x: int, y: int) -> None:
        assert self.hwnd is not None
        lp = (y << 16) | (x & 0xFFFF)
        self._u32.PostMessageW(self.hwnd, 0x0200, 0, lp)
        self._u32.PostMessageW(self.hwnd, 0x0201, 1, lp)
        time.sleep(0.06)
        self._u32.PostMessageW(self.hwnd, 0x0202, 0, lp)

    def send_vk(self, vk: int) -> None:
        assert self.hwnd is not None
        self._u32.PostMessageW(self.hwnd, WM_KEYDOWN, vk, 0)
        time.sleep(0.04)
        self._u32.PostMessageW(self.hwnd, WM_KEYUP, vk, 0)

    def send_text_sync(self, text: str, delay: float = 0.002) -> None:
        assert self.hwnd is not None
        for ch in text:
            self._u32.SendMessageW(self.hwnd, WM_CHAR, ord(ch), 0)
            time.sleep(delay)

    def wake_home(self) -> None:
        """Wake UI safely without clicking F1 (which would open Edit if Catalog restored)."""
        self.send_vk(VK_ESCAPE)
        time.sleep(0.3)
        self.send_vk(VK_ESCAPE)
        time.sleep(0.3)
        self.click(*BTN_HOME)
        time.sleep(0.8)

    def press_shift_verified(self, retries: int = 5) -> None:
        for _ in range(retries):
            self.click(*BTN_SHIFT)
            time.sleep(0.5)
            img = self.capture()
            if is_shift_active_pixel(img.getpixel(SHIFT_INDICATOR_PX)):
                return
        raise RuntimeError("Failed to toggle Shift indicator on HPPrime.exe.")

    def open_program_catalog(self) -> None:
        self.wake_home()
        self.press_shift_verified()
        self.click(*BTN_PROG_1)
        time.sleep(1.0)

    def stream_program_lines(self, lines: Iterable[str]) -> float:
        assert self.hwnd is not None
        lines_list = list(lines)
        self.click(*EDITOR_BODY)
        time.sleep(0.3)
        t0 = time.time()
        for idx, line in enumerate(lines_list):
            self.send_text_sync(line, delay=0.0015)
            if idx < len(lines_list) - 1:
                self._u32.SendMessageW(self.hwnd, WM_KEYDOWN, VK_RETURN, 0)
                self._u32.SendMessageW(self.hwnd, WM_KEYUP, VK_RETURN, 0)
                time.sleep(0.008)
        return time.time() - t0

    def load_and_check(
        self,
        source_code: str,
        name: str,
        fresh: bool = True,
        out_dir: Path | str | None = None,
    ) -> tuple[bool, Path | None]:
        """Load source into HPPrime.exe and run Check. Returns (ok, error_line_screenshot)."""
        if fresh:
            hpprgm = self.calc_dir / f"{name}.hpprgm"
            if hpprgm.exists():
                hpprgm.unlink()

        self.open_program_catalog()
        if fresh:
            self.click(*BTN_NEW)
            time.sleep(0.8)
            self.send_text_sync(name, delay=0.05)
            time.sleep(0.3)
            self.click(*BTN_CHECK_RUN_OK)
            time.sleep(0.5)
            self.click(*BTN_CHECK_RUN_OK)
            time.sleep(1.2)
            # Clear auto-generated stub via Shift+Clear -> OK
            self.press_shift_verified()
            self.click(*BTN_ESC_CLEAR)
            time.sleep(0.6)
            self.click(*BTN_CHECK_RUN_OK)
            time.sleep(0.6)
        else:
            img_cat = self.capture()
            if not is_row_highlighted_pixel(img_cat.getpixel(ROW_2_HIGHLIGHT_PX)):
                self.click(*CATALOG_ROW_2)
                time.sleep(0.35)
            self.click(*BTN_EDIT_OR_CMDS)
            time.sleep(1.2)

        lines = compact_ppl_lines(source_code)
        self.stream_program_lines(lines)
        time.sleep(0.8)

        # Tap Check (F6)
        self.click(*BTN_CHECK_RUN_OK)
        time.sleep(4.0)
        check_img = self.capture(Path(out_dir) / "check.png" if out_dir else None)

        err_path: Path | None = None
        if has_error_icon(check_img):
            # Esc jumps cursor directly to the offending syntax error line
            self.click(*BTN_ESC_CLEAR)
            time.sleep(0.8)
            if out_dir:
                err_path = Path(out_dir) / "check_error_line.png"
                self.capture(err_path)
            else:
                self.capture()
            # Exit editor without leaving dangling dialogs
            self.click(*BTN_ESC_CLEAR)
            time.sleep(0.8)
            return False, err_path

        # Dismiss "No errors in the program" and exit Editor cleanly to save .hpprgm
        self.click(*BTN_ESC_CLEAR)
        time.sleep(0.6)
        self.click(*BTN_ESC_CLEAR)
        time.sleep(1.0)
        if out_dir:
            self.capture(Path(out_dir) / "catalog_saved.png")
        return True, None

    def choose_menu_row(self, row_1based: int) -> None:
        """Select a 1-based row in a CHOOSE dialog reliably using Down arrow + OK."""
        for _ in range(max(0, row_1based - 1)):
            self.send_vk(VK_DOWN)
            time.sleep(0.12)
        self.click(*BTN_CHECK_RUN_OK)
        time.sleep(0.9)

    def run_program(
        self,
        name: str,
        menu_rows: Sequence[int] = (),
        confirm_input: bool = False,
        wait_sec: float = 5.0,
        out_dir: Path | str | None = None,
        capture_info: bool = True,
    ) -> tuple[bool, Path | None]:
        """Open Program Catalog, Run highlighted program, navigate CHOOSE rows, capture Terminal."""
        self.open_program_catalog()
        cat_img = self.capture()
        if not is_row_highlighted_pixel(cat_img.getpixel(ROW_2_HIGHLIGHT_PX)):
            row_y = find_program_row_y(cat_img, name) or CATALOG_ROW_2[1]
            self.click(CATALOG_ROW_2[0], row_y)
            time.sleep(0.35)

        self.click(*BTN_CHECK_RUN_OK)  # Run
        time.sleep(1.5)
        if out_dir:
            self.capture(Path(out_dir) / "run_menu.png")

        for r in menu_rows:
            self.choose_menu_row(r)

        if confirm_input:
            self.click(*BTN_CHECK_RUN_OK)

        time.sleep(wait_sec)
        out_path = Path(out_dir) / "run_output.png" if out_dir else None
        out_img = self.capture(out_path)

        if has_error_icon(out_img):
            info_path: Path | None = None
            if capture_info:
                self.click(*BTN_INFO)
                time.sleep(0.8)
                info_path = Path(out_dir) / "run_error_info.png" if out_dir else None
                self.capture(info_path)
            return False, info_path

        return True, out_path

    def eval_home(self, expr: str, out_path: Path | str | None = None) -> None:
        """Type an expression on the HP Prime Home screen (handling auto-paired quotes)."""
        assert self.hwnd is not None
        self.send_vk(VK_ESCAPE)
        time.sleep(0.3)
        self.send_vk(VK_HOME)
        time.sleep(0.8)
        self.send_vk(VK_ESCAPE)
        time.sleep(0.3)

        in_q = False
        for ch in expr:
            if ch == '"':
                if not in_q:
                    self._u32.SendMessageW(self.hwnd, WM_CHAR, 34, 0)
                    in_q = True
                else:
                    self.send_vk(VK_RIGHT)
                    in_q = False
            else:
                self._u32.SendMessageW(self.hwnd, WM_CHAR, ord(ch), 0)
            time.sleep(0.02)
        self._u32.SendMessageW(self.hwnd, WM_KEYDOWN, VK_RETURN, 0)
        self._u32.SendMessageW(self.hwnd, WM_KEYUP, VK_RETURN, 0)
        time.sleep(1.0)
        if out_path:
            self.capture(out_path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Headless HPPrime.exe automation tool")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="Path to HPPrime.exe")
    parser.add_argument("--calc-dir", type=Path, default=DEFAULT_CALC_DIR, help="HP Prime Documents folder")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_load = sub.add_parser("load", help="Load a .ppl file into HPPrime.exe and run Check")
    p_load.add_argument("file", type=Path)
    p_load.add_argument("--name", help="Program name (defaults to file stem)")
    p_load.add_argument("--fresh", action="store_true", help="Delete any existing .hpprgm first (default)")
    p_load.add_argument("--no-fresh", action="store_true", help="Reuse existing .hpprgm instead of deleting")
    p_load.add_argument("--out", type=Path, default=Path("_emu_out"))

    p_run = sub.add_parser("run", help="Run a program in HPPrime.exe and capture output")
    p_run.add_argument("name", help="Program name in Program Catalog")
    p_run.add_argument("--menus", default="", help="Comma-separated 1-based CHOOSE rows, e.g. 4,1")
    p_run.add_argument("--confirm-input", action="store_true", help="Press OK on default INPUT dialog")
    p_run.add_argument("--wait", type=float, default=5.0, help="Seconds to wait for execution")
    p_run.add_argument("--out", type=Path, default=Path("_emu_out"))

    p_eval = sub.add_parser("eval", help="Evaluate an expression on the Home screen")
    p_eval.add_argument("expr")
    p_eval.add_argument("--out", type=Path, default=Path("_emu_out/home_eval.png"))

    args = parser.parse_args(argv)
    with HPPrimeEmulator(exe_path=args.exe, calc_dir=args.calc_dir) as emu:
        if args.cmd == "load":
            name = args.name or args.file.stem
            src = args.file.read_text(encoding="utf-8")
            ok, err_png = emu.load_and_check(src, name=name, fresh=not args.no_fresh, out_dir=args.out)
            if ok:
                print(f"CHECK PASS: {name} compiled cleanly (screenshots in {args.out})")
                return 0
            print(f"CHECK FAIL: syntax error captured at {err_png}", file=sys.stderr)
            return 1

        if args.cmd == "run":
            rows = [int(x.strip()) for x in args.menus.split(",") if x.strip()]
            ok, path = emu.run_program(
                args.name,
                menu_rows=rows,
                confirm_input=args.confirm_input,
                wait_sec=args.wait,
                out_dir=args.out,
            )
            if ok:
                print(f"RUN PASS: output captured at {path}")
                return 0
            print(f"RUN ERROR: Info dialog captured at {path}", file=sys.stderr)
            return 1

        if args.cmd == "eval":
            emu.eval_home(args.expr, out_path=args.out)
            print(f"EVAL DONE: screenshot saved to {args.out}")
            return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
