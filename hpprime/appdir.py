# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""Build and verify HP Prime .hpappdir app folders on a PC."""

from __future__ import annotations

from importlib import resources
import os
from pathlib import Path
import re
import shutil

from hpprime import hpprgm as program

WRAPPERS = ("hpapp", "hpappnote", "hpappprgm")

DESCRIPTORS = {"python": "python.hpapp", "blank": "blank.hpapp"}

MICROPYTHON = set(
    "math cmath array gc micropython hpprime graphic cas builtins".split()
)


class AppError(Exception):
    """Raised when building or checking an .hpappdir fails."""


def _template_bytes(rel_path: str) -> bytes:
    """Load bytes from ``hpprime/templates/<rel_path>``."""
    parts = rel_path.split("/")
    node = resources.files("hpprime") / "templates"
    for part in parts:
        node = node / part
    return node.read_bytes()


def _read_bytes(path: str | Path) -> bytes:
    return Path(path).read_bytes()


def _read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def top_level_imports(text: str) -> list[str]:
    """Return top-level imported module names in a Python source file."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t"):
            continue
        m = re.match(r"\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", line)
        if m:
            out.append((m.group(1) or m.group(2)).split(".")[0])
    return out


def check_mouse(modules: list[str | Path]) -> list[tuple[str | Path, int]]:
    """Detect Python code passing raw PPL ``MOUSE`` results through ``eval``."""
    bad: list[tuple[str | Path, int]] = []
    for m in modules:
        for k, line in enumerate(_read_text(m).split("\n"), 1):
            code = line.split("#")[0]
            if re.search(r'\(\s*([\'"])\s*MOUSE\s*(\(\s*\d*\s*\))?\s*\1\s*\)', code, re.I):
                bad.append((m, k))
    return bad


def check_imports(
    modules: list[str | Path], allowed: list[str]
) -> list[tuple[str | Path, str]]:
    """Return ``(file, module_name)`` pairs for top-level imports absent on Prime MicroPython."""
    known = set(allowed) | MICROPYTHON
    known |= {os.path.splitext(os.path.basename(str(m)))[0] for m in modules}
    bad: list[tuple[str | Path, str]] = []
    for m in modules:
        for name in top_level_imports(_read_text(m)):
            if name not in known:
                bad.append((m, name))
    return bad


def app_path(name: str, base: str | Path = ".") -> str:
    return os.path.join(str(base), f"{name}.hpappdir")


def _parts(
    name: str,
    modules: list[str | Path],
    icon: str | Path | None,
    descriptor: str = "python",
) -> dict[str, tuple[str, str]]:
    """Map archive entry name -> ``('template' | 'file', path_or_rel)``."""
    if descriptor in DESCRIPTORS:
        hpapp_src = ("template", f"app/{DESCRIPTORS[descriptor]}")
    else:
        hpapp_src = ("file", str(descriptor))
    parts: dict[str, tuple[str, str]] = {
        f"{name}.hpapp": hpapp_src,
        f"{name}.hpappnote": ("template", "app/note.hpappnote"),
        f"{name}.hpappprgm": ("template", "app/program.hpappprgm"),
    }
    for m in modules:
        parts[os.path.basename(str(m))] = ("file", str(m))
    if icon:
        parts["icon.png"] = ("file", str(icon))
    return parts


def _load_part(kind: str, ref: str) -> bytes:
    if kind == "template":
        return _template_bytes(ref)
    return _read_bytes(ref)


def build(
    name: str,
    modules: list[str | Path],
    icon: str | Path | None = None,
    base: str | Path = ".",
    quiet: bool = False,
    descriptor: str = "python",
) -> str:
    """Create or rebuild ``<base>/<name>.hpappdir`` and return its folder path."""
    folder = app_path(name, base)
    os.makedirs(folder, exist_ok=True)
    parts = _parts(name, modules, icon, descriptor)
    for rel in sorted(parts):
        kind, ref = parts[rel]
        payload = _load_part(kind, ref)
        path = os.path.join(folder, rel)
        changed = not os.path.isfile(path) or payload != _read_bytes(path)
        Path(path).write_bytes(payload)
        if not quiet:
            tag = "   REBUILT" if changed else ""
            print(f"{rel:<24} {len(payload):7d} B{tag}")

    cache = os.path.join(folder, "__pycache__")
    if os.path.isdir(cache):
        shutil.rmtree(cache)
        if not quiet:
            print(f"{'__pycache__':<24}         removed")

    if not quiet:
        extra = [
            f
            for f in sorted(os.listdir(folder))
            if f not in parts and not f.startswith(".")
        ]
        if extra:
            print(f"\nin the folder but not in the recipe (left alone): {', '.join(extra)}")
    return folder


def app_name(folder: str | Path) -> str:
    """Return the app's base name from a folder path."""
    name = os.path.basename(str(folder).rstrip("/\\"))
    if name.endswith(".hpappdir"):
        name = name[: -len(".hpappdir")]
    return name


def is_ppl_app(folder: str | Path, name: str | None = None) -> bool:
    """Return True if the app's .hpappprgm holds a readable PPL source block."""
    path = os.path.join(str(folder).rstrip("/\\"), f"{name or app_name(folder)}.hpappprgm")
    if not os.path.isfile(path):
        return False
    try:
        program.read(_read_bytes(path))
        return True
    except Exception:
        return False


def _check_ppl_program(path: str | Path, ppl_source: str | Path | None) -> str | None:
    if not ppl_source:
        return None
    want = program.normalize_source(
        Path(ppl_source).read_text(encoding="utf-8-sig")
    )
    try:
        got = program.read(_read_bytes(path))[0]
    except program.UnexpectedFormat as exc:
        return f"is not readable as a program: {exc}"
    if got != want:
        return f"holds a different source from {ppl_source}"
    return None


def check(
    folder: str | Path,
    modules: list[str | Path],
    icon: str | Path | None = None,
    descriptor: str | None = None,
    ppl_source: str | Path | None = None,
) -> list[tuple[str, str]]:
    """Return a list of ``(entry_name, issue)`` discrepancies in ``folder``."""
    folder_str = str(folder).rstrip("/\\")
    name = app_name(folder_str)
    if not os.path.isdir(folder_str):
        raise AppError(f"no such folder: {folder_str}")

    ppl = is_ppl_app(folder_str, name)
    if descriptor is None:
        descriptor = "blank" if ppl else "python"
    program_rel = f"{name}.hpappprgm"

    out: list[tuple[str, str]] = []
    for rel, (kind, ref) in sorted(_parts(name, modules, icon, descriptor).items()):
        path = os.path.join(folder_str, rel)
        if not os.path.isfile(path):
            out.append((rel, "not in the app"))
            continue
        if rel == program_rel and ppl:
            problem = _check_ppl_program(path, ppl_source)
            if problem:
                out.append((rel, problem))
            continue
        expected = _load_part(kind, ref)
        if expected != _read_bytes(path):
            if rel.endswith(WRAPPERS):
                out.append((rel, "the calculator rewrote it: build the app again"))
            else:
                out.append((rel, "has diverged from the original"))
    if os.path.isdir(os.path.join(folder_str, "__pycache__")):
        out.append(("__pycache__", "does not belong: CPython .pyc files"))
    return out


def put_ppl_program(
    folder: str | Path,
    name: str,
    source: str | Path,
    template: str | Path | None = None,
) -> str:
    """Embed a PPL source file into ``<folder>/<name>.hpappprgm`` using a code template."""
    if template is None:
        tpl = program.default_template_bytes()
        tpl_label = "<builtin code.hpprgm>"
    else:
        tpl = _read_bytes(template)
        tpl_label = str(template)
    try:
        _, _, start, _ = program.read(tpl)
    except program.UnexpectedFormat as exc:
        raise AppError(f"template {tpl_label} is no use: {exc}") from exc
    if program.has_compiled_block(tpl, start):
        raise AppError(
            f"template {tpl_label} carries {start - program.HEADER_END} bytes of "
            "compiled block; changing its source would leave it out of step. "
            "Use a code program without a compiled block"
        )
    text = program.normalize_source(Path(source).read_text(encoding="utf-8-sig"))
    data = program.write(tpl, text)
    if program.read(data)[0] != text:
        raise AppError("what was written does not read back: do not install it")
    path = os.path.join(str(folder), f"{name}.hpappprgm")
    Path(path).write_bytes(data)
    return path
