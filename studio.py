"""Launch the local WebKit panel. The foreground process exclusively owns the SDK."""
import argparse
import base64
import ctypes
import sys
import threading
import json
import os
from pathlib import Path
import subprocess
import tempfile
import traceback

from console import ROOT
from console.controller import Console, SIDES, op

os.environ["MUJOCO_GL"]="disable"
FROZEN=getattr(sys, "frozen", False)
from console.model import picture


def build(folder):
    if FROZEN:
        return Path(sys._MEIPASS)/"native/NERO Panel"
    path=Path(folder)/"NERO Control"
    subprocess.run(["/usr/bin/clang","-fobjc-arc","-O2","-framework","Cocoa","-framework","WebKit",
                    str(ROOT/"native/window.m"),"-o",str(path)],check=True)
    return path


def run(capture=None):
    os.umask(0o077)
    controller=Console(allow_live=capture is None)
    previous=None
    with tempfile.TemporaryDirectory() as folder:
        argv=[str(build(folder)),str(ROOT/"ui/index.html")]
        if capture:
            argv.append(str(Path(capture).resolve()))
        with subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              text=True,encoding="utf-8") as child:
            if FROZEN:
                active=ctypes.CDLL(str(Path(sys._MEIPASS)/"native/foreground.dylib")).nero_front
                active.argtypes=[ctypes.c_int]
                active.restype=ctypes.c_int
                op._panel_active=lambda: child.poll() is None and bool(active(child.pid))
            if capture:
                watchdog=threading.Timer(55,child.kill)
                watchdog.daemon=True
                watchdog.start()
            for line in child.stdout:
                try:
                    response=controller.handle(json.loads(line))
                except Exception as exc:
                    controller.pending=None
                    response={"error":str(exc) or type(exc).__name__}
                    if capture:
                        traceback.print_exc()
                response.update(live=controller.live,arms=controller.arms,view=controller.view,
                                mount_corrected=controller.mount_corrected)
                key=tuple(tuple(controller.arms[s]["q"]) if s in controller.arms else None for s in SIDES)
                image_key=(key,controller.view,controller.mount_corrected)
                if None in key:
                    previous=None
                    response["image"]=None
                elif previous!=image_key:
                    try:
                        raw=picture(*key,controller.view,controller.mount_corrected)
                        response["image"]=base64.b64encode(raw).decode("ascii")
                        previous=image_key
                    except Exception as exc:
                        if capture:
                            traceback.print_exc()
                        response.update(image=None,renderError=str(exc))
                        previous=None
                child.stdin.write(json.dumps(response,allow_nan=False)+"\n")
                child.stdin.flush()
            result=child.wait()
            op._panel_active=None
            if capture:
                watchdog.cancel()
            return result


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--ui-test",metavar="PNG",help="仅离线窗口测试并保存截图，禁用真机模式")
    args.add_argument("--check-package",action="store_true",help="离线检查资源及原生通道编译，不枚举 USB")
    opts=args.parse_args()
    if opts.check_package:
        sim=Console()
        assert picture(*(tuple(sim.arms[s]["q"]) for s in SIDES)).startswith(b"\x89PNG")
        q=tuple(tuple(sim.arms[s]["q"]) for s in SIDES)
        assert picture(*q, mount_corrected=True) != picture(*q)
        assert len(op.devices.registered())==3
        with tempfile.TemporaryDirectory() as tmp:
            for usb in op.USBLayout:
                # Exercise the packaged registry, including the selected ports,
                # from in-memory examples. Never enumerate USB in this mode.
                ports=op.devices.registered()
                for r,port in ports.items():
                    port.update(usb="moved",actual_location=usb.paths[r])
                assert op.devices.active_profile(op.devices.receive_profile(ports)) is usb
                for side in SIDES:
                    for phase in ("status","firmware","enable","disable","move","meter","trial"):
                        op.build(tmp,side,phase,fixture=False,percent=1,usb=usb)
                for phase in ("meter","move"):
                    op.build(tmp,"left",phase,fixture=False,percent=1,usb=usb,direct_joint=True,left_delta=True)
                op.monitor.build(Path(tmp)/("probe-"+usb.key),ack_rx=True,usb=usb)
                print(usb.label, "· 2 arms x 7 builds, 2 left jog builds and ACK receiver PASS")
        print("OFFLINE CHECK PASS")
    else:
        raise SystemExit(run(opts.ui_test))
