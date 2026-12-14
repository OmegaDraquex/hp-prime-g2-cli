"""Standardized exit codes and USB/CLI exception hierarchy for hpprime."""

from __future__ import annotations

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_LINT = 2
EXIT_USB = 3


class USBDeviceError(RuntimeError):
    """Base error for USB HID discovery, locking, or mode issues."""

    error_type = "usb_error"


class USBDeviceNotFoundError(USBDeviceError):
    """Raised when no HP Prime G2 is detected on USB HID."""

    error_type = "usb_not_found"


class USBDeviceBusyError(USBDeviceError):
    """Raised when the HID handle cannot be opened (e.g. locked by Connectivity Kit)."""

    error_type = "usb_busy"


class USBUpdateModeError(USBDeviceError):
    """Raised when the HP Prime G2 is connected in firmware-update/recovery mode (PID=0x2541)."""

    error_type = "usb_update_mode"


class USBHIDMissingError(USBDeviceError):
    """Raised when hidapi (`import hid`) is not installed."""

    error_type = "usb_hid_missing"
