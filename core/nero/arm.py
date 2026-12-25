"""Persistent, practical Python SDK for AgileX NERO arms on macOS."""
from __future__ import annotations

import math
import threading
import time
from typing import Sequence

from gsusb.bus import MacGsUsbBus
from gsusb.devices import ROLES, load_config, resolve_serial, save_config
from .kinematics import fk_deg, jacobian_rank, pretty_pose, solve_ik
from .protocol import (
    BOUNDS,
    INITIAL_DEG,
    MAX_TRAVEL_DEG,
    PARK_DEG,
    READY_DEG,
    ZERO_DEG,
    ArmState,
    encode_can_ctrl,
    encode_enable,
    encode_firmware_query,
    encode_gripper,
    encode_joint_target,
    encode_mode,
    encode_reset,
    validate_joints,
    validate_speed,
)


class NeroArm:
    """Persistent connection to a single NERO arm over macOS gs_usb.

    Example::

        with NeroArm("left", speed=15) as arm:
            arm.enable()
            arm.move_joint(1, 5.0, relative=True, wait=True)
            print(arm.joints)
    """

    def __init__(
        self,
        side: str = "left",
        *,
        serial: str | None = None,
        bitrate: int | None = None,
        speed: int | None = None,
        bus=None,
        max_travel_deg: float = MAX_TRAVEL_DEG,
        mode_settle_s: float = 0.02,
    ) -> None:
        if side not in ROLES:
            raise ValueError("机械臂侧别必须为 left 或 right")
        self.side = side
        self._explicit_serial = serial
        self._explicit_bitrate = bitrate
        cfg = load_config()[side]
        self.serial: str = serial or cfg["serial"]
        self.bitrate: int = int(bitrate or cfg["bitrate"])
        self._speed: int = validate_speed(speed if speed is not None else cfg["speed_percent"])
        self.max_travel_deg = float(max_travel_deg)
        self.mode_settle_s = max(0.0, float(mode_settle_s))

        self._injected_bus = bus
        self._bus = None
        self.state = ArmState()
        self._stop = threading.Event()
        self._rx_thread: threading.Thread | None = None
        self._rx_error: str | None = None
        self._mode_sent_speed: int | None = None
        self._lock = threading.Lock()

    @property
    def connected(self) -> bool:
        return self._bus is not None and not self._stop.is_set()

    @property
    def speed(self) -> int:
        return self._speed

    def set_speed_percent(self, percent: int, *, persist: bool = False) -> NeroArm:
        self._speed = validate_speed(percent)
        self._mode_sent_speed = None
        if persist:
            cfg = load_config()
            cfg[self.side]["speed_percent"] = self._speed
            save_config(cfg)
        return self

    def connect(self, *, wait_feedback: float = 1.5, listen_only: bool = False) -> NeroArm:
        with self._lock:
            if self.connected:
                return self
            self._stop.clear()
            self._rx_error = None
            self._mode_sent_speed = None
            self.state = ArmState()

            if self._injected_bus is not None:
                self._bus = self._injected_bus
            else:
                serial, bitrate = resolve_serial(self.side, self._explicit_serial)
                self.serial = serial
                self.bitrate = self._explicit_bitrate or bitrate
                self._bus = MacGsUsbBus(self.serial, self.bitrate, listen_only=listen_only)

            self._rx_thread = threading.Thread(
                target=self._rx_loop, name=f"nero-rx-{self.side}", daemon=True
            )
            self._rx_thread.start()

        if wait_feedback > 0:
            self.state.wait_ready(timeout=wait_feedback)
        return self

    def disconnect(self) -> None:
        with self._lock:
            self._stop.set()
            bus, self._bus = self._bus, None
            thread, self._rx_thread = self._rx_thread, None
            self._mode_sent_speed = None
        if bus is not None and bus is not self._injected_bus:
            try:
                bus.close()
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.5)

    def __enter__(self) -> NeroArm:
        return self.connect()

    def __exit__(self, *_) -> None:
        self.disconnect()

    def _rx_loop(self) -> None:
        while not self._stop.is_set():
            bus = self._bus
            if bus is None:
                break
            try:
                frame = bus.recv(timeout=0.05)
            except Exception as exc:
                if not self._stop.is_set():
                    self._rx_error = str(exc)
                break
            if frame is None or frame.is_echo:
                continue
            self.state.ingest(frame.can_id, frame.data, frame.timestamp)

    def _send_frames(self, frames: Sequence[tuple[int, bytes]]) -> None:
        if not self.connected or self._bus is None:
            raise RuntimeError(f"{ROLES[self.side]}未连接，请先调用 connect()")
        for cid, data in frames:
            self._bus.send(cid, data)

    def _ensure_mode(self, percent: int | None = None, *, force: bool = False) -> int:
        spd = validate_speed(self._speed if percent is None else percent)
        if force or self._mode_sent_speed != spd:
            frames = encode_mode(spd, move_mode=1)
            gap = self.mode_settle_s / len(frames) if self.mode_settle_s > 0 else 0.0
            for cid, data in frames:
                self._send_frames([(cid, data)])
                if gap > 0:
                    time.sleep(gap)
            self._mode_sent_speed = spd
        return spd

    @property
    def joints(self) -> list[float] | None:
        """Latest 7 joint angles in degrees, or None if no feedback yet."""
        return self.state.snapshot()["q_deg"]

    @property
    def flange(self) -> list[float] | None:
        """Latest flange pose [x_m, y_m, z_m, roll_rad, pitch_rad, yaw_rad]."""
        snap = self.state.snapshot()
        if snap["flange"] is not None:
            return snap["flange"]
        if snap["q_deg"] is not None:
            return fk_deg(snap["q_deg"])
        return None

    def status(self) -> dict:
        """Return live telemetry snapshot (instant, non-blocking)."""
        snap = self.state.snapshot()
        q = snap["q_deg"]
        pose = snap["flange"] if snap["flange"] is not None else (fk_deg(q) if q is not None else None)
        warning = "，".join(
            f"J{i} 反馈角 {v:.3f}° 超出软件目标范围 [{lo:g}°, {hi:g}°]"
            for i, (v, (lo, hi)) in enumerate(zip(q or (), BOUNDS), 1)
            if not lo <= v <= hi
        )
        if warning:
            snap["detail"] += " · " + warning
        snap.update(
            side=self.side,
            feedback_warning=warning,
            serial=self.serial,
            connected=self.connected,
            rx_error=self._rx_error,
            speed_percent=self._speed,
            rank=jacobian_rank(q) if q is not None else None,
            pose=pretty_pose(pose) if pose is not None else None,
            measured=snap["flange"] is not None,
        )
        return snap

    def read_status(self, *, timeout: float = 1.5) -> dict:
        """Return fresh telemetry; auto-connects transiently if not already connected."""
        if self.connected:
            if not self.state.snapshot()["ready"]:
                self.state.wait_ready(timeout=timeout)
            return self.status()
        with self:
            if not self.state.wait_ready(timeout=timeout):
                raise RuntimeError(f"{ROLES[self.side]}在 {timeout:g} 秒内未收到 CAN 反馈")
            return self.status()

    def read_firmware(self, *, timeout: float = 1.0) -> str:
        """Query firmware version from the arm controller."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0.3)
        try:
            self._send_frames(encode_firmware_query())
            ver = self.state.wait_firmware(timeout=timeout)
            if ver is None:
                raise RuntimeError(f"{ROLES[self.side]}未返回固件版本")
            return ver
        finally:
            if transient:
                self.disconnect()

    def get_gripper_status(self, *, timeout: float = 1.5) -> dict:
        """Read AGX feedback. Width is in metres, angle in degrees and force in N."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0)
        try:
            seq = 0 if transient else self.state.gripper_seq
            feedback = self.state.wait_gripper(timeout, after=seq)
            if feedback is None:
                raise TimeoutError(f"{ROLES[self.side]}未收到夹爪反馈")
            return feedback
        finally:
            if transient:
                self.disconnect()

    def _move_gripper(self, mode: str, value: float, force: float) -> None:
        frame = encode_gripper(mode, value, force)
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0)
        try:
            self._send_frames([frame])
        finally:
            if transient:
                self.disconnect()

    def move_gripper_m(self, value: float = 0.0, force: float = 1.0) -> None:
        """Send a gripper width in metres and force in newtons."""
        self._move_gripper("width", value, force)

    def move_gripper_deg(self, value: float = 0.0, force: float = 1.0) -> None:
        """Send a gripper angle in degrees and force in newtons."""
        self._move_gripper("angle", value, force)

    def disable_gripper(self, *, timeout: float = 1.5) -> bool:
        """Disable only the gripper in its current mode and verify new feedback."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0)
        try:
            feedback = self.state.wait_gripper(timeout, after=0 if transient else self.state.gripper_seq)
            if feedback is None:
                raise TimeoutError(f"{ROLES[self.side]}未收到夹爪模式，未发送失能指令")
            self._send_frames([encode_gripper(feedback["mode"], 0, 0, enable=False)])
            return self.state.wait_gripper(timeout, after=self.state.gripper_seq, disabled=True) is not None
        finally:
            if transient:
                self.disconnect()

    def reset(self, *, settle: float = 0.2) -> dict:
        """Send 0x150 reset/recovery to clear E-stop or fault state."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0.5)
        try:
            self._send_frames(encode_reset())
            self._mode_sent_speed = None
            if settle > 0:
                time.sleep(settle)
            return self.status()
        finally:
            if transient:
                self.disconnect()

    def enable(self, *, wait: bool = True, timeout: float = 2.0) -> dict:
        """Switch into CAN control mode if needed, then enable all 7 arm joints."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0.5)
        try:
            # Align with official pyAgxArm v112+: ensure ctrl_mode == CAN_CTRL (1) before 0x471.
            can_deadline = time.monotonic() + 0.3
            toggle = 1
            while time.monotonic() < can_deadline:
                snap = self.status()
                if snap["ready"] and snap["ctrl_mode"] == 1:
                    break
                self._send_frames(encode_can_ctrl(self._speed, can_push=toggle))
                toggle ^= 1
                time.sleep(0.02)

            self._send_frames(encode_enable(True))
            self._mode_sent_speed = None
            if wait:
                deadline = time.monotonic() + timeout
                retried = False
                while time.monotonic() < deadline:
                    snap = self.status()
                    if snap["enabled"]:
                        return snap
                    if not retried and deadline - time.monotonic() < timeout * 0.65:
                        if snap["ready"] and snap["ctrl_mode"] != 1:
                            self._send_frames(encode_can_ctrl(self._speed, can_push=1))
                            time.sleep(0.02)
                        self._send_frames(encode_enable(True))
                        retried = True
                    time.sleep(0.03)
                snap = self.status()
                if not snap["enabled"]:
                    off = "、".join(f"J{i}" for i, b in enumerate(snap["bits"], 1) if not b)
                    raise RuntimeError(
                        f"{ROLES[self.side]}上使能未完成（{sum(snap['bits'])}/7，"
                        f"未使能: {off or '无反馈'} · {snap['detail']}）"
                    )
            return self.status()
        finally:
            if transient:
                self.disconnect()

    def disable(self, *, wait: bool = True, timeout: float = 2.0) -> dict:
        """Disable all 7 arm joints. Ensure the arm is mechanically supported."""
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=0.5)
        try:
            self._send_frames(encode_enable(False))
            self._mode_sent_speed = None
            if wait:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    snap = self.status()
                    if snap["ready"] and not any(snap["bits"]):
                        return snap
                    time.sleep(0.03)
            return self.status()
        finally:
            if transient:
                self.disconnect()

    def wait_until_reached(
        self,
        target_deg: Sequence[float],
        *,
        tol_deg: float = 0.5,
        timeout: float = 30.0,
    ) -> dict:
        """Wait until all 7 joints are within tol_deg of target_deg."""
        target = [float(x) for x in target_deg]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snap = self.status()
            q = snap["q_deg"]
            if q is not None and max(abs(a - b) for a, b in zip(q, target)) <= tol_deg:
                return snap
            time.sleep(0.03)
        raise TimeoutError(f"{ROLES[self.side]}等待到位超时 ({timeout:g}s)")

    def move_j(
        self,
        angles_deg: Sequence[float],
        *,
        speed: int | None = None,
        wait: bool = False,
        tol_deg: float = 0.5,
        timeout: float = 30.0,
        force_mode: bool = False,
    ) -> dict:
        """Send a 7-axis MOVE_J target in degrees.

        When ``wait=False`` (default for persistent streaming), returns immediately
        so callers can stream continuous trajectories or rapid jogs.
        """
        target = validate_joints(angles_deg)
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=1.0)
        try:
            q = self.joints
            if q is not None:
                travel = max(abs(a - b) for a, b in zip(q, target))
                if travel > self.max_travel_deg:
                    raise ValueError(f"单次最大关节行程 {travel:.1f}° 超过上限 {self.max_travel_deg:g}°")
            self._ensure_mode(speed, force=force_mode)
            self._send_frames(encode_joint_target(target))
            if wait or transient:
                return self.wait_until_reached(target, tol_deg=tol_deg, timeout=timeout)
            return self.status()
        finally:
            if transient:
                self.disconnect()

    def move_joint(
        self,
        joint: int,
        degrees: float,
        *,
        relative: bool = False,
        speed: int | None = None,
        wait: bool = False,
        tol_deg: float = 0.5,
        timeout: float = 30.0,
    ) -> dict:
        """Move a single joint (1–7) to an absolute angle or by a relative delta (deg)."""
        if not isinstance(joint, int) or not (1 <= joint <= 7):
            raise ValueError("关节编号须为 1–7")
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=1.0)
        try:
            q = self.joints
            if q is None:
                if not self.state.wait_ready(timeout=1.5):
                    raise RuntimeError(f"{ROLES[self.side]}尚未收到当前关节角反馈")
                q = self.joints
            assert q is not None
            target = list(q)
            target[joint - 1] = (target[joint - 1] + float(degrees)) if relative else float(degrees)
            return self.move_j(target, speed=speed, wait=wait or transient, tol_deg=tol_deg, timeout=timeout)
        finally:
            if transient:
                self.disconnect()

    def go_initial(self, *, speed: int | None = None, wait: bool = False, timeout: float = 30.0) -> dict:
        """Move to the non-singular near-zero initial pose (0, 2, 2, 2, 2, 0, 0)."""
        return self.move_j(INITIAL_DEG, speed=speed, wait=wait, timeout=timeout)

    def go_park(self, *, speed: int | None = None, wait: bool = False, timeout: float = 30.0) -> dict:
        """Move to this arm's park pose. Leave arm and gripper power unchanged."""
        return self.move_j(PARK_DEG[self.side], speed=speed, wait=wait, timeout=timeout)

    def go_ready(self, *, speed: int | None = None, wait: bool = False, timeout: float = 30.0) -> dict:
        """Move to this arm's ready pose."""
        return self.move_j(READY_DEG[self.side], speed=speed, wait=wait, timeout=timeout)

    def go_zero(self, *, speed: int | None = None, wait: bool = False, timeout: float = 30.0) -> dict:
        """Move all 7 joints to 0°."""
        return self.move_j(ZERO_DEG, speed=speed, wait=wait, timeout=timeout)

    def move_p(
        self,
        xyz_mm: Sequence[float],
        rpy_deg: Sequence[float] | None = None,
        *,
        speed: int | None = None,
        wait: bool = False,
        tol_deg: float = 0.5,
        timeout: float = 30.0,
    ) -> dict:
        """Move flange to absolute xyz (mm) and optional rpy (deg) via local IK + MOVE_J."""
        if len(xyz_mm) != 3:
            raise ValueError("xyz_mm 须包含 3 个数值")
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=1.0)
        try:
            q = self.joints
            if q is None:
                if not self.state.wait_ready(timeout=1.5):
                    raise RuntimeError(f"{ROLES[self.side]}尚未收到当前关节角反馈")
                q = self.joints
            assert q is not None
            cur_pose = self.flange or fk_deg(q)
            rpy_rad = (
                [math.radians(float(a)) for a in rpy_deg]
                if rpy_deg is not None
                else list(cur_pose[3:])
            )
            target_pose = [float(v) / 1000.0 for v in xyz_mm] + rpy_rad
            target_q = solve_ik(q, target_pose)
            return self.move_j(target_q, speed=speed, wait=wait or transient, tol_deg=tol_deg, timeout=timeout)
        finally:
            if transient:
                self.disconnect()

    def offset(
        self,
        delta_mm: Sequence[float],
        *,
        speed: int | None = None,
        wait: bool = False,
        tol_deg: float = 0.5,
        timeout: float = 30.0,
    ) -> dict:
        """Move flange by relative delta_mm [dx, dy, dz] keeping current orientation."""
        if len(delta_mm) != 3:
            raise ValueError("delta_mm 须包含 3 个数值")
        transient = not self.connected
        if transient:
            self.connect(wait_feedback=1.0)
        try:
            q = self.joints
            if q is None:
                if not self.state.wait_ready(timeout=1.5):
                    raise RuntimeError(f"{ROLES[self.side]}尚未收到当前关节角反馈")
                q = self.joints
            assert q is not None
            cur_pose = self.flange or fk_deg(q)
            xyz_mm = [(cur_pose[i] * 1000.0 + float(delta_mm[i])) for i in range(3)]
            return self.move_p(xyz_mm, None, speed=speed, wait=wait or transient, tol_deg=tol_deg, timeout=timeout)
        finally:
            if transient:
                self.disconnect()


class DualArm:
    """Manage left and right NERO arms simultaneously over persistent connections."""

    def __init__(
        self,
        *,
        left_serial: str | None = None,
        right_serial: str | None = None,
        speed: int | None = None,
    ) -> None:
        self.left = NeroArm("left", serial=left_serial, speed=speed)
        self.right = NeroArm("right", serial=right_serial, speed=speed)

    def connect(self, sides: Sequence[str] = ("left", "right"), *, wait_feedback: float = 1.5) -> DualArm:
        for side in sides:
            getattr(self, side).connect(wait_feedback=wait_feedback)
        return self

    def disconnect(self) -> None:
        self.left.disconnect()
        self.right.disconnect()

    def status(self) -> dict[str, dict]:
        out = {}
        for side in ("left", "right"):
            arm = getattr(self, side)
            if arm.connected:
                out[side] = arm.status()
        return out

    def __enter__(self) -> DualArm:
        return self.connect()

    def __exit__(self, *_) -> None:
        self.disconnect()
