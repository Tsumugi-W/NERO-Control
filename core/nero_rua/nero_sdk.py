"""NERO V121 packet adapter. No SDK connect, socket, USB or executable user input."""
import math
from pathlib import Path
import sys

from .feedback import ROOT, HIGH, LOW, PARTS, POSE, IK, LEADER, GRIP_COMMAND

VENDOR = ROOT.parent / "vendor"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

import can
import pyAgxArm as sdk

if Path(sdk.__file__).resolve().parent != VENDOR / "pyAgxArm" or sdk.__version__ != "1.0.0":
    raise ImportError("请使用项目内的松灵 pyAgxArm 1.0.0")

PROFILE = sdk.resolve_firmware_profile(sdk.ArmModel.NERO, "1.22")
if PROFILE != sdk.NeroFW.V121:
    raise ImportError("NERO 固件档位不匹配")


class Trace:
    """Sink for SDK calls. It has no forwarding or transport option."""
    def __init__(self):
        self.packets = []

    def send(self, msg):
        if len(self.packets) >= 48 or msg.is_extended_id or msg.is_remote_frame or msg.is_error_frame or msg.is_fd:
            raise ValueError("意外 SDK 输出")
        self.packets.append(dict(id=f"0x{msg.arbitration_id:03X}", data=bytes(msg.data).hex().upper()))

    def close(self):
        pass


def feed(arm, ident, data):
    arm.get_context()._run_parser_packet_funs(
        can.Message(arbitration_id=ident, data=data, is_extended_id=False, check=True))


class Instance:
    def __init__(self, role):
        if role not in ("left", "right"):
            raise ValueError("仅限左右臂")
        cfg = sdk.create_agx_arm_config(robot=sdk.ArmModel.NERO, firmeware_version=PROFILE,
                                        interface="virtual", channel="studio-memory-"+role)
        arm = sdk.AgxArmFactory.create_arm(cfg)
        if ".nero.versions.v121." not in type(arm).__module__ or arm.joint_nums != 7:
            raise RuntimeError("SDK 未选择 NERO V121")
        self.arm = arm
        self.grip = arm.init_effector(arm.OPTIONS.EFFECTOR.AGX_GRIPPER)
        self.trace = Trace()
        arm.get_context().comm = self.trace

    def inject(self, frames):
        for ident, data in sorted(frames.items()):
            if len(data) != 8 or ident not in (*PARTS, *POSE, *HIGH, *LOW, *IK, *LEADER, *GRIP_COMMAND, 0x2A1, 0x2A8):
                raise ValueError("非 NERO 反馈帧")
            feed(self.arm, ident, data)


def decode(role, frames):
    """One isolated set, no reused parser data or SDK False-as-missing."""
    unit = Instance(role)
    unit.inject(frames)
    a = unit.arm
    if not set((*PARTS, 0x2A1)) <= frames.keys():
        raise ValueError("缺少七轴或状态反馈")
    q = a.get_joint_angles().msg
    st = a.get_arm_status().msg
    flange = a.get_flange_pose().msg if set(POSE) <= frames.keys() else None
    fk = a.fk(q)
    motors = []
    for j, (hi, lo) in enumerate(zip(HIGH, LOW), 1):
        high = a.get_motor_states(j).msg if hi in frames else None
        low = a.get_driver_states(j).msg if lo in frames else None
        motors.append(dict(joint=j, velocity=high.velocity if high else None,
            current=high.current if high else None, torque=high.torque if high else None,
            position=high.position if high else None, voltage=low.vol if low else None,
            driver_c=low.foc_temp if low else None, motor_c=low.motor_temp if low else None,
            flags=frames[lo][5] if low else None, bit6=(frames[lo][5]>>6)&1 if low else None))
    grip = unit.grip.get_gripper_status() if 0x2A8 in frames else None
    grip_target = unit.grip.get_gripper_ctrl_states() if 0x159 in frames else None
    def optional(ids,method):
        data=method() if set(ids)<=frames.keys() else None
        return [round(math.degrees(v),3) for v in data.msg] if data else None
    ik=optional(IK,a.get_ik_joint_angles)
    leader=optional(LEADER,a.get_leader_joint_angles)
    if unit.trace.packets:
        raise ValueError("反馈读取意外产生 SDK 请求")
    return dict(q_deg=[round(math.degrees(x),3) for x in q], status=frames[0x2A1].hex(),
                mode=st.ctrl_mode.name, state=st.arm_status.name, error=st.err_code,
                motion=st.motion_status.name, trajectory=st.trajectory_num, motors=motors,
                flange=flange, fk=fk, delta_mm=round(1000*math.dist(fk[:3],flange[:3]),5) if flange else None,
                gripper=dict(value=grip.msg.value, force=grip.msg.force, mode=grip.msg.mode,
                             flags=frames[0x2A8][6]) if grip else None,
                ik_deg=ik,leader_deg=leader,gripper_command=grip_target.msg.status_code if grip_target else None,
                drive_enabled=None)
