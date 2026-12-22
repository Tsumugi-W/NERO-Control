"""Simplified NERO dual-arm control core."""
from .arm import NeroArm, DualArm
from .kinematics import BOUNDS, INITIAL_DEG, ZERO_DEG, fk_deg, jacobian_rank, solve_ik

__all__ = [
    "NeroArm",
    "DualArm",
    "BOUNDS",
    "INITIAL_DEG",
    "ZERO_DEG",
    "fk_deg",
    "jacobian_rank",
    "solve_ik",
]
