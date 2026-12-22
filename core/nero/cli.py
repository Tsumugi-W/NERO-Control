"""Clean CLI implementation for nero-control and 实机/*.py scripts."""
from __future__ import annotations

import argparse
import sys

from gsusb.devices import ROLES, load_config, save_config, scan
from .arm import NeroArm
from .kinematics import compare_initial
from .messages import ACTION, SIDE
from .protocol import INITIAL_DEG

ACTIONS = {
    "scan": "扫描当前连接的 gs_usb 适配器",
    "bind": "将 gs_usb 序列号绑定到左臂或右臂",
    "read": "读取状态，指定 --arm 读单臂，省略时读已配置的全部机械臂",
    "angles": "读取七轴关节角",
    "bits": "读取七轴使能位",
    "firmware": "查询固件版本",
    "enable": "单臂上使能",
    "disable": "单臂下使能",
    "initial": "回初始位 (0, 2, 2, 2, 2, 0, 0)",
    "zero": "单臂回零",
    "joints": "关节控制（单轴绝对/相对或七轴绝对角）",
    "position": "法兰位置控制（局部逆解后执行 MOVE_J）",
    "speed": "保存单臂默认速度百分比 (1–100)",
}


def parse(action: str, argv: list[str] | None = None) -> argparse.Namespace:
    if action not in ACTIONS:
        raise ValueError(f"未知命令: {action}")
    parser = argparse.ArgumentParser(description="NERO Control · " + ACTIONS[action], allow_abbrev=False)
    if action in ("scan",):
        return parser.parse_args(argv)
    if action == "bind":
        parser.add_argument("--arm", choices=("left", "right"), required=True, help="绑定侧别")
        parser.add_argument("--serial", required=True, help="gs_usb 适配器序列号")
        parser.add_argument("--bitrate", type=int, default=1_000_000, help="CAN 波特率（默认 1000000）")
        return parser.parse_args(argv)

    parser.add_argument("--arm", choices=("left", "right"), required=(action != "read"), help="操作臂侧")
    parser.add_argument("--serial", default=None, help="临时指定 gs_usb 序列号（覆盖配置）")
    if action == "initial":
        parser.add_argument("--preview", action="store_true", help="仅离线计算初始位奇异性，不连接设备")
    if action in ("zero", "initial", "joints", "position", "speed"):
        parser.add_argument("--percent", "--speed-percent", type=int, required=(action == "speed"),
                            help="SDK 运行速度百分比 (1–100)")
    if action in ("zero", "initial", "joints", "position"):
        parser.add_argument("--no-wait", action="store_true", help="发送目标后立即返回，不等待到位")
        parser.add_argument("--timeout", type=float, default=30.0, help="等待到位超时（秒）")
    if action == "joints":
        select = parser.add_mutually_exclusive_group(required=True)
        select.add_argument("--joint", type=int, choices=range(1, 8), help="单关节编号 1–7")
        select.add_argument("--joints", type=float, nargs=7, help="J1–J7 绝对角度 (°)")
        amount = parser.add_mutually_exclusive_group()
        amount.add_argument("--deg", type=float, help="单关节绝对角度 (°)")
        amount.add_argument("--delta-deg", type=float, help="单关节相对增量 (°)")
    if action == "position":
        select = parser.add_mutually_exclusive_group(required=True)
        select.add_argument("--xyz-mm", type=float, nargs=3, help="法兰绝对位置 (mm)")
        select.add_argument("--delta-mm", type=float, nargs=3, help="法兰相对位移 (mm)")
        parser.add_argument("--rpy-deg", type=float, nargs=3, help="法兰目标姿态 RPY (°)，省略则保持")
    args = parser.parse_args(argv)
    if action == "joints" and ((args.joint is not None) != (args.deg is not None or args.delta_deg is not None)):
        parser.error("单关节需配 --deg 或 --delta-deg，七轴只用 --joints")
    if action == "position" and args.delta_mm is not None and args.rpy_deg is not None:
        parser.error("相对位移保持姿态，不能附带 --rpy-deg")
    return args


def _print_status(side: str, snap: dict, *, show_angles: bool = True, show_bits: bool = True) -> None:
    print(f"{SIDE[side]} ({snap['serial'] or '未指定'})｜{snap['detail']} · {snap['rx_hz']} Hz")
    if show_bits:
        print("  使能位:", snap["bits"])
    if show_angles and snap["q_deg"] is not None:
        print("  J1–J7 (°):", [round(v, 3) for v in snap["q_deg"]])
    if snap["pose"] is not None:
        print("  法兰 XYZ(mm)/RPY(°):", snap["pose"])


def status(sides: tuple[str, ...] = ("left", "right")) -> dict[str, dict]:
    """Read live status of configured (or attached) arms."""
    cfg = load_config()
    out: dict[str, dict] = {}
    for side in sides:
        if not cfg[side]["serial"] and len(sides) > 1:
            continue
        arm = NeroArm(side)
        out[side] = arm.read_status()
    if not out and len(sides) == 2:
        # Convenience fallback: if no serials configured yet, try connecting left on the sole adapter.
        out["left"] = NeroArm("left").read_status()
    return out


def main(action: str, argv: list[str] | None = None) -> int:
    args = parse(action, argv)
    try:
        if action == "scan":
            adapters = scan()
            cfg = load_config()
            if not adapters:
                print("未检测到 gs_usb 适配器。")
                return 0
            print(f"检测到 {len(adapters)} 个 gs_usb 适配器:")
            for item in adapters:
                bound = [ROLES[s] for s in ("left", "right") if cfg[s]["serial"] == item["serial"]]
                tag = f"  [{', '.join(bound)}]" if bound else ""
                print(f"  SN={item['serial'] or '(无序列号)'}  location={item['location']}{tag}")
            return 0

        if action == "bind":
            cfg = load_config()
            cfg[args.arm]["serial"] = args.serial.strip()
            cfg[args.arm]["bitrate"] = int(args.bitrate)
            path = save_config(cfg)
            print(f"{SIDE[args.arm]}已绑定到序列号 {args.serial.strip()} ({args.bitrate} bit/s)，配置: {path}")
            return 0

        if action == "initial" and args.preview:
            print(f"{SIDE[args.arm]}｜离线正运动学对比:")
            for q, rank, mm in compare_initial():
                mark = " ← 初始位" if tuple(q) == INITIAL_DEG else ""
                print(f"  {list(q)}  秩 {rank}/6  位移 {mm:.1f} mm{mark}")
            return 0

        if action == "read" and args.arm is None:
            rows = status()
            for side, snap in rows.items():
                _print_status(side, snap)
            return 0

        arm = NeroArm(args.arm, serial=args.serial, speed=getattr(args, "percent", None))
        if action == "speed":
            arm.set_speed_percent(args.percent, persist=True)
            print(f"{SIDE[args.arm]}默认速度已保存为 {args.percent}%。")
            return 0

        if action == "read":
            _print_status(args.arm, arm.read_status())
            return 0
        if action == "angles":
            snap = arm.read_status()
            print(f"{SIDE[args.arm]} J1–J7 (°):", [round(v, 3) for v in snap["q_deg"]])
            return 0
        if action == "bits":
            snap = arm.read_status()
            print(f"{SIDE[args.arm]} 使能位:", snap["bits"])
            return 0
        if action == "firmware":
            print(f"{SIDE[args.arm]} 固件版本:", arm.read_firmware())
            return 0
        if action == "enable":
            snap = arm.enable(wait=True)
            print(f"{SIDE[args.arm]}上使能完成，使能位:", snap["bits"])
            return 0
        if action == "disable":
            snap = arm.disable(wait=True)
            print(f"{SIDE[args.arm]}下使能完成，使能位:", snap["bits"])
            return 0

        wait = not args.no_wait
        if action == "initial":
            snap = arm.go_initial(wait=wait, timeout=args.timeout)
        elif action == "zero":
            snap = arm.go_zero(wait=wait, timeout=args.timeout)
        elif action == "joints":
            if args.joints is not None:
                snap = arm.move_j(args.joints, wait=wait, timeout=args.timeout)
            else:
                rel = args.delta_deg is not None
                snap = arm.move_joint(
                    args.joint, args.delta_deg if rel else args.deg,
                    relative=rel, wait=wait, timeout=args.timeout,
                )
        elif args.xyz_mm is not None:
            snap = arm.move_p(args.xyz_mm, args.rpy_deg, wait=wait, timeout=args.timeout)
        else:
            snap = arm.offset(args.delta_mm, wait=wait, timeout=args.timeout)
        print(f"{SIDE[args.arm]}{ACTION[action]}完成。当前 J1–J7 (°):",
              [round(v, 3) for v in snap["q_deg"]] if snap.get("q_deg") else None)
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
