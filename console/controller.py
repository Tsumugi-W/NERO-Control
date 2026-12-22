"""Simplified GUI/rehearsal controller backed by persistent NeroArm connections."""
from __future__ import annotations

from contextlib import redirect_stderr
from datetime import datetime
import io
import math
import shlex

from .model import EXAMPLE
from gsusb.devices import load_config, save_config, scan
from nero.arm import NeroArm
from nero.cli import parse as parse_cli
from nero.kinematics import fk_deg, jacobian_rank, pretty_pose, solve_ik
from nero.messages import ACTION, SIDE, STATE, status_words
from nero.protocol import BOUNDS, INITIAL_DEG, MAX_TRAVEL_DEG, ZERO_DEG, validate_joints, validate_speed

SCRIPTS = {
    "nero_read_status.py": "read",
    "nero_read_joint_angles.py": "angles",
    "nero_read_joints_enable_status_list.py": "bits",
    "nero_read_firmware.py": "firmware",
    "nero_ctrl_enable.py": "enable",
    "nero_ctrl_disable.py": "disable",
    "nero_ctrl_go_zero.py": "zero",
    "nero_ctrl_go_initial.py": "initial",
    "nero_ctrl_move_j.py": "joints",
    "nero_ctrl_move_p.py": "position",
}
READS = {"read", "angles", "bits", "firmware"}
MOTION = {"zero", "initial", "joints", "position"}
SIDES = ("left", "right")


def _sim_card(side: str, q_deg: list[float], enabled: bool = True) -> dict:
    q = [round(float(v), 3) for v in q_deg]
    r = jacobian_rank(q)
    state_code = (3 if r < 6 else 0) if enabled else 6
    raw = bytes([1, state_code, 1, 0, 0, 0, 0, 0])
    return {
        "q": q,
        "bits": [1 if enabled else 0] * 7,
        "velocity": [0.0] * 7,
        "version": None,
        "code": raw.hex(),
        "state": STATE[state_code],
        "detail": status_words(raw),
        "singular": state_code == 3,
        "rank": r,
        "pose": pretty_pose(fk_deg(q)),
        "measured": False,
        "serial": "SIM-" + side.upper(),
        "connected": True,
        "rx_hz": 0.0,
        "time": datetime.now().strftime("%H:%M:%S"),
    }


def _live_card(arm: NeroArm) -> dict | None:
    if not arm.connected:
        return None
    snap = arm.status()
    if not snap["ready"] or snap["q_deg"] is None:
        return None
    return {
        "q": [round(v, 3) for v in snap["q_deg"]],
        "bits": snap["bits"],
        "velocity": snap["velocity"],
        "version": snap["firmware"],
        "code": snap["status_hex"],
        "state": snap["state"],
        "detail": snap["detail"],
        "singular": snap["singular"],
        "rank": snap["rank"],
        "pose": snap["pose"],
        "measured": snap["measured"],
        "serial": snap["serial"],
        "connected": True,
        "rx_hz": snap["rx_hz"],
        "time": datetime.now().strftime("%H:%M:%S"),
    }


def parse_line(line: str, selected: str):
    if not isinstance(line, str) or not (0 < len(line) <= 512) or any(c in line for c in "\r\n\x00"):
        raise ValueError("只接受单行项目命令")
    args = shlex.split(line)
    if args and args[0] in ("python", "python3"):
        args.pop(0)
    if not args:
        raise ValueError("命令为空")
    name = args.pop(0).removeprefix("实机/")
    if name not in SCRIPTS:
        raise ValueError("只支持本项目的读数、使能或运动命令")
    action = SCRIPTS[name]
    with redirect_stderr(io.StringIO()) as err:
        try:
            ns = parse_cli(action, args)
        except SystemExit:
            lines = err.getvalue().strip().splitlines()
            raise ValueError(lines[-1] if lines else "命令参数无效") from None
    if ns.arm not in (selected, None):
        raise ValueError("命令侧别和当前所选手臂不同，请先切换手臂")
    if action in MOTION:
        if ns.percent is None:
            ns.percent = 10
        validate_speed(ns.percent)
    return action, ns, shlex.join(["python3", "实机/" + name, *args])


def _resolve_dest(action: str, ns, current_card: dict) -> list[float] | None:
    if action not in MOTION:
        return None
    origin = list(current_card["q"])
    if action == "initial":
        dest = list(INITIAL_DEG)
    elif action == "zero":
        dest = list(ZERO_DEG)
    elif action == "joints":
        if ns.joints is not None:
            dest = list(ns.joints)
        elif ns.delta_deg is not None:
            dest = list(origin)
            dest[ns.joint - 1] += float(ns.delta_deg)
        else:
            dest = list(origin)
            dest[ns.joint - 1] = float(ns.deg)
    else:  # position
        pose = current_card["pose"]
        cur_pose = [v / 1000.0 for v in pose[:3]] + [math.radians(v) for v in pose[3:]]
        if ns.delta_mm is not None:
            target_pose = [cur_pose[i] + float(ns.delta_mm[i]) / 1000.0 for i in range(3)] + cur_pose[3:]
        else:
            rpy = [math.radians(v) for v in ns.rpy_deg] if ns.rpy_deg is not None else cur_pose[3:]
            target_pose = [float(v) / 1000.0 for v in ns.xyz_mm] + rpy
        dest = solve_ik(origin, target_pose)
    dest = validate_joints(dest)
    travel = max(abs(a - b) for a, b in zip(origin, dest))
    if travel > MAX_TRAVEL_DEG:
        raise ValueError(f"目标行程 {travel:.1f}° 超过上限 {MAX_TRAVEL_DEG:g}°")
    return [round(v, 3) for v in dest]


class Console:
    """State controller for the WebKit UI and offline rehearsal() API."""

    def __init__(self, *, allow_live: bool = True) -> None:
        self.allow_live = allow_live
        self.live = False
        self.view = "iso"
        self.mount_corrected = False
        self.sim = {s: _sim_card(s, list(EXAMPLE[s])) for s in SIDES}
        self._live_arms: dict[str, NeroArm] = {}
        self.pending = None

    @property
    def arms(self) -> dict[str, dict]:
        if not self.live:
            return self.sim
        out: dict[str, dict] = {}
        for side in SIDES:
            arm = self._live_arms.get(side)
            if arm is not None:
                card = _live_card(arm)
                if card is not None:
                    out[side] = card
        return out

    def connected_sides(self) -> list[str]:
        return [s for s in SIDES if s in self._live_arms and self._live_arms[s].connected]

    def close(self) -> None:
        for arm in list(self._live_arms.values()):
            arm.disconnect()
        self._live_arms.clear()

    def connect_arm(self, side: str, serial: str | None = None) -> dict:
        if not self.allow_live:
            raise ValueError("当前仅允许离线演练")
        if side not in SIDES:
            raise ValueError("请指定 left 或 right")
        if side in self._live_arms:
            self._live_arms[side].disconnect()
        arm = NeroArm(side, serial=serial)
        arm.connect(wait_feedback=1.5)
        self._live_arms[side] = arm
        return arm.status()

    def disconnect_arm(self, side: str | None = None) -> None:
        targets = SIDES if side is None else (side,)
        for s in targets:
            arm = self._live_arms.pop(s, None)
            if arm is not None:
                arm.disconnect()

    def prepare(self, selected: str, line: str) -> dict:
        self.pending = None
        if selected not in SIDES:
            raise ValueError("请指定手臂")
        action, ns, cmd = parse_line(line, selected)
        if action in READS:
            raise ValueError("读数请直接读取")
        side = ns.arm or selected
        row = self.arms.get(side)
        if row is None:
            raise ValueError(f"请先连接{SIDE[side]}")
        dest = _resolve_dest(action, ns, row)
        self.pending = (self.live, action, side, ns, cmd, dest)
        return {
            "action": action,
            "side": side,
            "command": cmd,
            "q": dest,
            "percent": getattr(ns, "percent", None),
        }

    def execute(self) -> str:
        item, self.pending = self.pending, None
        if item is None or item[0] != self.live:
            raise ValueError("没有待提交的目标")
        _, action, side, ns, _cmd, dest = item
        if not self.live:
            q = self.sim[side]["q"] if dest is None else dest
            self.sim[side] = _sim_card(side, q, enabled=(action != "disable"))
            return f"离线演练 · {SIDE[side]}{ACTION[action]}完成"

        arm = self._live_arms.get(side)
        if arm is None or not arm.connected:
            raise ValueError(f"{SIDE[side]}未连接，请先点击「连接设备」")
        if action == "enable":
            arm.enable(wait=True, timeout=2.0)
            return f"{SIDE[side]}上使能完成"
        if action == "disable":
            arm.disable(wait=True, timeout=2.0)
            return f"{SIDE[side]}下使能完成"
        assert dest is not None
        arm.move_j(dest, speed=ns.percent, wait=False)
        return f"{SIDE[side]}{ACTION[action]}已发送 ({ns.percent}%)"

    def handle(self, req: dict) -> dict:
        kind = req.get("kind")
        if kind == "execute":
            return {"message": self.execute()}
        if kind == "poll":
            return {}
        self.pending = None

        if kind == "start":
            return {
                "limits": [list(b) for b in BOUNDS],
                "config": load_config(),
                "message": "离线演练已就绪。切换到「真机操控」可扫描并连接任意 gs_usb 适配器。",
            }

        if kind == "mode":
            mode = req.get("mode")
            if mode not in ("live", "sim"):
                raise ValueError("模式错误")
            if mode == "live" and not self.allow_live:
                raise ValueError("当前仅支持离线演练")
            self.live = mode == "live"
            if not self.live:
                self.close()
                return {"message": "已切回离线演练（已断开实机连接）"}
            return {
                "config": load_config(),
                "message": "已进入真机模式。点击「连接设备」选择适配器或直接读取。",
            }

        if kind == "scan_usb":
            adapters = scan()
            return {
                "adapters": adapters,
                "config": load_config(),
                "connected": self.connected_sides(),
                "message": f"扫描完成：发现 {len(adapters)} 个 gs_usb 适配器。",
            }

        if kind == "bind_usb":
            side = req.get("side")
            serial = str(req.get("serial") or "").strip()
            if side not in SIDES:
                raise ValueError("侧别错误")
            cfg = load_config()
            cfg[side]["serial"] = serial
            save_config(cfg)
            return {
                "config": cfg,
                "message": f"{SIDE[side]}已绑定序列号 {serial or '（空）'}",
            }

        if kind == "connect":
            if not self.live or not self.allow_live:
                raise ValueError("请先切换到真机操控模式")
            side = req.get("side")
            serial = req.get("serial") or None
            targets = list(SIDES) if side == "all" else [side]
            connected_msgs = []
            errors = []
            cfg = load_config()
            for s in targets:
                sn = serial if (len(targets) == 1 and serial) else (cfg[s]["serial"] or None)
                if len(targets) > 1 and not sn:
                    continue
                try:
                    self.connect_arm(s, serial=sn)
                    connected_msgs.append(f"{SIDE[s]}({self._live_arms[s].serial})")
                except Exception as exc:
                    errors.append(f"{SIDE[s]}: {exc}")
            if not connected_msgs and len(targets) > 1 and not errors:
                # Try auto-connecting single plugged-in adapter to left arm
                self.connect_arm("left", serial=None)
                connected_msgs.append(f"左臂({self._live_arms['left'].serial})")
            if errors and not connected_msgs:
                raise ValueError("；".join(errors))
            msg = "已连接 " + "、".join(connected_msgs)
            if errors:
                msg += "（部分失败: " + "；".join(errors) + "）"
            return {"connected": self.connected_sides(), "message": msg}

        if kind == "disconnect":
            side = req.get("side")
            self.disconnect_arm(None if side in (None, "all") else side)
            return {
                "connected": self.connected_sides(),
                "message": "已断开实机连接" if side in (None, "all") else f"已断开{SIDE[side]}",
            }

        if kind == "mount":
            enabled = req.get("enabled")
            if type(enabled) is not bool:
                raise ValueError("左肩显示修正仅支持开启或关闭")
            self.mount_corrected = enabled
            text = "左肩安装方向已在预览中旋转 −90°" if enabled else "已恢复原始安装预览"
            return {"message": text + "（仅改变画面，不影响控制）"}

        if kind == "view":
            v = req.get("view")
            if v not in ("iso", "front", "top"):
                raise ValueError("视图无效")
            self.view = v
            return {}

        if kind == "cancel":
            return {"message": "已取消"}

        if kind != "command" or req.get("side") not in SIDES:
            raise ValueError("未知操作")

        action, ns, cmd = parse_line(req["line"], req["side"])
        if action not in READS:
            preview = self.prepare(req["side"], cmd)
            if req.get("direct"):
                return {"message": self.execute(), "command": cmd}
            return {"preview": preview}

        # Read actions
        if not self.live:
            subject = "双臂" if ns.arm is None else SIDE[ns.arm]
            detail = f"{subject}固件（离线模式）" if action == "firmware" else f"离线状态 · {subject}"
            return {"message": detail, "command": cmd}

        # In live mode, auto-connect if needed or read from persistent arm
        if action == "firmware":
            side = ns.arm or req["side"]
            if side not in self._live_arms or not self._live_arms[side].connected:
                self.connect_arm(side)
            ver = self._live_arms[side].read_firmware()
            return {"message": f"{SIDE[side]}固件版本: {ver}", "command": cmd}

        if ns.arm is None:
            if not self.connected_sides():
                return self.handle({"kind": "connect", "side": "all"})
            return {"message": "已刷新实时状态", "command": cmd}

        if ns.arm not in self._live_arms or not self._live_arms[ns.arm].connected:
            self.connect_arm(ns.arm)
        return {"message": f"已刷新{SIDE[ns.arm]}实时状态", "command": cmd}
