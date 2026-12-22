"""Local Mac sessions for the foreground CLI or packaged operator window.
Imports, argument parsing and builds do not open USB. No network route.
"""
import argparse
import contextlib
import ctypes
from contextvars import ContextVar
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading

from gsusb import devices, monitor
from gsusb.left_bridge import RIGHT_SERIAL, _scoped_visit
from gsusb.usb_profiles import USBLayout, SERIALS
from gsusb.left_sdk import Session, Release, check
from gsusb.mac_can import snapshot
from gsusb.left_motion import ZERO, TOL, STILL, distance, valid_angles
from gsusb.sdk_motion import SdkMotion, percentage, TRIAL_MDEG
from gsusb.telemetry import LIVE
from gsusb.arm_targets import Target, pretty_pose, verify_pose
from nero_rua.feedback import PAIR_S, FRESH_S
from nero_rua.sdk_console import live_row
from gsusb.initial_pose import INITIAL_DEG, INITIAL_MDEG, compare
from diagnostics import terminal_messages as messages

VERBOSE = ContextVar("nero_terminal_verbose", default=False)


def detail(*args, **kwargs):
    if VERBOSE.get():
        print(*args, **kwargs)



class Right:
    ROLE, SERIAL = "right", RIGHT_SERIAL
    # Synthetic right-arm identity for the in-memory example.
    REPLY = bytes.fromhex("0222222222220116")


class RightEnable(Right, Session):
    pass


class RightDisable(Right, Release):
    pass


class RightMotion(Right, SdkMotion):
    pass


ARM = {"left": Session, "right": RightEnable}
CLASSES = {
    "enable": ARM,
    "disable": {"left": Release, "right": RightDisable},
    "trial": {"left": SdkMotion, "right": RightMotion},
    "move": {"left": SdkMotion, "right": RightMotion},
    "meter": {"left": SdkMotion, "right": RightMotion},
}
ACTIONS = {"read": "读取状态，指定侧别时单臂接收，省略时双臂接收 4 秒",
           "angles": "读取七轴关节角", "bits": "读取七轴使能位",
           "firmware": "单臂查询一次固件版本", "enable": "单臂上使能",
           "trial": "按目标试走", "move": "SDK 单次目标", "meter": "采集静止起点",
           "initial":"回初始位", "zero": "单臂回零", "joints":"关节控制", "position":"法兰位置控制", "speed":"保存单臂 SDK 速度百分比", "disable": "单臂下使能"}


def build(folder, side, phase, *, fixture, goal=ZERO, percent=None, seed=None,
          direct_joint=False, fixture_status=None, usb=None, left_delta=False, fixture_time=False):
    """One symbol, one USB binding and one operation per build."""
    if fixture and usb is None:
        usb = USBLayout.ORIGINAL
    check(isinstance(usb,USBLayout), "原生通道缺少已核对的 USB 布局")
    diagnostic = phase in ("status", "firmware")
    check(type(fixture) is bool and (phase in CLASSES or diagnostic) and side in ARM, "无效的构建选项")
    motion = phase in ("trial", "move", "meter")
    check(type(direct_joint) is bool and (motion or not direct_joint), "关节选项与操作不符")
    check(type(left_delta) is bool and (not left_delta or
          (direct_joint and side=="left" and percent==1 and phase in ("meter","move"))), "点动复核与操作不符")
    name = f"nero_{side}_{phase}"
    symbol = name + "_visit"
    options = [*usb.compile_flags, "-DNERO_LEFT_V121", "-DNERO_OPERATOR_V121", "-DNERO_ONE_VISIT="+symbol]
    check(type(fixture_time) is bool and (fixture or not fixture_time), "模拟时钟仅用于内存测试")
    if fixture_time:
        options.append("-DNERO_FIXTURE_TIME")
    if not VERBOSE.get():
        options.append("-DNERO_CONCISE_TERMINAL")
    if side == "right":
        options.append("-DNERO_RIGHT_BENCH")
    if diagnostic:
        options.append("-DNERO_OPERATOR_DIAGNOSTIC")
        if phase == "firmware":
            options.append("-DNERO_FW_ONLY")
    if motion:
        if left_delta:
            options.append("-DNERO_LEFT_DELTA_OBSERVE")
        if direct_joint:
            options.append("-DNERO_DIRECT_JOINT")
        options += ["-DNERO_LEFT_MOTION", {"trial":"-DNERO_LEFT_TRIAL",
                    "move":"-DNERO_BOUNDED_MOVE", "meter":"-DNERO_METER_ONLY"}[phase]]
        if phase != "meter":
            check(valid_angles(goal), "原生目标越界")
            options += ["-DNERO_PLAN_TARGET="+",".join(map(str, goal)),
                        f"-DNERO_SDK_PERCENT={percentage(percent)}"]
    if seed is not None:
        check(fixture and motion and valid_angles(seed), "仅内存测试可设置模拟起点")
        options.append("-DNERO_FIXTURE_SEED="+",".join(map(str, seed)))
    if fixture_status is not None:
        check(fixture and motion and type(fixture_status) is bytes and len(fixture_status)==8,
              "仅内存测试可设置模拟状态")
        options.append("-DNERO_FIXTURE_STATUS="+",".join(map(str, fixture_status)))
    if phase == "disable":
        options.append("-DNERO_DRIVE_DISABLE")
    if fixture:
        symbol = "nero_motion_fixture" if motion else "nero_fixture_visit"
        pipe = {"status": "NeroLeftSdkFixturePipe", "firmware": "NeroLeftSdkFixturePipe",
                "enable": "NeroLeftSdkFixturePipe", "disable": "NeroDisableFixturePipe",
                "trial": "NeroMotionTrialMemory", "move": "NeroMotionMemory", "meter":"NeroMotionMeterMemory"}[phase]
        # macOS retains Objective-C classes process-wide across separate loads.
        options += ["-DLEFT_DRIVE_FIXTURE", f"-D{pipe}={name}_memory_{secrets.token_hex(6)}"]
    # dyld keeps a loaded image for each path. Never reuse a previous target's image.
    out = Path(folder)/(name + "_" + secrets.token_hex(8) + ("_fixture" if fixture else "") + ".dylib")
    subprocess.run(["/usr/bin/clang", "-Wall", "-Wextra", "-Werror", "-O2", "-fobjc-arc",
                    "-fvisibility=hidden", "-dynamiclib", "-framework", "IOKit", "-framework",
                    "Foundation", "-framework", "IOUSBHost", *options,
                    str(devices.HERE/"left_drive_port.m"), "-o", str(out)], check=True, timeout=25)
    exports = subprocess.check_output(["/usr/bin/nm", "-gU", str(out)], text=True, timeout=5)
    check([s.split()[-1] for s in exports.splitlines() if "_nero_" in s] == ["_"+symbol],
          "原生通道构建不符")
    return out, symbol


def layout():
    ports = devices.receive_profile(devices.inventory())
    devices.active_profile(ports)
    check(all(cls.ROLE == side and cls.SERIAL == SERIALS[side] for side,cls in ARM.items()),
          "三路 USB 布局与控制侧绑定不符")
    check(not LIVE.exists(), "检测到实时会话或遗留快照")
    return ports


def pair_rows(summary, usb):
    rows = {}
    check(summary["link_mode"] == "normal_ack_rx", "接收模式异常")
    for side, expected in usb.arms.items():
        ch, arm = summary["channels"][side], summary["arms"][side]
        check(all((v["serial"], v["location"]) == expected for v in (ch, arm))
              and ch["frames"] > 0 and ch["bitrate"] == 1000000 and not ch["errors"]
              and ch["stop_accepted"] is True and arm["fresh"] is True
              and 0 <= arm["joint_age_ms"] <= 1000*FRESH_S, f"{side} 接收、时效或关闭状态异常")
        row = live_row(side, arm)
        check(row and 0 <= row["age_ms"] <= 1000*FRESH_S and len(row["q_deg"]) == 7
              and len(row["motors"]) == 7 and all(m["flags"] is not None and m["velocity"] is not None
              for m in row["motors"]), f"{side} 缺少同期七轴及驱动反馈")
        row["enable_bits"] = [m["bit6"] for m in row["motors"]]
        row["usb_binding"] = usb.key
        rows[side] = row
    arms = summary["arms"]
    check(abs(arms["left"]["joint_age_ms"]-arms["right"]["joint_age_ms"]) <= 1000*PAIR_S,
          "两臂采样相差超过 60 ms")
    return rows


def read_pair(stop, *, ack):
    check(ack is True, "未确认普通接收")
    usb = devices.active_profile(layout())
    print(f"{usb.label} · 正在读取双臂状态，约 4 秒。",flush=True)
    consent = dict(onsite=ack, dedicated=ack, allow_ack=ack, token="ACK",
                   studio_rx_bindings=usb.arms, usb_profile=usb)
    summary = monitor.capture(list(ARM), 4, consent, stop, ack_rx=True, quiet=not VERBOSE.get())
    check(not stop.is_set(), "读取已取消")
    rows = pair_rows(summary, usb)
    detail("采集末段快照，已关闭通道。使能位为驱动反馈，不能证明抱闸已锁定。")
    for side, r in rows.items():
        print(messages.snapshot_text(side, dict(status_hex=r["status"],enable=r["enable_bits"],
              q_deg=r["q_deg"],velocity_rad_s=[m["velocity"] for m in r["motors"]],
              joint_window=summary["channels"][side].get("joint_window"))))
        if not VERBOSE.get():
            continue
        print(devices.ROLES[side], SERIALS[side], r["mode"], r["state"], r["motion"],
              "错误码", r["error"], "状态帧", r["status"])
        print("  J1–J7 (°)", r["q_deg"], "使能位", r["enable_bits"])
        print("  速度 (rad/s)", [m["velocity"] for m in r["motors"]])
        if r["flange"] is not None:
            print("  法兰 XYZ (mm) / RPY (°)", pretty_pose(r["flange"]))
    return rows


def exchange(visit, side, phase, record, event, cancel, *, usb, goal=ZERO, percent=None, reference=None,
             direct_joint=False, from_zero=False, left_delta=False):
    check(not cancel(), "已取消")
    check(phase in CLASSES and side in ARM, "未知阶段")
    check(type(left_delta) is bool and (not left_delta or (side=="left" and direct_joint and percent==1
          and phase in ("meter","move") and record.get("action")=="joints"
          and (record.get("request") or {}).get("kind")=="delta"
          and not record.get("trial_only") and not record.get("meter_review"))),
          "静止复核仅适用于左臂单轴增量")
    if phase in ("meter","trial","move"):
        percentage(percent)
    record.update(side=side, phase=phase, closed=False)
    cls = CLASSES[phase][side]

    def operation(port):
        check(not cancel(), "已取消")
        # Also check cancellation after logging the intent, just before entering native USB.
        port.cancel = cancel
        if phase in ("trial", "move", "meter"):
            tx = cls(port, event, cancel, reference=reference, goal=goal, percent=percent,
                     direct_joint=direct_joint, from_zero=from_zero, left_delta=left_delta)
            record["transaction"] = tx.report
            tx.execute(mode=phase if phase != "move" else ("zero" if goal == ZERO else "target"))
        else:
            tx = cls(port, event)
            record["transaction"] = tx.report
            if phase == "enable":
                tx.run(enable=True)
            else:
                tx.release()

    _scoped_visit(visit, usb.paths[side], None, operation, role=side, usb=usb)
    record["closed"] = True
    tx = record["transaction"]
    check(not cancel(), "已中止，不自动重发或失能")
    if tx.get("rest_review") is not None:
        check(left_delta and tx["rest_review"]["completed"],"点动静止复核未完成")
    if phase == "meter":
        check(tx["result"] == "baseline_only" and tx["stopped_observed"], "未核实静止起点")
    elif phase in ("trial","move"):
        check(tx["version_reply"] == ARM[side].REPLY.hex() and tx["stopped_observed"]
              and tx["stable_s"] >= STILL and tx["batches"] in (0,1)
              and tx["control_tx_attempts"] == tx["control_echoes"] == 6*tx["batches"],
              "未核实版本、发送记录或到位静止")
        if tx["batches"]:
            check(tx["speed_percent_requested"] == percent and
                  distance(tx["last_mdeg"],tx["last_target_mdeg"])<=TOL, "速度请求或位置反馈不符")
        if phase=="trial" and tx["batches"]:
            check(tx["result"]=="trial_stationary" and tx["max_step_mdeg"]<=TRIAL_MDEG
                  and distance(tx["last_mdeg"],goal)<distance(tx["origin_mdeg"],goal),
                  "试走未验证向目标跟随")
        else:
            check(tx["result"] in ("already_zero","zero_observed","target_observed","already_at_target")
                  and distance(tx["last_mdeg"],goal)<=TOL, "未核实到位静止")
    else:
        check(tx["result"] == ("feedback_observed" if phase == "enable" else "disabled_observed"),
              "未核实七轴状态")
    return tx


# An app launched by Finder has no tty. Only its own frontmost, living
# native panel can submit in this process. CLI keeps its terminal check.
_panel_active = None

def foreground():
    if getattr(sys, "frozen", False):
        return _panel_active is not None and _panel_active()
    return (sys.stdin is not None and sys.stdout is not None and sys.stdin.isatty() and sys.stdout.isatty()
            and os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp())


@contextlib.contextmanager
def watch(stop):
    def cancel(*_):
        stop.set()
    handlers = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP):
            handlers[sig] = signal.signal(sig, cancel)
        yield
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def display(tx):
    if "after" in tx:
        print(tx["result"], "状态帧", tx["after"]["status"], "使能位", tx["after"]["bits"])
        q = tx["after"]["q_mdeg"]
    else:
        print(tx["result"], "目标组数", tx["batches"], "最高实测角差分 (°/s)",
              round(tx["max_angle_rate_deg_s"], 4), "最高电机速度 (mrad/s)", tx["max_raw_mrad_s"])
        print("起点 J1–J7 (°)", [x/1000 for x in tx["origin_mdeg"]])
        print("起步前非零速度帧", tx["prestart_nonzero_frames"], "起步前峰值 (mrad/s)", tx["prestart_peak_mrad_s"])
        if tx["first_step_mdeg"] is not None:
            print("本次目标最大轴位移 (°)", tx["first_step_mdeg"]/1000, "运动段峰值 (mrad/s)", tx["motion_peak_mrad_s"])
        q = tx["last_mdeg"]
    print("末段 J1–J7 (°)", [x/1000 for x in q], flush=True)


SPEED_DIR = (devices.USER_DIR if devices.INSTALLED else devices.HERE.parents[1])/"config"


def speed_path(side):
    check(side in ARM, "请明确选择 left 或 right")
    return SPEED_DIR/f"nero-percent-{side}.json"


def load_speed(side):
    path = speed_path(side)
    check(path.is_file(), "请用 --percent 显式指定 SDK 百分比，或用 nero_set_speed.py 保存该臂默认值。旧 °/s 配置不转换。")
    data = json.loads(path.read_text())
    check(isinstance(data,dict) and set(data)=={"serial","percent"}
          and data["serial"]==ARM[side].SERIAL, "速度配置或机械臂序列号不符")
    return percentage(data["percent"])


def save_speed(side, percent):
    path = speed_path(side)
    percentage(percent)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(dict(serial=ARM[side].SERIAL, percent=percent), f)
    os.replace(f.name, path)
    print(f"{devices.ROLES[side]}｜速度设置已保存。后续运动默认使用 {percent}%，未连接设备。")
    detail(path)


def left_jog(side,action,target,trial_only,percent):
    # Only the low-speed incremental control observed here, up to the largest
    # single UI step. All other operations keep their original preflight.
    return (side=="left" and action=="joints" and isinstance(target,Target)
            and target.kind=="delta" and not trial_only and percent==1
            and 0<abs(target.values[0])<=5)


def operator(side, action, stop, trial_only=False, *, target=None, percent=None, from_zero=False, expected_origin=None,
             expected_binding=None):
    check(side in ARM and action in ("enable","disable","zero","initial","joints","position"), "操作或侧别不符")
    check(type(trial_only) is bool, "试走选项无效")
    check(type(from_zero) is bool and (not from_zero or action=="initial"), "零位起点仅用于回初始位")
    # Position commands also end in move_j. Bind the policy to the original
    # request, including its meter phase, never to the final SDK method.
    direct_joint = action in ("joints", "initial")
    check(foreground(), "请保持本机操作窗口在前台")
    motion_phase = "trial" if trial_only else "move"
    phases = (action,)
    if action in ("enable","disable"):
        check(target is None and not trial_only, "使能操作不能附带目标")
    elif action in ("zero","initial"):
        check(target is None, "预设动作不接受另一个目标")
        phases = (motion_phase,)
    else:
        kinds = ("joint","delta","joints") if action=="joints" else ("xyz","offset","pose")
        check(isinstance(target, Target) and target.kind in kinds, "目标类型不符")
        phases = ("meter",motion_phase)
    print(f"{devices.ROLES[side]}｜准备{messages.ACTION[action]}。",flush=True)
    detail("设备序列号", ARM[side].SERIAL,flush=True)
    if action=="initial":
        print("初始位目标（J1–J7，度）", list(INITIAL_DEG),flush=True)
        if from_zero:
            print("仅从零位附近出发，不会先回零。",flush=True)
    if action == "disable":
        print("下使能前不按速度拦截。失能可能立即掉落，必须已静止且有独立承托。", flush=True)
    elif action == "enable":
        print("上使能可能松闸并持续带力矩。", flush=True)
    else:
        percentage(percent)
        print(f"SDK {percent}% ·", "仅试走，每轴最多 0.030°。" if trial_only else "将一次提交完整目标。",
              "退出或中断监测不能撤回目标，不能代替硬件急停。", flush=True)
    LIVE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    devices.LOGS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (LIVE.parent/"monitor.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ports = layout()
        usb = devices.active_profile(ports)
        check(expected_binding is None or usb.key == expected_binding,
              "三路 USB 布局已变化，请重新读取双臂并核对目标")
        reference, pose = expected_origin, None
        goal = INITIAL_MDEG if action=="initial" else ZERO
        meter_review=None
        for phase in phases:
            left_delta=left_jog(side,action,target,trial_only,percent) and meter_review is None
            check(not stop.is_set() and foreground(), "前台退出或已取消")
            path, symbol = build(tmp, side, phase, fixture=False, usb=usb, goal=goal, percent=percent,
                                 direct_joint=direct_joint, left_delta=left_delta)
            visit = getattr(ctypes.CDLL(str(path)), symbol)
            check(layout() == ports and foreground() and not stop.is_set(), "设备变化或操作中止")
            stem = devices.LOGS / (datetime.now().strftime(f"SDK-{side}-{phase}-%Y%m%d-%H%M%S-")
                                   + secrets.token_hex(4))
            record = dict(device=ports[side], started=datetime.now().astimezone().isoformat(),
                          phase=phase, side=side, closed=False, outcome="unknown", action=action,
                          request=vars(target) if target else None, trial_only=trial_only,
                          sdk="pyAgxArm 1.0.0 V121", log=stem.name,
                          selected_percent=percent)
            if meter_review is not None:
                record["meter_review"]=meter_review
            detail(ACTIONS[phase], "日志", stem.with_suffix(".json"), flush=True)
            with stem.with_suffix(".json").open("x") as summary, stem.with_suffix(".usb").open("xb") as raw:
                def event(kind, stamp, wire):
                    if kind == "intent":
                        check(not stop.is_set() and foreground(), "前台退出或已取消")
                    raw.write(f"{kind} {stamp:.9f} {wire.hex()}\n".encode("ascii"))
                try:
                    with watch(stop):
                        tx = exchange(visit, side, phase, record, event, stop.is_set, usb=usb,
                                      goal=goal, percent=percent, reference=reference,
                                      direct_joint=direct_joint, from_zero=from_zero, left_delta=left_delta)
                    check(not stop.is_set(), "已取消，不再推进")
                    if phase == "meter":
                        meter_review=tx.get("rest_review")
                        if expected_origin is not None:
                            check(distance(expected_origin,tx["last_mdeg"]) <= 20, "实测姿态已变化，请重新读取并核对目标")
                        plan = target.resolve(side, tx["last_mdeg"], tx.get("flange"))
                        record["plan"] = plan
                        reference, goal, pose = plan["origin"], plan["destination"], plan["pose"]
                        print("关节目标（J1–J7，度）", [v/1000 for v in goal], flush=True)
                    elif phase in ("trial", "move") and pose is not None:
                        record["requested_flange"] = pose
                        if phase == "move" or tx["batches"] == 0:
                            record["pose_error"] = verify_pose(tx.get("flange"), pose)
                            detail("法兰反馈误差", record["pose_error"])
                        else:
                            from gsusb.arm_targets import fk
                            from nero_rua.nero_sdk import Instance
                            verify_pose(tx.get("flange"), fk(Instance(side).arm, tx["last_mdeg"]))
                    record["outcome"] = tx["result"]
                    if phase!="meter":
                        record["message"] = messages.success(side,action,tx)
                        review=tx.get("rest_review") or meter_review
                        if review:
                            record["message"]+=messages.review_note(review)
                except BaseException as exc:
                    record["error"] = str(exc) or type(exc).__name__
                    exc.nero_record = record
                    record["message"] = messages.failure(side,action,exc,record)
                    raise
                finally:
                    record["ended"] = datetime.now().astimezone().isoformat()
                    json.dump(record, summary, ensure_ascii=False, allow_nan=False, indent=2)
            if VERBOSE.get():
                display(tx)
            if phase!="meter":
                print(record["message"], flush=True)
    return record


def runtime():
    check(sys.version_info[:2] == (3, 13) and __debug__, "请激活项目 Python 3.13 标准环境")
    check(foreground(), "请保持本机操作窗口在前台")


def status():
    runtime()
    stop = threading.Event()
    with watch(stop):
        return read_pair(stop, ack=True)


def read_one(side, action):
    """A bounded, synchronous SDK session. No automatic drive or mode changes."""
    runtime()
    check(action in ("read","angles","bits","firmware") and side in ARM, "未指定诊断项目或臂侧")
    phase = "firmware" if action=="firmware" else "status"
    profile = ARM[side]
    stop = threading.Event()
    LIVE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    devices.LOGS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (LIVE.parent/"monitor.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ports=layout()
        usb = devices.active_profile(ports)
        path,symbol=build(tmp,side,phase,fixture=False,usb=usb)
        visit=getattr(ctypes.CDLL(str(path)),symbol)
        check(layout()==ports and foreground(),"设备或前台窗口变化")
        stem=devices.LOGS/(datetime.now().strftime(f"MacCAN-{side}-{action}-%Y%m%d-%H%M%S-")
                           +secrets.token_hex(4))
        detail(devices.ROLES[side],profile.SERIAL,"普通 CAN · 1 Mbit/s ·",
              "一次版本查询" if phase=="firmware" else "零应用帧","日志",stem.with_suffix(".json"),flush=True)
        rec=dict(side=side,action=action,closed=False,device=ports[side])
        with stem.with_suffix(".json").open("x") as summary, stem.with_suffix(".usb").open("xb") as raw:
            def event(kind,stamp,wire):
                if kind=="intent":
                    check(foreground() and not stop.is_set(),"已取消查询")
                raw.write(f"{kind} {stamp:.9f} {wire.hex()}\n".encode("ascii"))
            def operation(port):
                port.cancel=stop.is_set
                return snapshot(port,profile,phase,event,stop.is_set)
            try:
                with watch(stop):
                    data=_scoped_visit(visit,usb.paths[side],None,operation,role=side,usb=usb)
                data["usb_binding"]=usb.key
                rec["closed"]=True
                check(not stop.is_set(),"已取消读取")
                rec["data"]=data
                rec["message"]=messages.snapshot_text(side,data,angles=action=="angles")
            except BaseException as exc:
                rec["error"]=str(exc) or type(exc).__name__
                exc.nero_record=rec
                raise
            finally:
                json.dump(rec,summary,ensure_ascii=False,allow_nan=False,indent=2)
    print(rec["message"])
    if not VERBOSE.get():
        return data
    print("RX",data["rx"],"TX",data["tx"],"通道已关闭")
    if phase=="firmware":
        print("软件版本",data["version"],"USB 回显和该侧版本回包已核对")
    print(data["control"],data["status"],"错误码",data["error"],"状态帧",data["status_hex"])
    print("J1–J7 (°)",data["q_deg"],"使能位",data["enable"])
    if action=="angles":
        print("J1–J7 (rad)",data["q_rad"])
    print("速度 (rad/s)",data["velocity_rad_s"])
    return data


class NeroArm:
    """Operator API. Creating a handle and setting its rate never opens a port."""
    def __init__(self, side, *, percent=None):
        check(side in ARM, "请指定 left 或 right")
        self._side = side
        self._percent = None if percent is None else percentage(percent)

    def set_speed_percent(self, percent, *, persist=False):
        percentage(percent)
        if persist:
            save_speed(self._side, percent)
        self._percent = percent
        return self

    def _run(self, action, trial_only=False, target=None, *, from_zero=False):
        runtime()
        percent = None
        if action not in ("enable","disable"):
            percent = self._percent if self._percent is not None else load_speed(self._side)
        return operator(self._side, action, threading.Event(), trial_only, target=target,
                        percent=percent, from_zero=from_zero)

    def enable(self):
        return self._run("enable")

    def disable(self):
        return self._run("disable")

    def go_zero(self, *, trial_only=False):
        return self._run("zero", trial_only)

    def go_initial(self, *, trial_only=False, from_zero=False):
        return self._run("initial",trial_only,from_zero=from_zero)

    def move_joint(self, joint, degrees, *, relative=False, trial_only=False):
        check(type(relative) is bool, "增量选项无效")
        return self._run("joints", trial_only, Target("delta" if relative else "joint", (degrees,), joint))

    def move_j(self, degrees, *, trial_only=False):
        return self._run("joints", trial_only, Target("joints", degrees))

    def read_status(self):
        return read_one(self._side,"read")

    def read_firmware(self):
        return read_one(self._side,"firmware")["version"]

    def move_p(self, xyz_mm, rpy_deg=None, *, trial_only=False):
        xyz = Target("xyz", xyz_mm)
        if rpy_deg is not None:
            xyz = Target("pose", xyz.values+tuple(rpy_deg))
        return self._run("position", trial_only, xyz)

    def offset(self, delta_mm, *, trial_only=False):
        return self._run("position", trial_only, Target("offset", delta_mm))


class Once(argparse.Action):
    def __call__(self, parser, args, values, option_string=None):
        if getattr(args, self.dest) is not None:
            parser.error(f"只允许指定一次 {option_string}")
        setattr(args, self.dest, values)


def parse(action, argv=None):
    check(action in ("read","angles","bits","firmware","enable","disable","zero","initial","speed","joints","position"), "未知程序")
    parser = argparse.ArgumentParser(description="NERO 实机 · "+ACTIONS[action], allow_abbrev=False)
    parser.add_argument("--verbose", action="store_true", help="同时显示原始状态、通信细节和日志路径")
    if action=="initial":
        parser.add_argument("--preview",action="store_true",help="仅用离线模型比较姿态，不连接设备")
        parser.add_argument("--from-zero",action="store_true",help="仅从七轴零位附近出发，不执行回零")
    if action == "read":
        parser.add_argument("--ack", action="store_true", help="兼容旧命令，普通 CAN 接收始终会参与应答")
    parser.add_argument("--arm", choices=tuple(ARM), required=action!="read", action=Once, help="仅操作指定一臂")
    if action in ("zero","initial","joints","position","speed"):
        parser.add_argument("--percent", "--speed-percent", type=int, action=Once, required=action=="speed",
                            help="SDK 运行速度百分比，整数 0–100。运动时覆盖已保存值，0%% 不能用作停机")
    if action in ("zero","initial","joints","position"):
        parser.add_argument("--trial-only", action="store_true",
                            help="只发一次短目标，每轴最多 0.030°。省略时一次提交完整目标")
    if action == "joints":
        select = parser.add_mutually_exclusive_group(required=True)
        select.add_argument("--joint", type=int, action=Once, choices=range(1,8))
        select.add_argument("--joints", type=float, nargs=7, action=Once, help="J1–J7 绝对角度 (°)")
        amount = parser.add_mutually_exclusive_group()
        amount.add_argument("--deg", type=float, action=Once, help="单关节绝对角度")
        amount.add_argument("--delta-deg", type=float, action=Once, help="单关节有符号相对增量")
    if action == "position":
        select = parser.add_mutually_exclusive_group(required=True)
        select.add_argument("--xyz-mm", type=float, nargs=3, action=Once, help="单臂基座系的法兰绝对位置")
        select.add_argument("--delta-mm", type=float, nargs=3, action=Once, help="单臂基座系的法兰位移")
        parser.add_argument("--rpy-deg", type=float, nargs=3, action=Once, help="绝对目标姿态，省略则保持")
    args = parser.parse_args(argv)
    if action == "joints" and ((args.joint is not None) != (args.deg is not None or args.delta_deg is not None)):
        parser.error("单关节需配 --deg 或 --delta-deg，七轴只用 --joints")
    if action == "position" and args.delta_mm is not None and args.rpy_deg is not None:
        parser.error("相对位移保持姿态，不能附带 RPY")
    if action=="initial" and args.preview and (args.percent is not None or args.trial_only or args.from_zero):
        parser.error("离线预览不接受运动参数")
    return args


def main(action, argv=None):
    args = parse(action, argv)
    if action=="initial" and args.preview:
        print(f"{devices.ROLES[args.arm]}｜仅离线计算，未连接设备。")
        print("关节角 J1–J7（度）    独立运动方向数    相对全零位的法兰位移")
        for q,rank,mm in compare(args.arm):
            print(list(q), f"  {rank}/6    {mm:.1f} mm", " ← 初始位" if q==INITIAL_DEG else "")
        print("即使有 6 个方向，仍可能接近奇异点。未验证主控判据、路径、碰撞和实际净空。")
        return 0
    token=VERBOSE.set(args.verbose)
    try:
        os.umask(0o077)
        if action in ("read","angles","bits","firmware"):
            if args.arm is None:
                status()
            else:
                read_one(args.arm,action)
            return 0
        a = NeroArm(args.arm, percent=getattr(args,"percent",None))
        if action == "speed":
            a.set_speed_percent(args.percent, persist=True)
        elif action == "enable":
            a.enable()
        elif action == "disable":
            a.disable()
        elif action=="initial":
            a.go_initial(trial_only=args.trial_only,from_zero=args.from_zero)
        elif action == "zero":
            a.go_zero(trial_only=args.trial_only)
        elif action == "joints":
            if args.joints is not None:
                a.move_j(args.joints, trial_only=args.trial_only)
            else:
                relative = args.delta_deg is not None
                a.move_joint(args.joint, args.delta_deg if relative else args.deg,
                             relative=relative, trial_only=args.trial_only)
        elif args.xyz_mm is not None:
            a.move_p(args.xyz_mm, args.rpy_deg, trial_only=args.trial_only)
        else:
            a.offset(args.delta_mm, trial_only=args.trial_only)
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        rec=getattr(exc,"nero_record",None)
        print(messages.failure(args.arm,action,exc,rec),file=sys.stderr)
        detail("原始信息",str(exc) or type(exc).__name__,file=sys.stderr)
        return 1
    finally:
        VERBOSE.reset(token)
