"""Tests for display-only left-shoulder mount correction. No CAN or USB."""
from __future__ import annotations

import copy
import importlib.util
from math import radians
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from console.controller import Console
from console.model import EXAMPLE, LEFT_MOUNT_DEG, picture, pose_data

HAS_MUJOCO = importlib.util.find_spec("mujoco") is not None

LEFT = (92.0, 90.0, 15.0, 2.0, -3.0, -18.0, 16.0)
RIGHT = (-2.0, 93.0, 6.0, 9.0, -30.0, 1.0, 20.0)


class MountTests(unittest.TestCase):
    def test_mount_toggle_does_not_alter_angles_or_targets(self):
        c = Console(allow_live=False)
        self.assertFalse(c.mount_corrected)
        original = copy.deepcopy(c.arms)
        line = "nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 0.5 --percent 10"
        before = c.prepare("left", line)
        for enabled in (True, True, False, True):
            c.handle({"kind": "mount", "enabled": enabled})
            self.assertIsNone(c.pending)
            self.assertEqual(c.arms, original)
            self.assertEqual(c.mount_corrected, enabled)
            self.assertEqual(c.prepare("left", line), before)

    def test_mount_validation(self):
        c = Console(allow_live=False)
        for bad in ({"kind": "mount"}, {"kind": "mount", "enabled": -90}, {"kind": "mount", "enabled": "true"}):
            with self.assertRaises(ValueError):
                c.handle(bad)

    @unittest.skipUnless(HAS_MUJOCO, "mujoco not installed in this environment")
    def test_only_left_installation_rotates_in_mujoco(self):
        self.assertEqual(LEFT_MOUNT_DEG, -90.0)
        a, x = pose_data(LEFT, RIGHT, False)
        b, y = pose_data(LEFT, RIGHT, True)
        self.assertIsNot(a, b)
        np.testing.assert_array_equal(x.qpos, y.qpos)
        for side, joints in (("left", LEFT), ("right", RIGHT)):
            for j, value in enumerate(joints, 1):
                self.assertEqual(y.joint(f"{side}_joint{j}").qpos[0], radians(value))
        changed = np.flatnonzero((a.body_quat != b.body_quat).any(axis=1))
        self.assertEqual(changed.tolist(), [a.body("left_base_link").id])
        self.assertNotEqual(picture(LEFT, RIGHT, "iso", False), picture(LEFT, RIGHT, "iso", True))


if __name__ == "__main__":
    unittest.main()
