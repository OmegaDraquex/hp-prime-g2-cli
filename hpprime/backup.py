# Pre-overwrite backup and full calculator archive logic adapted from
# golba98/hp-prime-emulator (MIT License, Copyright (c) 2024 golba98) and
# BeatSkip/PrimeDev (MIT License, Copyright (c) 2022 Oscar Spierings).
"""Pre-overwrite backups and full calculator ZIP archive backup/restore."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING
import zipfile

from hpprime.files import (
    TYPE_APP,
    TYPE_APP_NOTE,
    TYPE_APP_PROGRAM,
    TYPE_LIST,
    TYPE_MATRIX,
    TYPE_NOTE,
    TYPE_PROGRAM,
    TYPE_SETTINGS,
    PrimeObject,
    decode_note_text,
    decode_ppl_source,
    encode_f7_object,
    decode_f7_message,
    parse_hpapp_body,
    write_hpappdir_from_wire,
)

if TYPE_CHECKING:
    from hpprime.protocol import DeviceInfo


DEFAULT_BACKUP_DIR = Path(".hpprime_backups")


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", name.strip())
    return cleaned or "object"


def save_pre_overwrite_backup(
    existing: PrimeObject,
    backup_dir: Path = DEFAULT_BACKUP_DIR,
    *,
    timestamp: str | None = None,
) -> Path:
    """Save a timestamped local backup of ``existing`` before overwriting it on the calculator."""
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = f"{_safe_stem(existing.name)}_{ts}"

    if existing.file_type in (TYPE_PROGRAM, TYPE_APP_PROGRAM):
        dest = backup_dir / f"{stem}.ppl"
        dest.write_text(decode_ppl_source(existing), encoding="utf-8", newline="\n")
        return dest
    if existing.file_type == TYPE_MATRIX:
        dest = backup_dir / f"{stem}.hpmat"
        dest.write_bytes(existing.body)
        return dest
    if existing.file_type == TYPE_LIST:
        dest = backup_dir / f"{stem}.hplist"
        dest.write_bytes(existing.body)
        return dest
    if existing.file_type in (TYPE_NOTE, TYPE_APP_NOTE):
        dest = backup_dir / f"{stem}.hpnote"
        dest.write_text(decode_note_text(existing), encoding="utf-8", newline="\n")
        return dest
    if existing.file_type == TYPE_APP:
        app_obj = parse_hpapp_body(existing.name, existing.body)
        container = backup_dir / stem
        return write_hpappdir_from_wire(app_obj, container)

    dest = backup_dir / f"{stem}.f7raw"
    dest.write_bytes(existing.raw)
    return dest


def write_backup_archive(
    objects: Sequence[PrimeObject],
    dest: Path,
    *,
    device_info: DeviceInfo | None = None,
    include_settings: bool = False,
) -> dict[str, object]:
    """Write calculator 0xF7 objects and manifest metadata into a `.zip` backup archive."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    selected = [
        obj for obj in objects if include_settings or obj.file_type != TYPE_SETTINGS
    ]
    entries: list[dict[str, object]] = []

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, obj in enumerate(selected, start=1):
            arc_name = f"objects/{idx:04d}_0x{obj.file_type:02x}_{_safe_stem(obj.name)}.f7body"
            zf.writestr(arc_name, obj.body)
            digest = hashlib.sha256(obj.body).hexdigest()
            entries.append(
                {
                    "index": idx,
                    "file_type": obj.file_type,
                    "type_name": obj.type_name,
                    "name": obj.name,
                    "size": len(obj.body),
                    "crc_ok": obj.crc_ok,
                    "compressed": obj.compressed,
                    "sha256": digest,
                    "archive_path": arc_name,
                }
            )

        manifest: dict[str, object] = {
            "schema_version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "include_settings": include_settings,
            "object_count": len(entries),
            "total_bytes": sum(int(e["size"]) for e in entries),
            "device": (
                {
                    "protocol_version": device_info.protocol_version,
                    "device_id": device_info.device_id,
                    "firmware_version": device_info.firmware_version,
                    "serial_number": device_info.serial_number,
                    "build_number": device_info.build_number,
                }
                if device_info is not None
                else None
            ),
            "objects": entries,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")

    return manifest


def read_backup_archive(src: Path) -> tuple[dict[str, object], list[PrimeObject]]:
    """Read and integrity-check a `.zip` backup archive into ``(manifest, objects)``."""
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(f"Backup archive not found: {src}")

    with zipfile.ZipFile(src, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        entries = manifest.get("objects", [])
        objects: list[PrimeObject] = []
        for entry in entries:
            arc_path = str(entry["archive_path"])
            body = zf.read(arc_path)
            expected_hash = entry.get("sha256")
            if expected_hash:
                actual_hash = hashlib.sha256(body).hexdigest()
                if actual_hash != expected_hash:
                    raise ValueError(
                        f"Checksum mismatch for {entry.get('name')!r} ({arc_path})"
                    )
            file_type = int(entry["file_type"])
            name = str(entry["name"])
            compressed = bool(entry.get("compressed", False))
            wire_msg = encode_f7_object(file_type, name, body, compress=compressed)
            objects.append(decode_f7_message(wire_msg))

    return manifest, objects
