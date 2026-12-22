"""Offline flange Jacobian rank comparison. No device or CAN access."""
import argparse
from pathlib import Path
import sys

CORE = Path(__file__).resolve().parents[1] / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from nero.kinematics import jacobian_rank
from nero.protocol import BOUNDS


def main() -> None:
    parser = argparse.ArgumentParser(description="离线比较七轴角度对法兰运动方向数的影响。")
    parser.add_argument("--arm", default="left", choices=("left", "right"))
    parser.add_argument("--angles", nargs=7, required=True, type=float, metavar="度")
    args = parser.parse_args()
    for i, (v, (lo, hi)) in enumerate(zip(args.angles, BOUNDS), 1):
        if not lo <= v <= hi:
            parser.error(f"J{i} 超出模型范围 {lo}° 至 {hi}°")
    rank = jacobian_rank(args.angles)
    print(f"离线正运动学分析：当前姿态雅可比秩 = {rank}/6。")
    print("轴       −2°       +2°")
    for i, (lo, hi) in enumerate(BOUNDS):
        row = []
        for offset in (-2, 2):
            q = args.angles.copy()
            q[i] += offset
            row.append(f"{jacobian_rank(q)}/6" if lo <= q[i] <= hi else "越界")
        print(f"J{i + 1}       {row[0]}       {row[1]}")


if __name__ == "__main__":
    main()
