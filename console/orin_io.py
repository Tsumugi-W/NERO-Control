"""Serial-bound Orin SocketCAN transports. No interface configuration on open."""
from __future__ import annotations

import json
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import threading
import time

from gsusb.bus import CanFrame

PORTS = Path.home() / ".config/nero-control/ports.json"
RATES = {"left": 1000000, "right": 1000000, "base": 500000}
FRAME = struct.Struct("=IB3x8s")


def bindings(path=PORTS):
    data = json.loads(path.read_text())
    ids = [data.get(role, "") for role in RATES]
    if not all(isinstance(s, str) and re.fullmatch("[A-Za-z0-9_-]{4,80}", s) for s in ids) or len(set(ids)) != len(ids):
        raise ValueError("请核对 Orin 的 ports.json，三路序列号必须有效且互不重复")
    return dict(zip(RATES, ids))


def inventory(ports):
    links = json.loads(subprocess.check_output(
        ["/usr/sbin/ip", "-j", "-d", "link", "show", "type", "can"], timeout=2))
    result = {}
    for row in links:
        name = row["ifname"]
        if not re.fullmatch(r"can[0-9]+", name):
            continue
        dev = (Path("/sys/class/net") / name / "device").resolve()
        if (dev / "driver").resolve().name != "gs_usb":
            continue
        serial = (dev.parent / "serial").read_text().strip()
        info = row["linkinfo"]["info_data"]
        for role, sn in ports.items():
            if sn != serial:
                continue
            if role in result:
                raise RuntimeError("CAN 序列号重复，拒绝连接")
            result[role] = dict(iface=name, index=row["ifindex"], serial=sn,
                                up="UP" in row["flags"], state=info.get("state"),
                                bitrate=info.get("bittiming", {}).get("bitrate"),
                                listen="LISTEN-ONLY" in info.get("ctrlmode", []))
    return result


def checked(links, role):
    row = links.get(role)
    if not row:
        raise ValueError(f"未找到已绑定的 {role} 适配器")
    if not row["up"] or row["bitrate"] != RATES[role] or row["listen"] != (role == "base"):
        raise ValueError(f"{row['iface']} 未准备好，请检查速率和监听模式")
    if row["state"] != "ERROR-ACTIVE":
        raise ValueError(f"{row['iface']} 总线异常 {row['state']}")
    return row


class Receiver:
    def __init__(self, ports, role):
        row = checked(inventory(ports), role)
        self.iface = row["iface"]
        self.sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        try:
            self.sock.bind((self.iface,))
            if socket.if_nametoindex(self.iface) != row["index"]:
                raise RuntimeError("CAN 设备已变化，请重新连接")
        except Exception:
            self.close()
            raise

    def recv(self, timeout=0.05):
        if not select.select([self.sock], [], [], timeout)[0]:
            return None
        cid, size, data = FRAME.unpack(self.sock.recv(FRAME.size))
        if cid > 0x7ff or size > 8:
            return None
        return CanFrame(cid, data[:size], size, time.monotonic())

    def close(self):
        self.sock.close()


class ArmBus(Receiver):
    def __init__(self, ports, side, *, read_only):
        if side not in ("left", "right"):
            raise ValueError("机械臂接口错误")
        super().__init__(ports, side)
        self.read_only = read_only

    def send(self, cid, data):
        if self.read_only:
            raise PermissionError("本连接仅允许读取反馈")
        if not 0 <= cid <= 0x7ff or len(data) > 8:
            raise ValueError("CAN 帧格式错误")
        packet = FRAME.pack(cid, len(data), data)
        if self.sock.send(packet, socket.MSG_DONTWAIT) != len(packet):
            raise OSError("CAN 发送失败")


class Chassis:
    """AGX V2 status + velocity. The base transport exposes no send method."""
    def __init__(self, ports):
        self.bus = Receiver(ports, "base")
        self.stop = threading.Event()
        self.status = self.motion = None
        self.error = ""
        self.worker = threading.Thread(target=self._loop, daemon=True)
        self.worker.start()

    def _loop(self):
        try:
            while not self.stop.is_set():
                frame = self.bus.recv()
                if frame and frame.dlc == 8:
                    if frame.can_id == 0x211:
                        self.status = frame
                    elif frame.can_id == 0x221:
                        self.motion = frame
        except OSError as exc:
            self.error = str(exc)

    def snapshot(self):
        result = {"iface": self.bus.iface}
        status, motion = self.status, self.motion
        if self.error or not status or not motion or time.monotonic() - min(status.timestamp, motion.timestamp) > 1:
            return dict(result, error=self.error or "等待底盘状态和速度反馈")
        state, mode, voltage, fault, _, _ = struct.unpack(">BBhHBB", status.data)
        vx, omega, vy, steer = struct.unpack(">hhhh", motion.data)
        return dict(result, voltage=voltage/10, state=state, mode=mode, fault=fault,
                    vx=vx/1000, vy=vy/1000, omega=omega/1000, steer=steer/1000)

    def close(self):
        self.stop.set()
        self.worker.join(timeout=0.3)
        self.bus.close()
