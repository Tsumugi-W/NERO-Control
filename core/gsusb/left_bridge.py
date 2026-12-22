"""Bounded native adapter for a local session owner. No CLI, auto-load or discovery."""
import ctypes as ct
import threading
import time
from .usb_profiles import USBLayout, SERIALS
from .telemetry import GS_SOURCE  # sets up the project-local nero_rua package
from nero_rua.left_drive import LEFT_SERIAL, FRAME

RIGHT_SERIAL = "DEAD00000000000000000002"
RX_REJECT = {20:"控制回显超时", 21:"总线异常或非预期帧", 22:"主控模式或状态异常",
             23:"驱动使能位或电压异常", 24:"运动速度反馈超过 34 mrad/s",
             25:"发目标前速度反馈超过 20 mrad/s", 26:"关节限位或跟随误差异常",
             27:"反馈间隔超限", 28:"驱动基线或版本反馈校验失败",
             29:"发目标前关节相对起点变化超过 0.010°，未发位置目标",
             30:"实测角越出起点和目标之间的范围，已发目标可能仍在执行",
             31:"发送前速度反复波动，未确认停稳",
             32:"点动前电机速度反馈绝对值超过 34 mrad/s，未确认停稳",
             33:"静止复核超时，未取得连续七轴零速反馈",
             34:"静止复核期间关节角极差超过 0.003°"}
Buffer = ct.c_ubyte * FRAME.size
Transfer = ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.POINTER(ct.c_ubyte),
                       ct.POINTER(ct.c_double), ct.c_double)
Visit = ct.CFUNCTYPE(ct.c_int, Transfer, Transfer, ct.c_void_p)


class _BoundPort:
    """Synchronous scoped lease. C validates the USB identity before binding."""
    bitrate, firmware = 1_000_000, "1.22"

    def __init__(self, rx, tx, context, enabled_bit):
        self.rx, self.tx, self.context = rx, tx, context
        self.enabled_bit = enabled_bit
        self.cancel = None
        self.session = object()
        self.owner = threading.get_ident()

    @property
    def exclusive(self):
        return bool(self.context) and self.owner == threading.get_ident()

    @staticmethod
    def now():
        return time.monotonic()

    def read(self, deadline):
        buf, ts = Buffer(), ct.c_double()
        code = self.rx(self.context, buf, ct.byref(ts), deadline) if self.exclusive else -1
        if -code in RX_REJECT:
            wire = bytes(buf)
            k = FRAME.unpack(wire)[1]
            speed = (f"，J{k-0x250}={int.from_bytes(wire[12:14],'big',signed=True)} mrad/s"
                     if 0x251 <= k <= 0x257 else "")
            raise OSError(f"{RX_REJECT[-code]}，ID=0x{k:X}{speed}，拒收帧={wire.hex()}")
        if code != FRAME.size:
            raise OSError("USB 读取失败、通道关闭或超时，状态未知")
        return ts.value, bytes(buf)

    def send(self, raw):
        if not self.exclusive or len(raw) != FRAME.size:
            raise ValueError("无效的会话或报文")
        if self.cancel is not None and self.cancel():
            raise ValueError("已取消本次提交")
        ts = ct.c_double()
        return self.tx(self.context, Buffer.from_buffer_copy(raw), ct.byref(ts), self.now()+.10)


def _scoped_visit(visit, location, enabled_bit, operator, *, role, usb):
    """The caller binds the native symbol, never a client-supplied transport."""
    if (not isinstance(usb,USBLayout) or role not in ("left", "right")
            or location != usb.paths[role] or (LEFT_SERIAL if role=="left" else RIGHT_SERIAL) != SERIALS[role]):
        raise ValueError("未知机械臂或端口错配")
    result = []
    failures = []
    @Visit
    def run(rx, tx, context):
        port = _BoundPort(rx, tx, context, enabled_bit)
        port.location = location
        port.usb_profile = usb
        port.role, port.serial = role, SERIALS[role]
        try:
            if result or failures:
                raise RuntimeError("禁止重复进入会话")
            result.append(operator(port))
            return 0
        except BaseException as exc:
            failures.append(exc)
            return -1
        finally:
            port.context = None
    visit.argtypes = [Visit]
    visit.restype = ct.c_int
    code = visit(run)
    if failures:
        raise failures[0]
    if code or len(result) != 1:
        raise OSError("事务或通道关闭未确认")
    return result[0]
