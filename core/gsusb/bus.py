"""Reusable macOS gs_usb CAN bus transport + in-memory mock bus for tests."""
from __future__ import annotations

from collections import deque
import ctypes as ct
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time

RX_ECHO_ID = 0xFFFFFFFF


@dataclass(frozen=True)
class CanFrame:
    can_id: int
    data: bytes
    dlc: int = 8
    timestamp: float = 0.0
    is_echo: bool = False
    flags: int = 0


def _compile_driver() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "native/gsusb_mac.dylib"
    src = Path(__file__).resolve().with_name("gsusb_mac.m")
    cache_dir = src.parent.parent / ".cache"
    cache_dir.mkdir(exist_ok=True)
    digest = sha256(src.read_bytes() + platform.machine().encode()).hexdigest()[:16]
    dest = cache_dir / f"gsusb_mac-{digest}.dylib"
    if not dest.is_file():
        tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
        subprocess.run(
            [
                "/usr/bin/clang", "-Wall", "-Wextra", "-Werror", "-O2",
                "-fobjc-arc", "-fvisibility=hidden", "-dynamiclib",
                "-framework", "IOKit", "-framework", "Foundation", "-framework", "IOUSBHost",
                str(src), "-o", str(tmp),
            ],
            check=True,
            timeout=30,
        )
        tmp.replace(dest)
    return dest


@lru_cache(maxsize=1)
def load_driver() -> ct.CDLL:
    lib = ct.CDLL(str(_compile_driver()))
    lib.gsusb_timing_test.argtypes = []
    lib.gsusb_timing_test.restype = ct.c_int

    lib.gsusb_list.argtypes = [ct.c_char_p, ct.c_int]
    lib.gsusb_list.restype = ct.c_int

    lib.gsusb_open.argtypes = [ct.c_char_p, ct.c_uint32, ct.c_int, ct.c_char_p, ct.c_int]
    lib.gsusb_open.restype = ct.c_void_p

    lib.gsusb_send.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint8, ct.c_double]
    lib.gsusb_send.restype = ct.c_int

    lib.gsusb_recv.argtypes = [
        ct.c_void_p,
        ct.POINTER(ct.c_uint32),
        ct.POINTER(ct.c_uint8),
        ct.POINTER(ct.c_uint8),
        ct.POINTER(ct.c_uint32),
        ct.POINTER(ct.c_uint8),
        ct.POINTER(ct.c_double),
        ct.c_double,
    ]
    lib.gsusb_recv.restype = ct.c_int

    lib.gsusb_close.argtypes = [ct.c_void_p]
    lib.gsusb_close.restype = ct.c_int
    return lib


def list_adapters() -> list[dict[str, str]]:
    """Enumerate all connected gs_usb adapters without opening any CAN channel."""
    lib = load_driver()
    buf = ct.create_string_buffer(8192)
    rc = lib.gsusb_list(buf, len(buf))
    if rc < 0:
        return []
    return json.loads(buf.value.decode("utf-8"))


class MacGsUsbBus:
    """Persistent gs_usb CAN bus backed by the precompiled IOUSBHost dylib."""

    def __init__(self, serial: str | None = None, bitrate: int = 1_000_000, *, listen_only: bool = False):
        self.serial = serial or ""
        self.bitrate = int(bitrate)
        self.listen_only = bool(listen_only)
        self._lib = load_driver()
        err = ct.create_string_buffer(512)
        handle = self._lib.gsusb_open(
            self.serial.encode("utf-8") if self.serial else None,
            self.bitrate,
            1 if self.listen_only else 0,
            err,
            len(err),
        )
        if not handle:
            raise RuntimeError(err.value.decode("utf-8", errors="replace") or "打开 gs_usb 设备失败")
        self._handle = handle
        self._tx_lock = threading.Lock()
        self._closed = False

    def send(self, can_id: int, data: bytes, timeout: float = 0.2) -> None:
        if self._closed or not self._handle:
            raise RuntimeError("CAN 通道已关闭")
        payload = bytes(data)
        if len(payload) > 8:
            raise ValueError(f"CAN DLC 超过 8 字节: {len(payload)}")
        buf = (ct.c_uint8 * len(payload))(*payload) if payload else None
        with self._tx_lock:
            rc = self._lib.gsusb_send(self._handle, int(can_id), buf, len(payload), float(timeout))
        if rc != 0:
            raise RuntimeError(f"CAN 发送失败 (id=0x{can_id:X}, rc={rc})")

    def recv(self, timeout: float = 0.1) -> CanFrame | None:
        if self._closed or not self._handle:
            return None
        cid = ct.c_uint32()
        raw = (ct.c_uint8 * 8)()
        dlc = ct.c_uint8()
        echo_id = ct.c_uint32()
        flags = ct.c_uint8()
        ts = ct.c_double()
        rc = self._lib.gsusb_recv(
            self._handle,
            ct.byref(cid),
            raw,
            ct.byref(dlc),
            ct.byref(echo_id),
            ct.byref(flags),
            ct.byref(ts),
            float(timeout),
        )
        if rc == 0:
            return None
        if rc < 0:
            if self._closed:
                return None
            raise RuntimeError(f"CAN 接收中断 (rc={rc})")
        length = min(int(dlc.value), 8)
        return CanFrame(
            can_id=int(cid.value),
            data=bytes(raw[:length]),
            dlc=length,
            timestamp=float(ts.value),
            is_echo=(int(echo_id.value) != RX_ECHO_ID),
            flags=int(flags.value),
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        handle, self._handle = self._handle, None
        if handle:
            self._lib.gsusb_close(handle)

    def __enter__(self) -> MacGsUsbBus:
        return self

    def __exit__(self, *_) -> None:
        self.close()


class MemoryBus:
    """In-memory CAN bus for offline testing without real hardware."""

    def __init__(self, on_send=None):
        self.sent: list[CanFrame] = []
        self._rx: deque[CanFrame] = deque()
        self._cond = threading.Condition()
        self._on_send = on_send
        self._closed = False

    def inject(self, can_id: int, data: bytes, *, timestamp: float | None = None, is_echo: bool = False) -> None:
        frame = CanFrame(
            can_id=int(can_id),
            data=bytes(data),
            dlc=len(data),
            timestamp=time.monotonic() if timestamp is None else timestamp,
            is_echo=is_echo,
        )
        with self._cond:
            self._rx.append(frame)
            self._cond.notify_all()

    def send(self, can_id: int, data: bytes, timeout: float = 0.2) -> None:
        if self._closed:
            raise RuntimeError("CAN 通道已关闭")
        frame = CanFrame(can_id=int(can_id), data=bytes(data), dlc=len(data), timestamp=time.monotonic())
        self.sent.append(frame)
        if self._on_send:
            self._on_send(self, frame)

    def recv(self, timeout: float = 0.1) -> CanFrame | None:
        with self._cond:
            if not self._rx and not self._closed:
                self._cond.wait(timeout)
            if self._rx:
                return self._rx.popleft()
            return None

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
