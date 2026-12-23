"""Concise Chinese status labels for NERO feedback frames."""
from __future__ import annotations

SIDE = {"left": "左臂", "right": "右臂"}
ACTION = {
    "enable": "上使能",
    "disable": "下使能",
    "zero": "回零",
    "initial": "回初始位",
    "park": "回下使能位",
    "ready": "回准备位",
    "gripper": "夹爪控制",
    "joints": "关节运动",
    "position": "法兰运动",
    "speed": "保存速度",
    "firmware": "读取版本",
    "read": "读取状态",
    "angles": "读取角度",
    "bits": "读取使能状态",
}
SOURCE = (
    "待机", "CAN 控制", "示教模式", "以太网控制", "Wi-Fi 控制",
    "遥控器控制", "联动示教输入", "离线轨迹", "TCP 控制",
)
STATE = (
    "状态正常", "已急停", "目标无解", "处于奇异点", "目标角度超限",
    "关节通信异常", "关节抱闸未打开", "检测到碰撞", "拖动示教时超速",
    "关节状态异常", "其他异常", "正在记录示教", "正在执行示教",
    "示教已暂停", "主控温度过高", "释放电阻温度过高",
)
MODE = ("位姿模式", "关节模式", "直线模式", "圆弧模式", "MIT 模式", "CPV 模式", "MIT 模式")


def label(names: tuple[str, ...], n: int) -> str:
    return names[n] if 0 <= n < len(names) else f"未知状态 0x{n:02X}"


def status_words(frame: bytes) -> str:
    if not isinstance(frame, (bytes, bytearray)) or len(frame) != 8:
        return "状态反馈不完整"
    src, state, mode, teach, moving, _, high, low = frame
    parts = [label(STATE, state), label(SOURCE, src), label(MODE, mode)]
    if moving:
        parts.append("运动中" if moving == 1 else "到位状态未知")
    if teach:
        parts.append("示教模式中")
    for flags, name in ((high, "角度超限"), (low, "通信异常")):
        axes = "、".join(f"J{i + 1}" for i in range(7) if flags & (1 << i))
        if axes:
            parts.append(axes + name)
    return " · ".join(parts)
