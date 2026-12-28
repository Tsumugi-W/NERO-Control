"""Mac transport for one interactive Orin session and an optional RGB-D preview."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import threading
import time

from .dc1 import frames, wrist_bindings

HOST = "j@j-agx.local"
SERVER = "cd /home/j/NERO-Control && exec .venv/bin/python -B -u -m console.orin_server"
CAMERA = "cd /home/j/NERO-Control/core/.cache && exec ./dc1 --preview 30"
ASKPASS = '''#!/usr/bin/osascript
on run argv
    set prompt to "请输入 j@j-agx.local 的 SSH 登录密码"
    if (item 1 of argv) contains "passphrase" then set prompt to "请输入本机 SSH 私钥口令"
    set answerBox to display dialog prompt default answer "" with hidden answer with title "NERO Control · Orin" buttons {"取消", "连接"} default button "连接" cancel button "取消" giving up after 45
    if gave up of answerBox then error number -128
    return text returned of answerBox
end run
'''


def terminate(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream:
            stream.close()


class Preview:
    def __init__(self, argv):
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.recent = {}
        self.error = ""
        self.worker = threading.Thread(target=self._read, daemon=True)
        self.worker.start()

    def _read(self):
        try:
            for row in frames(self.proc.stdout):
                for k in ("color", "depth"):
                    row[k] = base64.b64encode(row[k]).decode("ascii")
                del row["raw"]
                with self.lock:
                    self.recent[row["serial"]] = (time.monotonic(), row)
            self.error = "相机流已结束，请检查 USB、权限及设备占用"
        except (ValueError, OSError, EOFError) as exc:
            self.error = str(exc)

    def snapshot(self, bindings):
        now = time.monotonic()
        with self.lock:
            recent = {sn: row for sn, (ts, row) in self.recent.items() if now - ts < 1.5}
        rows = [dict(recent[sn], side=side) for side, sn in bindings.items() if sn in recent]
        error = self.error or ("未收到已绑定相机的画面" if not rows and now - self.started > 6 else "")
        return {"active": True, "error": error, "frames": [] if error else rows,
                "starting": not error and now - self.started < 5}

    def close(self):
        terminate(self.proc)
        self.worker.join(timeout=1)


class OrinClient:
    def __init__(self, *, shared_socket=None, read_only=False):
        self.preview = self.proc = self.temp = None
        self.wrists = {}
        self.camera_error = ""
        self.ticket = None
        self.buffer = bytearray()
        self.temp = tempfile.TemporaryDirectory(prefix="nero-", dir="/tmp")
        folder = Path(self.temp.name)
        control = str(shared_socket or folder / "ssh")
        common = ["/usr/bin/ssh", "-T", "-S", control, "-o", "StrictHostKeyChecking=yes",
                  "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
                  "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=2",
                  "-o", "ServerAliveCountMax=2", "-o", "NumberOfPasswordPrompts=1"]
        env = dict(os.environ)
        if shared_socket:
            args = ["-o", "BatchMode=yes"]
        else:
            prompt = folder / "prompt"
            prompt.write_text(ASKPASS)
            prompt.chmod(0o700)
            env.update(SSH_ASKPASS=str(prompt), SSH_ASKPASS_REQUIRE="force", DISPLAY=":0")
            args = ["-M", "-o", "ControlPersist=no"]
            key = Path.home() / ".ssh/nero_orin_ed25519"
            if key.is_file():
                args.extend(["-i", str(key)])
        self.video_argv = common + ["-o", "BatchMode=yes", HOST, CAMERA]
        command = SERVER + (" --read-only" if read_only else "")
        try:
            self.proc = subprocess.Popen(common + args + [HOST, command], env=env,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, bufsize=0)
        except Exception:
            self.close()
            raise

    def _receive(self, timeout):
        end = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.buffer:
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise TimeoutError("Orin 响应超时，连接已断开，请核实真机状态")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise ConnectionError("Orin 连接中断，请检查网络、SSH 登录及远端程序")
            self.buffer.extend(chunk)
            if len(self.buffer) > 524288:
                raise ValueError("Orin 回复过长")
        line, _, self.buffer = self.buffer.partition(b"\n")
        return json.loads(line)

    def _preview(self, enabled):
        self.camera_error = ""
        if self.preview:
            self.preview.close()
            self.preview = None
        if enabled and self.wrists:
            try:
                self.preview = Preview(self.video_argv)
            except OSError as exc:
                self.camera_error = f"无法打开相机通道 {exc}"

    def call(self, req):
        kind = req["kind"]
        if kind == "camera":
            self._preview(req.get("enabled"))
            req = {"kind": "poll"}
        packet = json.dumps(dict(req, ticket=self.ticket), allow_nan=False).encode() + b"\n"
        if self.proc.stdin.write(packet) != len(packet):
            raise ConnectionError("Orin 请求未完整送达，已断开")
        self.proc.stdin.flush()
        timeout = 58 if kind == "hello" else (2 if kind == "poll" else 7)
        reply = self._receive(timeout)
        if kind == "hello" and reply.get("protocol") != 1:
            raise RuntimeError(reply.get("error") or "Orin 通信版本不匹配")
        self.ticket = reply["ticket"]
        reply["remote"] = True
        if kind in ("hello", "scan_usb") and "error" not in reply:
            self.wrists = wrist_bindings(reply.get("wrists"))
            if kind == "hello" or not self.wrists:
                self._preview(bool(self.wrists))
        camera = self.preview.snapshot(self.wrists) if self.preview else {
            "active": False, "frames": [], "error": self.camera_error}
        if not self.wrists:
            camera["error"] = "请检查 Orin 腕摄序列号绑定"
        reply["camera"] = dict(camera, bindings=self.wrists)
        if kind == "camera":
            reply["message"] = camera["error"] or ("正在打开相机" if self.preview else "已关闭相机")
        return reply

    def close(self):
        if self.preview:
            self.preview.close()
            self.preview = None
        terminate(self.proc)
        self.proc = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None


class PanelSession:
    """Own one route at a time. Never retry or forward a failed request elsewhere."""
    def __init__(self, local, factory=OrinClient):
        self.local, self.factory = local, factory
        self.remote = None
        self.selected = False

    @property
    def polling(self):
        return self.remote is not None or (self.local.live and self.local.connected_sides())

    def close(self):
        if self.remote:
            self.remote.close()
            self.remote = None
        self.local.close()

    def handle(self, req):
        switching = req.get("kind") == "mode"
        if switching:
            self.close()
            self.local.handle({"kind": "mode", "mode": "sim"})
            self.selected = req.get("mode") == "orin" and self.local.allow_live
        if self.selected:
            try:
                if switching:
                    self.remote = self.factory()
                    req = {"kind": "hello", "protocol": 1}
                if self.remote is None:
                    raise ConnectionError("请重新点击「Orin 远程」建立连接")
                return self.remote.call(req)
            except Exception as exc:
                self.close()
                return dict(error=str(exc), remote=True, lost=True, live=True,
                            arms={}, connected=[], undoCount=0, view="iso", mount_corrected=False)
        try:
            # A telemetry tick must not reset the local press-and-hold undo group.
            reply = {} if req["kind"] == "poll" else self.local.handle(req)
            if switching:
                reply["presets"] = self.local.handle({"kind": "start"})["presets"]
        except Exception as exc:
            self.local.pending = None
            reply = {"error": str(exc) or type(exc).__name__}
        return dict(reply, arms=self.local.arms, connected=self.local.connected_sides(),
                    live=self.local.live, view=self.local.view, mount_corrected=self.local.mount_corrected)
