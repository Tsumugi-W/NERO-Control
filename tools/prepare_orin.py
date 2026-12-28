"""Operator-run after boot or USB replug. No CAN messages, no boot services."""
import os
from pathlib import Path
import pwd
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from console.orin_io import bindings, checked, inventory, RATES

IP = "/usr/sbin/ip"


def prepare_bus(ports, role):
    row = inventory(ports).get(role)
    if row is None:
        print(role, "未找到绑定设备")
        return
    name = row["iface"]

    def change(*args):
        current = inventory(ports).get(role)
        if not current or current["index"] != row["index"] or current["iface"] != name:
            raise RuntimeError("设备已变化，请重新核对")
        subprocess.run(["/usr/bin/sudo", IP, "link", "set", "dev", name, *args], check=True)

    if not row["up"]:
        options = ["type", "can", "bitrate", str(RATES[role])]
        if role == "base":
            options.extend(["listen-only", "on"])
        change(*options)
        pending = inventory(ports)[role]
        if pending["listen"] != (role == "base") or pending["bitrate"] != RATES[role]:
            raise RuntimeError(f"{role} 模式或速率校验失败，未启动")
        change("up")
        if role == "base" and not inventory(ports)[role]["listen"]:
            change("down")
            raise RuntimeError("底盘静默模式丢失，接口已关闭")
    checked(inventory(ports), role)
    print(role, name, RATES[role], "静默监听" if role == "base" else "已准备")


def cameras():
    user = pwd.getpwuid(os.getuid()).pw_name
    for dev in Path("/sys/bus/usb/devices").glob("*"):
        if not (dev / "idVendor").is_file():
            continue
        if (dev / "idVendor").read_text().strip() != "2bc5" or (dev / "idProduct").read_text().strip() not in ("0557", "0657"):
            continue
        bus, number = (int((dev / k).read_text()) for k in ("busnum", "devnum"))
        node = f"/dev/bus/usb/{bus:03d}/{number:03d}"
        if not os.access(node, os.R_OK | os.W_OK):
            subprocess.run(["/usr/bin/sudo", "/usr/bin/setfacl", "-m", f"u:{user}:rw", node], check=True)
        print("DC1 USB 接口", dev.name, node)


if __name__ == "__main__":
    if os.getuid() == 0:
        sys.exit("请以 Orin 普通登录账号运行")
    ports = bindings()
    for role in RATES:
        prepare_bus(ports, role)
    cameras()
