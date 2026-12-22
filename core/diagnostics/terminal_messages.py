"""Plain-language NERO terminal output. No device or SDK access."""
import math
import re

SIDE = {"left":"左臂", "right":"右臂"}
ACTION = {"enable":"上使能", "disable":"下使能", "zero":"回零", "initial":"回初始位",
          "joints":"关节运动", "position":"法兰运动", "speed":"保存速度", "firmware":"读取版本",
          "read":"读取状态", "angles":"读取角度", "bits":"读取使能状态"}
# V121, status feedback 0x2A1. Byte 0 is the control source, NOT arm status.
SOURCE = ("待机","CAN 控制","示教模式","以太网控制","Wi-Fi 控制","遥控器控制",
          "联动示教输入","离线轨迹","TCP 控制")
STATE = ("状态正常","已急停","目标无解","处于奇异点","目标角度超限","关节通信异常",
         "关节抱闸未打开","检测到碰撞","拖动示教时超速","关节状态异常","其他异常",
         "正在记录示教","正在执行示教","示教已暂停","主控温度过高","释放电阻温度过高")
MODE = ("位姿模式","关节模式","直线模式","圆弧模式","MIT 模式","CPV 模式","MIT 模式")


def label(names, n):
    return names[n] if n < len(names) else f"未知状态 0x{n:02X}"


def status_words(frame):
    if not isinstance(frame,bytes) or len(frame)!=8:
        return "状态反馈不完整"
    src, state, mode, teach, moving, _, high, low = frame
    parts = [label(STATE,state),label(SOURCE,src),label(MODE,mode)]
    if moving:
        parts.append("尚未到达目标" if moving==1 else "到位状态未知")
    if teach:
        parts.append("示教状态非零")
    for flags, name in ((high,"角度超限"),(low,"通信异常")):
        axes = "、".join(f"J{i+1}" for i in range(7) if flags & (1<<i))
        if axes:
            parts.append(axes+name)
    if (high|low)&128:
        parts.append(f"未识别的故障位 0x{high:02X}{low:02X}")
    return " · ".join(parts)


def joint_window_text(window):
    axes = window["axes"]
    if len(axes)!=7 or any(not a["samples"] or a["min_mdeg"] is None for a in axes):
        return "采样不完整，无法判断七轴速度变化。"
    span = f'采样 {window["seconds"]:g} 秒'
    details = []
    for i,a in enumerate(axes,1):
        spread = (a["max_mdeg"]-a["min_mdeg"])/1000
        if a["nonzero"]:
            details.append(f'J{i} 速度非零 {a["nonzero"]}/{a["samples"]} 次，'
                           f'峰值 {a["peak_mrad_s"]} mrad/s，角度极差 {spread:g}°')
        elif spread:
            details.append(f'J{i} 速度读数为零，角度极差 {spread:g}°')
    if not details:
        return span + "，所收七轴速度均为零，角度读数未变。"
    return span + "，" + "。".join(details) + "。"


def snapshot_text(side, data, *, angles=False):
    frame=bytes.fromhex(data["status_hex"])
    bits, q, vel = data["enable"],data["q_deg"],data["velocity_rad_s"]
    if list(bits)==[1]*7:
        drives="七轴已使能"
    elif list(bits)==[0]*7:
        drives="七轴已失能，抱闸锁定情况需另行核实"
    else:
        drives="使能状态不一致，请暂停操作"
    where = "零位附近 · " if len(q)==7 and max(map(abs,q))<=.010 else ""
    speed = ("七轴速度读数均为零" if list(vel)==[0]*7 else
             "有非零速度读数 " + "、".join(f"J{i+1} {v:g} rad/s" for i,v in enumerate(vel) if v))
    lines = [f"{SIDE[side]}｜{status_words(frame)}", f"{drives} · {where}末次{speed}"]
    if data.get("joint_window"):
        lines.append(joint_window_text(data["joint_window"]))
    if data.get("version") is not None:
        lines.insert(0,f"{SIDE[side]}｜读取版本成功，软件版本 {data['version']}")
    if angles:
        lines.append("  ".join(f"J{i+1} {v:g}°" for i,v in enumerate(q)))
    if frame[1]==3:
        lines.append("本机对关节控制和回初始位仅提示奇异点，仍拦截法兰位置控制。请勿用下使能解除奇异点。")
    return "\n".join(lines)


def disable_observations(tx):
    notes = []
    if tx.get("post_disable_peak_mrad_s"):
        notes.append(f'发送后电机速度峰值 {tx["post_disable_peak_mrad_s"]} mrad/s')
    if tx.get("post_disable_delta_mdeg"):
        notes.append(f'发送后相对起点最大角差 {tx["post_disable_delta_mdeg"]/1000:g}°')
    if tx.get("post_position_mismatch"):
        notes.append("电机位置与关节角读数不一致")
    return "，".join(notes) + "。" if notes else ""


def success(side, action, tx):
    """Only called AFTER transaction, close, feedback and pose verification."""
    name=SIDE[side]
    if action in ("enable","disable"):
        if action=="enable":
            return f"{name}｜上使能成功。七个关节均已使能，仍可能带力矩。"
        state = tx.get("after", {}).get("status")
        summary = f"{name}｜下使能成功。七个驱动的使能位均为 0。"
        if state and bytes.fromhex(state)[1] != 6:
            summary += "主控此时仍报告正常，未报告抱闸状态。"
        return "\n".join(filter(None, (summary, disable_observations(tx),
            "未确认停稳或机械锁定。保持独立承托，勿用手接臂。")))
    if tx["result"] in ("already_zero","already_at_target"):
        text = f"{name}｜已在目标位置并确认停稳，本次未发运动目标。"
    elif tx["result"]=="trial_stationary":
        text = f"{name}｜短距离试走成功，已停稳。没有继续发送完整目标。"
    else:
        text = f"{name}｜{ACTION[action]}成功。已到达目标并确认停稳，未下使能。"
    if tx.get("last_status_hex") == "0103010000000000":
        text += "\n主控仍报告处于奇异点，法兰位置控制仍被拦截。"
    elif tx.get("singularity_seen") and tx.get("last_status_hex") == "0100010000000000":
        text += "\n曾报告奇异点，末次主控反馈为正常。"
    return text


def review_note(review):
    speed=review["pulse_mrad_s"]
    axis=review["joint"]
    if review["completed"]:
        return (f'\n发令前 J{axis} 报告 {speed} mrad/s，随后七轴连续零速 '
                f'{review["observed_ms"]} ms，最大角度极差 {review["span_mdeg"]/1000:g}°。')
    return f'\nJ{axis} 曾报告 {speed} mrad/s，未能确认七轴持续停稳。'


def reason(error):
    raw=str(error)
    frame=re.search(r"拒收帧=([0-9a-fA-F]{40})\b",raw)
    if frame:
        wire=bytes.fromhex(frame.group(1))
        if wire[:12]==bytes.fromhex("ffffffffa102000008000000"):
            return "主控报告" + status_words(wire[12:]) + "。"
        ident = int.from_bytes(wire[4:8],"little")
        if ("驱动基线或版本反馈校验失败" in raw and 0x251<=ident<=0x257
                and wire[:4]==b"\xff"*4 and wire[8:12]==b"\x08\0\0\0"):
            speed = int.from_bytes(wire[12:14],"big",signed=True)
            if speed:
                return f"静止检查未通过。J{ident-0x250} 电机速度反馈 {speed} mrad/s（约 {math.degrees(speed/1000):.2f}°/s）。"
        raw=raw.split("，拒收帧=")[0]
        raw=re.sub(r"，ID=0x[0-9A-Fa-f]+", "", raw)
    if raw == "三路 USB 布局与登记不符":
        return "扩展坞上的 USB 接口与登记位置不一致。"
    if "高速电机位置与七轴角度不一致" in raw:
        return "两路关节位置读数不一致，监测已中断。"
    if "事务或通道关闭未确认" in raw:
        return "无法确认通信是否正常结束。"
    if not raw:
        return "操作已取消或中断。"
    return raw.rstrip("。")+"。"


def failure(side, action, error, record=None):
    """Classify the current invocation only. A transport echo is not arrival."""
    rec=record or {}
    tx=rec.get("transaction",{})
    subject=SIDE.get(side,"双臂")+ACTION[action]
    warning=""
    if action in ("read","angles","bits","firmware","speed"):
        heading=f"{subject}失败"
    elif not rec and str(error).startswith(("请用 --percent", "请激活项目", "仅支持本机前台", "需要前台终端", "速度配置或机械臂", "三路 USB 布局", "SDK 速度百分比须为")):
        heading=f"{subject}指令未发送"
    elif action in ("enable","disable"):
        if tx.get(action+"_attempted") is False:
            heading=f"{subject}指令未发送"
        else:
            heading=f"{subject}结果未确认"
            warning="请保持隔离和独立承托，不要重复发令。"
    elif rec.get("phase")=="meter" or tx.get("control_tx_attempts")==0:
        heading=f"{subject}指令未发送"
    elif tx.get("profile")=="sdk_move_j" and tx.get("control_tx_attempts") in (1,2):
        heading=f"{subject}目标未发送，速度或模式可能已改变"
    else:
        heading=f"{subject}指令已发送，到位未确认" if tx.get("batches") else f"{subject}结果未确认"
        warning="机械臂可能仍在运动。请保持隔离，不要重发，退出程序不能停机。"
    why=reason(error)
    if tx.get("rest_review") and not tx["rest_review"]["completed"]:
        why += review_note(tx["rest_review"])
    if action=="disable" and tx.get("disable_attempted") is False:
        if str(error) == "关节角发生变化" and "peak_delta_mdeg" in tx:
            why = f'发送前相对起点最大角差 {tx["peak_delta_mdeg"]/1000:g}°，超过 Mac 端的 0.010°。'
        if why.startswith("静止检查未通过"):
            if tx.get("version_echo") and tx.get("version_reply") and tx.get("version"):
                why=f'版本 {tx["version"]} 已核对。'+why
            elif not tx.get("groups"):
                why+="尚未查询版本。"
        warning="请按仍带力矩处理，保持隔离和独立承托，不要反复重试。"
    elif action=="disable" and tx.get("disable_usb_accepted"):
        heading = f"{subject}请求已提交，结果未确认"
        if tx.get("disable_echo"):
            why = "已收到 USB 回显，尚不能确认最终状态。" + why
        why += disable_observations(tx)
    if "处于奇异点" in why:
        warning=warning or "本机检查已拦截。请勿用下使能解除奇异点。"
    return "\n".join(x for x in (heading+"。",why,warning) if x)
