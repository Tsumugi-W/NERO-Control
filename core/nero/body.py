"""NERO 2.0 operator frame. XYZ = robot right, forward, up.

The fixed shoulder transforms match models/dual_nero.xml relative to the
chassis origin. The optional left preview rotation never changes commands.
Poses use metres and radians, as in nero.kinematics.
"""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from .kinematics import fk_deg, matrix_to_pose, pose_to_matrix, pretty_pose


# Columns are the arm's base X/Y/Z axes and origin expressed in the body.
_BODY_FROM_BASE = {
    "left": np.array([[0, 0, -1, -0.130],
                      [0, 1,  0,  0.107],
                      [1, 0,  0,  1.320],
                      [0, 0,  0,  1.000]]),
    "right": np.array([[0,  0, 1, 0.130],
                       [0, -1, 0, 0.107],
                       [1,  0, 0, 1.320],
                       [0,  0, 0, 1.000]]),
}
_BASE_FROM_BODY = {side: np.linalg.inv(t) for side, t in _BODY_FROM_BASE.items()}
_REFLECT_X = np.diag([-1.0, 1.0, 1.0])


def body_pose(side: str, base_pose: Sequence[float]) -> list[float]:
    return matrix_to_pose(_BODY_FROM_BASE[side] @ pose_to_matrix(base_pose))


def body_readout(side: str, snap: dict) -> list[float]:
    """Display measured flange data if available, otherwise use joint FK."""
    pose = snap["flange"] if snap["flange"] is not None else fk_deg(snap["q_deg"])
    return pretty_pose(body_pose(side, pose))


def base_pose(side: str, body_target: Sequence[float]) -> list[float]:
    return matrix_to_pose(_BASE_FROM_BODY[side] @ pose_to_matrix(body_target))


def base_delta(side: str, body_delta: Sequence[float]) -> list[float]:
    """Displacements only rotate. Their units are unchanged."""
    return (_BASE_FROM_BODY[side][:3, :3] @ body_delta).tolist()


def from_mm_deg(xyz_mm: Sequence[float], rpy_deg: Sequence[float]) -> list[float]:
    return [v / 1000.0 for v in xyz_mm] + [math.radians(v) for v in rpy_deg]


def jog_target(side: str, pose: Sequence[float], axis: int, step: float, *,
               angular: bool, mirror: bool, mirror_side: str = "right") -> list[float]:
    """Apply a body-axis increment at the flange, then return a base-frame IK target."""
    target = pose_to_matrix(pose)
    reflect = mirror and side == mirror_side
    if angular:
        rpy = [0.0] * 3
        rpy[axis] = step
        rotation = pose_to_matrix([0.0, 0.0, 0.0, *rpy])[:3, :3]
        if reflect:
            # Mirror the increment only: roll stays positive, pitch and yaw reverse.
            rotation = _REFLECT_X @ rotation @ _REFLECT_X
        target[:3, :3] = rotation @ target[:3, :3]
    else:
        target[axis, 3] += -step if reflect and axis == 0 else step
    return matrix_to_pose(_BASE_FROM_BODY[side] @ target)
