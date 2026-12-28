"""Launch the local WebKit panel with live-streaming multi-view telemetry."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import traceback

from console import ROOT
from console.controller import Console, SIDES
from console.orin import PanelSession
from nero.version import __version__

os.environ["MUJOCO_GL"] = "disable"
FROZEN = getattr(sys, "frozen", False)
from console.model import EXAMPLE, picture


def build_panel(folder: str | Path) -> Path:
    if FROZEN:
        return Path(sys._MEIPASS) / "native/NERO Panel"
    path = Path(folder) / "NERO Control"
    subprocess.run(
        [
            "/usr/bin/clang", "-fobjc-arc", "-O2",
            "-framework", "Cocoa", "-framework", "WebKit",
            str(ROOT / "native/window.m"), "-o", str(path),
        ],
        check=True,
    )
    return path


def _widths_mm(arms: dict):
    def width(row):
        g = row.get("gripper")
        if g and g["mode"] == "width" and not row.get("gripper_stale"):
            return round(max(0, min(70, g["value"] * 1000)), 1)
        return 36.0  # nominal preview only, never used for commands
    return tuple(width(arms.get(side, {})) for side in SIDES)


def _pose_key(arms: dict, mount_corrected: bool):
    qs = []
    for s in SIDES:
        row = arms.get(s)
        qs.append(None if row is None else tuple(round(v * 20) / 20 for v in row["q"]))
    return (tuple(qs), mount_corrected)


def run(capture: str | None = None) -> int:
    session = PanelSession(Console(allow_live=(capture is None)))
    session_lock = threading.Lock()
    io_lock = threading.Lock()
    stop_push = threading.Event()
    cache = {"main_key": None, "pose_key": None}

    def emit(child, response: dict, *, is_push: bool = False) -> None:
        arms = response["arms"]
        view, corrected = response["view"], response["mount_corrected"]
        if is_push:
            response["push"] = True

        raw_qs = tuple(tuple(arms[s]["q"]) if s in arms else None for s in SIDES)
        widths = _widths_mm(arms)
        pose_k = (_pose_key(arms, corrected), widths)
        main_k = (pose_k, view)

        if not any(q is not None for q in raw_qs):
            cache["main_key"] = None
            cache["pose_key"] = None
            response["image"] = None
            response["imageTop"] = None
            response["imageFront"] = None
        else:
            filled = tuple(q if q is not None else tuple(EXAMPLE[s]) for s, q in zip(SIDES, raw_qs))
            if cache["main_key"] != main_k:
                try:
                    raw = picture(*filled, view, corrected, 1000, 560, widths)
                    response["image"] = base64.b64encode(raw).decode("ascii")
                    cache["main_key"] = main_k
                except Exception as exc:
                    if capture:
                        traceback.print_exc()
                    response.update(image=None, renderError=str(exc))
                    cache["main_key"] = None
            if cache["pose_key"] != pose_k:
                try:
                    top_raw = picture(*filled, "top", corrected, 500, 280, widths)
                    front_raw = picture(*filled, "front", corrected, 500, 280, widths)
                    response["imageTop"] = base64.b64encode(top_raw).decode("ascii")
                    response["imageFront"] = base64.b64encode(front_raw).decode("ascii")
                    cache["pose_key"] = pose_k
                except Exception:
                    cache["pose_key"] = None

        payload = json.dumps(response, allow_nan=False) + "\n"
        with io_lock:
            if child.poll() is None and child.stdin:
                child.stdin.write(payload)
                child.stdin.flush()

    with tempfile.TemporaryDirectory() as folder:
        argv = [str(build_panel(folder)), str(ROOT / "ui/index.html")]
        if capture:
            argv.append(str(Path(capture).resolve()))
        with subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
            env={**os.environ, "NERO_CONTROL_VERSION": __version__},
        ) as child:
            watchdog = None
            if capture:
                watchdog = threading.Timer(55, child.kill)
                watchdog.daemon = True
                watchdog.start()

            def live_pusher():
                while not stop_push.is_set() and child.poll() is None:
                    # Keep the last preview fresh without changing local USB polling.
                    remote = session.remote
                    time.sleep(0.095 if remote and remote.preview else 0.15)
                    with session_lock:
                        if session.polling and not stop_push.is_set():
                            try:
                                emit(child, session.handle({"kind": "poll"}), is_push=True)
                            except BrokenPipeError:
                                return

            pusher = threading.Thread(target=live_pusher, name="nero-ui-push", daemon=True)
            pusher.start()

            try:
                assert child.stdout is not None
                for line in child.stdout:
                    with session_lock:
                        try:
                            req = json.loads(line)
                        except ValueError:
                            req = {"kind": "invalid"}
                        emit(child, session.handle(req), is_push=False)
            finally:
                stop_push.set()
                with session_lock:
                    session.close()
                if watchdog:
                    watchdog.cancel()
            return child.wait()


def check_package() -> None:
    from gsusb.bus import load_driver
    sim = Console(allow_live=False)
    q = tuple(tuple(sim.arms[s]["q"]) for s in SIDES)
    assert picture(*q).startswith(b"\x89PNG")
    assert picture(*q, view="top", width=500, height=280).startswith(b"\x89PNG")
    assert picture(*q, mount_corrected=True) != picture(*q)
    lib = load_driver()
    assert lib.gsusb_timing_test() == 0
    print("OFFLINE CHECK PASS (MuJoCo multi-view render + gsusb_mac.dylib + timing)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NERO Control macOS GUI")
    parser.add_argument("--ui-test", metavar="PNG", help="离线窗口自检并保存截图")
    parser.add_argument("--check-package", action="store_true", help="离线检查渲染与原生 gs_usb 驱动编译")
    opts = parser.parse_args()
    if opts.check_package:
        check_package()
    else:
        raise SystemExit(run(opts.ui_test))
