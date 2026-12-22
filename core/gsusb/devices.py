"""Serial-first identification. ioreg only, no USB/CAN device open."""
import datetime
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from nero_rua.feedback import INSTALLED, USER_DIR
from gsusb.usb_profiles import ROLES, SERIALS, USBLayout, match_layout

HERE = Path(__file__).resolve().parent
LOGS = (USER_DIR/"logs" if INSTALLED or getattr(sys,"frozen",False)
        else HERE.parents[1]/"runtime/logs")
CONFIG = HERE / "adapters.json"


def scan():
    tree = subprocess.check_output(["/usr/sbin/ioreg", "-p", "IOUSB", "-l", "-w", "0"],
                                   text=True, timeout=4)
    devices = {}
    for block in re.split(r"(?m)^.*?\+-o ", tree)[1:]:
        props = dict(re.findall(r'"([^"]+)" = ("[^"]*"|\d+)', block))
        if (props.get("idVendor"), props.get("idProduct")) != ("7504", "24687"):
            continue
        sn = props.get("USB Serial Number", "").strip('"')
        if not sn or sn in devices:
            raise ValueError("适配器缺少序列号或存在重复序列号")
        devices[sn] = "%08x" % int(props["locationID"])
    return dict(sorted(devices.items()))


def watch(seconds):
    last = None
    start = time.monotonic()
    log = LOGS / datetime.datetime.now().strftime("MAP-%Y%m%d-%H%M%S.jsonl")
    print(log, flush=True)
    with log.open("x") as stream:
        while time.monotonic() - start < seconds:
            current = scan()
            if current != last:
                entry = json.dumps(dict(at=datetime.datetime.now().astimezone().isoformat(),
                                        devices=current))
                print(entry, file=stream, flush=True)
                print(entry, flush=True)
                last = current
            time.sleep(.5)


if __name__ == "__main__":
    if sys.argv[1:]==["watch"]:
        watch(600)
    else:
        print(scan())


def registered(path=CONFIG):
    def unique(items):
        d = dict(items)
        if len(d) != len(items):
            raise ValueError("重复的配置键")
        return d
    config = json.loads(path.read_text(), object_pairs_hook=unique)
    roles = {}
    for sn, item in config.items():
        role = item["role"]
        if not re.fullmatch("[A-F0-9]{24}", sn) or not re.fullmatch("[a-f0-9]{8}", item["location"]):
            raise ValueError("无效 USB 标识")
        if role not in ROLES or role in roles:
            raise ValueError("角色未知或重复")
        if role != "base" and item["bitrate"] != 1_000_000:
            raise ValueError("机械臂位率不匹配")
        if role == "base" and item["bitrate"] is not None and (
            item["bitrate"] not in (125000,250000,500000,1000000) or
            not all(item.get(k) for k in ("model","protocol","wiring_verified"))):
            raise ValueError("缺少底盘型号、协议或接线依据")
        if sn != SERIALS[role] or any(item.get(profile.field) != profile.paths[role] for profile in USBLayout):
            raise ValueError("三路 USB 布局登记表与程序内置绑定不符，请使用完整的发行包")
        roles[role] = dict(item,serial=sn)
    if set(roles) != set(ROLES) or len({r["location"] for r in roles.values()}) != 3:
        raise ValueError("登记不完整或 USB 位置冲突")
    return roles


def inventory():
    devices = scan()
    result = registered()
    for r in result.values():
        actual = devices.get(r["serial"])
        r.update(actual_location=actual, usb="missing" if actual is None else
                 "matched" if actual == r["location"] else "moved")
    return result


def receive_profile(ports):
    """Resolve one complete operator layout; never fall back to the old bench recording."""
    profile = match_layout(ports)
    if not all(p.get("usb") == "moved" and p.get("location") != p["actual_location"]
               for p in ports.values()):
        raise ValueError("三路 USB 布局的示例记录与端口信息不一致")
    return {r:dict(p, prior_location=p["location"], location=profile.paths[r],
                   usb="matched", binding=profile.key) for r,p in ports.items()}


def active_profile(ports):
    """Check the normalized view again before binding native code or a UI snapshot."""
    profile = match_layout(ports)
    if not all(p.get("binding") == profile.key and p.get("usb") == "matched"
               and p.get("location") == profile.paths[r] for r,p in ports.items()):
        raise ValueError("三路 USB 布局在检查期间变化，请重新读取")
    return profile
