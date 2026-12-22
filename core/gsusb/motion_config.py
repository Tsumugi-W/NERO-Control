"""Operator tuning within the native commissioning envelope. No I/O or mode selection."""
import json
from pathlib import Path
from types import MappingProxyType

PATH = Path(__file__).resolve().parents[2] / "config" / "left-motion.json"

# Bounds cannot expand C trial travel, enable another target, or allow stale data.
RANGE = {
    "tolerance_mdeg": (1, 10),
    "raw_trip_mrad_s": (1, 34),
    "stable_ms": (500, 800), "fast_feedback_ms": (1, 20),
    "driver_feedback_ms": (1, 40), "baseline_timeout_ms": (400, 750),
    "meter_window_ms": (2500, 4000),
}


def load(path=PATH):
    values = json.loads(path.read_text(encoding="utf-8"))
    if type(values) is not dict or values.keys() != RANGE.keys():
        raise ValueError("关节监测配置缺项或含未知字段")
    for key,(minimum,maximum) in RANGE.items():
        if type(values[key]) is not int or not minimum <= values[key] <= maximum:
            raise ValueError(f"关节监测参数 {key} 超出校验范围 {minimum}–{maximum}")
    if values["driver_feedback_ms"] < values["fast_feedback_ms"]:
        raise ValueError("关节监测低频反馈窗口小于高频窗口")
    return MappingProxyType(values)


LIMITS = load()
