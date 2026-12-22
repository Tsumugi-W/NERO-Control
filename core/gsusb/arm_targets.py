"""NERO flange targets use the SDK's convention and FK, measured joints as seed.
No transport. All public distances are millimetres and angles are degrees.
"""
from dataclasses import dataclass
import math

import numpy as np
from .left_motion import BOUNDS, valid_angles, ZERO, MAX_TRAVEL, distance
from .left_sdk import check
from nero_rua.nero_sdk import Instance
from pyAgxArm.utiles.tf import pose6_to_T16


def numbers(seq, n):
    check(isinstance(seq, (list, tuple)) and len(seq) == n and all(
        type(v) in (float, int) and math.isfinite(v) for v in seq), f"需要 {n} 个有限数值")
    return tuple(seq)


def matrix(pose):
    return np.array(pose6_to_T16(list(numbers(pose, 6))), dtype=float).reshape(4, 4)


def residual(a, b):
    """Translation mm and angular separation deg, invariant to RPY wrapping."""
    x, y = matrix(a), matrix(b)
    cos_angle = (np.trace(x[:3, :3].T @ y[:3, :3])-1)/2
    return math.dist(a[:3], b[:3])*1000, math.degrees(math.acos(float(np.clip(cos_angle, -1, 1))))


def verify_pose(observed, target):
    check(observed is not None, "缺少同期法兰实测值")
    mm, deg = residual(observed, target)
    check(mm <= .5 and deg <= .15, f"法兰反馈不符，偏差 {mm:.3f} mm / {deg:.3f}°")
    return dict(mm=mm, deg=deg)


def fk(arm, q):
    return list(arm.fk([math.radians(v/1000) for v in q]))


def solve(arm, origin, target):
    """Local damped least squares with the SDK FK and a bounded joint branch."""
    seed = np.radians(np.array(origin)/1000)
    q = seed.copy()
    limits = np.radians(np.array(BOUNDS))
    def feature(pose):
        m = matrix(pose)
        return np.r_[m[:3, 3], .15*m[:3, :3].flatten()]
    def f(x):
        return feature(arm.fk(x.tolist()))
    goal = feature(target)
    for _ in range(90):
        trial = tuple(round(math.degrees(v)*1000) for v in q)
        mm, deg = residual(fk(arm, trial), target)
        if mm <= .06 and deg <= .025:
            check(valid_angles(trial), "逆解超出关节限位")
            return trial
        base = f(q)
        jac = np.column_stack([(f(q+e)-base)/1e-6 for e in np.eye(7)*1e-6])
        step = np.linalg.solve(jac.T@jac+.000025*np.eye(7), jac.T@(goal-base))
        q += step/max(1., float(np.max(np.abs(step)))/.04)
        q = np.clip(q, limits[:, 0], limits[:, 1])
        check(float(max(abs(q-seed))) <= math.radians(30), "逆解偏离当前构型过大，请缩短位移")
    raise ValueError("当前位置附近无满足精度和限位的逆解，未发送位置目标")


@dataclass(frozen=True)
class Target:
    kind: str
    values: tuple = ()
    joint: int | None = None

    def __post_init__(self):
        sizes = {"zero": 0, "joint": 1, "delta": 1, "joints": 7, "xyz": 3, "offset": 3, "pose": 6}
        check(self.kind in sizes, "未知目标类型")
        v = numbers(self.values, sizes[self.kind])
        object.__setattr__(self, "values", v)
        if self.kind in ("joint", "delta"):
            check(type(self.joint) is int and 1 <= self.joint <= 7, "关节为 1–7")
            if self.kind == "joint":
                low, high = BOUNDS[self.joint-1]
                check(low <= v[0] <= high, "单关节目标越界")
            else:
                check(abs(v[0]) <= 160, "关节增量超出单次行程")
        else:
            check(self.joint is None, "多余的关节编号")
        if self.kind == "joints":
            check(all(a <= x <= b for x, (a, b) in zip(v, BOUNDS)), "七轴目标越界")
        if self.kind in ("xyz", "offset", "pose"):
            check(math.hypot(*v[:3]) <= 1500, "位置超出范围，单位为 mm")
        if self.kind == "pose":
            check(all(abs(a) <= b for a,b in zip(v[3:], (180,90,180))), "RPY 范围异常")

    def resolve(self, side, origin, flange):
        check(valid_angles(origin), "测量起点无效")
        goal = list(origin)
        pose = None
        if self.kind == "zero":
            goal = ZERO
        elif self.kind in ("joint", "delta"):
            i = self.joint-1
            goal[i] = (origin[i] if self.kind == "delta" else 0)+round(self.values[0]*1000)
        elif self.kind == "joints":
            goal = [round(a*1000) for a in self.values]
        else:
            arm = Instance(side).arm
            verify_pose(flange, fk(arm, origin))
            pose = [v/1000 for v in self.values[:3]]
            if self.kind == "offset":
                pose = [a+b for a,b in zip(flange[:3], pose)]
            pose += ([math.radians(x) for x in self.values[3:]] if self.kind == "pose"
                     else list(flange[3:]))
            goal = solve(arm, origin, pose)
        check(valid_angles(goal) and distance(origin,goal) <= MAX_TRAVEL, "关节目标或单次行程越界")
        return dict(destination=tuple(goal), pose=pose, origin=tuple(origin))


def pretty_pose(pose):
    return [round(v*1000, 3) for v in pose[:3]]+[round(math.degrees(v), 3) for v in pose[3:]]
