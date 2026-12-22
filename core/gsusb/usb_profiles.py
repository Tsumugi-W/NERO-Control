"""Closed list of operator layouts. No enumeration, CAN, or user-selected addresses."""
from enum import Enum
from types import MappingProxyType

SERIALS = MappingProxyType({
    "left":  "DEAD00000000000000000001",
    "right": "DEAD00000000000000000002",
    "base":  "DEAD00000000000000000003",
})
ROLES = MappingProxyType({"left":"左臂", "right":"右臂", "base":"底盘"})


class USBLayout(Enum):
    ORIGINAL = ("standard-demo", "原接法", "verified_rx_location",
                "71100000", "71200000", "71300000")
    DOCK = ("dock-demo", "多功能扩展坞", "dock_location",
            "72100000", "72200000", "72300000")

    def __init__(self, key, label, field, left, right, base):
        self.key, self.label, self.field = key, label, field
        self.paths = MappingProxyType(dict(left=left, right=right, base=base))

    @property
    def arms(self):
        return {s:(SERIALS[s], self.paths[s]) for s in ("left", "right")}

    @classmethod
    def by_key(cls, key):
        for candidate in cls:
            if key == candidate.key:
                return candidate
        raise ValueError("三路 USB 布局未登记，请重新读取")

    @property
    def compile_flags(self):
        if self is USBLayout.ORIGINAL:
            return ("-DNERO_USB_STANDARD",)
        if self is USBLayout.DOCK:
            return ("-DNERO_USB_DOCK",)
        raise ValueError("未知 USB 布局")


def match_layout(ports):
    """Every role must match the same row set. The chassis is identity-only."""
    if set(ports) != set(SERIALS):
        raise ValueError("三路 USB 布局不完整")
    for role, serial in SERIALS.items():
        p = ports[role]
        if (p.get("serial") != serial or p.get("role") != role
                or p.get("bitrate") != (None if role == "base" else 1_000_000)):
            raise ValueError("三路 USB 布局与登记不符，" + ROLES[role] + "身份或位率异常")
    for candidate in USBLayout:
        if all(ports[r].get("actual_location") == loc == ports[r].get(candidate.field)
               for r,loc in candidate.paths.items()):
            return candidate
    missing = [ROLES[r] for r,p in ports.items() if not p.get("actual_location")]
    if missing:
        raise ValueError("三路 USB 布局不完整，未识别到已登记的" + "、".join(missing)
                         + "。请检查 USB 数据线、扩展坞和配件授权。")
    observed = "，".join(ROLES[r]+" "+str(ports[r].get("actual_location")) for r in SERIALS)
    raise ValueError("三路 USB 布局与登记不符。当前为" + observed + "。请接回同一套已登记的端口。")
