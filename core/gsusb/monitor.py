"""Operator-started, bounded receive-only probes. No application TX or mode fallback."""
from datetime import datetime
import fcntl
import json
import os
import selectors
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from .devices import HERE, LOGS, ROLES, inventory, receive_profile, active_profile
from .usb_profiles import USBLayout
from .telemetry import Channel, LIVE, build_snapshot


def build(dest, *, ack_rx=False, usb=None):
    if (ack_rx and not isinstance(usb,USBLayout)) or (not ack_rx and usb is not None):
        raise ValueError("普通接收须绑定一套已登记的 USB 布局")
    flags = usb.compile_flags if ack_rx else ()
    subprocess.run(["/usr/bin/clang","-Werror","-Wall","-Wextra","-O2","-fobjc-arc",*flags,
                    "-framework","IOKit","-framework","Foundation","-framework","IOUSBHost",
                    str(HERE/("ack_rx.m" if ack_rx else "listen.m")),"-o",str(dest)],check=True)
    subprocess.run([str(dest),"--test"],check=True)


def choose(roles, seconds, confirmations, devices):
    if type(seconds)!=int or seconds not in (4,60) or not roles or len(set(roles))!=len(roles):
        raise ValueError("仅允许选择已核实的通道，采样 4 或 60 秒")
    if (confirmations.get("onsite") is not True or confirmations.get("dedicated") is not True
            or confirmations.get("ack") is not True or confirmations.get("token")!="LISTEN"):
        raise ValueError("现场、独立 ACK 节点、专用适配器和位率未全部确认，未打开 CAN")
    selected = {}
    for role in roles:
        if role not in ROLES or devices[role]["usb"]!="matched" or not devices[role]["bitrate"]:
            raise ValueError("序列号、USB 位置或位率不符，未打开 CAN")
        selected[role]=devices[role]
    return selected


def choose_ack(roles, seconds, confirmations, devices):
    if (type(seconds)!=int or seconds!=4 or not roles or len(set(roles))!=len(roles)
            or not set(roles)<={"left","right"} or confirmations.get("token")!="ACK"
            or any(confirmations.get(k) is not True for k in ("onsite","dedicated","allow_ack"))):
        raise ValueError("普通接收仅限已确认现场条件、专线闲置、允许 ACK 的机械臂 4 秒")
    if any(devices[r]["usb"]!="matched" or devices[r]["bitrate"]!=1000000 for r in roles):
        raise ValueError("USB 位置、序列号或速率不符")
    return {r:devices[r] for r in roles}


def publish(snap, live):
    tmp = live.with_suffix(".gs.tmp")
    tmp.write_text(json.dumps(snap, allow_nan=False, ensure_ascii=False))
    tmp.replace(live)


def collect(probe, selected, seconds, stop, logdir, live=LIVE, *, ack_rx=False, session_id=None, quiet=False):
    if ack_rx and (seconds!=4 or not selected or not set(selected)<={"left","right"}):
        raise ValueError("普通接收仅限已核实的机械臂，时长 4 秒")
    mode="normal_ack_rx" if ack_rx else "silent"
    sid = uuid.uuid4().hex if session_id is None else uuid.UUID(hex=session_id).hex
    stem = logdir / (datetime.now().strftime("RX-%Y%m%d-%H%M%S-")+sid[:8])
    # The first packets after opening can repeat the previous session's angles.
    # Keep every raw frame, but start each arm decoder with an empty buffer.
    channels = {k:Channel(v,warmup=.5 if k in ("left","right") else 0) for k,v in selected.items()}
    procs, pending = {}, {}
    last_save = 0
    if not quiet:
        print(f"原始日志 {stem}.raw  快照记录 {stem}.jsonl", flush=True)
    with selectors.DefaultSelector() as sel, stem.with_suffix(".raw").open("x") as raw, \
            stem.with_suffix(".jsonl").open("x") as history:
        raw.write(json.dumps(dict(devices=selected,session_id=sid,unix_s=time.time(),
                                  link_mode=mode,seconds=seconds))+"\n")
        try:
            for role,d in selected.items():
                if stop.is_set():
                    raise RuntimeError("已取消")
                proc = subprocess.Popen([str(probe),"--ack-rx" if ack_rx else "--listen-only",d["serial"],d["location"],
                                         str(d["bitrate"]),str(seconds)],stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                        env=dict(os.environ,NERO_MONITOR="ACK_RX" if ack_rx else "LISTEN"))
                procs[role] = proc
                sel.register(proc.stdout,selectors.EVENT_READ,role)
                pending[role] = b""
            interrupted = False
            deadline = time.monotonic()+seconds+8
            while sel.get_map():
                if time.monotonic()>deadline:
                    raise RuntimeError("采集进程超时，需核对适配器状态")
                if stop.is_set() and not interrupted:
                    interrupted=True
                    for proc in procs.values():
                        if proc.poll() is None:
                            proc.terminate()
                for key,_ in sel.select(.015):
                    role = key.data
                    buf = os.read(key.fd,65536)
                    channel = channels[role]
                    if not buf:
                        sel.unregister(key.fileobj)
                        if pending[role] or procs[role].wait()!=0 or not channel.stopped:
                            channel.errors["capture_failed"]+=1
                            stop.set()
                        continue
                    *lines,pending[role]=(pending[role]+buf).split(b"\n")
                    now,wall=time.monotonic(),time.time()
                    for line in lines:
                        s=line.decode(errors="replace")
                        raw.write(role+" "+s+"\n")
                        channel.line(s,now,wall)
                        if not quiet and not s.startswith(("RX ","TIMEOUT ")):
                            print(role,s,flush=True)
                    if channel.errors:
                        stop.set()
                now=time.monotonic()
                if now-last_save>=.04 or not sel.get_map():
                    snap=build_snapshot(channels,sid,now,time.time())
                    snap["link_mode"]=mode
                    if interrupted or stop.is_set():
                        snap.update(healthy=False,paired=False)
                    if live is not None and snap["arms"]:
                        publish(snap,live)
                    record=dict(snap,source="gs_usb_recording",recorded_source=snap["source"])
                    history.write(json.dumps(record,ensure_ascii=False,allow_nan=False)+"\n")
                    history.flush()
                    raw.flush()
                    last_save=now
        finally:
            if live is not None and any(r in ("left","right") for r in channels):
                live.unlink(missing_ok=True)
            for proc in procs.values():
                if proc.poll() is None:
                    proc.terminate()
                proc.stdout.close()
            for role,proc in procs.items():
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    channels[role].errors["stop_unknown"]+=1
            summary=build_snapshot(channels,sid,time.monotonic(),time.time())
            summary.update(healthy=False,paired=False,source="gs_usb_recording",log=stem.name,link_mode=mode)
            for role,ch in channels.items():
                if ch.joint_window is not None:
                    summary["channels"][role]["joint_window"] = ch.joint_window.summary()
                if not ch.stopped and (ch.start is not None or any(s.startswith("START requested ") for s in ch.diagnostics)):
                    summary["channels"][role]["errors"]["stop_unconfirmed"]=1
            stem.with_suffix(".summary").write_text(json.dumps(summary,indent=2,ensure_ascii=False))
        return summary


def capture(roles, seconds, confirmations, stop, *, ack_rx=False, session_id=None, quiet=False):
    if type(ack_rx)!=bool:raise ValueError("未知接收模式")
    check=choose_ack if ack_rx else choose
    usb = confirmations.get("usb_profile")
    if ack_rx and (not isinstance(usb, USBLayout) or confirmations.get("studio_rx_bindings") != usb.arms):
        raise ValueError("缺少双臂 USB 绑定")
    def checked_inventory():
        ports=inventory()
        expected=confirmations.get("studio_rx_bindings")
        if expected is not None:
            ports=receive_profile(ports)
            if active_profile(ports) is not usb or any(
                    expected.get(r) != (ports[r]["serial"],ports[r]["location"]) for r in roles):
                raise ValueError("设备位置与确认时不同，请重新检查")
        return check(roles,seconds,confirmations,ports)
    selected = checked_inventory()
    LOGS.mkdir(mode=0o700,parents=True,exist_ok=True)
    LIVE.parent.mkdir(mode=0o700,exist_ok=True)
    with (LIVE.parent/"monitor.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        probe = Path(tmp) / "listen"
        build(probe,ack_rx=ack_rx,usb=usb)
        if checked_inventory()!=selected:
            raise RuntimeError("设备变化，请重新核对")
        if LIVE.exists() and time.time()-LIVE.stat().st_mtime<1:
            raise RuntimeError("存在其他实时快照写入器，取消采集")
        return collect(probe,selected,seconds,stop,LOGS,ack_rx=ack_rx,session_id=session_id,quiet=quiet)
