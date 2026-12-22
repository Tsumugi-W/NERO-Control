"""Protocol constants shared by the two Mac drive sessions."""
import struct

from .feedback import PARTS, LOW, HIGH, POSE

LEFT_SERIAL = "DEAD00000000000000000001"
LEFT_LOCATION = "70100000"
FRAME = struct.Struct("<IIBBBB8s")
RX = 0xffffffff
STATUS = 0x2a1
REQUIRED = {STATUS, *PARTS, *LOW}
TELEMETRY = REQUIRED | {*HIGH, *POSE, 0x2a8}
COMMANDS = {"disable": 1, "enable": 2}


def drive_frame(action):
    """V121 follows V112, joint_nums + 1 on NERO. No arbitrary payload."""
    if type(action) is not str or action not in COMMANDS:
        raise ValueError("仅支持下使能或上使能")
    flag = COMMANDS[action]
    return FRAME.pack(flag - 1, 0x471, 8, 0, 0, 0, bytes([8, flag]) + bytes(6))


def check(condition, message):
    if not condition:
        raise ValueError(message)
