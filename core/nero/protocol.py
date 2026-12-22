"""Clean NERO CAN protocol encoder/decoder and thread-safe feedback state."""
from __future__ import annotations

import math
import struct
import threading
import time
from typing import Sequence

from .messages import STATE, status_words

# Conservative joint bounds in degrees (J1..J7).
BOUNDS: tuple[tuple[float, float], ...] = (
    (-154.0, 154.0),
    (-99.0, 99.0),
    (-157.0, 157.0),
    (-57.0, 122.0),
    (-157.0, 157.0),
    (-41.0, 49.0),
    (-89.0, 89.0),
)
ZERO_DEG: tuple[float, ...] = (0.0,) * 7
INITIAL_DEG: tuple[float, ...] = (0.0, 2.0, 2.0, 2.0, 2.0, 0.0, 0.0)
MAX_TRAVEL_DEG = 180.0

# NERO CAN IDs
ID_MODE = 0x151
IDS_JOINT_CMD = (0x155, 0x156, 0x157, 0x170)
ID_ENABLE = 0x471
ID_FIRMWARE = 0x4AF

ID_STATUS = 0x2A1
IDS_POSE = (0x2A2, 0x2A3, 0x2A4)
IDS_JOINTS = (0x2A5, 0x2A6, 0x2A7, 0x2A9)
ID_GRIPPER = 0x2A8
IDS_HIGH = tuple(range(0x251, 0x258))
IDS_LOW = tuple(range(0x261, 0x268))


def validate_joints(angles_deg: Sequence[float]) -> list[float]:
    if len(angles_deg) != 7:
        raise ValueError(f"需要 7 个关节角，收到 {len(angles_deg)} 个")
    out: list[float] = []
    for i, (val, (lo, hi)) in enumerate(zip(angles_deg, BOUNDS), 1):
        v = float(val)
        if not math.isfinite(v):
            raise ValueError(f"J{i} 角度无效: {val}")
        if not (lo <= v <= hi):
            raise ValueError(f"J{i} 目标角 {v:.3f}° 超出限位 [{lo}°, {hi}°]")
        out.append(v)
    return out


def validate_speed(percent: int) -> int:
    if isinstance(percent, bool) or not isinstance(percent, int) or not (1 <= percent <= 100):
        raise ValueError("速度百分比须为 1–100 的整数")
    return percent


def encode_firmware_query() -> list[tuple[int, bytes]]:
    return [(ID_FIRMWARE, b"\x01")]


def encode_enable(enable: bool, joint_index: int = 8) -> list[tuple[int, bytes]]:
    # On NERO, joint_index=8 targets all 7 arm joints; flag 2=enable, 1=disable.
    flag = 2 if enable else 1
    return [(ID_ENABLE, bytes((joint_index, flag, 0, 0, 0, 0, 0, 0)))]


def encode_mode(speed_percent: int, move_mode: int = 1) -> list[tuple[int, bytes]]:
    """Return CAN mode/speed frames: set CAN control + speed + MOVE_J (move_mode=1)."""
    spd = validate_speed(speed_percent)
    return [
        (ID_MODE, bytes((1, 0xFF, spd, 0, 0, 0, 0, 0))),
        (ID_MODE, bytes((1, move_mode, spd, 0, 0, 0, 0, 0))),
    ]


def encode_joint_target(angles_deg: Sequence[float]) -> list[tuple[int, bytes]]:
    q = validate_joints(angles_deg)
    mdeg = [round(v * 1000.0) for v in q]
    body = struct.pack(">7i4x", *mdeg)
    return [(cid, body[8 * i : 8 * i + 8]) for i, cid in enumerate(IDS_JOINT_CMD)]


class ArmState:
    """Thread-safe live feedback state updated continuously by the CAN RX thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._joint_parts: dict[int, bytes] = {}
        self._pose_parts: dict[int, bytes] = {}
        self.q_deg: list[float] | None = None
        self.flange_pose: list[float] | None = None  # [x_m, y_m, z_m, roll_rad, pitch_rad, yaw_rad]
        self.status_bytes: bytes | None = None
        self.enable_bits: list[int | None] = [None] * 7
        self.velocity_rad_s: list[float] = [0.0] * 7
        self.current_a: list[float] = [0.0] * 7
        self.voltage_v: list[float] = [0.0] * 7
        self.driver_temp_c: list[int] = [0] * 7
        self.motor_temp_c: list[int] = [0] * 7
        self.firmware: str | None = None
        self.firmware_raw: bytes | None = None
        self.last_rx_mono: float = 0.0
        self.last_joint_mono: float = 0.0
        self.rx_frames: int = 0
        self._joint_times: list[float] = []
        self._updated = threading.Condition(self._lock)

    def ingest(self, can_id: int, data: bytes, timestamp: float | None = None) -> None:
        now = time.monotonic() if timestamp is None else timestamp
        with self._lock:
            self.rx_frames += 1
            self.last_rx_mono = now

            if can_id == ID_STATUS and len(data) == 8:
                self.status_bytes = bytes(data)

            elif can_id in IDS_JOINTS and len(data) == 8:
                self._joint_parts[can_id] = bytes(data)
                if len(self._joint_parts) == 4:
                    raw = b"".join(self._joint_parts[k] for k in IDS_JOINTS)
                    vals = struct.unpack(">7i", raw[:28])
                    if all(abs(v) <= 360_000 for v in vals):
                        self.q_deg = [v / 1000.0 for v in vals]
                        self.last_joint_mono = now
                        self._joint_times = (self._joint_times[-29:] + [now])

            elif can_id in IDS_POSE and len(data) == 8:
                self._pose_parts[can_id] = bytes(data)
                if len(self._pose_parts) == 3:
                    raw = b"".join(self._pose_parts[k] for k in IDS_POSE)
                    vals = struct.unpack(">6i", raw)
                    self.flange_pose = [
                        vals[0] / 1_000_000.0,
                        vals[1] / 1_000_000.0,
                        vals[2] / 1_000_000.0,
                        math.radians(vals[3] / 1000.0),
                        math.radians(vals[4] / 1000.0),
                        math.radians(vals[5] / 1000.0),
                    ]

            elif can_id in IDS_HIGH and len(data) == 8:
                idx = can_id - IDS_HIGH[0]
                speed_mrad, current_ma, _pos_mrad = struct.unpack(">hHi", data)
                self.velocity_rad_s[idx] = speed_mrad / 1000.0
                self.current_a[idx] = current_ma / 1000.0

            elif can_id in IDS_LOW and len(data) == 8:
                idx = can_id - IDS_LOW[0]
                vol_10, drv_c, mot_c, flags, _bus = struct.unpack(">HhbBH", data)
                self.voltage_v[idx] = vol_10 / 10.0
                self.driver_temp_c[idx] = drv_c
                self.motor_temp_c[idx] = mot_c
                self.enable_bits[idx] = (flags >> 6) & 1

            elif can_id == ID_FIRMWARE and len(data) == 8:
                self.firmware_raw = bytes(data)
                self.firmware = f"{int(data[6])}.{int(data[7]):02d}"

            self._updated.notify_all()

    def wait_ready(self, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._lock:
            while self.q_deg is None or self.status_bytes is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._updated.wait(min(remaining, 0.05))
            return True

    def wait_firmware(self, timeout: float = 1.0) -> str | None:
        deadline = time.monotonic() + timeout
        with self._lock:
            while self.firmware is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._updated.wait(min(remaining, 0.05))
            return self.firmware

    def snapshot(self) -> dict:
        with self._lock:
            hz = 0.0
            if len(self._joint_times) >= 2:
                span = self._joint_times[-1] - self._joint_times[0]
                if span > 0:
                    hz = round((len(self._joint_times) - 1) / span, 1)
            status = self.status_bytes or bytes(8)
            bits = [0 if b is None else b for b in self.enable_bits]
            return {
                "ready": self.q_deg is not None and self.status_bytes is not None,
                "q_deg": list(self.q_deg) if self.q_deg is not None else None,
                "flange": list(self.flange_pose) if self.flange_pose is not None else None,
                "bits": bits,
                "enabled": all(b == 1 for b in bits) and all(b is not None for b in self.enable_bits),
                "velocity": list(self.velocity_rad_s),
                "current": list(self.current_a),
                "voltage": list(self.voltage_v),
                "driver_temp": list(self.driver_temp_c),
                "motor_temp": list(self.motor_temp_c),
                "status_hex": status.hex(),
                "state_code": status[1],
                "state": STATE[status[1]] if status[1] < len(STATE) else f"状态 0x{status[1]:02X}",
                "detail": status_words(status),
                "moving": status[4] != 0,
                "singular": status[1] == 3,
                "error_code": int.from_bytes(status[6:8], "big"),
                "firmware": self.firmware,
                "rx_frames": self.rx_frames,
                "rx_hz": hz,
                "age_ms": round((time.monotonic() - self.last_rx_mono) * 1000.0, 1) if self.last_rx_mono else None,
            }
