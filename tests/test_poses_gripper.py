"""Park, Ready and AGX gripper regression tests. MemoryBus only."""
from contextlib import redirect_stdout
import importlib.util
import io
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nero_control as sdk
from console.model import pose_data
from gsusb.bus import MemoryBus
from nero import cli
from nero.protocol import ArmState, ID_GRIPPER, ID_GRIPPER_CMD, IDS_JOINT_CMD, ID_MODE, PARK_DEG, encode_gripper
from tests.test_arm import _inject_arm_state


class PoseTests(unittest.TestCase):
    def test_four_presets_and_motion_frames(self):
        cases = {
            ("left", "park"): [4286, 91236, 6825, 1555, 1336, 8329, -15810],
            ("right", "park"): [3423, 92791, -2793, 7361, -7175, -1705, -1411],
            ("left", "ready"): [-3550, 44240, -76290, 110010, 105910, 1020, 58370],
            ("right", "ready"): [3680, 44330, 75900, 110530, -106640, 70, 58290],
        }
        for (side, action), mdeg in cases.items():
            with self.subTest(side=side, action=action):
                bus = MemoryBus()
                _inject_arm_state(bus, sdk.INITIAL_DEG)
                with sdk.NeroArm(side, bus=bus) as arm:
                    getattr(arm, "go_" + action)(speed=87)
                self.assertEqual([f.can_id for f in bus.sent], [ID_MODE, ID_MODE, *IDS_JOINT_CMD])
                self.assertEqual(bus.sent[1].data[2], 87)
                self.assertEqual(b"".join(f.data for f in bus.sent[2:]), struct.pack(">7i4x", *mdeg))
                panel = sdk.rehearsal()
                panel.handle(dict(kind="preset", action="go", name="初始位", target="both"))
                panel.handle(dict(kind="preset", action="go", target=side,
                                  name="下使能位" if action == "park" else "准备位"))
                self.assertEqual(panel.arms[side]["q"], [v / 1000 for v in mdeg])
                self.assertEqual(panel.arms[side]["bits"], [1] * 7)
                other = "left" if side == "right" else "right"
                self.assertEqual(panel.arms[other]["q"], list(sdk.INITIAL_DEG))

    def test_cli_and_console_preview_do_not_move(self):
        with patch.object(cli, "NeroArm", side_effect=AssertionError("preview tried to connect")):
            for action in ("park", "ready"):
                for side in ("left", "right"):
                    with redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(cli.main(action, ["--arm", side, "--preview"]), 0)
                    self.assertIn("离线预览", out.getvalue())
                    panel = sdk.rehearsal()
                    line = f"nero_ctrl_go_{action}.py --arm {side} --preview"
                    panel.handle(dict(kind="command", side=side, line=line, direct=True))
                    self.assertEqual(panel.arms[side]["q"], list(sdk.READY_DEG[side]))
                    self.assertIsNone(panel.pending)

    @unittest.skipUnless(importlib.util.find_spec("mujoco"), "mujoco not installed")
    def test_both_park_poses_hang_vertically_downward(self):
        _, data = pose_data(PARK_DEG["left"], PARK_DEG["right"], mount_corrected=False)
        for side in ("left", "right"):
            shoulder = data.body(f"{side}_link1").xpos
            elbow = data.body(f"{side}_link4").xpos
            wrist = data.body(f"{side}_link7").xpos
            tip = data.site(f"{side}_tcp").xpos
            self.assertTrue(shoulder[2] > elbow[2] > wrist[2] > tip[2])
            self.assertLess(tip[2] - shoulder[2], -0.68)
            self.assertLess(abs(tip[1] - shoulder[1]), 0.15)


class GripperTests(unittest.TestCase):
    def test_gripper_only_sends_159(self):
        for side in ("left", "right"):
            bus = MemoryBus()
            arm = sdk.NeroArm(side, bus=bus)
            with patch.object(cli, "NeroArm", return_value=arm):
                for args, expected in [
                    (["open"], (70000, 1000, 1, 0)),
                    (["close"], (0, 1000, 1, 0)),
                    (["--width-mm", "23.456", "--force-n", "1.25"], (23456, 1250, 1, 0)),
                    (["--angle-deg", "12.345"], (12345, 1000, 5, 0)),
                ]:
                    with redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(cli.main("gripper", [*args, "--arm", side]), 0)
                    self.assertIn("未确认到位", out.getvalue())
                    self.assertEqual(bus.sent[-1].data, struct.pack(">iHBB", *expected))
            self.assertEqual([f.can_id for f in bus.sent], [0x159] * 4)
            self.assertFalse(arm.connected)

    def test_read_signed_force_modes_and_missing_feedback(self):
        bus = MemoryBus()
        arm = sdk.NeroArm("right", bus=bus)
        for mode, name, value in [(0, "width", 0.023), (1, "angle", 23)]:
            bus.inject(ID_GRIPPER, struct.pack(">ihBB", 23000, -3, 0x40, mode))
            info = arm.get_gripper_status()
            self.assertEqual((info["mode"], info["value"], info["force"]), (name, value, -0.003))
            self.assertTrue(info["enabled"])
        self.assertEqual(bus.sent, [])
        with self.assertRaises(TimeoutError):
            arm.get_gripper_status(timeout=0.01)

    def test_disable_gripper_in_reported_mode_only(self):
        for mode in (0, 1):
            bus = MemoryBus(on_send=lambda b, _: b.inject(ID_GRIPPER, bytes(7) + bytes([mode])))
            bus.inject(ID_GRIPPER, struct.pack(">ihBB", 0, 0, 0x40, mode))
            arm = sdk.NeroArm("left", bus=bus)
            self.assertTrue(arm.disable_gripper(timeout=0.3))
            self.assertEqual([(f.can_id, f.data) for f in bus.sent],
                             [(ID_GRIPPER_CMD, bytes(6) + bytes([4 * mode, 0]))])

    def test_no_fabricated_feedback_or_overflow(self):
        state = ArmState()
        state.ingest(ID_GRIPPER, b"short")
        self.assertIsNone(state.snapshot()["gripper"])
        for val, force in [(float("nan"), 1), (1, -1), (0, 66)]:
            with self.assertRaises(ValueError):
                encode_gripper("width", val, force)

    def test_simulated_grippers_are_independent(self):
        sim = sdk.rehearsal()
        def command(side, args):
            return sim.handle(dict(kind="command", side=side, direct=True,
                                   line=f"nero_gripper_ctrl.py --arm {side} {args}"))["message"]
        command("left", "--width-mm 22")
        command("right", "close")
        self.assertIn("22 mm", command("left", "read"))
        self.assertIn("0 mm", command("right", "read"))
        self.assertEqual(sim.arms["left"]["q"], list(sdk.READY_DEG["left"]))
