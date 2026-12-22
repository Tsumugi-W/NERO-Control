"""Decode NERO feedback only. No serial I/O and no motor control protocol."""
import json
import math
import re
import struct
import time
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Share the original terminal/Studio lock when installed beside it.
_legacy = ROOT.parents[1] / "NERO-Control-local"
if getattr(sys, "frozen", False):
    _legacy = Path(sys.executable).resolve().parents[3] / "NERO-Control-local"
_runtime = _legacy/"runtime" if _legacy.is_dir() else Path.home()/"Library/Application Support/NERO-Control"
USER_DIR = Path.home()/"Library/Application Support/NERO-Control"
INSTALLED = ROOT.parent.name == "nero_control"
LIVE = _runtime/"real.json"
PARTS = (0x2A5, 0x2A6, 0x2A7, 0x2A9)
POSE = (0x2A2, 0x2A3, 0x2A4)
FRESH_S = .25
SKEW_S = .04
HIGH = tuple(range(0x251, 0x258))
LOW = tuple(range(0x261, 0x268))
IK = tuple(range(0x2AA, 0x2AE))
LEADER = (0x155,0x156,0x157,0x170)
GRIP_COMMAND = (0x159,)
GS_SOURCE = "real_gs_usb_rx"
PAIR_S = .06


def joint_angles(data):
    raw = struct.unpack(">7i", data[:28])
    return [math.radians(v/1000) for v in raw] if max(map(abs,raw)) <= 360000 else None


def decode_line(line):
    """LAWICEL standard data frame, DLC 8, optional 16-bit timestamp."""
    match = re.fullmatch(rb"t([0-7][0-9A-Fa-f]{2})8([0-9A-Fa-f]{16})(?:[0-9A-Fa-f]{4})?",line)
    if match:
        return int(match[1],16), bytes.fromhex(match[2].decode("ascii"))
    return None


class Feedback:
    def __init__(self):
        self.frames = {}
        self.total = self.cycles = 0
        self.prev_cycle = -1
        self.last_times = []
        self.completed = {}
        self.previous = None
        self.qd = None
        self.last_stamp = -1

    def ingest(self, line, stamp):
        packet = decode_line(line)
        if packet is None:
            return
        self.ingest_frame(*packet, stamp)

    def ingest_frame(self, ident, data, stamp):
        """Standard classic CAN only. Callers filter EFF, FD, RTR, errors and echoes."""
        if ident in (*IK,*LEADER,*GRIP_COMMAND):
            # These frames must never qualify the arm as live or update measured joints.
            if len(data)==8 and math.isfinite(stamp) and stamp>=max(self.last_stamp,self.frames.get(ident,(-1,))[0]):
                self.frames[ident]=(stamp,bytes(data))
            return
        if (ident not in (*PARTS, *POSE, 0x2A1, 0x2A8, *HIGH, *LOW) or len(data)!=8
                or not math.isfinite(stamp) or stamp < self.last_stamp):
            return
        self.last_stamp = stamp
        self.total += 1
        self.frames[ident] = (stamp, bytes(data))
        ids = PARTS if ident in PARTS else POSE if ident in POSE else None
        if ids and all(k in self.frames for k in ids):
            stamps = [self.frames[k][0] for k in ids]
            last = self.completed.get(ids)
            if (last and min(stamps) <= last[2]) or max(stamps)-min(stamps) > SKEW_S:
                return
            raw = b"".join(self.frames[k][1] for k in ids)
            self.completed[ids] = (raw,min(stamps),max(stamps))
            if ids == PARTS:
                q = joint_angles(raw)
                self.qd = None
                dt = stamp-self.prev_cycle
                if self.previous and q and .001 <= dt <= .1:
                    self.qd = [(x-y)/dt for x,y in zip(q,self.previous)]
                self.previous = q
                self.prev_cycle = stamp
                if q is not None:
                    self.cycles += 1
                    self.last_times = self.last_times[-49:] + [stamp]
                else:
                    self.last_times.clear()

    def _read(self, ids, now):
        if ids in (PARTS, POSE):
            item = self.completed.get(ids)
            return item if item and item[2]<=now and now-item[1]<=FRESH_S else None
        if any(k not in self.frames for k in ids):
            return None
        stamps = [self.frames[k][0] for k in ids]
        if max(stamps) > now or now - min(stamps) > FRESH_S or max(stamps)-min(stamps) > SKEW_S:
            return None
        return b"".join(self.frames[k][1] for k in ids), min(stamps), max(stamps)

    def sdk_group(self, now):
        """Use the same completed cycles for both decoders, never a partial next cycle."""
        group = self._read(PARTS, now)
        if not group:
            return None
        first, last = group[1:]
        values = {}
        for ids in (PARTS, (0x2A1,), POSE, (0x2A8,), *((i,) for i in (*HIGH, *LOW)),
                    IK, LEADER, GRIP_COMMAND):
            row = self._read(ids, now)
            if not row or max(last,row[2])-min(first,row[1]) > SKEW_S:
                continue
            first,last = min(first,row[1]), max(last,row[2])
            for n,ident in enumerate(ids):
                values[str(ident)] = row[0][8*n:8*n+8].hex()
        if str(0x2A1) in values:
            return dict(age_ms=(now-first)*1000, frames=values)

    def observe(self, now):
        out = {"received": self.total, "complete_sets": self.cycles, "q_rad": None,
               "status": None, "controller_pose": None, "fresh": False, "rx_hz_est": None,
               "qd_est_rad_s":None, "gripper":None, "motor_high":[], "motor_low":[]}
        group = self._read(PARTS, now)
        if group:
            data, oldest, newest = group
            q = joint_angles(data)
            if q is not None:
                out.update(q_rad=q, qd_est_rad_s=self.qd, joint_age_ms=1000*(now-oldest), skew_ms=1000*(newest-oldest))
                if len(self.last_times) > 1:
                    out["rx_hz_est"] = round((len(self.last_times)-1)/(self.last_times[-1]-self.last_times[0]),2)
        status = self._read((0x2A1,), now)
        if status:
            data, oldest, _ = status
            out["status"] = {"ctrl_mode":data[0], "arm_status":data[1],
                             "mode":data[2], "teach":data[3], "motion":data[4], "point":data[5],
                             "limit_faults":[j+1 for j in range(7) if data[6] & (1<<j)],
                             "comm_faults":[j+1 for j in range(7) if data[7] & (1<<j)],
                             "err_code":int.from_bytes(data[6:],"big"), "raw":data.hex(),
                             "age_ms":1000*(now-oldest)}
        pose = self._read(POSE, now)
        if pose:
            data, oldest, _ = pose
            raw = struct.unpack(">6i", data)
            out["controller_pose"] = {
                "frame":"controller reported, uncalibrated", "xyz_mm":[x/1000 for x in raw[:3]],
                "rpy_rad":[math.radians(x/1000) for x in raw[3:]], "age_ms":1000*(now-oldest)}
        grip = self._read((0x2a8,),now)
        if grip:
            position, torque, flags, _ = struct.unpack(">ihBB",grip[0])
            out["gripper"] = dict(travel_mm=position/1000, torque_raw=torque, flags=flags,
                                  age_ms=1000*(now-grip[1]))
        for hi,lo in zip(HIGH,LOW):
            high,low = self._read((hi,),now),self._read((lo,),now)
            h = l = None
            if high:
                speed,current,position = struct.unpack(">hHi", high[0])
                h = dict(velocity_rad_s=speed/1000,current_A=current/1000,
                         position_rad=position/1000,age_ms=1000*(now-high[1]))
            if low:
                voltage,driver,motor,flags,bus = struct.unpack(">HhbBH",low[0])
                l = dict(voltage_V=voltage/10, driver_C=driver, motor_C=motor,
                         flags=flags, bit6_raw=(flags>>6)&1, bus_current_raw=bus,
                         age_ms=1000*(now-low[1]))
            out["motor_high"].append(h)
            out["motor_low"].append(l)
        out["fresh"] = out["q_rad"] is not None and out["status"] is not None
        return out


def snapshot(streams, now, wall):
    return {"source":"real_slcan_rx", "motion_allowed":False, "monotonic":now,
            "unix_s":wall, "arms":{s:v.observe(now) for s,v in streams.items()}}


def read_live(path=LIVE):
    """Reject stale, future, malformed or incomplete data. No fallback to sim."""
    empty = {"source":None,"motion_allowed":False,"available":False,"arms":{}}
    try:
        data = json.loads(path.read_text())
        if data["source"] not in ("real_slcan_rx",GS_SOURCE) or data["motion_allowed"] is not False:
            raise ValueError("unexpected source")
        empty["source"] = data["source"]
        gs = data["source"] == GS_SOURCE
        if gs and (data.get("link_mode") not in ("silent","normal_ack_rx") or not data.get("session_id")):
            raise ValueError("unexpected gs_usb mode")
        age = time.monotonic()-data["monotonic"]
        wall_age = time.time()-data["unix_s"]
        if not (0 <= age <= FRESH_S and 0 <= wall_age <= FRESH_S):
            return dict(empty,reason="stale monitor")
        arms = data["arms"]
        if not arms or not set(arms) <= {"left","right"}:
            raise ValueError("invalid roles")
        if gs:
            # The observed pose disagrees with the installed CAD transforms.
            # A capture or replay cannot assert that the model is calibrated.
            empty.update(mount_verified=False, model_pose_verified=False,
                         model_warning="Left arm pose disagrees with the site observation. Joint reference and base transforms unverified.")
            from gsusb.usb_profiles import USBLayout, SERIALS
            mapping = json.loads((ROOT/"gsusb/adapters.json").read_text())
            # Legacy recordings may use the original bench addresses. Never mix
            # columns across the same snapshot, or infer a side from a port alone.
            matched = any(all(
                arm["serial"] == SERIALS[side]
                and arm["location"] == mapping[arm["serial"]].get(profile.field) == profile.paths[side]
                for side,arm in arms.items()) for profile in USBLayout)
            legacy = all(arm["serial"] == SERIALS[side] and
                         arm["location"] == mapping[arm["serial"]]["location"]
                         for side,arm in arms.items())
            if not (matched or legacy):
                raise ValueError("unverified or mixed USB layout")
            empty["channels"] = {s: {k:c.get(k) for k in ("serial","frames","hz","errors",
                                  "usb_timeouts","last_unix_s","receiving")} for s,c in data["channels"].items()}
            if data["healthy"] is not True:
                return dict(empty,reason="capture interrupted or USB/CAN error")
        incomplete = []
        for side,entry in list(arms.items()):
            if gs:
                sn = entry["serial"]
                channel = data["channels"][side]
                expected="START requested "+("NORMAL_ACK_RX" if data["link_mode"]=="normal_ack_rx" else "LISTEN_ONLY")
                starts=[s for s in channel.get("diagnostics",[]) if s.startswith("START requested ")]
                duration=channel["duration_s"]
                if (channel.get("warmup_s")!=.5 or not math.isfinite(duration) or duration<.5 or
                        starts!=[expected]):
                    return dict(empty,reason="unconfirmed receiver or startup quarantine")
                if (channel["serial"]!=sn or channel["location"]!=entry["location"] or
                        channel["bitrate"]!=1000000 or channel["receiving"] is not True or channel["errors"]
                        or mapping[sn]["role"]!=side or not entry["location"]
                        or mapping[sn]["bitrate"]!=1000000):
                    raise ValueError("unverified gs_usb mapping")
                if entry.get("fresh") is False:
                    incomplete.append(side)
                    del arms[side]
                    continue
                if type(entry["complete_sets"]) is not int or entry["complete_sets"]<1:
                    raise ValueError("no complete set")
            q = entry["q_rad"]
            status = entry["status"]
            extra = max(age, wall_age)*1000
            if not (entry["fresh"] is True and isinstance(q,list) and len(q)==7 and
                    all(type(v) in (int,float) and abs(v)<=2*math.pi for v in q) and
                    isinstance(status,dict) and type(status["arm_status"]) is int and
                    type(status["err_code"]) is int and 0 <= entry["skew_ms"] <= 1000*SKEW_S and
                    0 <= entry["joint_age_ms"] <= 1000*FRESH_S-extra and
                    0 <= status["age_ms"] <= 1000*FRESH_S-extra):
                return dict(empty, reason="missing or stale joint/status frames")
            entry["joint_age_ms"] += extra
            status["age_ms"] += extra
            def aged(part):
                if part is None or not 0 <= part["age_ms"] <= 1000*FRESH_S-extra:
                    return None
                part["age_ms"] += extra
                return part
            for k in ("controller_pose","gripper","sdk_group"):
                entry[k] = aged(entry.get(k))
            for k in ("motor_high","motor_low"):
                if k in entry:
                    entry[k] = [aged(v) for v in entry[k]]
            if gs:
                raw=bytes.fromhex(status["raw"])
                if (len(raw)!=8 or raw[1]!=status["arm_status"] or raw[0]!=status["ctrl_mode"] or
                    raw[3]!=status["teach"] or raw[4]!=status["motion"] or
                    int.from_bytes(raw[6:],"big")!=status["err_code"]):
                    raise ValueError("inconsistent status")
        if not arms:
            return dict(empty,reason="missing or stale joint/status frames",incomplete=incomplete)
        if gs and len(arms)==2 and abs(arms["left"]["joint_age_ms"]-arms["right"]["joint_age_ms"])>PAIR_S*1000:
            return dict(empty,reason="unsynchronized pair")
        return dict(empty,available=True, arms=arms, incomplete=incomplete, received_unix_s=data["unix_s"],
                    session_id=data.get("session_id"),link_mode=data.get("link_mode","unknown"))
    except FileNotFoundError:
        return dict(empty,reason="operator monitor offline")
    except (OSError, TypeError, KeyError, ValueError, OverflowError, AttributeError):
        return dict(empty,reason="invalid monitor snapshot")
