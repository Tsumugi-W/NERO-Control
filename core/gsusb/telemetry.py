"""Host side of gs_usb. Each channel owns a decoder and independent counters."""
import math
import struct
import sys
from collections import Counter
from .devices import HERE
from .chassis import ChassisFeedback


from nero_rua.feedback import Feedback, GS_SOURCE, HIGH, LIVE, PAIR_S, PARTS


class JointWindow:
    """Summarize measured samples only. Never used to authorize a command."""
    def __init__(self):
        self.first = self.last = None
        self.axes = [dict(samples=0, nonzero=0, peak_mrad_s=0, min_mdeg=None,
                          max_mdeg=None) for _ in HIGH]

    def observe(self, ident, data, stamp):
        if len(data) != 8 or ident not in HIGH and ident not in PARTS:
            return
        if self.first is None:
            self.first = stamp
        self.last = stamp
        if ident in HIGH:
            axis = self.axes[HIGH.index(ident)]
            v = struct.unpack_from(">h", data)[0]
            axis["samples"] += 1
            if v:
                axis["nonzero"] += 1
                if abs(v) > abs(axis["peak_mrad_s"]):
                    axis["peak_mrad_s"] = v
        else:
            start = PARTS.index(ident)*2
            for axis, q in zip(self.axes[start:start+2], struct.unpack(">ii", data)):
                if axis["min_mdeg"] is None or q < axis["min_mdeg"]:
                    axis["min_mdeg"] = q
                if axis["max_mdeg"] is None or q > axis["max_mdeg"]:
                    axis["max_mdeg"] = q

    def summary(self):
        elapsed = 0 if self.first is None else self.last-self.first
        return dict(seconds=round(elapsed, 3), axes=[a.copy() for a in self.axes])


def parse_packet(raw):
    # No hardware timestamp, padding or FD was negotiated. Never guess the layout.
    if len(raw) != 20:
        return "length", None
    echo, can_id, dlc, channel, flags, _ = struct.unpack_from("<IIBBBB",raw)
    if channel != 0 or dlc > 8 or flags & ~1:
        return "format", None
    if echo != 0xffffffff:
        return "echo", None
    if can_id & 0x20000000:
        return "can_error", None
    if can_id & 0x40000000:
        return "remote", None
    if not can_id & 0x80000000 and can_id > 0x7ff:
        return "invalid_id", None
    return ("overflow" if flags & 1 else None), (can_id, raw[12:12+dlc])


class Channel:
    def __init__(self, device, *, warmup=0):
        self.device = device
        self.role = device["role"]
        self.decoder = ChassisFeedback() if self.role == "base" else Feedback()
        self.joint_window = JointWindow() if self.role in ("left","right") else None
        self.counts, self.errors = Counter(), Counter()
        self.start = self.end = self.last = self.last_wall = None
        self.max_gap = 0
        self.timeouts = self.packets = self.count = 0
        self.stopped = False
        self.diagnostics = []
        self.warmup = warmup
        self.excluded = 0

    def line(self, line, now, wall):
        if line.startswith("RX "):
            _,stamp,hexdata = line.split()
            t = float(stamp)
            self.packets += 1
            if (self.start is None or self.end is not None or not math.isfinite(t)
                    or t < (self.last or self.start) or t > now + .00001):
                self.errors["timestamp"] += 1
                return
            err, frame = parse_packet(bytes.fromhex(hexdata))
            if err:
                self.errors[err] += 1
            if frame:
                can_id, payload = frame
                if self.last is not None:
                    self.max_gap = max(self.max_gap, t-self.last)
                self.last = t
                self.last_wall = wall-(now-t)
                self.count += 1
                self.counts[can_id] += 1
                if t-self.start < self.warmup:
                    self.excluded += 1
                elif not err and not can_id & 0x80000000:
                    self.decoder.ingest_frame(can_id,payload,t)
                    if self.joint_window is not None:
                        self.joint_window.observe(can_id,payload,t)
        elif line.startswith("TIMEOUT "):
            self.timeouts += 1
        elif line.startswith("BEGIN "):
            _,stamp,location,rate = line.split()
            if location!=self.device["location"] or int(rate)!=self.device["bitrate"]:
                raise ValueError("通道身份或位率不符")
            self.start = float(stamp)
        elif line.startswith("END "):
            self.end = float(line.split()[1])
            if line.split()[2] != f"packets={self.packets}":
                self.errors["packet_count"] += 1
        elif line=="STOP accepted":
            self.stopped = True
        else:
            self.diagnostics.append(line)
            if line.startswith("ERROR "):
                self.errors["usb"] += 1

    def stats(self, now):
        seconds = ((self.end or now) - self.start) if self.start is not None else 0
        def hz(n):
            return round(n/seconds,2) if seconds>0 else None
        ids = {("EFF:" if ident & 0x80000000 else "") + f"0x{ident & 0x1fffffff:03X}":
               {"n":count,"hz":hz(count)} for ident,count in sorted(self.counts.items())}
        return dict(serial=self.device["serial"], location=self.device["location"],
                    bitrate=self.device["bitrate"], duration_s=round(seconds,4),
                    receiving=self.start is not None and self.end is None and not self.stopped,
                    stop_accepted=self.stopped, packets=self.packets, frames=self.count,
                    last_unix_s=self.last_wall, hz=hz(self.count), ids=ids,
                    last_age_ms=None if self.last is None else round(1000*(now-self.last),2),
                    max_gap_ms=round(self.max_gap*1000,2) if self.count>1 else None,
                    warmup_s=self.warmup, excluded_startup_frames=self.excluded,
                    errors=dict(self.errors), usb_timeouts=self.timeouts, diagnostics=self.diagnostics.copy())

    def observe(self, now):
        result = dict(self.decoder.observe(now), serial=self.device["serial"], location=self.device["location"])
        if self.role in ("left","right") and result["fresh"]:
            result["sdk_group"] = self.decoder.sdk_group(now)
        return result


def build_snapshot(channels, session_id, now, wall):
    stats = {k:v.stats(now) for k,v in channels.items()}
    healthy = bool(stats) and all(s["receiving"] and not s["errors"] for s in stats.values())
    arms = {k:v.observe(now) for k,v in channels.items() if k in ("left","right")}
    paired = len(arms)==2 and all(a["fresh"] for a in arms.values()) and (
        abs(arms["left"]["joint_age_ms"]-arms["right"]["joint_age_ms"]) <= 1000*PAIR_S)
    return dict(source=GS_SOURCE, motion_allowed=False, link_mode="silent", session_id=session_id,
                monotonic=now, unix_s=wall, healthy=healthy, channels=stats,
                paired=healthy and paired, arms=arms,
                base=channels["base"].observe(now) if "base" in channels else None)
