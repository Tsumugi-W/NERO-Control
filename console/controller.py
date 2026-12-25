"""GUI/rehearsal controller with atomic human+agent remote actions and dual-arm control."""
from __future__ import annotations

from contextlib import redirect_stderr
from datetime import datetime
import io
import json
import math
from pathlib import Path
import shlex
import sys

from . import ROOT
from .model import EXAMPLE
from gsusb.devices import USER_DIR, INSTALLED, load_config, save_config, scan
from nero.arm import NeroArm
from nero.body import base_pose, body_pose, body_readout, from_mm_deg, jog_target
from nero.cli import gripper_command, parse as parse_cli, pose_preview
from nero.kinematics import fk_deg, jacobian_rank, pretty_pose, solve_ik
from nero.messages import ACTION, SIDE, STATE, status_words
from nero.protocol import (
    BOUNDS, INITIAL_DEG, MAX_TRAVEL_DEG, SIDE_POSES, ZERO_DEG, encode_gripper, validate_joints, validate_speed,
)
from nero.version import __updated__, __version__

SCRIPTS = {
    "nero_read_status.py": "read",
    "nero_read_joint_angles.py": "angles",
    "nero_read_joints_enable_status_list.py": "bits",
    "nero_read_firmware.py": "firmware",
    "nero_ctrl_enable.py": "enable",
    "nero_ctrl_disable.py": "disable",
    "nero_ctrl_go_zero.py": "zero",
    "nero_ctrl_go_initial.py": "initial",
    "nero_ctrl_go_park.py": "park",
    "nero_ctrl_go_ready.py": "ready",
    "nero_gripper_ctrl.py": "gripper",
    "nero_ctrl_move_j.py": "joints",
    "nero_ctrl_move_p.py": "position",
}
READS = {"read", "angles", "bits", "firmware"}
MOTION = {"zero", "initial", "joints", "position", *SIDE_POSES}
SIDES = ("left", "right")
TARGETS = ("left", "right", "both", "mirror")
AXIS_NAMES = ("X", "Y", "Z")
RPY_NAMES = ("Roll", "Pitch", "Yaw")
# Left/right mirror signs for J1..J7 (based on NERO dual-arm symmetry)
MIRROR_JOINT_SIGNS = (-1, 1, -1, 1, -1, 1, 1)
JOG_FEEDBACK_MS = 500

PRESETS_PATH = (USER_DIR if (INSTALLED or getattr(sys, "frozen", False)) else ROOT / "config") / "presets.json"
BUILTIN_PRESETS = {
    "准备位": {s: list(SIDE_POSES["ready"][s]) for s in SIDES},
    "下使能位": {s: list(SIDE_POSES["park"][s]) for s in SIDES},
    "初始位": {
        "left": list(INITIAL_DEG),
        "right": list(INITIAL_DEG),
    },
}


def _load_presets() -> dict[str, dict[str, list[float]]]:
    data = {k: {"left": list(v["left"]), "right": list(v["right"])} for k, v in BUILTIN_PRESETS.items()}
    if PRESETS_PATH.is_file():
        try:
            saved = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for name, entry in saved.items():
                    if name in ("下使能位", "准备位"):
                        continue
                    if isinstance(entry, dict) and "left" in entry and "right" in entry:
                        data[str(name)] = {
                            "left": [float(x) for x in entry["left"]],
                            "right": [float(x) for x in entry["right"]],
                        }
        except Exception:
            pass
    return data


def _save_presets(presets: dict[str, dict[str, list[float]]]) -> None:
    custom = {k: v for k, v in presets.items() if k not in BUILTIN_PRESETS}
    PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRESETS_PATH.write_text(json.dumps(custom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
        "pose": pretty_pose(body_pose(side, fk_deg(q))),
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
        "feedback_warning": snap["feedback_warning"],
        "gripper": snap["gripper"],
        "gripper_stale": snap["gripper_age_ms"] is None or snap["gripper_age_ms"] > JOG_FEEDBACK_MS,
        "joints_stale": snap["joint_age_ms"] is None or snap["joint_age_ms"] > JOG_FEEDBACK_MS,
        "singular": snap["singular"],
        "rank": snap["rank"],
        "pose": body_readout(arm.side, snap),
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
            ns.percent = 15
        validate_speed(ns.percent)
    return action, ns, shlex.join(["python3", "实机/" + name, *args])


def _resolve_dest(action: str, ns, current_card: dict) -> list[float] | None:
    if action not in MOTION:
        return None
    origin = list(current_card["q"])
    if action == "initial":
        dest = list(INITIAL_DEG)
    elif action in SIDE_POSES:
        dest = list(SIDE_POSES[action][ns.arm])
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
    else:
        pose = current_card["pose"]
        if ns.delta_mm is not None:
            xyz = [pose[i] + ns.delta_mm[i] for i in range(3)]
        else:
            xyz = ns.xyz_mm
        target = from_mm_deg(xyz, ns.rpy_deg if ns.rpy_deg is not None else pose[3:])
        dest = solve_ik(origin, base_pose(ns.arm, target))
    dest = validate_joints(dest)
    travel = max(abs(a - b) for a, b in zip(origin, dest))
    if travel > MAX_TRAVEL_DEG:
        raise ValueError(f"目标行程 {travel:.1f}° 超过上限 {MAX_TRAVEL_DEG:g}°")
    return [round(v, 3) for v in dest]


class Console:
    """State controller for the WebKit remote controller UI and rehearsal() API."""

    def __init__(self, *, allow_live: bool = True) -> None:
        self.allow_live = allow_live
        self.live = False
        self.view = "iso"
        self.mount_corrected = False
        self.sim = {s: _sim_card(s, list(EXAMPLE[s])) for s in SIDES}
        self._sim_grippers = {s: dict(mode="width", value=0.036, force=0.0, enabled=True) for s in SIDES}
        self._last_hold = None
        self._live_arms: dict[str, NeroArm] = {}
        self.pending = None
        self._undo_stack: list[dict[str, list[float]]] = []
        self._presets = _load_presets()

    @property
    def arms(self) -> dict[str, dict]:
        if not self.live:
            return {s: dict(row, gripper=self._sim_grippers[s].copy()) for s, row in self.sim.items()}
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

    def _active_sides(self, target: str) -> list[str]:
        if target not in TARGETS:
            raise ValueError("控制对象无效")
        wanted = [target] if target in SIDES else list(SIDES)
        arms = self.arms
        active = [s for s in wanted if s in arms]
        if len(active) != len(wanted) and len(wanted) == 2:
            raise ValueError("双臂联动需要左右臂均已连接并收到反馈")
        if not active:
            label = SIDE[target] if target in SIDES else "机械臂"
            raise ValueError(f"请先连接{label}")
        return active

    def _push_undo(self, sides: list[str]) -> None:
        arms = self.arms
        snap = {s: list(arms[s]["q"]) for s in sides if s in arms}
        if snap:
            self._undo_stack.append(snap)
            if len(self._undo_stack) > 30:
                self._undo_stack.pop(0)

    def _apply_joint_goals(self, goals: dict[str, list[float]], speed: int, *, record_undo: bool = True) -> None:
        speed = validate_speed(int(speed))
        validated = {s: [round(v, 3) for v in validate_joints(q)] for s, q in goals.items()}
        if record_undo:
            self._push_undo(list(validated.keys()))
        if not self.live:
            for s, q in validated.items():
                enabled = all(self.sim[s]["bits"])
                self.sim[s] = _sim_card(s, q, enabled=enabled)
            return
        for s, q in validated.items():
            arm = self._live_arms.get(s)
            if arm is None or not arm.connected:
                raise ValueError(f"{SIDE[s]}未连接")
            arm.move_j(q, speed=speed, wait=False, force_mode=True)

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
        if action in SIDE_POSES and ns.preview:
            return {"action": action, "side": selected, "q": list(SIDE_POSES[action][selected]),
                    "command": cmd, "preview": True}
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
        if action in ("enable", "disable"):
            return self._set_power(side, action == "enable")
        if action == "gripper":
            return self._gripper(side, ns)
        assert dest is not None
        self._apply_joint_goals({side: dest}, ns.percent, record_undo=True)
        prefix = "离线演练 · " if not self.live else ""
        return f"{prefix}{SIDE[side]}{ACTION[action]}已执行 ({ns.percent}%)"

    def _gripper(self, side: str, ns) -> str:
        if self.live:
            arm = self._live_arms.get(side)
            if arm is None or not arm.connected:
                raise ValueError(f"{SIDE[side]}未连接")
            return gripper_command(arm, ns)
        grip = self._sim_grippers[side]
        if ns.operation == "disable":
            grip["enabled"] = False
        elif ns.operation != "read":
            if ns.width_mm is not None:
                mode, value = "width", ns.width_mm / 1000
            else:
                mode, value = "angle", ns.angle_deg
            encode_gripper(mode, value, ns.force_n)
            grip.update(mode=mode, value=value, force=ns.force_n, enabled=True)
        value = f"开度 {grip['value'] * 1000:g} mm" if grip["mode"] == "width" else f"角度 {grip['value']:g}°"
        detail = f"目标夹持力 {grip['force']:g} N" if grip["enabled"] else "已失能"
        return f"离线演练 · {SIDE[side]}夹爪 {value} · {detail}"

    def _jog_gripper(self, req: dict) -> dict:
        """One finite increment from the selected jaw's feedback, never a velocity latch."""
        side = req.get("side")
        if side not in SIDES or req.get("sign") not in (-1, 1):
            raise ValueError("夹爪侧别或方向无效")
        row = self.arms.get(side)
        if not row or not row.get("gripper") or row.get("gripper_stale"):
            raise ValueError(f"{SIDE[side]}夹爪缺少最新开度反馈，已停止点动")
        grip = row["gripper"]
        if grip["mode"] != "width" or grip.get("fault_bits"):
            raise ValueError(f"{SIDE[side]}夹爪需要正常的宽度模式反馈才能点动")
        width = round(grip["value"] * 1000, 3)
        if not 0 <= width <= 70:
            raise ValueError("夹爪开度反馈超出 0–70 mm，已停止点动")
        goal = max(0, min(70, width + req["sign"]))
        if goal == width:
            return {"message": f"{SIDE[side]}夹爪已到 {goal:g} mm", "endHold": True}
        ns = parse_cli("gripper", ["--arm", side, "--width-mm", str(goal),
                                   "--force-n", str(float(req.get("force_n", 1)))])
        return {"message": self._gripper(side, ns), "endHold": goal in (0, 70)}

    def _set_power(self, side: str, enable: bool) -> str:
        if side not in SIDES:
            raise ValueError("请指定 left 或 right")
        if not self.live:
            self.sim[side] = _sim_card(side, self.sim[side]["q"], enabled=enable)
            return f"离线 · {SIDE[side]}{'已上使能' if enable else '已下使能'}"
        arm = self._live_arms.get(side)
        if arm is None or not arm.connected:
            raise ValueError(f"{SIDE[side]}未连接")
        if enable:
            arm.enable(wait=True, timeout=2.0)
            return f"{SIDE[side]}上使能完成"
        arm.disable(wait=True, timeout=2.0)
        return f"{SIDE[side]}下使能完成"

    def _target_label(self, target: str) -> str:
        return {"left": "左臂", "right": "右臂", "both": "双臂同向", "mirror": "左右镜像"}[target]

    def handle(self, req: dict) -> dict:
        kind = req.get("kind")
        if kind != "nudge_joint":
            self._last_hold = None
        if kind == "nudge_gripper":
            self.pending = None
            return self._jog_gripper(req)
        if kind == "execute":
            msg = self.execute()
            return {"message": msg, "undoCount": len(self._undo_stack)}
        if kind == "poll":
            return {"undoCount": len(self._undo_stack)}
        self.pending = None

        if kind == "start":
            return {
                "limits": [list(b) for b in BOUNDS],
                "config": load_config(),
                "presets": list(self._presets.keys()),
                "version": __version__,
                "updated": __updated__,
                "undoCount": len(self._undo_stack),
                "message": "离线演练 · 长按关节或夹爪 ± 连续微调",
            }

        if kind == "mode":
            mode = req.get("mode")
            if mode not in ("live", "sim"):
                raise ValueError("模式错误")
            if mode == "live" and not self.allow_live:
                raise ValueError("当前仅支持离线演练")
            self.live = mode == "live"
            self._undo_stack.clear()
            if not self.live:
                self.close()
                return {"undoCount": 0, "message": "已切回离线演练"}
            return {
                "config": load_config(),
                "undoCount": 0,
                "message": "已进入真机模式 · 请点右上角「连接设备」接入机械臂",
            }

        if kind in ("nudge_xyz", "nudge_rpy"):
            target = req.get("target", "left")
            axis = int(req["axis"])
            sign = 1 if int(req["sign"]) >= 0 else -1
            speed = int(req.get("percent", 15))
            angular = kind == "nudge_rpy"
            arrow = "+" if sign > 0 else "−"
            if angular:
                degrees = float(req.get("step_deg", 5.0))
                if axis not in (0, 1, 2) or not (0.1 <= degrees <= 60.0):
                    raise ValueError("旋转参数超出范围")
                step = math.radians(degrees)
                label = f"{RPY_NAMES[axis]} {arrow}{degrees:g}°"
            else:
                mm = float(req.get("step_mm", 10.0))
                if axis not in (0, 1, 2) or not (0.1 <= mm <= 200.0):
                    raise ValueError("平移参数超出范围")
                step = mm / 1000.0
                label = f"平移 {arrow}{mm:g} mm ({AXIS_NAMES[axis]})"
            sides = self._active_sides(target)
            arms = self.arms
            goals: dict[str, list[float]] = {}
            # Reflect the other arm relative to the panel that initiated this jog.
            mirror_side = "left" if req.get("source") == "right" else "right"
            for s in sides:
                pose = arms[s]["pose"]
                goal = jog_target(s, from_mm_deg(pose[:3], pose[3:]), axis, sign * step,
                                  angular=angular, mirror=target == "mirror", mirror_side=mirror_side)
                goals[s] = solve_ik(arms[s]["q"], goal)
            self._apply_joint_goals(goals, speed)
            return {
                "undoCount": len(self._undo_stack),
                "message": f"{self._target_label(target)} {label}",
            }

        if kind == "nudge_joint":
            target = req.get("target", "left")
            joint = int(req["joint"])
            sign = 1 if int(req["sign"]) >= 0 else -1
            step_deg = float(req.get("step_deg", 5.0))
            speed = int(req.get("percent", 15))
            if not (1 <= joint <= 7) or not (0.05 <= step_deg <= 90.0):
                raise ValueError("关节参数超出范围")
            sides = self._active_sides(target)
            arms = self.arms
            goals = {}
            hold = (req["hold"], target, joint, sign) if req.get("hold") else None
            for s in sides:
                if hold and self.live:
                    row = arms[s]
                    if row["joints_stale"] or not all(row["bits"]) or row["code"][2:4] not in ("00", "03"):
                        raise ValueError(f"{SIDE[s]}关节反馈过期、未使能或状态异常，已停止长按")
                q = list(arms[s]["q"])
                reflected = target == "mirror" and s != req.get("source", "left")
                delta_sign = sign * MIRROR_JOINT_SIGNS[joint - 1] if reflected else sign
                q[joint - 1] += delta_sign * step_deg
                goals[s] = q
            self._apply_joint_goals(goals, speed, record_undo=not hold or hold != self._last_hold)
            self._last_hold = hold
            arrow = "+" if sign > 0 else "−"
            return {
                "undoCount": len(self._undo_stack),
                "message": f"{self._target_label(target)} J{joint} {arrow}{step_deg:g}°",
            }

        if kind == "stop":
            held = []
            if self.live:
                for s, arm in self._live_arms.items():
                    if arm.connected and arm.joints is not None:
                        try:
                            arm.move_j(arm.joints, speed=1, wait=False, force_mode=True)
                            arm._mode_sent_speed = None
                            held.append(SIDE[s])
                        except Exception:
                            pass
                msg = f"已发送停止保持指令（{'、'.join(held)}）" if held else "无活跃实机连接"
            else:
                msg = "已停止（离线模式保持当前姿态）"
            return {"undoCount": len(self._undo_stack), "message": msg}

        if kind == "undo":
            if not self._undo_stack:
                raise ValueError("没有可撤销的上一步动作")
            speed = int(req.get("percent", 15))
            prev = self._undo_stack.pop()
            self._apply_joint_goals(prev, speed, record_undo=False)
            names = "、".join(SIDE[s] for s in prev)
            return {"undoCount": len(self._undo_stack), "message": f"已撤销上一步（{names}）"}

        if kind == "preset":
            act = req.get("action", "go")
            name = str(req.get("name") or "").strip()
            if not name:
                raise ValueError("请提供预设名称")
            if act == "save":
                if name in ("下使能位", "准备位"):
                    raise ValueError("请用其他名称保存，保留固定的下使能位和准备位")
                arms = self.arms
                left_q = list(arms["left"]["q"]) if "left" in arms else list(EXAMPLE["left"])
                right_q = list(arms["right"]["q"]) if "right" in arms else list(EXAMPLE["right"])
                self._presets[name] = {"left": left_q, "right": right_q}
                _save_presets(self._presets)
                return {
                    "presets": list(self._presets.keys()),
                    "undoCount": len(self._undo_stack),
                    "message": f"已保存当前姿态为预设「{name}」",
                }
            if act == "delete":
                if name in BUILTIN_PRESETS:
                    raise ValueError("内置预设不可删除")
                self._presets.pop(name, None)
                _save_presets(self._presets)
                return {
                    "presets": list(self._presets.keys()),
                    "undoCount": len(self._undo_stack),
                    "message": f"已删除预设「{name}」",
                }
            if name not in self._presets:
                raise ValueError(f"未找到预设「{name}」")
            target = req.get("target", "both")
            speed = int(req.get("percent", 15))
            sides = self._active_sides(target)
            goals = {s: list(self._presets[name][s]) for s in sides}
            self._apply_joint_goals(goals, speed)
            return {
                "undoCount": len(self._undo_stack),
                "message": f"{self._target_label(target)} 移动至「{name}」({speed}%)",
            }

        if kind == "power":
            side = req.get("side")
            enable = bool(req.get("enable"))
            msg = self._set_power(side, enable)
            return {"undoCount": len(self._undo_stack), "message": msg}

        if kind == "reset":
            side = req.get("side")
            if side not in SIDES:
                raise ValueError("请指定 left 或 right")
            if not self.live:
                self.sim[side] = _sim_card(side, self.sim[side]["q"], enabled=all(self.sim[side]["bits"]))
                return {"undoCount": len(self._undo_stack), "message": f"离线 · {SIDE[side]}状态已复位"}
            arm = self._live_arms.get(side)
            if arm is None or not arm.connected:
                raise ValueError(f"{SIDE[side]}未连接")
            snap = arm.reset()
            return {"undoCount": len(self._undo_stack), "message": f"{SIDE[side]}已发送复位指令 · {snap['detail']}"}

        if kind == "scan_usb":
            adapters = scan()
            return {
                "adapters": adapters,
                "config": load_config(),
                "connected": self.connected_sides(),
                "message": f"扫描完成：发现 {len(adapters)} 个 gs_usb 适配器",
            }

        if kind == "bind_usb":
            side = req.get("side")
            serial = str(req.get("serial") or "").strip()
            if side not in SIDES:
                raise ValueError("侧别错误")
            cfg = load_config()
            cfg[side]["serial"] = serial
            save_config(cfg)
            return {"config": cfg, "message": f"{SIDE[side]}已绑定序列号 {serial or '（空）'}"}

        if kind == "connect":
            if not self.live or not self.allow_live:
                raise ValueError("请先切换到真机操控模式")
            side = req.get("side")
            serial = req.get("serial") or None
            targets = list(SIDES) if side == "all" else [side]
            connected_msgs, errors = [], []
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
            text = "左肩安装预览已旋转 −90°" if enabled else "已恢复原始安装预览"
            return {"message": text + "（仅影响显示）"}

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
        if action in SIDE_POSES and ns.preview:
            return {"message": pose_preview(action, ns.arm), "command": cmd}
        if action == "gripper" and ns.operation == "read":
            return {"message": self._gripper(ns.arm, ns), "command": cmd}
        if action not in READS:
            preview = self.prepare(req["side"], cmd)
            if req.get("direct"):
                return {"message": self.execute(), "command": cmd, "undoCount": len(self._undo_stack)}
            return {"preview": preview}

        if not self.live:
            subject = "双臂" if ns.arm is None else SIDE[ns.arm]
            detail = f"{subject}固件（离线模式）" if action == "firmware" else f"离线状态 · {subject}"
            return {"message": detail, "command": cmd}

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
