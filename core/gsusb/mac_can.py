"""Mac terminal only. The caller owns one serial-bound native visit.
No device enumeration, global python-can registration or background reader.
"""
import math
import struct
import time

import can

from .telemetry import JointWindow
from .usb_profiles import USBLayout
from .left_sdk import (FRAME, RX, STATUS, REQUIRED, TELEMETRY, VERSION, VERSION_WIRE,
                       PARTS, HIGH, LOW, check)
from nero_rua.nero_sdk import sdk, PROFILE
from pyAgxArm.protocols.can_protocol.comms.can_comm import CanCommImpl


class MacComm(CanCommImpl):
    """Use the SDK's serializer, parser and callback without a global Bus replacement."""
    def __init__(self, config, bus):
        super().__init__(config)
        self.bound = bus

    def connect(self, **kwargs):
        check(self.bound.is_open, "Mac CAN 会话已结束")
        self.recv_bus = self.send_bus = self.bound
        self._is_connected, self._is_stopped = True, False


def connect(bus):
    config = sdk.create_agx_arm_config(
        robot=sdk.ArmModel.NERO, firmeware_version=PROFILE,
        interface="nero_mac", channel=bus.serial, bitrate=1_000_000,
        auto_connect=False, enable_check_can=False, timeout=.05,
    )
    robot = sdk.AgxArmFactory.create_arm(config)
    check(".nero.versions.v121." in type(robot).__module__ and robot.joint_nums==7,
          "SDK 未选择七轴 NERO V121")
    ctx = robot.get_context()
    check(ctx.get_comm() is None, "SDK 已有其他连接")
    comm = MacComm(config["comm"]["can"], bus)
    comm.set_callback(ctx._run_parser_packet_funs)
    ctx.comm = comm
    try:
        # Transfer functions are thread-affine. The owner pumps recv synchronously.
        robot.connect(start_read_thread=False)
        check(robot.is_connected() and comm.recv_bus is bus, "SDK 连接不符")
        return robot
    except BaseException:
        robot.disconnect()
        raise


class MacBus(can.BusABC):
    """Classic CAN. A status build has no TX. Firmware allows one exact query."""
    def __init__(self, port, profile, phase, event, cancelled):
        check(phase in ("status","firmware") and port.exclusive and port.bitrate==1_000_000
              and isinstance(port.usb_profile, USBLayout)
              and (port.role,port.serial)==(profile.ROLE,profile.SERIAL)
              and (port.serial, port.location)==port.usb_profile.arms[profile.ROLE],
              "适配器或会话不匹配")
        self.port, self.serial, self.phase = port, port.serial, phase
        self.channel_info = f"Mac candleLight {port.role} {port.serial}"
        self.cancelled, self.event = cancelled,event
        self.expected = FRAME.pack(RX,VERSION,8,0,0,0,profile.REPLY)
        self.start = self.last = port.now()
        self.samples = {}
        self.joint_window = JointWindow()
        self.sent = self.echo = self.reply = False
        self.rx_count = 0
        super().__init__(channel=self.serial)

    @property
    def is_open(self):
        return not self._is_shutdown and self.port.exclusive and not self.cancelled()

    def ready(self):
        now = self.port.now()
        return (now-self.start>=.12 and all(k in self.samples and
                0<=now-self.samples[k][0]<=.040 for k in REQUIRED))

    def send(self, msg, timeout=None):
        check(self.is_open and self.phase=="firmware" and self.ready() and not self.sent
              and msg.arbitration_id==VERSION and msg.dlc==1 and bytes(msg.data)==b"\x01"
              and not (msg.is_extended_id or msg.is_error_frame or msg.is_remote_frame or msg.is_fd),
              "仅允许本次 SDK 单次固件查询")
        self.sent = True
        self.event("intent",self.port.now(),VERSION_WIRE)
        check(self.is_open and self.port.send(VERSION_WIRE)==FRAME.size, "版本查询提交未确认")
        self.event("usb",self.port.now(),VERSION_WIRE)

    def _recv_internal(self, timeout):
        check(self.is_open, "已取消或通道关闭")
        if timeout is not None and timeout<=0:
            return None,False
        end = self.port.now()+min(.05,timeout if timeout is not None else .05)
        while self.port.now()<end:
            stamp,raw = self.port.read(end)
            self.event("in",stamp,raw)
            check(self.is_open and self.last<=stamp<=self.port.now()<=end and
                  self.port.now()-stamp<=.04, "反馈中断或已过期")
            self.last=stamp
            if self.sent and not self.echo and raw==VERSION_WIRE:
                self.echo=True
                continue
            echo,k,n,ch,flags,r,data=FRAME.unpack(raw)
            check(echo==RX and n==8 and not (ch or flags or r), "异常帧或非预期回显")
            if k==VERSION:
                check(self.sent and not self.reply and raw==self.expected, "版本或臂侧不符")
                self.reply=True
            else:
                check(k in TELEMETRY, "总线出现非 NERO 反馈")
                self.samples[k]=(stamp,data)
                self.joint_window.observe(k,data,stamp)
            self.rx_count+=1
            return can.Message(timestamp=time.time(),channel=self.serial,
                               arbitration_id=k,data=data,is_extended_id=False,check=True),False
        return None,False


def snapshot(port, profile, phase, event, cancelled):
    """Bounded SDK snapshot. No drive API is reachable via the native read builds."""
    with MacBus(port,profile,phase,event,cancelled) as bus:
        robot=connect(bus)
        try:
            comm=robot.get_context().get_comm()
            def wait_for(predicate, duration):
                end=port.now()+duration
                while not predicate():
                    check(bus.is_open and port.now()<end, "等待七轴反馈或版本超时")
                    comm.recv()
            wait_for(bus.ready,1.)
            version=None
            if phase=="firmware":
                robot.get_firmware(timeout=0)
                check(bus.sent,"SDK 未生成版本查询")
                wait_for(lambda: bus.echo and bus.reply and bus.ready(),.65)
                firmware=robot.get_firmware(timeout=0,min_interval=60)
                check(firmware and firmware["software_version"]=="1.22","固件不匹配")
                version=firmware["software_version"]
            status=robot.get_arm_status().msg
            angles=list(robot.get_joint_angles().msg)
            bits=list(robot.get_joints_enable_status_list())
            velocities=[robot.get_motor_states(j).msg.velocity for j in range(1,8)]
            raw=bus.samples
            q=struct.unpack(">7i",b"".join(raw[k][1] for k in PARTS)[:28])
            check([round(math.degrees(a)*1000) for a in angles]==list(q)
                  and [int(v) for v in bits]==[(raw[k][1][5]>>6)&1 for k in LOW]
                  and [round(v*1000) for v in velocities]==[struct.unpack_from(">h",raw[k][1])[0] for k in HIGH]
                  and bus.ready(), "SDK 与同期七轴反馈不一致或已过期")
            return dict(serial=bus.serial,rx=bus.rx_count,tx=int(bus.sent),echo=bus.echo,
                        joint_window=bus.joint_window.summary(),
                        version=version,control=status.ctrl_mode.name,status=status.arm_status.name,
                        error=status.err_code,status_hex=raw[STATUS][1].hex(),
                        q_rad=angles,q_deg=[x/1000 for x in q],enable=[int(v) for v in bits],
                        velocity_rad_s=velocities)
        finally:
            robot.disconnect()
