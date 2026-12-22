"""Bounded NERO 1.22 operator transaction. No discovery, CLI, worker or retry.

Separate enable and supported disable profiles. Require independent feedback.
"""
import math
import struct
from .left_bridge import FRAME, LEFT_SERIAL
from nero_rua.feedback import PARTS, HIGH, LOW, SKEW_S
from nero_rua.left_drive import STATUS, RX, TELEMETRY, check, drive_frame
from nero_rua.nero_sdk import Instance, feed
from .usb_profiles import USBLayout

VERSION = 0x4AF
VERSION_WIRE = FRAME.pack(0, VERSION, 1, 0, 0, 0, b"\x01")
# Synthetic left-arm response for offline use. Reject different bytes,
# including a right-arm response with the same version suffix.
LEFT_REPLY = bytes.fromhex("0211111111110116")
BRAKED = bytes.fromhex("0106010000000000")
NORMAL = bytes.fromhex("0100010000000000")
REQUIRED = {STATUS, *PARTS, *LOW, *HIGH}


def _staged(unit, index, expected):
    """Transport the vendor's exact output only if the whole call was allowed."""
    batch = unit.trace.packets
    check(len(batch) == index+1, "SDK 请求额外帧或缺少预期帧，停止提交")
    payload = bytes.fromhex(batch[index]["data"])
    check(len(payload) <= 8, "SDK 输出长度异常")
    wire = FRAME.pack(index, int(batch[index]["id"], 16), len(payload), 0, 0, 0, payload)
    check(wire == expected, "SDK 帧与本机核验值不一致")
    return wire


def _sdk_check(unit, frames, enabled, *, direct_joint=False):
    """Feed one complete group, never use cached or missing low-speed samples."""
    unit.inject(frames)
    arm = unit.arm
    status = arm.get_arm_status().msg
    expected = "NORMAL" if enabled else "JOINT_BRAKE_NOT_RELEASED"
    if enabled and direct_joint and frames[STATUS][1] == 3:
        expected = "SINGULARITY_POINT"
    check(status.ctrl_mode.name == "CAN_CTRL" and not status.err_code and
          status.arm_status.name == expected,
          "SDK 状态与独立解码不一致")
    check(all(arm.get_driver_states(i) is not None for i in range(1, 8)) and
          arm.get_joints_enable_status_list() == [enabled]*7, "SDK 七轴反馈不全或有分歧")
    q = struct.unpack(">7i", b"".join(frames[k] for k in PARTS)[:28])
    check([round(math.degrees(x)*1000) for x in arm.get_joint_angles().msg] == list(q),
          "SDK 关节角与原始反馈不一致")


class Session:
    """An exclusive callback-scoped port, with observed facts kept on any failure."""
    ROLE, SERIAL, REPLY = "left", LEFT_SERIAL, LEFT_REPLY
    ACTION = "enable"
    INITIAL, FINAL, BEFORE, AFTER = BRAKED, NORMAL, 0, 64

    def __init__(self, port, event):
        self.port = port
        self.usb_profile = port.usb_profile
        self.event = event
        self.unit = Instance(self.ROLE)
        self.last = port.now()
        self.origin = {}
        self.sent = 0
        self.used = False
        self.report = dict(result="not_sent", groups=[], peak_delta_mdeg=0)
        for field in ("attempted", "usb_accepted", "echo"):
            self.report[f"{self.ACTION}_{field}"] = False
        self.identity()

    def identity(self):
        p = self.port
        check(isinstance(self.usb_profile, USBLayout) and p.usb_profile is self.usb_profile
              and (p.serial, p.location) == self.usb_profile.arms[self.ROLE]
              and p.role == self.ROLE and p.serial == self.SERIAL
              and p.bitrate == 1000000 and p.exclusive is True, "单臂身份或独占状态不符")

    def read(self, end):
        stamp, raw = self.port.read(end)
        now = self.port.now()
        check(self.last <= stamp <= now <= end and now-stamp <= SKEW_S
              and stamp-self.last <= SKEW_S, "单臂回报超时或时间异常")
        self.last = stamp
        check(type(raw) is bytes and len(raw) == FRAME.size, "USB 报文长度异常")
        self.event("in", stamp, raw)
        return raw

    def action_wire(self):
        # USB echo slot 0 belongs to the firmware query, 1 to the drive request.
        return b"\x01" + drive_frame(self.ACTION)[1:]

    def submit(self, wire):
        self.identity()
        is_action = self.sent == 1
        check(self.sent < 2 and wire == (self.action_wire() if is_action else VERSION_WIRE),
              "禁止其他帧或重试")
        self.event("intent", self.port.now(), wire)
        check(0 <= self.port.now()-self.last <= .01, "提交前反馈已过期")
        self.sent += 1
        if is_action:
            self.report[self.ACTION+"_attempted"] = True
            self.report["result"] = "unknown"
        check(self.port.send(wire) == FRAME.size, "USB 提交未确认，禁止重试")
        if is_action:
            self.report[self.ACTION+"_usb_accepted"] = True
        self.event("usb", self.port.now(), wire)

    def telemetry(self, raw, after=False):
        echo, ident, length, channel, flags, reserved, data = FRAME.unpack(raw)
        check(echo == RX and ident in TELEMETRY and length == 8 and
              not (channel or flags or reserved), "总线错误、回显异常或非预期流量")
        if ident == STATUS:
            check(data == self.INITIAL or (after and data == self.FINAL), "控制模式、轨迹或主控状态异常")
        elif ident in LOW:
            check(data[5] == self.BEFORE or (after and data[5] == self.AFTER), "驱动状态与操作前提不符")
            check(int.from_bytes(data[:2],"big") > 0, "驱动器无电压反馈")
        elif ident in HIGH:
            velocity = struct.unpack_from(">h", data)[0]
            if self.ACTION == "disable":
                # Velocity is evidence of possible movement, not a drive enable bit.
                key = "post_disable_peak_mrad_s" if after else "pre_disable_peak_mrad_s"
                self.report[key] = max(self.report.get(key, 0), abs(velocity))
            else:
                check(abs(velocity) <= (20 if after and self.AFTER else 0), "检测到关节速度变化")
        elif ident in PARTS:
            values = struct.unpack(">ii", data)[:1 if ident == PARTS[-1] else 2]
            check(all(abs(v) <= 360000 for v in values), "关节角度越界")
            base = self.origin.setdefault(ident, values)
            change = max(abs(a-b) for a,b in zip(base, values))
            self.report["peak_delta_mdeg"] = max(self.report["peak_delta_mdeg"], change)
            if after and self.ACTION == "disable":
                self.report["post_disable_delta_mdeg"] = max(
                    self.report.get("post_disable_delta_mdeg", 0), change)
            else:
                check(change <= (100 if after else 10), "关节角发生变化")
        return ident, data

    def group(self, end, after=False, settled=False):
        frames = {}
        first = None
        while len(frames) < len(REQUIRED):
            ident, data = self.telemetry(self.read(end), after)
            if first is None:
                first = self.last
            check(self.last-first <= SKEW_S, "七轴状态不同步")
            if ident in REQUIRED:
                if settled and (ident == STATUS or ident in LOW):
                    check(data == self.FINAL if ident == STATUS else data[5] == self.AFTER,
                          "驱动状态回退")
                frames[ident] = data
        # NERO reports motor position in mrad and joint angle in 0.001 degree.
        # This check is specific to the stationary NERO 1.22 session.
        angles = struct.unpack(">7i", b"".join(frames[k] for k in PARTS)[:28])
        for hi, angle in zip(HIGH, angles):
            position = struct.unpack_from(">i", frames[hi], 4)[0]
            if abs(position-math.radians(angle)) > 2.:
                if after and self.ACTION == "disable":
                    self.report["post_position_mismatch"] = True
                else:
                    raise ValueError("高速电机位置与七轴角度不一致")
        return frames

    def baseline(self):
        start = self.port.now()
        end = start+.45
        n = 0
        while n < 3 or self.last-start < .12:
            frames = self.group(end)
            n += 1
        _sdk_check(self.unit, frames, bool(self.BEFORE))
        self.report["groups"].append(n)
        self.report["before"] = dict(status=frames[STATUS].hex(), bits=[frames[i][5]>>6 for i in LOW],
                                     q_mdeg=[v for k in PARTS for v in self.origin[k]])
        return frames

    def identify(self):
        self.unit.arm.get_firmware(timeout=0)
        query = _staged(self.unit, 0, VERSION_WIRE)
        self.submit(query)
        echo = reply = False
        end = self.port.now()+.55
        expected = FRAME.pack(RX, VERSION, 8, 0, 0, 0, self.REPLY)
        while not (echo and reply):
            raw = self.read(end)
            if raw == query and not echo:
                echo = True
            elif raw == expected and not reply:
                feed(self.unit.arm, VERSION, raw[12:])
                reply = True
            else:
                self.telemetry(raw)
        version = self.unit.arm.get_firmware(timeout=0, min_interval=60)
        check(version and version["software_version"] == "1.22" and
              self.unit.trace.packets == [{"id":"0x4AF", "data":"01"}], "固件核对失败")
        self.report.update(version=version["software_version"], version_echo=True, version_reply=self.REPLY.hex())

    def _wait_echo(self, wire, start):
        while True:
            raw = self.read(start+.25)
            if raw == wire:
                self.report[self.ACTION+"_echo"] = True
                break
            self.telemetry(raw, True)

    def post(self, wire):
        start = self.port.now()
        self._wait_echo(wire, start)
        # No samples from before the echo count towards the requested status.
        since = None
        n = 0
        while True:
            frames = self.group(start+2., after=True, settled=since is not None)
            if frames[STATUS] == self.FINAL and all(frames[i][5] == self.AFTER for i in LOW):
                if since is None:
                    since = self.last
                n += 1
                if n >= 3 and self.last-since >= .5 and self.last-start >= 1.25:
                    _sdk_check(self.unit, frames, bool(self.AFTER))
                    self.report.update(post_groups=n, post_s=round(self.last-start,4),
                        after=dict(status=frames[STATUS].hex(),bits=[frames[i][5]>>6 for i in LOW],
                          q_mdeg=list(struct.unpack(">7i",b"".join(frames[k] for k in PARTS)[:28]))))
                    return
            else:
                check(since is None and self.last-start <= 1.4, "未及时得到七轴及主控一致反馈")

    def run(self, *, enable):
        check(self.ACTION == "enable", "不允许在下使能会话中上使能")
        self._transact(enable)

    def _transact(self, apply):
        check(not self.used and type(apply) is bool, "仅允许一次明确的会话")
        self.used = True
        self.baseline()
        self.identify()
        self.baseline()
        if not apply:
            self.report.update(result="verified_only")
            return
        # Stage into memory first. The SDK may otherwise switch mode or retry.
        ready = (self.unit.arm.enable if self.ACTION == "enable" else self.unit.arm.disable)(timeout=0)
        check(ready is False, "SDK 操作前反馈不符")
        wire = _staged(self.unit, 1, self.action_wire())
        self.submit(wire)
        self.post(wire)
        self.report.update(result="feedback_observed" if self.AFTER else "disabled_observed")


class Release(Session):
    """Only on a stationary, fully supported arm. Never a stop mechanism."""
    ACTION = "disable"
    INITIAL, FINAL, BEFORE, AFTER = NORMAL, BRAKED, 64, 0

    def release(self):
        self._transact(True)

    def post(self, wire):
        """Observe the SDK disable predicate without issuing another request."""
        start = self.port.now()
        self._wait_echo(wire, start)
        self.report["post_groups"] = 0
        while True:
            frames = self.group(start+1.5, after=True)
            self.report["post_groups"] += 1
            # A missing driver message also yields False in the SDK. Only
            # evaluate after a new frame from each driver since the USB echo.
            self.unit.inject(frames)
            arm = self.unit.arm
            bits = [frames[i][5] >> 6 for i in LOW]
            check(all(arm.get_driver_states(i) is not None for i in range(1, 8))
                  and arm.get_joints_enable_status_list() == bits, "SDK 七轴反馈不全或有分歧")
            self.report["after"] = dict(status=frames[STATUS].hex(), bits=bits,
                q_mdeg=list(struct.unpack(">7i", b"".join(frames[k] for k in PARTS)[:28])))
            if not any(bits):
                self.report["post_s"] = round(self.last-start, 4)
                return
