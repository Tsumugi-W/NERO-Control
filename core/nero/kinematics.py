"""Self-contained NERO Modified-DH forward kinematics, Jacobian rank, and local IK.

Matches pyAgxArm's exact MDH parameters and sxyz Euler convention without requiring python-can.
"""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from .protocol import BOUNDS, INITIAL_DEG, ZERO_DEG, joint_values, validate_joints

# Exact Modified-DH table from AgileX pyAgxArm for NERO: (d, a, alpha, theta_offset)
NERO_MDH: tuple[tuple[float, float, float, float], ...] = (
    (0.138, 0.0, 0.0, 0.0),
    (0.0, 0.0, math.pi / 2, math.pi),
    (0.31, 0.0, math.pi / 2, math.pi),
    (0.0, 0.0, math.pi / 2, math.pi),
    (0.27001, 0.0, math.pi / 2, math.pi / 2),
    (0.0, 0.0, math.pi / 2, math.pi / 2),
    (0.0235, 0.0, math.pi / 2, 0.0),
)
_EPS = 1e-10


def _mdh_matrix(d: float, a: float, alpha: float, theta: float) -> np.ndarray:
    ca, sa = math.cos(alpha), math.sin(alpha)
    ct, st = math.cos(theta), math.sin(theta)
    return np.array(
        [
            [ct, -st, 0.0, a],
            [ca * st, ca * ct, -sa, -sa * d],
            [sa * st, sa * ct, ca, ca * d],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=float,
    )


def fk_transform(angles_rad: Sequence[float]) -> np.ndarray:
    """Return 4x4 flange homogeneous transform in base frame."""
    t = np.eye(4, dtype=float)
    for (d, a, alpha, offset), q in zip(NERO_MDH, angles_rad, strict=True):
        t = t @ _mdh_matrix(d, a, alpha, float(q) + offset)
    return t


def matrix_to_pose(t: np.ndarray) -> list[float]:
    """Convert 4x4 transform to [x_m, y_m, z_m, roll_rad, pitch_rad, yaw_rad] (sxyz)."""
    m00, m10, m11, m12 = float(t[0, 0]), float(t[1, 0]), float(t[1, 1]), float(t[1, 2])
    m20, m21, m22 = float(t[2, 0]), float(t[2, 1]), float(t[2, 2])
    cy = math.hypot(m00, m10)
    if cy > _EPS:
        rx = math.atan2(m21, m22)
        ry = math.atan2(-m20, cy)
        rz = math.atan2(m10, m00)
    else:
        rx = math.atan2(-m12, m11)
        ry = math.atan2(-m20, cy)
        rz = 0.0
    return [float(t[0, 3]), float(t[1, 3]), float(t[2, 3]), rx, ry, rz]


def pose_to_matrix(pose: Sequence[float]) -> np.ndarray:
    """Convert [x_m, y_m, z_m, roll_rad, pitch_rad, yaw_rad] (sxyz) to 4x4 transform."""
    x, y, z, rx, ry, rz = [float(v) for v in pose]
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return np.array(
        [
            [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx, x],
            [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx, y],
            [-sy, cy * sx, cy * cx, z],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=float,
    )


def fk_rad(angles_rad: Sequence[float]) -> list[float]:
    """Forward kinematics from joint radians -> [x_m, y_m, z_m, r, p, y]."""
    return matrix_to_pose(fk_transform(angles_rad))


def fk_deg(angles_deg: Sequence[float]) -> list[float]:
    """Forward kinematics from joint degrees -> [x_m, y_m, z_m, r, p, y]."""
    return fk_rad([math.radians(v) for v in angles_deg])


def pretty_pose(pose: Sequence[float]) -> list[float]:
    """Format [x_m, y_m, z_m, r_rad, p_rad, y_rad] as [x_mm, y_mm, z_mm, r_deg, p_deg, y_deg]."""
    return [round(float(v) * 1000.0, 3) for v in pose[:3]] + [round(math.degrees(float(v)), 3) for v in pose[3:]]


def pose_residual(a: Sequence[float], b: Sequence[float]) -> tuple[float, float]:
    """Return (translation_mm, orientation_deg) error between two 6D poses."""
    ta, tb = pose_to_matrix(a), pose_to_matrix(b)
    mm = math.dist(a[:3], b[:3]) * 1000.0
    cos_ang = (float(np.trace(ta[:3, :3].T @ tb[:3, :3])) - 1.0) / 2.0
    deg = math.degrees(math.acos(max(-1.0, min(1.0, cos_ang))))
    return mm, deg


def jacobian_rank(angles_deg: Sequence[float]) -> int:
    """Numerical rank (0–6) of the 6x7 geometric flange Jacobian."""
    q = np.deg2rad(joint_values(angles_deg))
    t = fk_transform(q)
    h = 1e-5
    cols = []
    for step in h * np.eye(7):
        dt = (fk_transform(q + step) - fk_transform(q - step)) / (2.0 * h)
        omega = dt[:3, :3] @ t[:3, :3].T
        cols.append(np.r_[dt[:3, 3], omega[2, 1], omega[0, 2], omega[1, 0]])
    return int(np.linalg.matrix_rank(np.array(cols).T, tol=1e-7))


def solve_ik(
    origin_deg: Sequence[float],
    target_pose: Sequence[float],
    *,
    max_jump_deg: float = 45.0,
    max_iter: int = 100,
) -> list[float]:
    """Local damped least-squares IK seeded from current joint angles (degrees)."""
    seed = np.deg2rad(validate_joints(origin_deg))
    q = seed.copy()
    limits = np.deg2rad(np.array(BOUNDS, dtype=float))
    goal_t = pose_to_matrix(target_pose)
    goal_feat = np.r_[goal_t[:3, 3], 0.15 * goal_t[:3, :3].ravel()]

    def feat(x: np.ndarray) -> np.ndarray:
        t = fk_transform(x)
        return np.r_[t[:3, 3], 0.15 * t[:3, :3].ravel()]

    for _ in range(max_iter):
        q_deg = [round(math.degrees(v), 3) for v in q]
        mm, deg = pose_residual(fk_deg(q_deg), target_pose)
        if mm <= 0.1 and deg <= 0.05:
            return validate_joints(q_deg)
        base = feat(q)
        jac = np.column_stack([(feat(q + e) - base) / 1e-6 for e in np.eye(7) * 1e-6])
        step = np.linalg.solve(jac.T @ jac + 2.5e-5 * np.eye(7), jac.T @ (goal_feat - base))
        q = q + step / max(1.0, float(np.max(np.abs(step))) / 0.05)
        q = np.clip(q, limits[:, 0], limits[:, 1])
        if float(np.max(np.abs(q - seed))) > math.radians(max_jump_deg):
            raise ValueError(f"逆解偏离当前构型超过 {max_jump_deg:g}°，请缩短单次位移")
    raise ValueError("当前位置附近无满足精度和限位的逆解")


def compare_initial() -> list[tuple[tuple[float, ...], int, float]]:
    """Compare candidate near-zero poses by Jacobian rank and flange displacement (mm)."""
    p0 = fk_transform([0.0] * 7)[:3, 3]
    out = []
    for q in (ZERO_DEG, (5, 0, 0, 0, 0, 0, 0), (0, 1, 1, 1, 1, 0, 0), INITIAL_DEG, (0, 5, 5, 5, 5, 0, 0)):
        pos = fk_transform([math.radians(v) for v in q])[:3, 3]
        out.append((tuple(float(x) for x in q), jacobian_rank(q), float(np.linalg.norm(pos - p0) * 1000.0)))
    return out
