"""Per-side panel controls. The only transport in these tests is MemoryBus."""
import struct
import time
import unittest

from console.controller import Console
from gsusb.bus import MemoryBus
from nero.arm import NeroArm
from nero.protocol import (ID_GRIPPER, ID_GRIPPER_CMD, IDS_JOINTS, ID_STATUS,
                           INITIAL_DEG, PARK_DEG, READY_DEG)
from tests.test_arm import _inject_arm_state


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.panel = Console(allow_live=False)
        self.addCleanup(self.panel.close)

    def memory_arm(self, enabled=True):
        self.bus = MemoryBus()
        _inject_arm_state(self.bus, INITIAL_DEG, enabled=enabled)
        arm = NeroArm("left", serial="MOCK", bus=self.bus)
        arm.connect(wait_feedback=1)
        self.panel._live_arms["left"] = arm
        self.panel.live = True  # exercise feedback and encoding without device discovery
        return arm.state

    def jog(self, **kw):
        req = dict(kind="nudge_joint", target="left", joint=1, sign=1, hold=9,
                   step_deg=0.5, percent=5)
        return self.panel.handle({**req, **kw})

    def grip(self, sign=1):
        return self.panel.handle(dict(kind="nudge_gripper", side="left", sign=sign, force_n=1.3))

    def test_mirror_right_leads_and_hold_has_one_undo(self):
        before = self.panel.arms
        for _ in range(4):
            r = self.jog(target="mirror", source="right")
            self.assertEqual(r["undoCount"], 1)
        for side, delta in (("left", -2), ("right", 2)):
            self.assertAlmostEqual(self.panel.arms[side]["q"][0], before[side]["q"][0] + delta)
        self.panel.handle(dict(kind="undo", percent=5))
        for side in before:
            self.assertEqual(self.panel.arms[side]["q"], before[side]["q"])
        self.assertEqual(self.jog(hold=10)["undoCount"], 1)
        self.assertEqual(self.jog(hold=11)["undoCount"], 2)

    def test_grippers_independent_from_presets(self):
        self.grip(-1)
        for name, q in (("准备位", READY_DEG), ("下使能位", PARK_DEG)):
            self.panel.handle(dict(kind="preset", target="both", name=name, percent=5))
            for side in q:
                self.assertEqual(self.panel.arms[side]["q"], list(q[side]))
        self.assertAlmostEqual(self.panel.arms["left"]["gripper"]["value"], .035)
        self.assertAlmostEqual(self.panel.arms["right"]["gripper"]["value"], .036)

    def test_gripper_uses_feedback_and_stops_at_ends(self):
        state = self.memory_arm()
        for raw, sign, goal in ((24900, 1, 25900), (69900, 1, 70000), (802, -1, 0)):
            state.ingest(ID_GRIPPER, struct.pack(">ihBB", raw, 0, 64, 0))
            self.assertEqual(self.grip(sign)["endHold"], goal in (0, 70000))
            frame = self.bus.sent[-1]
            self.assertEqual(frame.can_id, ID_GRIPPER_CMD)
            self.assertEqual(struct.unpack(">iHBB", frame.data), (goal, 1300, 1, 0))
        for raw, sign in ((70000, 1), (0, -1)):
            state.ingest(ID_GRIPPER, struct.pack(">ihBB", raw, 0, 64, 0))
            self.assertTrue(self.grip(sign)["endHold"])
        self.assertEqual(len(self.bus.sent), 3)

    def test_jaw_rejects_missing_old_faulty_and_angle_data(self):
        state = self.memory_arm()
        with self.assertRaises(ValueError):
            self.grip()
        for age, flags, mode in ((2, 64, 0), (0, 65, 0), (0, 64, 1)):
            state.ingest(ID_GRIPPER, struct.pack(">ihBB", 32000, 0, flags, mode),
                         timestamp=time.monotonic() - age)
            with self.assertRaises(ValueError):
                self.grip()
        self.assertEqual(self.bus.sent, [])

    def test_one_stale_packet_stops_joint_hold(self):
        state = self.memory_arm()
        state.ingest(IDS_JOINTS[0], bytes(8), timestamp=time.monotonic() - 2)
        state.ingest(IDS_JOINTS[-1], bytes(8))
        state.ingest(ID_STATUS, bytes(8))
        with self.assertRaisesRegex(ValueError, "已停止长按"):
            self.jog()
        self.assertEqual(self.bus.sent, [])

    def test_missing_second_arm_or_disabled(self):
        self.memory_arm(enabled=False)
        for target in ("left", "both", "mirror"):
            with self.assertRaises(ValueError):
                self.jog(target=target)
        self.assertEqual(self.bus.sent, [])
