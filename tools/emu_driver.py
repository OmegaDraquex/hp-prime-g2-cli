"""Headless Windows automation CLI & library for HP Prime Virtual Calculator (HPPrime.exe).

Encapsulates all firmware 2.4.2 UI quirks verified against real HPPrime.exe sessions:
- Repositions the 676x1556 skin window to (100, 0) via SetWindowPos so bottom Shift/1 keys stay on-screen.
- Loads program source in ~1s via Qt Edit -> Paste (64-bit-safe clipboard save/restore) with automatic
  WM_CHAR streaming fallback (--no-paste to force streaming).
- Wakes cleanly via Esc + Home (never F1, which opens Edit if Program Catalog restored).
- Verifies cyan Shift indicator (23, 187) before pressing 1 (Program) or Clear.
- Never re-clicks an already-highlighted row in Program Catalog before tapping Run.
- Never sends VK_HOME inside the Program Editor (triggers calculator [Home] and exits).
- Waits past Home history scroll (~50ms) before sending keys to the first CHOOSE dialog.
- Navigates CHOOSE menus via direct digit keys 1..9 (0x31..0x39) with Down+OK fallback,
  formats negative numeric INPUT values as '0-x' (avoiding Ans-), exits modules cleanly via
  Esc -> option 2, and captures runtime Info dialogs automatically on error.
"""

from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Iterable, Sequence

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from hpprime import screen_text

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
CATALOG_ROW_STEP_Y = 36
MENU_EDIT_POS = (270, 15)
LCD_CROP_TOP = 115
LCD_CROP_BOTTOM = 680

# Captured PNG image pixels (title+menu offset x=11, y=45) and 2x-scaled 640x480 LCD geometry.
SHIFT_INDICATOR_PX = (23, 187)
ROW_2_HIGHLIGHT_PX = (300, 285)
LCD_WIN_RECT = (17, 185, 657, 665)
LCD_CLI_ORIGIN = (6, 140)

CF_UNICODETEXT = 13
GMEM_MOVEABLE_ZERO = 0x0042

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


def format_numeric_input(val: str) -> str:
    """Format numeric INPUT string so leading '-' becomes '0-...' (avoids Ans- trap)."""
    cleaned = val.strip()
    if cleaned.startswith("-"):
        return "0" + cleaned
    return cleaned


def resolve_eval_out_path(out_path: Path | str) -> Path:
    """Resolve an `eval --out` destination to a PNG file path cleanly."""
    p = Path(out_path)
    if p.is_dir() or not p.suffix:
        return p / "home_eval.png"
    return p


SUPPORTED_MAILBOX_SUFFIXES = (".hpprgm", ".hpappdir", ".hpmat")


def resolve_calc_dir(calc_dir: Path | None = None) -> Path:
    """Resolve the Virtual Calculator mailbox directory, respecting HPPRIME_EMU_ROOT."""
    if calc_dir is not None:
        return Path(calc_dir)
    env_root = os.environ.get("HPPRIME_EMU_ROOT")
    if env_root:
        return Path(env_root)
    return DEFAULT_CALC_DIR


def lcd_to_client(lx: int, ly: int) -> tuple[int, int]:
    """Map 320x240 LCD coordinates to 2x-scaled HPPrime.exe client coordinates."""
    return (LCD_CLI_ORIGIN[0] + lx * 2, LCD_CLI_ORIGIN[1] + ly * 2)


def crop_lcd(image):
    """Crop the 2x-scaled 640x480 calculator LCD region from a captured window image."""
    w, h = image.size
    x0, y0, x1, y1 = LCD_WIN_RECT
    return image.crop((min(x0, w), min(y0, h), min(x1, w), min(y1, h)))


def list_emulator_programs(calc_dir: Path) -> list[str]:
    """Return ``*.hpprgm`` program stems in ``calc_dir`` ordered by mtime then name."""
    root = Path(calc_dir)
    if not root.is_dir():
        return []
    items = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() == ".hpprgm"]
    items.sort(key=lambda p: (p.stat().st_mtime, p.stem.lower()))
    return [p.stem for p in items]


def purge_emulator_program(name: str, calc_dir: Path) -> bool:
    """Delete ``<name>.hpprgm`` from ``calc_dir`` before HPPrime.exe launch. Returns True if removed."""
    hpprgm = Path(calc_dir) / f"{name}.hpprgm"
    if hpprgm.is_file():
        hpprgm.unlink()
        return True
    return False


def is_emulator_running() -> bool:
    """Return True if HPPrime.exe appears to be running on Windows."""
    if os.name != "nt":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq HPPrime.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return "HPPrime.exe" in proc.stdout
    except OSError:
        return False


def install_to_emulator(
    src: Path,
    calc_dir: Path,
    *,
    force: bool = False,
    check_running: bool = True,
) -> Path:
    """Copy a ``.hpprgm``, ``.hpappdir``, or ``.hpmat`` into the Virtual Calculator folder."""
    src_path = Path(src)
    if not src_path.exists():
        raise FileNotFoundError(f"Source does not exist: {src_path}")
    suffix = src_path.suffix.lower()
    if suffix not in SUPPORTED_MAILBOX_SUFFIXES:
        raise ValueError(
            f"Unsupported mailbox item {src_path.name!r}; expected one of {', '.join(SUPPORTED_MAILBOX_SUFFIXES)}"
        )
    if check_running and not force and is_emulator_running():
        raise RuntimeError(
            "HPPrime.exe is currently running; close it first or pass --force "
            "(the Virtual Calculator reads its folder at launch)."
        )

    dest_dir = Path(calc_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src_path.name
    if src_path.is_dir():
        if suffix != ".hpappdir":
            raise ValueError(f"Directory source must end with .hpappdir, got {src_path.name!r}")
        shutil.copytree(src_path, dest, dirs_exist_ok=True)
    else:
        if suffix == ".hpappdir":
            raise ValueError(f"{src_path} must be a directory for .hpappdir")
        shutil.copy2(src_path, dest)
    return dest


def pull_matrix_from_emulator(
    mat_name: str,
    out_path: Path,
    calc_dir: Path,
) -> Path:
    """Copy an ``M0..M9.hpmat`` matrix out of the Virtual Calculator folder."""
    raw = mat_name.strip()
    if raw.isdigit():
        filename = f"M{raw}.hpmat"
    elif raw.lower().endswith(".hpmat"):
        filename = raw
    else:
        filename = f"{raw}.hpmat"

    src = Path(calc_dir) / filename
    if not src.is_file():
        raise FileNotFoundError(
            f"{src} not found (close HPPrime.exe after running so it flushes M*.hpmat)."
        )
    dest = Path(out_path)
    if dest.parent:
        dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest


def is_shift_active_pixel(rgb: Sequence[int]) -> bool:
    """True when the cyan '↑S' Shift indicator pixel at (23, 187) is active."""
    return rgb[0] < 50 and rgb[1] > 200 and rgb[2] > 200


def is_row_highlighted_pixel(rgb: Sequence[int]) -> bool:
    """True when a Program Catalog row shows the light-blue selection highlight."""
    return rgb[2] > 220 and rgb[0] < 200


def has_error_icon(image) -> bool:
    """Return True if a modal dialog's red X error circle is visible over a light dialog."""
    px = image.load()
    w, h = image.size
    red_hits = 0
    for y in range(min(220, h), min(430, h), 3):
        for x in range(min(110, w), min(310, w), 3):
            c = px[x, y]
            if c[0] > 160 and c[1] < 55 and c[2] < 55:
                red_hits += 1
                if red_hits >= 15:
                    break
        if red_hits >= 15:
            break
    if red_hits < 15:
        return False
    light_hits = 0
    for y in range(min(250, h), min(420, h), 6):
        for x in range(min(240, w), min(460, w), 6):
            c = px[x, y]
            if c[0] > 200 and c[1] > 200 and c[2] > 200:
                light_hits += 1
                if light_hits >= 25:
                    return True
    return False


def is_new_program_dialog(image) -> bool:
    """Return True when the light blue-gray New Program modal is still blocking editor entry."""
    w, h = image.size
    if w <= 500 or h <= 420:
        return False
    p1 = image.getpixel((100, 420))
    p2 = image.getpixel((500, 420))
    return (p1[2] > p1[0] and p1[0] < 248) and (p2[2] > p2[0] and p2[0] < 248)


def find_program_row_y(
    image,
    prog_name: str,
    calc_dir: Path | None = None,
) -> int | None:
    """Resolve client Y for ``prog_name`` in Program Catalog via OCR then ``calc_dir`` order."""
    target = prog_name.strip().lower()
    if image is not None and target:
        try:
            ocr = extract_emu_lcd_text(image)
            rows = ocr.get("history") or []
            for idx, line in enumerate(rows):
                if idx == 0:
                    continue
                first_tok = str(line).strip().split(" ", 1)[0].lower()
                if first_tok == target:
                    return CATALOG_ROW_2[1] + (idx - 1) * CATALOG_ROW_STEP_Y
        except Exception:
            pass
    if calc_dir is not None:
        progs = [p.lower() for p in list_emulator_programs(calc_dir)]
        if target in progs:
            return CATALOG_ROW_2[1] + progs.index(target) * CATALOG_ROW_STEP_Y
        return None
    return CATALOG_ROW_2[1]


def extract_emu_lcd_text(image) -> dict[str, object]:
    """Crop the emulator LCD region, downsample to 320x240, and run deterministic LCD OCR."""
    from PIL import Image

    w, h = image.size
    if (w, h) != (320, 240):
        cropped = image.crop((0, min(LCD_CROP_TOP, h), w, min(LCD_CROP_BOTTOM, h)))
        resample = getattr(getattr(Image, "Resampling", Image), "NEAREST")
        lcd_img = cropped.convert("RGB").resize((320, 240), resample=resample)
    else:
        lcd_img = image.convert("RGB")
    buf = io.BytesIO()
    lcd_img.save(buf, format="PNG")
    return screen_text.extract_screen_text(buf.getvalue()).to_dict()


def _win32():
    if os.name != "nt":
        raise RuntimeError("HPPrime.exe UI automation is supported only on Windows.")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    user32.SetProcessDPIAware()

    # 64-bit-safe pointer signatures for clipboard operations.
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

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
        self._k32 = ctypes.windll.kernel32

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

    def lcd_bytes(self) -> bytes:
        """Capture the calculator LCD region as raw bytes for fast screen-change polling."""
        img = self.capture()
        w, h = img.size
        crop = img.crop((0, min(LCD_CROP_TOP, h), w, min(LCD_CROP_BOTTOM, h)))
        return crop.tobytes()

    def wait_for_change(
        self,
        prev_bytes: bytes,
        timeout: float = 4.0,
        poll: float = 0.12,
        settle: float = 0.15,
    ) -> bool:
        """Poll LCD until pixels differ from prev_bytes; returns True on change."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.lcd_bytes() != prev_bytes:
                if settle > 0:
                    time.sleep(settle)
                return True
            time.sleep(poll)
        return False

    def wait_until_stable(
        self,
        timeout: float = 3.0,
        stable_for: float = 0.35,
        poll: float = 0.12,
    ) -> None:
        """Wait until two consecutive LCD snapshots separated by stable_for match."""
        deadline = time.monotonic() + timeout
        prev = self.lcd_bytes()
        while time.monotonic() < deadline:
            time.sleep(stable_for)
            cur = self.lcd_bytes()
            if cur == prev:
                return
            prev = cur
            time.sleep(poll)

    def _open_clipboard(self, retries: int = 5) -> bool:
        for _ in range(retries):
            if self._u32.OpenClipboard(0):
                return True
            time.sleep(0.05)
        return False

    def _get_clipboard_text(self) -> str | None:
        if not self._u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        if not self._open_clipboard():
            return None
        try:
            h = self._u32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return None
            ptr = self._k32.GlobalLock(h)
            try:
                return ctypes.wstring_at(ptr) if ptr else None
            finally:
                if ptr:
                    self._k32.GlobalUnlock(h)
        finally:
            self._u32.CloseClipboard()

    def _set_clipboard_text(self, text: str) -> bool:
        if not self._open_clipboard():
            return False
        data = (text + "\x00").encode("utf-16le")
        h = self._k32.GlobalAlloc(GMEM_MOVEABLE_ZERO, len(data))
        if not h:
            self._u32.CloseClipboard()
            return False
        try:
            self._u32.EmptyClipboard()
            ptr = self._k32.GlobalLock(h)
            if not ptr:
                self._k32.GlobalFree(h)
                return False
            ctypes.memmove(ptr, data, len(data))
            self._k32.GlobalUnlock(h)
            if not self._u32.SetClipboardData(CF_UNICODETEXT, h):
                self._k32.GlobalFree(h)
                return False
            # System owns clipboard handle after SetClipboardData succeeds.
            return True
        finally:
            self._u32.CloseClipboard()

    def _find_qt_popup(self) -> int | None:
        assert self.proc is not None
        res: list[int] = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, self._wintypes.HWND, self._wintypes.LPARAM)

        def cb(hwnd, _lp):
            if hwnd != self.hwnd and self._u32.IsWindowVisible(hwnd):
                pid = self._wintypes.DWORD()
                self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == self.proc.pid:
                    cls = ctypes.create_unicode_buffer(128)
                    self._u32.GetClassNameW(hwnd, cls, 128)
                    if "QWindowPopup" in cls.value:
                        res.append(hwnd)
            return True

        self._u32.EnumWindows(EnumProc(cb), 0)
        return res[0] if res else None

    def paste_clipboard_text(self, text: str) -> bool:
        """Paste text via Windows clipboard and HPPrime.exe Qt Edit->Paste menu."""
        assert self.hwnd is not None
        orig = self._get_clipboard_text()
        try:
            if not self._set_clipboard_text(text):
                return False
            before = self.lcd_bytes()
            self.click(*MENU_EDIT_POS)
            popup_hwnd: int | None = None
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                popup_hwnd = self._find_qt_popup()
                if popup_hwnd:
                    break
                time.sleep(0.05)
            if not popup_hwnd:
                return False
            for vk in (VK_DOWN, VK_DOWN, VK_RETURN):
                self._u32.PostMessageW(popup_hwnd, WM_KEYDOWN, vk, 0)
                time.sleep(0.04)
                self._u32.PostMessageW(popup_hwnd, WM_KEYUP, vk, 0)
                time.sleep(0.08)
            return self.wait_for_change(before, timeout=3.0, settle=0.25)
        finally:
            if orig is not None:
                self._set_clipboard_text(orig)

    def paste_program_source(self, lines: Sequence[str]) -> tuple[float, bool]:
        """Load program lines via clipboard paste, falling back to WM_CHAR streaming."""
        lines_list = list(lines)
        self.click(*EDITOR_BODY)
        time.sleep(0.25)
        t0 = time.monotonic()
        if self.paste_clipboard_text("\n".join(lines_list)):
            self.wait_until_stable(timeout=4.0, stable_for=0.35)
            return time.monotonic() - t0, True
        print("WARN: Qt Edit->Paste failed; falling back to WM_CHAR streaming", file=sys.stderr)
        elapsed = self.stream_program_lines(lines_list)
        return elapsed, False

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
        use_paste: bool = True,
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
            if is_new_program_dialog(self.capture()):
                raise RuntimeError(
                    f"New Program dialog remained open for {name!r}; ensure {name}.hpprgm was purged before launch."
                )
            # Clear auto-generated stub via Shift+Clear -> OK
            self.press_shift_verified()
            self.click(*BTN_ESC_CLEAR)
            time.sleep(0.6)
            self.click(*BTN_CHECK_RUN_OK)
            time.sleep(0.6)
        else:
            img_cat = self.capture()
            row_y = find_program_row_y(img_cat, name, calc_dir=self.calc_dir)
            if row_y is None:
                raise RuntimeError(
                    f"Program {name!r} not found in {self.calc_dir}; use --fresh to create it."
                )
            if row_y != CATALOG_ROW_2[1] or not is_row_highlighted_pixel(
                img_cat.getpixel(ROW_2_HIGHLIGHT_PX)
            ):
                self.click(CATALOG_ROW_2[0], row_y)
                time.sleep(0.35)
            self.click(*BTN_EDIT_OR_CMDS)
            time.sleep(1.2)
            # Clear existing program contents before pasting/streaming so --no-fresh never appends.
            self.press_shift_verified()
            self.click(*BTN_ESC_CLEAR)
            time.sleep(0.6)
            self.click(*BTN_CHECK_RUN_OK)
            time.sleep(0.6)

        lines = compact_ppl_lines(source_code)
        if use_paste:
            elapsed, used_paste = self.paste_program_source(lines)
            print(f"Loaded {len(lines)} lines in {elapsed:.2f}s (paste={used_paste})")
        else:
            elapsed = self.stream_program_lines(lines)
            time.sleep(0.8)
            print(f"Streamed {len(lines)} lines in {elapsed:.2f}s (paste=False)")

        # Tap Check (F6) and poll for Check result popup.
        before_chk = self.lcd_bytes()
        self.click(*BTN_CHECK_RUN_OK)
        self.wait_for_change(before_chk, timeout=6.0, settle=0.25)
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

    def choose_menu_row(self, row_1based: int, use_digit: bool = True) -> None:
        """Select a 1-based row in a CHOOSE dialog via digit key (1-9) or Down+OK fallback."""
        before = self.lcd_bytes()
        if use_digit and 1 <= row_1based <= 9:
            self.send_vk(0x30 + row_1based)
            self.wait_for_change(before, timeout=2.5, settle=0.15)
            return
        for _ in range(max(0, row_1based - 1)):
            self.send_vk(VK_DOWN)
            time.sleep(0.22)
        self.click(*BTN_CHECK_RUN_OK)
        self.wait_for_change(before, timeout=2.5, settle=0.15)

    def launch_program_from_home(self, name: str, menu_wait: float = 1.4) -> None:
        """Run a zero-arg program from Home and wait past the ~50ms Home history scroll."""
        self.reset_home()
        self.send_text_sync(name, delay=0.04)
        time.sleep(0.2)
        self.send_vk(VK_RETURN)
        time.sleep(menu_wait)
        self.wait_until_stable(timeout=1.5, stable_for=0.2)

    def _edit_focused_field(self, raw_text: str, wait: float = 0.2) -> None:
        before_edit = self.lcd_bytes()
        self.click(*BTN_EDIT_OR_CMDS)
        self.wait_for_change(before_edit, timeout=2.0, settle=0.1)
        self.press_shift_verified()
        self.click(*BTN_ESC_CLEAR)
        time.sleep(0.25)
        self.send_text_sync(raw_text, delay=0.03)
        time.sleep(0.2)
        before_ok = self.lcd_bytes()
        self.click(*BTN_CHECK_RUN_OK)
        self.wait_for_change(before_ok, timeout=2.0, settle=wait)

    def edit_field_str(self, val: str, wait: float = 0.2) -> None:
        """Edit focused string INPUT field.

        Note: 1-field INPUT dialogs submit immediately on OK; multi-field dialogs advance
        to the next field and require a final `confirm_dialog()`.
        """
        self._edit_focused_field(chr(34) + val, wait=wait)

    def edit_field_num(self, val: str, wait: float = 0.2) -> None:
        """Edit focused numeric INPUT field safely (formats '-x' as '0-x' to avoid Ans-).

        Note: 1-field INPUT dialogs submit immediately on OK; multi-field dialogs advance
        to the next field and require a final `confirm_dialog()`.
        """
        self._edit_focused_field(format_numeric_input(val), wait=wait)

    def confirm_dialog(self, wait_stable: float = 0.0) -> None:
        """Click OK on a dialog/MSGBOX and optionally wait for Terminal output to stabilize."""
        before = self.lcd_bytes()
        self.click(*BTN_CHECK_RUN_OK)
        self.wait_for_change(before, timeout=3.0, settle=0.15)
        if wait_stable > 0:
            self.wait_until_stable(timeout=wait_stable, stable_for=0.55)

    def dismiss_pause(self, wait_stable: float = 2.5) -> None:
        """Dismiss a PauseStep (`WAIT(0)`) prompt cleanly and wait for subsequent output."""
        before = self.lcd_bytes()
        self.send_vk(VK_ESCAPE)
        self.wait_for_change(before, timeout=3.0, settle=0.15)
        if wait_stable > 0:
            self.wait_until_stable(timeout=wait_stable, stable_for=0.55)

    def exit_module_to_home(self, exit_row: int = 2) -> None:
        """Exit PauseStep('Done') -> EndMenu -> exit_row ('Exit to Home')."""
        before = self.lcd_bytes()
        self.send_vk(VK_ESCAPE)
        self.wait_for_change(before, timeout=2.5, settle=0.15)
        self.choose_menu_row(exit_row)

    def reset_home(self) -> None:
        """Dismiss any stray dialog cleanly and return to an empty Home command line."""
        for _ in range(4):
            self.send_vk(VK_ESCAPE)
            time.sleep(0.25)
        self.click(*BTN_HOME)
        time.sleep(0.75)
        self.click(*BTN_ESC_CLEAR)
        time.sleep(0.25)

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
        row_y = find_program_row_y(cat_img, name, calc_dir=self.calc_dir)
        if row_y is None:
            raise RuntimeError(f"Program {name!r} not found in {self.calc_dir}.")
        if row_y != CATALOG_ROW_2[1] or not is_row_highlighted_pixel(
            cat_img.getpixel(ROW_2_HIGHLIGHT_PX)
        ):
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
        if out_path is not None:
            self.capture(resolve_eval_out_path(out_path))


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for headless HPPrime.exe automation."""
    parser = argparse.ArgumentParser(description="Headless HPPrime.exe automation tool")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="Path to HPPrime.exe")
    parser.add_argument("--calc-dir", type=Path, default=DEFAULT_CALC_DIR, help="HP Prime Documents folder")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_load = sub.add_parser("load", help="Load a .ppl file into HPPrime.exe and run Check")
    p_load.add_argument("file", type=Path)
    p_load.add_argument("--name", help="Program name (defaults to file stem)")
    p_load.add_argument("--fresh", action="store_true", help="Delete any existing .hpprgm first (default)")
    p_load.add_argument("--no-fresh", action="store_true", help="Reuse existing .hpprgm instead of deleting")
    p_load.add_argument("--no-paste", action="store_true", help="Force slower WM_CHAR streaming instead of Qt clipboard paste")
    p_load.add_argument("--out", type=Path, default=Path("_emu_out"))
    p_load.add_argument("--json", action="store_true", help="Emit OCR JSON result to stdout")

    p_run = sub.add_parser("run", help="Run a program in HPPrime.exe and capture output")
    p_run.add_argument("name", help="Program name in Program Catalog")
    p_run.add_argument("--menus", default="", help="Comma-separated 1-based CHOOSE rows, e.g. 4,1")
    p_run.add_argument("--confirm-input", action="store_true", help="Press OK on default INPUT dialog")
    p_run.add_argument("--wait", type=float, default=5.0, help="Seconds to wait for execution")
    p_run.add_argument("--no-capture-info", action="store_true", help="Skip clicking Info on runtime error dialogs")
    p_run.add_argument("--out", type=Path, default=Path("_emu_out"))
    p_run.add_argument("--json", action="store_true", help="Emit OCR JSON result to stdout")

    p_eval = sub.add_parser("eval", help="Evaluate an expression on the Home screen")
    p_eval.add_argument("expr")
    p_eval.add_argument("--out", type=Path, default=Path("_emu_out/home_eval.png"))
    p_eval.add_argument("--json", action="store_true", help="Emit OCR JSON result to stdout")

    p_install = sub.add_parser(
        "install",
        help="Copy a .hpprgm, .hpappdir, or .hpmat into the Virtual Calculator mailbox folder",
    )
    p_install.add_argument("path", type=Path, help="Path to .hpprgm, .hpappdir, or .hpmat")
    p_install.add_argument(
        "--force",
        action="store_true",
        help="Copy even if HPPrime.exe is running",
    )

    p_pull_mat = sub.add_parser(
        "pull-mat",
        help="Copy an M0..M9.hpmat matrix out of the Virtual Calculator mailbox folder",
    )
    p_pull_mat.add_argument("matrix", nargs="?", default="M9", help="Matrix name or index (default: M9)")
    p_pull_mat.add_argument("-o", "--out", type=Path, default=Path("M9.hpmat"), help="Destination .hpmat path")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    effective_calc_dir = (
        resolve_calc_dir(None) if args.calc_dir == DEFAULT_CALC_DIR else args.calc_dir
    )

    if args.cmd == "install":
        dest = install_to_emulator(
            args.path, effective_calc_dir, force=args.force
        )
        print(f"INSTALLED: {args.path} -> {dest}")
        return 0

    if args.cmd == "pull-mat":
        dest = pull_matrix_from_emulator(
            args.matrix, args.out, effective_calc_dir
        )
        print(f"PULLED MATRIX: {dest}")
        return 0

    if args.cmd == "load" and not args.no_fresh:
        purge_emulator_program(args.name or args.file.stem, effective_calc_dir)

    with HPPrimeEmulator(exe_path=args.exe, calc_dir=effective_calc_dir) as emu:
        if args.cmd == "load":
            name = args.name or args.file.stem
            src = args.file.read_text(encoding="utf-8")
            ok, err_png = emu.load_and_check(
                src,
                name=name,
                fresh=not args.no_fresh,
                out_dir=args.out,
                use_paste=not args.no_paste,
            )
            if args.json:
                from PIL import Image

                check_png = args.out / "check.png"
                target_png = check_png if check_png.is_file() else err_png
                ocr = extract_emu_lcd_text(Image.open(target_png)) if target_png and target_png.is_file() else None
                print(
                    json.dumps(
                        {
                            "ok": ok,
                            "name": name,
                            "screenshot": str(err_png or check_png),
                            "text": ocr,
                        },
                        separators=(",", ":"),
                    )
                )
                return 0 if ok else 1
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
                capture_info=not args.no_capture_info,
            )
            if args.json:
                from PIL import Image

                ocr = extract_emu_lcd_text(Image.open(path)) if path and path.is_file() else None
                print(
                    json.dumps(
                        {
                            "ok": ok,
                            "name": args.name,
                            "screenshot": str(path) if path else None,
                            "text": ocr,
                        },
                        separators=(",", ":"),
                    )
                )
                return 0 if ok else 1
            if ok:
                print(f"RUN PASS: output captured at {path}")
                return 0
            print(f"RUN ERROR: Info dialog captured at {path}", file=sys.stderr)
            return 1

        if args.cmd == "eval":
            resolved_out = resolve_eval_out_path(args.out)
            emu.eval_home(args.expr, out_path=resolved_out)
            if args.json:
                from PIL import Image

                ocr = extract_emu_lcd_text(Image.open(resolved_out)) if resolved_out.is_file() else None
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "expr": args.expr,
                            "screenshot": str(resolved_out),
                            "text": ocr,
                        },
                        separators=(",", ":"),
                    )
                )
                return 0
            print(f"EVAL DONE: screenshot saved to {resolved_out}")
            return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
