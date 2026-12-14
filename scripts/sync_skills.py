"""Synchronize or verify `.claude/skills/` against canonical `.agents/skills/`."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / ".agents" / "skills"
DST = ROOT / ".claude" / "skills"


def _iter_files(base: Path) -> dict[Path, bytes]:
    if not base.is_dir():
        return {}
    out: dict[Path, bytes] = {}
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[p.relative_to(base)] = p.read_bytes()
    return out


def check_sync(src: Path = SRC, dst: Path = DST) -> list[str]:
    src_files = _iter_files(src)
    dst_files = _iter_files(dst)
    diffs: list[str] = []
    for rel in sorted(set(src_files) | set(dst_files)):
        if rel not in src_files:
            diffs.append(f"extra in {dst.name}: {rel.as_posix()}")
        elif rel not in dst_files:
            diffs.append(f"missing in {dst.name}: {rel.as_posix()}")
        elif src_files[rel] != dst_files[rel]:
            diffs.append(f"differs: {rel.as_posix()}")
    return diffs


def sync_skills(src: Path = SRC, dst: Path = DST) -> int:
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    return len(_iter_files(dst))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if .claude/skills differs from .agents/skills.",
    )
    args = parser.parse_args(argv)

    if args.check:
        diffs = check_sync()
        if diffs:
            for line in diffs:
                print(line, file=sys.stderr)
            return 1
        print("Skills in .claude/skills match .agents/skills.")
        return 0

    count = sync_skills()
    print(f"Synced {count} file(s) from .agents/skills to .claude/skills.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
