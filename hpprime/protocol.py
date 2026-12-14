"""USB HID V3 transport and session protocol for the HP Prime G2."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
import struct
import sys
import time
from typing import Any

from hpprime.errors import (
    USBDeviceBusyError,
    USBDeviceNotFoundError,
    USBHIDMissingError,
    USBUpdateModeError,
)

hid: Any = None


def _get_hid() -> Any:
    """Lazily import hidapi (`hid`) so offline CLI/MCP/tests run without USB drivers."""
    global hid
    if hid is not None:
        return hid
    try:
        import hid as _hid  # noqa: PLC0415
    except ImportError as exc:
        raise USBHIDMissingError(
            "Python package 'hidapi' (import hid) is not installed. "
            "Install it with: pip install hidapi"
        ) from exc
    hid = _hid
    return hid
from hpprime.files import (
    TYPE_LIST,
    TYPE_MATRIX,
    TYPE_PROGRAM,
    PrimeAppObject,
    PrimeObject,
    decode_f7_message,
    encode_app_object,
    encode_delete_object,
    encode_f7_object,
    encode_list_object,
    encode_matrix_object,
    encode_ppl_program,
)
from hpprime.remote import (
    CMD_SCREEN,
    KEY_GAP,
    PNG_SIG,
    RELEASE,
    SCREEN_FORMAT,
    convert_g2_screen_png,
    key_code,
    key_frame,
    keys_for_text,
    read_png,
    to_rgb,
)


@dataclass(slots=True)
class DeviceInfo:
    """Device identification metadata returned by the 0xFA ready/info probe."""

    protocol_version: int
    device_id: str
    firmware_version: str
    serial_number: str
    build_number: int


def chunk_v3_message(seq: int, payload: bytes) -> list[bytes]:
    """Split a V3 protocol message into 1024-byte HID interrupt reports."""
    first_body = payload[:1015]
    first = (
        b"\x01"
        + struct.pack("<II", seq, len(payload))
        + first_body
    ).ljust(HPPrimeG2.REPORT_SIZE, b"\x00")
    chunks = [first]

    offset = 1015
    chunk_id = 2
    while offset < len(payload):
        if chunk_id > 253:
            raise ValueError(
                f"Message too large ({len(payload)} bytes exceeds 253 HID chunks)"
            )
        part = payload[offset : offset + 1023]
        chunks.append((bytes([chunk_id]) + part).ljust(HPPrimeG2.REPORT_SIZE, b"\x00"))
        offset += 1023
        chunk_id += 1

    return chunks


def _hid_open_hint(platform: str | None = None) -> str:
    """Return an OS-specific troubleshooting hint when hidapi fails to open the device."""
    plat = (sys.platform if platform is None else platform).lower()
    if plat.startswith("win"):
        return "Make sure HP Connectivity Kit is closed (Windows does not share exclusive HID handles)."
    if plat.startswith("linux"):
        return (
            "Make sure no other tool is holding the device and install a udev rule "
            "granting access to VID=03f0 PID=2441 (see README)."
        )
    if plat == "darwin":
        return (
            "Make sure HP Connectivity Kit is closed and grant Input Monitoring "
            "permission to your terminal in System Settings -> Privacy & Security -> Input Monitoring."
        )
    return "Make sure HP Connectivity Kit is closed and verify OS USB HID permissions."


USB_VID = 0x03F0
USB_PID = 0x2441
USB_PID_UPDATE = 0x2541


class HPPrimeG2:
    """Context-managed USB HID client for the HP Prime G2 (VID=0x03F0, PID=0x2441)."""

    VID = USB_VID
    PID = USB_PID
    PID_UPDATE = USB_PID_UPDATE
    REPORT_SIZE = 1024

    def __init__(self) -> None:
        self._dev: Any = None
        self._host_seq = 0
        self._last_calc_seq = 0
        self._rx_queue: deque[bytes] = deque()

    def __enter__(self) -> HPPrimeG2:
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def open(self) -> None:
        """Open the USB HID handle to the connected HP Prime G2."""
        hid_mod = _get_hid()
        devices = hid_mod.enumerate(self.VID, self.PID)
        if not devices:
            update_devices = hid_mod.enumerate(self.VID, self.PID_UPDATE)
            if update_devices:
                raise USBUpdateModeError(
                    "HP Prime G2 detected in firmware-update/recovery mode "
                    f"(VID=0x{self.VID:04X}, PID=0x{self.PID_UPDATE:04X}). "
                    "Reboot the calculator into normal OS mode (PID=0x2441) or finish recovery "
                    "via HP Connectivity Kit."
                )
            raise USBDeviceNotFoundError(
                f"HP Prime G2 (VID=0x{self.VID:04X}, PID=0x{self.PID:04X}) not found on USB HID. "
                "Check the USB cable and make sure the calculator is awake."
            )

        dev = hid_mod.device()
        try:
            dev.open_path(devices[0]["path"])
        except OSError as exc:
            raise USBDeviceBusyError(
                f"Unable to open HP Prime G2 HID device: {exc}. {_hid_open_hint()}"
            ) from exc
        self._dev = dev
        self._rx_queue.clear()

    def close(self) -> None:
        """Close the HID handle if open."""
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def _require_dev(self) -> Any:
        if self._dev is None:
            raise RuntimeError("HID device is not open")
        return self._dev

    def _write_report(self, report: bytes) -> None:
        if len(report) != self.REPORT_SIZE:
            raise ValueError(f"Expected {self.REPORT_SIZE}-byte report, got {len(report)}")
        dev = self._require_dev()
        # hidapi expects a leading Report ID byte (0x00) for devices without Report IDs across OSes.
        written = dev.write(b"\x00" + report)
        if written <= 0:
            raise OSError(f"HID write failed (returned {written})")

    def _read_report(self, timeout_ms: int = 3000) -> bytes:
        dev = self._require_dev()
        data = dev.read(self.REPORT_SIZE, timeout_ms)
        if not data:
            raise TimeoutError(f"Timed out after {timeout_ms} ms waiting for HID packet")
        return bytes(data)

    def _drain_input(self) -> None:
        dev = self._require_dev()
        for _ in range(16):
            data = dev.read(self.REPORT_SIZE, 20)
            if not data:
                break

    def _next_packet(self, timeout_ms: int = 3000) -> bytes:
        """Return the next non-heartbeat HID report within timeout_ms."""
        if self._rx_queue:
            pkt = self._rx_queue.popleft()
            if pkt[:3] != b"\xfe\x01\xff":
                return pkt

        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while True:
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            pkt = self._read_report(remaining_ms)
            if pkt[:3] == b"\xfe\x01\xff":
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for non-heartbeat HID packet")
                continue
            return pkt

    def get_info(self, timeout_ms: int = 3000) -> DeviceInfo:
        """Send 0xFA ready/info probe and parse device metadata."""
        self._drain_input()
        probe = b"\x00\xfa".ljust(self.REPORT_SIZE, b"\x00")
        self._write_report(probe)

        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while True:
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            pkt = self._next_packet(remaining_ms)
            if pkt[:2] == b"\x00\xfa":
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for 0xFA info reply")

        proto_ver = pkt[2]
        device_id = pkt[7:71].decode("utf-16le", errors="replace").split("\x00", 1)[0]
        build_number = struct.unpack_from("<I", pkt, 0x4F)[0]
        firmware_version = pkt[0x53:0x63].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        serial_number = pkt[0x63:0x73].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        return DeviceInfo(
            protocol_version=proto_ver,
            device_id=device_id,
            firmware_version=firmware_version,
            serial_number=serial_number,
            build_number=build_number,
        )

    def connect(self) -> DeviceInfo:
        """Perform 0xFA probe, 0xEC transport reset, and 0xFD Protocol V3 negotiation."""
        info = self.get_info()
        self._write_report(b"\xff\xec".ljust(self.REPORT_SIZE, b"\x00"))
        time.sleep(0.03)

        self._host_seq = 0
        self._last_calc_seq = 0
        self._rx_queue.clear()

        negotiate = b"\xfd\x01\x00\x00\x00\x01\x03"
        self.send_message(negotiate)
        reply = self.recv_message()
        if len(reply) >= 2 and reply[0] == 0xFD and reply[1] != 0x03:
            self.send_message(negotiate)
            reply = self.recv_message()

        if len(reply) < 2 or reply[0] != 0xFD or reply[1] != 0x03:
            raise RuntimeError(f"Protocol V3 negotiation failed: {reply.hex(' ')}")

        return info

    def _send_ack(self, acked_seq: int, num_chunks: int) -> None:
        capacity = 1015 + (num_chunks - 1) * 1023
        pkt = (
            b"\xfe\x01"
            + struct.pack("<HII", num_chunks, capacity, acked_seq)
            + (b"\x00" * 4)
            + (b"\xff" * 8)
            + (b"\x00" * 8)
            + struct.pack("<I", self._host_seq)
        ).ljust(self.REPORT_SIZE, b"\x00")
        self._write_report(pkt)

    def send_message(self, payload: bytes, timeout_ms: int = 5000) -> None:
        """Send a V3 message and wait for its 0xFE 0x01 transport ACK."""
        self._host_seq += 1
        seq = self._host_seq
        for chunk in chunk_v3_message(seq, payload):
            self._write_report(chunk)

        deadline = time.monotonic() + (timeout_ms / 1000.0)
        deferred: list[bytes] = []
        try:
            while True:
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                pkt = self._next_packet(remaining_ms)
                if pkt[:2] == b"\xfe\x01":
                    acked_seq = struct.unpack_from("<I", pkt, 8)[0]
                    if acked_seq == seq:
                        return
                    continue
                deferred.append(pkt)
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for ACK of seq={seq}")
        finally:
            for item in reversed(deferred):
                self._rx_queue.appendleft(item)

    def recv_message(self, timeout_ms: int = 5000) -> bytes:
        """Receive a complete V3 message from the calculator and ACK it."""
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while True:
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            pkt = self._next_packet(remaining_ms)
            if pkt[0] == 0x01:
                break
            if pkt[:2] == b"\xfe\x01":
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for V3 message start chunk")

        calc_seq, msg_len = struct.unpack_from("<II", pkt, 1)
        self._last_calc_seq = calc_seq
        buf = bytearray(pkt[9:])
        num_chunks = 1 if msg_len <= 1015 else 1 + ((msg_len - 1015 + 1022) // 1023)

        for expected_chunk_id in range(2, num_chunks + 1):
            while True:
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                cont = self._next_packet(remaining_ms)
                if cont[:2] == b"\xfe\x01":
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"Timed out waiting for chunk {expected_chunk_id} of seq={calc_seq}"
                        )
                    continue
                break
            if cont[0] != expected_chunk_id:
                raise RuntimeError(
                    f"Out-of-order chunk {cont[0]} (expected {expected_chunk_id}) for seq={calc_seq}"
                )
            buf.extend(cont[1:])

        self._send_ack(calc_seq, num_chunks)
        return bytes(buf[:msg_len])

    def list_objects(self, timeout_ms: int = 10000) -> list[PrimeObject]:
        """Request calculator object list via 0xF9 and decode all 0xF7 entries."""
        self.send_message(b"\xf9", timeout_ms=timeout_ms)
        objects: list[PrimeObject] = []
        while True:
            msg = self.recv_message(timeout_ms=timeout_ms)
            if msg[0] == 0xF9:
                break
            if msg[0] == 0xF7:
                objects.append(decode_f7_message(msg))
        return objects

    def send_ppl(
        self,
        name: str,
        source: str,
        *,
        compress: bool | None = None,
        timeout_ms: int = 5000,
    ) -> None:
        """Encode and send a PPL program to the calculator."""
        wire_msg = encode_ppl_program(name, source, compress=compress)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def send_object(
        self,
        file_type: int,
        name: str,
        body: bytes,
        *,
        compress: bool | None = None,
        timeout_ms: int = 5000,
    ) -> None:
        """Encode and send an arbitrary 0xF7 object to the calculator."""
        wire_msg = encode_f7_object(file_type, name, body, compress=compress)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def send_app(
        self,
        app: PrimeAppObject,
        *,
        compress: bool | None = True,
        timeout_ms: int = 10000,
    ) -> None:
        """Encode and send a 0x02 App directory object to the calculator."""
        wire_msg = encode_app_object(app, compress=compress)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def send_matrix(
        self,
        name: str,
        hpmat_bytes: bytes,
        *,
        compress: bool | None = None,
        timeout_ms: int = 5000,
    ) -> None:
        """Encode and send a 0x04 Matrix (.hpmat) object to the calculator."""
        wire_msg = encode_matrix_object(name, hpmat_bytes, compress=compress)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def send_list(
        self,
        name: str,
        hplist_bytes: bytes,
        *,
        compress: bool | None = None,
        timeout_ms: int = 5000,
    ) -> None:
        """Encode and send a 0x03 List (.hplist) object to the calculator."""
        wire_msg = encode_list_object(name, hplist_bytes, compress=compress)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def delete_object(
        self,
        name: str,
        *,
        file_type: int = TYPE_PROGRAM,
        timeout_ms: int = 5000,
    ) -> None:
        """Delete an object on the calculator via 0xEB."""
        wire_msg = encode_delete_object(name, file_type=file_type)
        self.send_message(wire_msg, timeout_ms=timeout_ms)

    def delete_ppl(self, name: str, *, timeout_ms: int = 5000) -> None:
        """Delete a PPL program on the calculator."""
        self.delete_object(name, file_type=TYPE_PROGRAM, timeout_ms=timeout_ms)

    # ------------------------------------------------------------------
    # Legacy framing (0xFC screen capture & 0xEC key injection)
    # Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
    # ------------------------------------------------------------------

    def _write_legacy_frame(self, frame: bytes) -> None:
        if len(frame) > self.REPORT_SIZE:
            raise ValueError(
                f"Legacy frame too long ({len(frame)} bytes > {self.REPORT_SIZE})"
            )
        self._write_report(frame.ljust(self.REPORT_SIZE, b"\x00"))

    def _read_legacy_reply(
        self,
        command: int,
        *,
        first_timeout_ms: int = 8000,
        next_timeout_ms: int = 2000,
    ) -> bytes:
        data: bytearray | None = None
        size = 0
        sequence = 0
        deadline = time.monotonic() + (first_timeout_ms / 1000.0)
        while True:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                if data is None:
                    raise TimeoutError(
                        f"Timed out after {first_timeout_ms} ms waiting for 0x{command:02X} reply"
                    )
                raise TimeoutError(
                    f"Reply for 0x{command:02X} stopped after {len(data)} of {size} bytes"
                )
            pkt = self._read_report(remaining_ms)
            if not pkt or pkt[0] in (0xFE, 0xFF):
                continue
            if data is None:
                if len(pkt) < 7 or pkt[0] != 0x00 or pkt[1] != command:
                    continue
                size = struct.unpack_from(">I", pkt, 3)[0]
                data = bytearray(pkt[7:])
            else:
                sequence = (sequence + 1) & 0xFF
                if pkt[0] != sequence:
                    raise RuntimeError(
                        f"Out-of-order legacy reply: report {pkt[0]} (expected {sequence})"
                    )
                data.extend(pkt[1:])
            if len(data) >= size:
                return bytes(data[:size])
            deadline = time.monotonic() + (next_timeout_ms / 1000.0)

    def capture_screen_raw(self, *, timeout_ms: int = 8000) -> bytes:
        """Request the calculator LCD via ``0xFC 0x08`` and return the raw embedded PNG."""
        self._drain_input()
        self._write_legacy_frame(bytes([0x00, CMD_SCREEN, SCREEN_FORMAT]))
        data = self._read_legacy_reply(CMD_SCREEN, first_timeout_ms=timeout_ms)
        start = data.find(PNG_SIG)
        if start < 0:
            raise RuntimeError("Screen reply did not contain a PNG image")
        return data[start:]

    def capture_screen_png(self, *, timeout_ms: int = 8000) -> tuple[int, int, bytes]:
        """Capture the calculator screen and return ``(width, height, rgb_png_bytes)``."""
        raw_png = self.capture_screen_raw(timeout_ms=timeout_ms)
        return convert_g2_screen_png(raw_png)

    def capture_screen_rgb(self, *, timeout_ms: int = 8000) -> tuple[int, int, list[bytes]]:
        """Capture the calculator screen and return ``(width, height, rgb_rows)``."""
        raw_png = self.capture_screen_raw(timeout_ms=timeout_ms)
        width, height, rows = read_png(raw_png)
        return width, height, to_rgb(rows, width)

    def press_keys(
        self, keys: Sequence[str | int], *, gap: float = KEY_GAP
    ) -> list[int]:
        """Send one or more key presses over USB HID (validates all keys upfront)."""
        codes = [key_code(k) for k in keys]
        for code in codes:
            self._write_legacy_frame(key_frame(code))
            self._write_legacy_frame(RELEASE)
            if gap > 0:
                time.sleep(gap)
        return codes

    def type_text(
        self, text: str, *, press_enter: bool = False, gap: float = KEY_GAP
    ) -> list[str]:
        """Type ASCII letters and digits on the calculator, optionally pressing Enter."""
        names = keys_for_text(text)
        if press_enter:
            names.append("enter")
        self.press_keys(names, gap=gap)
        return names
