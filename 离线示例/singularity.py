"""Compare flange Jacobian ranks with the local SDK. No device or CAN access."""
import argparse
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(PROJECT))

from gsusb.initial_pose import measure
from gsusb.left_motion import BOUNDS
from nero_rua.nero_sdk import Instance


def main():
    parser = argparse.ArgumentParser(description="离线比较七轴角度对法兰运动方向数的影响。")
    parser.add_argument("--arm", required=True, choices=("left", "right"))
    parser.add_argument("--angles", nargs=7, required=True, type=float, metavar="度")
    args = parser.parse_args()
    for i, (v, (lo, hi)) in enumerate(zip(args.angles, BOUNDS), 1):
        if not lo <= v <= hi:
            parser.error(f"J{i} 超出本地模型比较范围 {lo}° 至 {hi}°")
    unit = Instance(args.arm)
    _, rank = measure(unit, args.angles)
    print(f"仅离线计算，未连接设备。输入姿态的法兰独立运动方向数为 {rank}/6。")
    print("每行只改模型中的一个关节，其他角度保持输入值。")
    print("轴       −2°       +2°")
    for i, (lo, hi) in enumerate(BOUNDS):
        row = []
        for offset in (-2, 2):
            q = args.angles.copy()
            q[i] += offset
            row.append(f"{measure(unit, q)[1]}/6" if lo <= q[i] <= hi else "越界")
        print(f"J{i+1}       {row[0]}       {row[1]}")
    if unit.trace.packets:
        raise RuntimeError("离线计算意外生成了报文")
    print("6/6 仍可能接近奇异点。未检查实际路径、碰撞和主控阈值，表格不能用作真机指令。")


if __name__ == "__main__":
    main()
