"""One operator per Orin, stdio over SSH. No network listener or auto-enable."""
from __future__ import annotations

import fcntl
import json
import select
import sys
import time

from .controller import Console, SIDES, JOG_FEEDBACK_MS, NeroArm, SIDE
from .dc1 import wrist_bindings
from .orin_io import ArmBus, Chassis, PORTS, bindings, inventory


class OrinConsole(Console):
    def __init__(self, ports, *, read_only=False):
        super().__init__()
        self.live = True
        self.ports = ports
        self.read_only = read_only
        self.buses = {}
        self.base = None
        self.base_error = ""
        self.ticket = 0.0

    def scan(self):
        links = inventory(self.ports)
        if self.base:
            self.base.close()
            self.base = None
        try:
            self.base = Chassis(self.ports)
        except (OSError, ValueError, RuntimeError) as exc:
            self.base_error = str(exc)
        try:
            wrists = wrist_bindings(json.loads(PORTS.with_name("wrists.json").read_text()))
        except (OSError, ValueError):
            wrists = {}
        return {"ports": links, "wrists": wrists, "presets": list(self._presets),
                "config": {s: {"serial": self.ports[s]} for s in SIDES}}

    def disconnect_arm(self, side=None):
        super().disconnect_arm(side)
        for s in (SIDES if side is None else (side,)):
            if s in self.buses:
                self.buses.pop(s).close()
        self._undo_stack.clear()
        self._last_hold = self.pending = None

    def close(self):
        self.disconnect_arm()
        if self.base:
            self.base.close()
            self.base = None

    def connect_arm(self, side, serial=None):
        if side not in SIDES or (serial and serial != self.ports[side]):
            raise ValueError("Orin 仅允许连接已绑定的机械臂")
        self.disconnect_arm(side)
        bus = ArmBus(self.ports, side, read_only=self.read_only)
        self.buses[side] = bus
        try:
            arm = NeroArm(side, serial=self.ports[side], bus=bus)
            self._live_arms[side] = arm
            arm.connect(wait_feedback=1.5)
            snap = arm.status()
            if not snap["ready"] or snap["rx_error"]:
                raise ValueError(snap["rx_error"] or "未收到完整的 NERO 反馈")
            return snap
        except Exception:
            self.disconnect_arm(side)
            raise

    def expire(self):
        dropped = []
        for side, arm in list(self._live_arms.items()):
            snap = arm.status()
            age = snap["joint_age_ms"]
            if snap["rx_error"] or age is None or age > JOG_FEEDBACK_MS:
                self.disconnect_arm(side)
                dropped.append(SIDE[side])
        if dropped:
            raise RuntimeError("、".join(dropped) + "反馈中断，已断开，请检查后重新连接")

    def dispatch(self, req):
        kind = req.get("kind")
        if kind == "hello":
            if req.get("protocol") != 1:
                raise ValueError("请更新 Mac 和 Orin 端代码")
            return dict(self.scan(), protocol=1, message="已登录 Orin · 请在「Orin 设备」中连接机械臂")
        if kind == "poll":
            return {}
        if kind == "scan_usb":
            return dict(self.scan(), message="已刷新 Orin 设备")
        if kind in ("mode", "start", "bind_usb"):
            raise ValueError("远程模式不允许修改设备绑定或切换本机模式")
        if kind == "connect":
            side = req.get("side")
            if side not in (*SIDES, "all") or (side == "all" and req.get("serial")):
                raise ValueError("请选择已绑定的左臂或右臂")
            errors, connected = [], []
            for s in (SIDES if side == "all" else (side,)):
                try:
                    self.connect_arm(s, req.get("serial"))
                    connected.append(SIDE[s])
                except Exception as exc:
                    errors.append(f"{SIDE[s]} {exc}")
            if errors:
                raise RuntimeError(" · ".join(errors))
            return {"message": "已连接 " + "、".join(connected)}
        if kind not in ("disconnect", "view", "mount", "cancel"):
            if self.read_only:
                raise PermissionError("只读联调，不允许下发指令")
            if not self.ticket or req.get("ticket") != self.ticket or time.monotonic() - self.ticket > 1:
                raise TimeoutError("远程请求已过期，未下发")
        return super().handle(req)

    def exchange(self, req):
        try:
            self.expire()
            reply = self.dispatch(req)
            self.expire()
        except Exception as exc:
            self.pending = self._last_hold = None
            reply = {"error": str(exc) or type(exc).__name__}
        reply.update(arms=self.arms, connected=self.connected_sides(), live=True,
                     view=self.view, mount_corrected=self.mount_corrected,
                     undoCount=len(self._undo_stack), readOnly=self.read_only,
                     base=self.base.snapshot() if self.base else {"error": self.base_error})
        self.ticket = time.monotonic()
        reply["ticket"] = self.ticket
        return reply


def main():
    ports = bindings()
    with (PORTS.parent / "operator.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"error": "Orin 已有上位机连接，请先断开该会话"}), flush=True)
            return
        controller = OrinConsole(ports, read_only="--read-only" in sys.argv)
        try:
            # The client sends only one request at a time. EOF never sends a CAN command.
            while select.select([sys.stdin], [], [], 12)[0]:
                line = sys.stdin.buffer.readline(16385)
                if not line or len(line) > 16384 or not line.endswith(b"\n"):
                    break
                req = json.loads(line)
                if not isinstance(req, dict):
                    break
                print(json.dumps(controller.exchange(req), allow_nan=False), flush=True)
        finally:
            controller.close()


if __name__ == "__main__":
    main()
