"""Launch the local WebKit panel with live-streaming telemetry."""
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

os.environ["MUJOCO_GL"] = "disable"
FROZEN = getattr(sys, "frozen", False)
from console.model import picture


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


def _render_key(arms: dict, view: str, mount_corrected: bool):
    # Quantize to 0.05 deg for rendering cache so tiny encoder noise doesn't re-render constantly.
    qs = []
    for s in SIDES:
        row = arms.get(s)
        if row is None:
            qs.append(None)
        else:
            qs.append(tuple(round(v * 20) / 20 for v in row["q"]))
    return (tuple(qs), view, mount_corrected)


def run(capture: str | None = None) -> int:
    controller = Console(allow_live=(capture is None))
    io_lock = threading.Lock()
    stop_push = threading.Event()
    state = {"prev_image_key": None}

    def emit(child, response: dict, *, is_push: bool = False) -> None:
        arms = controller.arms
        response.update(
            live=controller.live,
            arms=arms,
            connected=controller.connected_sides(),
            view=controller.view,
            mount_corrected=controller.mount_corrected,
        )
        if is_push:
            response["push"] = True
        raw_qs = tuple(tuple(arms[s]["q"]) if s in arms else None for s in SIDES)
        image_key = _render_key(arms, controller.view, controller.mount_corrected)
        if None in raw_qs:
            # Even if only one arm is connected in live mode, render it using default pose for the other side
            if any(q is not None for q in raw_qs):
                from console.model import EXAMPLE
                filled = tuple(q if q is not None else tuple(EXAMPLE[s]) for s, q in zip(SIDES, raw_qs))
                if state["prev_image_key"] != image_key:
                    try:
                        response["image"] = base64.b64encode(
                            picture(*filled, controller.view, controller.mount_corrected)
                        ).decode("ascii")
                        state["prev_image_key"] = image_key
                    except Exception as exc:
                        response.update(image=None, renderError=str(exc))
                        state["prev_image_key"] = None
            else:
                state["prev_image_key"] = None
                response["image"] = None
        elif state["prev_image_key"] != image_key:
            try:
                raw = picture(*raw_qs, controller.view, controller.mount_corrected)
                response["image"] = base64.b64encode(raw).decode("ascii")
                state["prev_image_key"] = image_key
            except Exception as exc:
                if capture:
                    traceback.print_exc()
                response.update(image=None, renderError=str(exc))
                state["prev_image_key"] = None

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
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8"
        ) as child:
            watchdog = None
            if capture:
                watchdog = threading.Timer(55, child.kill)
                watchdog.daemon = True
                watchdog.start()

            def live_pusher():
                while not stop_push.is_set() and child.poll() is None:
                    time.sleep(0.15)
                    if controller.live and controller.connected_sides():
                        try:
                            emit(child, {}, is_push=True)
                        except Exception:
                            pass

            pusher = threading.Thread(target=live_pusher, name="nero-ui-push", daemon=True)
            pusher.start()

            try:
                assert child.stdout is not None
                for line in child.stdout:
                    try:
                        response = controller.handle(json.loads(line))
                    except Exception as exc:
                        controller.pending = None
                        response = {"error": str(exc) or type(exc).__name__}
                        if capture:
                            traceback.print_exc()
                    emit(child, response, is_push=False)
            finally:
                stop_push.set()
                controller.close()
                if watchdog:
                    watchdog.cancel()
            return child.wait()


def check_package() -> None:
    from gsusb.bus import load_driver
    sim = Console(allow_live=False)
    q = tuple(tuple(sim.arms[s]["q"]) for s in SIDES)
    assert picture(*q).startswith(b"\x89PNG")
    assert picture(*q, mount_corrected=True) != picture(*q)
    lib = load_driver()
    assert lib.gsusb_timing_test() == 0
    print("OFFLINE CHECK PASS (MuJoCo render + gsusb_mac.dylib + timing)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NERO Control macOS GUI")
    parser.add_argument("--ui-test", metavar="PNG", help="离线窗口自检并保存截图")
    parser.add_argument("--check-package", action="store_true", help="离线检查渲染与原生 gs_usb 驱动编译")
    opts = parser.parse_args()
    if opts.check_package:
        check_package()
    else:
        raise SystemExit(run(opts.ui_test))
