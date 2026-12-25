"""Tests for persistent NeroArm SDK over MemoryBus and device configuration."""
from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "core") not in sys.path:
    sys.path.insert(0, str(ROOT / "core"))

from gsusb.bus import MemoryBus
from gsusb.devices import load_config, resolve_serial, save_config
from console.controller import Console
from nero.arm import NeroArm
from nero.kinematics import fk_deg, pose_residual
from nero.protocol import (
    ID_ENABLE,
    ID_FIRMWARE,
    ID_MODE,
    ID_MOTION_CTRL,
    ID_STATUS,
    IDS_JOINTS,
    IDS_JOINT_CMD,
    IDS_LOW,
    INITIAL_DEG,
)


def _inject_arm_state(bus: MemoryBus, q_deg, *, enabled: bool = True):
    bus.inject(ID_STATUS, bytes([1, 0 if enabled else 6, 1, 0, 0, 0, 0, 0]))
    raw = struct.pack(">7i4x", *[round(v * 1000) for v in q_deg])
    for i, cid in enumerate(IDS_JOINTS):
        bus.inject(cid, raw[8 * i : 8 * i + 8])
    flag = 64 if enabled else 0
    for cid in IDS_LOW:
        bus.inject(cid, struct.pack(">HhbBH", 240, 30, 32, flag, 0))


class PersistentArmTests(unittest.TestCase):
    def test_console_connects_with_feedback_outside_target_bounds(self):
        bus = MemoryBus()
        q = [3.423, 99.947, -2.793, 7.361, -7.175, -1.705, -1.411]
        _inject_arm_state(bus, q, enabled=False)
        arm = NeroArm("right", serial="TEST-RIGHT", bus=bus)
        panel = Console()
        self.addCleanup(panel.close)
        panel.handle({"kind": "mode", "mode": "live"})
        with patch("console.controller.NeroArm", return_value=arm):
            reply = panel.handle({"kind": "connect", "side": "right", "serial": arm.serial})
        self.assertEqual(reply["connected"], ["right"])
        card = panel.arms["right"]
        self.assertEqual(card["q"], q)
        self.assertIn("J2", card["feedback_warning"])
        self.assertIn("99.947°", card["detail"])
        self.assertEqual(card["code"], "0106010000000000")
        self.assertIsInstance(card["rank"], int)
        self.assertIsNotNone(card["pose"])
        with self.assertRaisesRegex(ValueError, "J2 目标角"):
            arm.move_j(q)
        self.assertEqual(bus.sent, [])

    def test_feedback_warnings_update_without_masking_controller_faults(self):
        arm = NeroArm("left", serial="TEST-LEFT", bus=MemoryBus())
        arm.state.ingest(ID_STATUS, bytes.fromhex("0108010000000000"))
        for q, outside in [
            ([0, 0, 0, 0, 0, -41.001, 89.001], True),
            ([0, 0, 0, 0, 0, -41, 89], False),
        ]:
            raw = struct.pack(">7i4x", *[round(v * 1000) for v in q])
            for i, cid in enumerate(IDS_JOINTS):
                arm.state.ingest(cid, raw[8 * i:8 * i + 8])
            snap = arm.status()
            self.assertEqual(snap["q_deg"], q)
            self.assertEqual(bool(snap["feedback_warning"]), outside)
            if outside:
                self.assertIn("J6", snap["feedback_warning"])
                self.assertIn("J7", snap["feedback_warning"])
            self.assertIn("拖动示教时超速", snap["detail"])

    def _make_simulated_bus(self, init_q=INITIAL_DEG):
        sim = {"q": list(init_q), "enabled": False, "cmd_parts": {}}

        def on_send(bus, frame):
            if frame.can_id == ID_FIRMWARE:
                bus.inject(ID_FIRMWARE, bytes([2, 9, 9, 9, 9, 9, 2, 5]))
            elif frame.can_id == ID_ENABLE:
                sim["enabled"] = frame.data[1] == 2
                _inject_arm_state(bus, sim["q"], enabled=sim["enabled"])
            elif frame.can_id in IDS_JOINT_CMD:
                sim["cmd_parts"][frame.can_id] = frame.data
                if len(sim["cmd_parts"]) == 4:
                    raw = b"".join(sim["cmd_parts"][k] for k in IDS_JOINT_CMD)
                    sim["q"] = [v / 1000.0 for v in struct.unpack(">7i", raw[:28])]
                    sim["cmd_parts"].clear()
                    _inject_arm_state(bus, sim["q"], enabled=sim["enabled"])

        bus = MemoryBus(on_send=on_send)
        _inject_arm_state(bus, sim["q"], enabled=False)
        return bus, sim

    def test_persistent_session_streaming_and_wait(self):
        bus, _ = self._make_simulated_bus([-3.55, 44.24, -76.29, 110.01, 105.91, 1.02, 58.37])
        with NeroArm("left", serial="TEST-SN-1", speed=20, bus=bus) as arm:
            self.assertTrue(arm.connected)
            self.assertEqual(arm.read_firmware(), "2.05")
            arm.enable(wait=True)
            self.assertTrue(arm.status()["enabled"])

            # Streaming non-blocking move_j sends mode once then joint targets immediately
            arm.move_joint(1, 5.0, relative=True, wait=True)
            self.assertAlmostEqual(arm.joints[0], 1.45, places=2)

            # Second move at same speed does not spam mode frames unnecessarily
            mode_count_before = sum(1 for f in bus.sent if f.can_id == ID_MODE)
            arm.move_joint(1, -2.0, relative=True, wait=True)
            mode_count_after = sum(1 for f in bus.sent if f.can_id == ID_MODE)
            self.assertEqual(mode_count_before, mode_count_after)
            self.assertAlmostEqual(arm.joints[0], -0.55, places=2)

            # Relative flange offset via local IK
            before_pose = fk_deg(arm.joints)
            arm.offset([10.0, 0.0, 0.0], wait=True)
            after_pose = fk_deg(arm.joints)
            expected_pose = [before_pose[0] + 0.010, before_pose[1], before_pose[2], *before_pose[3:]]
            mm, deg = pose_residual(after_pose, expected_pose)
            self.assertLess(mm, 0.5)
            self.assertLess(deg, 0.2)

            arm.disable(wait=True)
            self.assertFalse(arm.status()["enabled"])
        self.assertFalse(arm.connected)

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arms.json"
            cfg = load_config(path)
            cfg["left"]["serial"] = "ABC123"
            cfg["right"]["serial"] = "DEF456"
            cfg["left"]["speed_percent"] = 35
            save_config(cfg, path)
            reloaded = load_config(path)
            self.assertEqual(reloaded["left"]["serial"], "ABC123")
            self.assertEqual(reloaded["right"]["serial"], "DEF456")
            self.assertEqual(reloaded["left"]["speed_percent"], 35)
            self.assertEqual(resolve_serial("left", config_path=path), ("ABC123", 1_000_000))
            self.assertEqual(resolve_serial("left", "OVERRIDE", config_path=path), ("OVERRIDE", 1_000_000))

    def test_speed_mode_settle_force_and_reenable(self):
        bus, _ = self._make_simulated_bus([-3.55, 44.24, -76.29, 110.01, 105.91, 1.02, 58.37])
        with NeroArm("left", serial="TEST-SN-1", speed=5, bus=bus, mode_settle_s=0.02) as arm:
            arm.enable(wait=True)
            arm.move_j([0.0, 2.0, 2.0, 2.0, 2.0, 0.0, 0.0], speed=1, wait=True, force_mode=True)
            mode_frames = [f for f in bus.sent if f.can_id == ID_MODE]
            first_joint_idx = next(i for i, f in enumerate(bus.sent) if f.can_id == IDS_JOINT_CMD[0])
            self.assertEqual(len(mode_frames), 2)
            self.assertEqual(mode_frames[0].data[:3], bytes([1, 0xFF, 1]))
            self.assertEqual(mode_frames[1].data[:3], bytes([1, 1, 1]))
            # Verify settle delay between mode frames and joint command
            self.assertGreaterEqual(bus.sent[first_joint_idx].timestamp - mode_frames[0].timestamp, 0.015)

            # Force mode resends 0x151 even at the same speed (used by GUI interactive clicks)
            arm.move_j([1.0, 2.0, 2.0, 2.0, 2.0, 0.0, 0.0], speed=1, wait=True, force_mode=True)
            self.assertEqual(sum(1 for f in bus.sent if f.can_id == ID_MODE), 4)

            # Re-enabling clears cached mode speed so next move always resends 0x151
            arm.enable(wait=True)
            self.assertIsNone(arm._mode_sent_speed)
            arm.move_j([0.0, 2.0, 2.0, 2.0, 2.0, 0.0, 0.0], speed=1, wait=True)
            self.assertEqual(sum(1 for f in bus.sent if f.can_id == ID_MODE), 6)

    def test_enable_switches_from_standby_to_can_ctrl_and_reset(self):
        sim = {"q": list(INITIAL_DEG), "ctrl_mode": 0, "enabled": False}

        def push_state(bus):
            bus.inject(ID_STATUS, bytes([sim["ctrl_mode"], 0 if sim["enabled"] else 6, 1, 0, 0, 0, 0, 0]))
            raw = struct.pack(">7i4x", *[round(v * 1000) for v in sim["q"]])
            for i, cid in enumerate(IDS_JOINTS):
                bus.inject(cid, raw[8 * i : 8 * i + 8])
            flag = 64 if sim["enabled"] else 0
            for cid in IDS_LOW:
                bus.inject(cid, struct.pack(">HhbBH", 240, 30, 32, flag, 0))

        def on_send(bus, frame):
            if frame.can_id == ID_MODE and frame.data[0] == 1:
                sim["ctrl_mode"] = 1
                push_state(bus)
            elif frame.can_id == ID_ENABLE and frame.data[1] == 2:
                # Real NERO ignores 0x471 if not in CAN_CTRL (1)
                if sim["ctrl_mode"] == 1:
                    sim["enabled"] = True
                    push_state(bus)

        bus = MemoryBus(on_send=on_send)
        push_state(bus)
        with NeroArm("left", serial="TEST-SN-1", speed=5, bus=bus) as arm:
            snap = arm.enable(wait=True, timeout=1.0)
            self.assertTrue(snap["enabled"])
            self.assertEqual(snap["ctrl_mode"], 1)
            arm.reset(settle=0.0)
            self.assertTrue(any(f.can_id == ID_MOTION_CTRL and f.data[0] == 2 for f in bus.sent))

    def test_enable_timeout_raises_diagnostic_error(self):
        bus = MemoryBus()
        _inject_arm_state(bus, INITIAL_DEG, enabled=False)
        with NeroArm("left", serial="TEST-SN-1", speed=5, bus=bus) as arm:
            with self.assertRaises(RuntimeError) as ctx:
                arm.enable(wait=True, timeout=0.15)
            self.assertIn("上使能未完成", str(ctx.exception))
            self.assertIn("J1", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
