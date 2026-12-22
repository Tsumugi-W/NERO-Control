"""Simple gs_usb device discovery and arm serial configuration.

No hardcoded serials, no USB locationID lock, no mandatory chassis adapter.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .bus import list_adapters

ROOT = Path(__file__).resolve().parents[2]
USER_DIR = Path.home() / "Library/Application Support/NERO-Control"
INSTALLED = Path(__file__).resolve().parents[2].name == "nero_control"
CONFIG_PATH = (USER_DIR if (INSTALLED or getattr(sys, "frozen", False)) else ROOT / "config") / "arms.json"
DEFAULT_CONFIG = ROOT / "config/arms.json"
DEFAULT_BITRATE = 1_000_000
ROLES = {"left": "左臂", "right": "右臂"}


def scan() -> list[dict[str, str]]:
    """Return all connected gs_usb adapters as [{'serial': ..., 'location': ...}]."""
    try:
        return sorted(list_adapters(), key=lambda x: (x.get("serial", ""), x.get("location", "")))
    except Exception:
        # Fallback to ioreg if the native driver cannot be loaded.
        tree = subprocess.check_output(["/usr/sbin/ioreg", "-p", "IOUSB", "-l", "-w", "0"], text=True, timeout=4)
        found = []
        for block in re.split(r"(?m)^.*?\+-o ", tree)[1:]:
            props = dict(re.findall(r'"([^"]+)" = ("[^"]*"|\d+)', block))
            if (props.get("idVendor"), props.get("idProduct")) != ("7504", "24687"):
                continue
            sn = props.get("USB Serial Number", "").strip('"')
            loc = "%08x" % int(props["locationID"]) if "locationID" in props else ""
            found.append({"serial": sn, "location": loc})
        return sorted(found, key=lambda x: (x["serial"], x["location"]))


def load_config(path: Path = CONFIG_PATH) -> dict[str, dict]:
    """Load arm bindings from config/arms.json (falls back to empty bindings)."""
    result = {
        "left": {"serial": "", "bitrate": DEFAULT_BITRATE, "speed_percent": 10},
        "right": {"serial": "", "bitrate": DEFAULT_BITRATE, "speed_percent": 10},
    }
    target = path if path.is_file() else (DEFAULT_CONFIG if DEFAULT_CONFIG.is_file() else None)
    if target is None:
        return result
    data = json.loads(target.read_text(encoding="utf-8"))
    for side in ("left", "right"):
        if isinstance(data.get(side), dict):
            entry = data[side]
            result[side]["serial"] = str(entry.get("serial") or "").strip()
            result[side]["bitrate"] = int(entry.get("bitrate") or DEFAULT_BITRATE)
            spd = entry.get("speed_percent", 10)
            if isinstance(spd, int) and 1 <= spd <= 100:
                result[side]["speed_percent"] = spd
    return result


def save_config(cfg: dict[str, dict], path: Path = CONFIG_PATH) -> Path:
    """Atomically save arm bindings to config/arms.json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {}
    for side in ("left", "right"):
        entry = cfg.get(side, {})
        clean[side] = {
            "serial": str(entry.get("serial") or "").strip(),
            "bitrate": int(entry.get("bitrate") or DEFAULT_BITRATE),
            "speed_percent": int(entry.get("speed_percent") or 10),
        }
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
        f.write("\n")
        tmp = f.name
    os.replace(tmp, path)
    return path


def resolve_serial(side: str, serial: str | None = None, *, config_path: Path = CONFIG_PATH) -> tuple[str, int]:
    """Resolve the USB serial and bitrate for a given arm side.

    Priority:
    1. Explicit ``serial`` argument
    2. Configured ``serial`` in ``arms.json``
    3. If exactly one gs_usb adapter is plugged in, auto-select it for convenience
    """
    if side not in ROLES:
        raise ValueError("机械臂侧别必须为 left 或 right")
    cfg = load_config(config_path)
    bitrate = cfg[side]["bitrate"]
    if serial:
        return serial.strip(), bitrate
    configured = cfg[side]["serial"]
    if configured:
        return configured, bitrate
    attached = scan()
    if len(attached) == 1 and attached[0]["serial"]:
        return attached[0]["serial"], bitrate
    if not attached:
        raise RuntimeError(f"未检测到 gs_usb 适配器，也未配置 {ROLES[side]} 序列号")
    serials = ", ".join(a["serial"] for a in attached)
    raise RuntimeError(f"检测到多个 gs_usb 适配器 ({serials})，请指定 --serial 或在配置中绑定 {ROLES[side]} 序列号")
