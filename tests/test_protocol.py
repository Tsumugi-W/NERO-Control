"""Tests for NERO CAN protocol, MDH kinematics/IK, and native gs_usb driver."""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "core") not in sys.path:
    sys.path.insert(0, str(ROOT / "core"))

import numpy as np

from gsusb.bus import load_driver
from nero.kinematics import fk_deg, jacobian_rank, pose_residual, solve_ik
from nero.protocol import (
    ArmState,
    BOUNDS,
    ID_ENABLE,
    ID_FIRMWARE,
    ID_MODE,
    ID_STATUS,
    IDS_HIGH,
    IDS_JOINTS,
    IDS_JOINT_CMD,
    IDS_LOW,
    INITIAL_DEG,
    ZERO_DEG,
    encode_enable,
    encode_firmware_query,
    encode_joint_target,
    encode_mode,
    validate_joints,
)


def _joint_frames(q_deg):
    mdeg = [round(v * 1000) for v in q_deg]
    raw = struct.pack(">7i4x", *mdeg)
    return [(cid, raw[8 * i : 8 * i + 8]) for i, cid in enumerate(IDS_JOINTS)]


class ProtocolAndKinematicsTests(unittest.TestCase):
    def test_native_gsusb_driver_compiles_and_timing_passes(self):
        lib = load_driver()
        self.assertEqual(lib.gsusb_timing_test(), 0)

    def test_encode_commands(self):
        self.assertEqual(encode_firmware_query(), [(ID_FIRMWARE, b"\x01")])
        self.assertEqual(encode_enable(True), [(ID_ENABLE, bytes([8, 2, 0, 0, 0, 0, 0, 0]))])
        self.assertEqual(encode_enable(False), [(ID_ENABLE, bytes([8, 1, 0, 0, 0, 0, 0, 0]))])
        self.assertEqual(
            encode_mode(25),
            [
                (ID_MODE, bytes([1, 0xFF, 25, 0, 0, 0, 0, 0])),
                (ID_MODE, bytes([1, 1, 25, 0, 0, 0, 0, 0])),
            ],
        )
        frames = encode_joint_target([1.5, -2.25, 3.0, 4.0, -5.0, 6.0, 7.5])
        self.assertEqual([cid for cid, _ in frames], list(IDS_JOINT_CMD))
        raw = b"".join(d for _, d in frames)
        self.assertEqual(struct.unpack(">7i", raw[:28]), (1500, -2250, 3000, 4000, -5000, 6000, 7500))

    def test_soft_limits(self):
        validate_joints(ZERO_DEG)
        validate_joints(INITIAL_DEG)
        with self.assertRaises(ValueError):
            validate_joints([BOUNDS[0][1] + 1.0, 0, 0, 0, 0, 0, 0])
        with self.assertRaises(ValueError):
            validate_joints([0, 0, 0])

    def test_arm_state_ingest(self):
        st = ArmState()
        st.ingest(ID_STATUS, bytes([1, 0, 1, 0, 0, 0, 0, 0]))
        for cid, data in _joint_frames([10.0, -20.5, 30.0, 40.0, -50.0, 10.0, 15.0]):
            st.ingest(cid, data)
        for idx, cid in enumerate(IDS_LOW):
            st.ingest(cid, struct.pack(">HhbBH", 240, 30, 35, 64, 0))
        for idx, cid in enumerate(IDS_HIGH):
            st.ingest(cid, struct.pack(">hHi", 50, 500, 100))
        # Arbitrary firmware version works (no 1.22 hardcode!)
        st.ingest(ID_FIRMWARE, bytes([2, 0, 0, 0, 0, 0, 1, 35]))

        snap = st.snapshot()
        self.assertTrue(snap["ready"])
        self.assertTrue(snap["enabled"])
        self.assertEqual(snap["q_deg"], [10.0, -20.5, 30.0, 40.0, -50.0, 10.0, 15.0])
        self.assertEqual(snap["firmware"], "1.35")
        self.assertAlmostEqual(snap["velocity"][0], 0.05)
        self.assertAlmostEqual(snap["voltage"][0], 24.0)

    def test_kinematics_fk_rank_and_ik(self):
        # Zero pose is singular (rank 4); initial pose is full rank (6)
        self.assertEqual(jacobian_rank(ZERO_DEG), 4)
        self.assertEqual(jacobian_rank(INITIAL_DEG), 6)

        start_q = [-3.55, 44.24, -76.29, 110.01, 105.91, 1.02, 58.37]
        p0 = fk_deg(start_q)
        target_pose = [p0[0] + 0.015, p0[1] - 0.010, p0[2] + 0.005, p0[3], p0[4], p0[5]]
        solved_q = solve_ik(start_q, target_pose)
        mm, deg = pose_residual(fk_deg(solved_q), target_pose)
        self.assertLessEqual(mm, 0.15)
        self.assertLessEqual(deg, 0.1)


if __name__ == "__main__":
    unittest.main()
