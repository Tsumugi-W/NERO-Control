"""Tests for persistent NeroArm SDK over MemoryBus and device configuration."""
from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "core") not in sys.path:
    sys.path.insert(0, str(ROOT / "core"))

from gsusb.bus import MemoryBus
from gsusb.devices import load_config, resolve_serial, save_config
from nero.arm import NeroArm
from nero.kinematics import fk_deg, pose_residual
from nero.protocol import (
    ID_ENABLE,
    ID_FIRMWARE,
    ID_MODE,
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


if __name__ == "__main__":
    unittest.main()
