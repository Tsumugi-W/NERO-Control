"""Tests for simplified Console state machine, rehearsal API, and CLI parsing."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import nero_control as sdk
from console.controller import Console
from nero.cli import parse as parse_cli


class ConsoleAndApiTests(unittest.TestCase):
    def test_rehearsal_prepare_and_execute(self):
        panel = sdk.rehearsal()
        before = panel.arms["left"]["q"][0]
        target = panel.prepare("left", "nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 2.5 --percent 15")
        self.assertAlmostEqual(target["q"][0], before + 2.5, places=3)
        msg = panel.execute()
        self.assertIn("左臂", msg)
        self.assertAlmostEqual(panel.arms["left"]["q"][0], before + 2.5, places=3)

        # Executing again without prepare must fail
        with self.assertRaises(ValueError):
            panel.execute()

    def test_direct_command_execution_skips_confirmation(self):
        c = Console(allow_live=False)
        before = c.arms["right"]["q"][1]
        resp = c.handle(
            {
                "kind": "command",
                "side": "right",
                "line": "nero_ctrl_move_j.py --arm right --joint 2 --delta-deg -1.5 --percent 20",
                "direct": True,
            }
        )
        self.assertNotIn("preview", resp)
        self.assertAlmostEqual(c.arms["right"]["q"][1], before - 1.5, places=3)

    def test_position_offset_and_disable_enable(self):
        c = Console(allow_live=False)
        c.handle({"kind": "command", "side": "left", "line": "nero_ctrl_move_p.py --arm left --delta-mm 5 0 0 --percent 10", "direct": True})
        c.handle({"kind": "command", "side": "left", "line": "nero_ctrl_disable.py --arm left", "direct": True})
        self.assertEqual(c.arms["left"]["bits"], [0] * 7)
        c.handle({"kind": "command", "side": "left", "line": "nero_ctrl_enable.py --arm left", "direct": True})
        self.assertEqual(c.arms["left"]["bits"], [1] * 7)

    def test_rehearsal_cannot_switch_to_live(self):
        c = sdk.rehearsal()
        with self.assertRaises(ValueError):
            c.handle({"kind": "mode", "mode": "live"})

    def test_remote_nudge_mirror_undo_and_stop(self):
        c = Console(allow_live=False)
        z0 = c.arms["left"]["pose"][2]
        c.handle({"kind": "nudge_xyz", "target": "left", "axis": 2, "sign": 1, "step_mm": 10, "percent": 15})
        self.assertAlmostEqual(c.arms["left"]["pose"][2], z0 + 10.0, delta=0.5)

        # Mirror X moves left +X and right -X simultaneously
        lx0, rx0 = c.arms["left"]["pose"][0], c.arms["right"]["pose"][0]
        c.handle({"kind": "nudge_xyz", "target": "mirror", "axis": 0, "sign": 1, "step_mm": 10, "percent": 15})
        self.assertAlmostEqual(c.arms["left"]["pose"][0], lx0 + 10.0, delta=0.5)
        self.assertAlmostEqual(c.arms["right"]["pose"][0], rx0 - 10.0, delta=0.5)

        # Undo restores both arms to before mirror move
        c.handle({"kind": "undo", "percent": 15})
        self.assertAlmostEqual(c.arms["left"]["pose"][0], lx0, delta=0.1)
        self.assertAlmostEqual(c.arms["right"]["pose"][0], rx0, delta=0.1)

        # Joint jog and RPY nudge
        j1 = c.arms["left"]["q"][0]
        c.handle({"kind": "nudge_joint", "target": "left", "joint": 1, "sign": 1, "step_deg": 5, "percent": 15})
        self.assertAlmostEqual(c.arms["left"]["q"][0], j1 + 5.0, delta=0.01)
        c.handle({"kind": "nudge_rpy", "target": "left", "axis": 2, "sign": 1, "step_deg": 5, "percent": 15})

        # Preset and stop
        c.handle({"kind": "preset", "action": "go", "name": "初始位", "target": "both", "percent": 15})
        self.assertEqual(c.arms["left"]["q"], [0.0, 2.0, 2.0, 2.0, 2.0, 0.0, 0.0])
        resp = c.handle({"kind": "stop"})
        self.assertIn("停止", resp["message"])

    def test_cli_parse_supports_new_and_legacy_flags(self):
        ns = parse_cli("joints", ["--arm", "left", "--joint", "1", "--delta-deg", "5", "--percent", "20", "--no-wait"])
        self.assertEqual((ns.arm, ns.joint, ns.delta_deg, ns.percent, ns.no_wait), ("left", 1, 5.0, 20, True))
        ns2 = parse_cli("bind", ["--arm", "right", "--serial", "SN123456"])
        self.assertEqual((ns2.arm, ns2.serial, ns2.bitrate), ("right", "SN123456", 1_000_000))
        self.assertEqual(sdk.rank("left", [0] * 7), 4)
        self.assertEqual(sdk.rank("right", [0, 2, 2, 2, 2, 0, 0]), 6)


if __name__ == "__main__":
    unittest.main()
