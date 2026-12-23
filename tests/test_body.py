"""Body-frame controls, checked against the two actual model flanges. No USB."""
import importlib.util
import itertools
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from console.controller import Console, SIDES, TARGETS, _live_card
from console.model import pose_data
from gsusb.bus import MemoryBus
from nero import cli
from nero.arm import NeroArm
from nero.kinematics import pose_to_matrix
from nero.protocol import ID_STATUS, IDS_JOINTS, IDS_POSE


def flanges(panel):
    """Read link7 directly from the CAD model, independently of the panel's XYZ."""
    _, data = pose_data(*(panel.arms[s]["q"] for s in SIDES))
    result = {}
    for side in SIDES:
        link = data.body(side + "_link7")
        result[side] = (link.xpos * 1000, link.xmat.reshape(3, 3).copy())
    return result


@unittest.skipUnless(importlib.util.find_spec("mujoco"), "mujoco not installed")
class ModelFrameTests(unittest.TestCase):
    def test_readout_and_absolute_and_relative_commands(self):
        for side, mode in itertools.product(SIDES, ("relative", "absolute", "pose")):
            with self.subTest(side=side, mode=mode):
                panel = Console(allow_live=False)
                pos, rot = flanges(panel)[side]
                pose = panel.arms[side]["pose"]
                np.testing.assert_allclose(pose[:3], pos, atol=0.001)
                rpy = np.array(pose[3:])
                np.testing.assert_allclose(pose_to_matrix([0, 0, 0, *np.radians(rpy)])[:3, :3],
                                           rot, atol=0.00003)
                goal = pos + [3, -4, 5]
                args = "--delta-mm 3 -4 5" if mode == "relative" else "--xyz-mm " + " ".join(map(str, goal))
                if mode == "pose":
                    rpy[2] += 2
                    args += " --rpy-deg " + " ".join(map(str, rpy))
                    rot = pose_to_matrix([0, 0, 0, *np.radians(rpy)])[:3, :3]
                panel.handle({"kind": "command", "side": side, "direct": True,
                              "line": f"nero_ctrl_move_p.py --arm {side} {args}"})
                xyz, orientation = flanges(panel)[side]
                np.testing.assert_allclose(xyz, goal, atol=0.1)
                np.testing.assert_allclose(orientation, rot, atol=0.001)

    def test_all_body_jogs_including_unselected_arm(self):
        before = flanges(Console(allow_live=False))
        for target, kind, axis, sign in itertools.product(TARGETS, ("nudge_xyz", "nudge_rpy"),
                                                         range(3), (-1, 1)):
            with self.subTest(target=target, kind=kind, axis=axis, sign=sign):
                panel = Console(allow_live=False)
                panel.handle(dict(kind=kind, target=target, axis=axis, sign=sign, step_mm=10, step_deg=5))
                for side, (pos, rot) in flanges(panel).items():
                    xyz0, rot0 = before[side]
                    direction = sign if target in (side, "both", "mirror") else 0
                    if target == "mirror" and side == "right":
                        direction *= ((-1, 1, 1) if kind == "nudge_xyz" else (1, -1, -1))[axis]
                    delta = np.zeros(3)
                    turn = np.eye(3)
                    if kind == "nudge_xyz":
                        delta[axis] = 10 * direction
                    else:
                        angle = np.radians(5 * direction)
                        i, j = (axis + 1) % 3, (axis + 2) % 3
                        turn[i, i] = turn[j, j] = np.cos(angle)
                        turn[j, i], turn[i, j] = np.sin(angle), -np.sin(angle)
                    np.testing.assert_allclose(pos - xyz0, delta, atol=0.1)
                    np.testing.assert_allclose(rot @ rot0.T, turn, atol=0.001)


class OperatorFrameTests(unittest.TestCase):
    # Same base-frame report [150, 220, 330, 0, 0, 90] on both sides.
    poses = {"left": [-460, 327, 1470, -90, 0, 90], "right": [460, -113, 1470, -90, 0, -90]}

    def test_measured_flange_overrides_fk_without_changing_sdk(self):
        for side, expected in self.poses.items():
            bus = MemoryBus()
            arm = NeroArm(side, serial="TEST", bus=bus)
            with self.subTest(side=side), arm.connect(wait_feedback=0):
                arm.state.ingest(ID_STATUS, bytes(8))
                for cid in IDS_JOINTS:
                    arm.state.ingest(cid, bytes(8))
                self.assertFalse(_live_card(arm)["measured"])
                raw = struct.pack(">6i", 150000, 220000, 330000, 0, 0, 90000)
                for i, cid in enumerate(IDS_POSE):
                    arm.state.ingest(cid, raw[8*i:8*i+8])
                self.assertEqual(arm.status()["pose"], [150, 220, 330, 0, 0, 90])
                self.assertEqual(_live_card(arm)["pose"], expected)
                self.assertEqual(bus.sent, [])

    def test_cli_converts_once_and_preserves_unspecified_orientation(self):
        for side, pose in self.poses.items():
            with self.subTest(side=side), patch.object(cli, "NeroArm") as factory, patch("builtins.print"):
                arm = factory.return_value
                args = ["--arm", side]
                self.assertEqual(cli.main("position", args + ["--delta-mm", "1", "2", "3"]), 0)
                expected = [3, 2, -1] if side == "left" else [3, -2, 1]
                np.testing.assert_allclose(arm.offset.call_args.args[0], expected)
                args += ["--xyz-mm", *map(str, pose[:3])]
                self.assertEqual(cli.main("position", args), 0)
                xyz, rpy = arm.move_p.call_args.args
                np.testing.assert_allclose(xyz, [150, 220, 330])
                self.assertIsNone(rpy)
                self.assertEqual(cli.main("position", args + ["--rpy-deg", *map(str, pose[3:])]), 0)
                xyz, rpy = arm.move_p.call_args.args
                np.testing.assert_allclose([*xyz, *rpy], [150, 220, 330, 0, 0, 90], atol=1e-9)
