"""Common V121 motion feedback for single-goal SDK calls.
Cancellation cannot retract an already submitted target.
"""
from collections import deque
import math
import struct

from .motion_config import LIMITS
from .left_sdk import (FRAME, HIGH, LOW, NORMAL, PARTS, REQUIRED, RX, STATUS,
                       TELEMETRY, Session, _sdk_check, check)
from nero_rua.feedback import LEADER, POSE

ZERO = (0,) * 7
TOL = LIMITS["tolerance_mdeg"]
VMAX = LIMITS["raw_trip_mrad_s"]
STILL = LIMITS["stable_ms"]/1000
FAST = LIMITS["fast_feedback_ms"]/1000
DRIVER = LIMITS["driver_feedback_ms"]/1000
PERCENT = 1
QUIET = .180
PRESTART_TRIP = min(20, VMAX)
MAX_TRAVEL = 160_000
# Conservative subset of the V121 model limits. Never clamp a measured position.
BOUNDS = ((-154,154),(-99,99),(-157,157),(-57,122),(-157,157),(-41,49),(-89,89))
IDS = {k: 2*i for i,k in enumerate(PARTS)}
MODE = 0x151
MOVING = bytes.fromhex("0100010001000000")
SINGULAR = bytes.fromhex("0103010000000000")
SINGULAR_MOVING = bytes.fromhex("0103010001000000")


def distance(a, b):
    return max(abs(x-y) for x,y in zip(a,b,strict=True))


def valid_angles(q):
    return len(q) == 7 and all(type(x) is int and lo*1000 <= x <= hi*1000
                               for x, (lo, hi) in zip(q, BOUNDS))


class RestReview:
    """Proof from new frames only. No transport, target, retry or motion API."""
    def __init__(self, stamp, ident, signed, report):
        self.by = stamp + min(.650, LIMITS["baseline_timeout_ms"]/1000)
        self.need_zero = ident
        self.parts = {}
        self.seen = set()
        self.since = None
        self.verified = False
        self.record = report["rest_review"] = dict(
            joint=HIGH.index(ident)+1, pulse_mrad_s=signed, completed=False,
            required_ms=round(STILL*1000), observed_ms=0, span_mdeg=0)

    def observe(self, stamp, ident, data):
        check(self.verified or stamp<=self.by, "静止复核超时，未取得连续七轴零速反馈")
        if ident not in REQUIRED:
            return
        if ident in HIGH:
            check(struct.unpack_from(">h",data)[0]==0, "静止复核期间再次出现非零速度")
        if self.need_zero is not None:
            if ident!=self.need_zero:
                return
            self.need_zero=None
        self.seen.add(ident)
        if ident in PARTS:
            self.parts[ident]=data
        if self.seen!=REQUIRED:
            return
        q=struct.unpack(">7i",b"".join(self.parts[k] for k in PARTS)[:28])
        if self.since is None:
            self.since=stamp
            self.lo=self.hi=q
        self.lo=tuple(map(min,self.lo,q))
        self.hi=tuple(map(max,self.hi,q))
        self.record["span_mdeg"]=distance(self.hi,self.lo)
        check(self.record["span_mdeg"]<=3, "静止复核期间关节角极差超过 0.003°")
        if not self.verified:
            self.record["observed_ms"]=int((stamp-self.since)*1000)
            if stamp-self.since>=STILL:
                self.verified=self.record["completed"]=True


def sdk_batch(unit, target, first, percent=PERCENT):
    """Stage the entire official SDK call and compare ALL bytes before any write."""
    batch = unit.trace.packets
    check(not batch, "SDK 发送缓存非空")
    if first:
        # Set MOVE_J once explicitly. Otherwise repeated move_j() calls can
        # cause extra time-dependent mode writes when SDK deduplication expires.
        unit.arm.set_auto_set_motion_mode_enabled(False)
        unit.arm.set_speed_percent(percent)
        unit.arm.set_motion_mode("j")
    unit.arm.move_j([math.radians(x/1000) for x in target])
    body = struct.pack(">7i4x", *target)
    expected = [(MODE, bytes((1,k,percent))+bytes(5)) for k in (255,1)] if first else []
    expected += [(k, body[8*i:8*i+8]) for i,k in enumerate(LEADER)]
    encoded = [(int(p["id"],16), bytes.fromhex(p["data"])) for p in batch]
    check(encoded == expected, "拒绝 SDK 限幅、模式变化、缺帧或额外输出")
    batch.clear()
    return encoded


class MotionSession(Session):
    """One registered arm. A failed or cancelled session cannot be resumed."""
    velocity_trip = rate_trip = None
    direct_joint = False
    left_delta = False

    def __init__(self, port, event, cancel, *, reference=None, goal=ZERO):
        super().__init__(port,event)
        check(valid_angles(goal), "目标无效")
        self.destination = tuple(goal)
        self.quiet_after = 0.
        self.rest_review = None
        self.pose_parts = {}
        self.cancel = cancel
        self.reference = reference
        self.dead = False
        self.times = {}
        self.first_q = {}
        self.samples = {k:deque() for k in PARTS}
        self.last_q = None
        self.last_activity = None
        self.anchor = None
        self.target = None
        self.last_tx = None
        self.report = dict(settings=dict(LIMITS), destination_mdeg=self.destination,
                           result="not_started", groups=0, batches=0, control_tx_attempts=0,
                           control_echoes=0, speed_percent_requested=None, max_step_mdeg=0,
                           prestart_nonzero_frames=0, prestart_peak_mrad_s=0, first_step_mdeg=None,
                           first_target_mdeg=None, motion_peak_mrad_s=0,
                           max_raw_mrad_s=0, max_angle_rate_deg_s=0., stopped_observed=False,
                           min_interval_s=None, physical_estop_tested=False)

    def run(self, **kwargs):
        raise ValueError("运动会话不提供使能操作")

    def submit(self, wire):
        check(self.sent==0 and not self.cancel() and not self.dead, "拒绝追加操作")
        self.require_rest()
        super().submit(wire)

    def require_rest(self):
        check(self.rest_review is None or self.rest_review.verified, "静止复核尚未完成")

    def telemetry(self, raw, after=False):
        echo,k,n,ch,flags,reserved,d = FRAME.unpack(raw)
        check(echo==RX and k in TELEMETRY and n==8 and not (ch or flags or reserved),
              "外部指令、未知回显、USB 或 CAN 故障")
        if k in REQUIRED:
            limit = DRIVER if k in LOW else FAST
            check(k not in self.times or 0 <= self.last-self.times[k] <= limit,
                  "关节或状态反馈中断")
            self.times[k] = self.last
        if k in POSE:
            self.pose_parts[k] = (self.last, d)
        prior_review=self.rest_review
        if k == STATUS:
            # Check the entire frame. 03 in the source byte is Ethernet.
            idle = d == NORMAL or (self.direct_joint and d == SINGULAR)
            moving = d == MOVING or (self.direct_joint and d == SINGULAR_MOVING)
            check(idle or (self.target is not None and moving),
                  "CAN 控制、MOVE_J、主控故障或轨迹状态不符")
            self.report["last_status_hex"] = d.hex()
            if d[1] == 3:
                self.report["singularity_seen"] = True
            if moving:
                self.last_activity=self.last
        elif k in LOW:
            check(d[5]==64 and int.from_bytes(d[:2],"big")>0, "单臂驱动异常、缺电压或未使能")
        elif k in HIGH:
            signed=struct.unpack_from(">h",d)[0]
            v = abs(signed)
            if v:
                self.last_activity=self.last
            self.report["max_raw_mrad_s"] = max(self.report["max_raw_mrad_s"],v)
            if self.target is None:
                previous_quiet=self.quiet_after
                if v:
                    self.quiet_after = self.last + QUIET
                    self.report["prestart_nonzero_frames"] += 1
                    self.report["prestart_peak_mrad_s"] = max(self.report["prestart_peak_mrad_s"],v)
                if v>PRESTART_TRIP:
                    check(self.left_delta and self.sent<=1 and v>20 and v<=VMAX,
                          f"发目标前速度反馈超限，J{HIGH.index(k)+1}={signed} mrad/s")
                    check(prior_review is None and self.last>=previous_quiet,
                          "发目标前速度反复波动，未确认停稳")
                    self.rest_review=RestReview(self.last,k,signed,self.report)
            else:
                self.report["motion_peak_mrad_s"] = max(self.report["motion_peak_mrad_s"],v)
                if self.velocity_trip is not None:
                    check(v <= self.velocity_trip, "运动速度反馈超限")
        elif k in PARTS:
            q = struct.unpack(">ii",d)[:1 if k==PARTS[-1] else 2]
            a = IDS[k]
            if self.anchor is not None and distance(q,self.anchor[a:a+len(q)])>3:
                self.last_activity=self.last
            check(all(lo*1000 <= x <= hi*1000 for x,(lo,hi) in zip(q, BOUNDS[a:])),
                  "当前关节位置越界")
            ref = self.first_q.setdefault(k,q)
            if self.target is None:
                check(distance(q,ref)<=TOL, "开始前关节不静止")
            else:
                self.check_motion_position(q,a,ref)
            history = self.samples[k]
            history.append((self.last,q))
            while len(history)>1 and self.last-history[1][0] >= .025:
                history.popleft()
            t0,q0 = history[0]
            dt = self.last-t0
            if dt >= .025:
                rate = distance(q,q0)/dt/1000
                self.report["max_angle_rate_deg_s"] = max(self.report["max_angle_rate_deg_s"],rate)
                if self.rate_trip is not None:
                    check(rate <= self.rate_trip, "关节角差分超速")
        if prior_review is not None and self.sent<=1:
            prior_review.observe(self.last,k,d)
        return k,d

    def sample(self, end):
        self.last_activity=None
        frames = self.group(end)
        _sdk_check(self.unit,frames,True,direct_joint=self.direct_joint)
        for j,k in enumerate(HIGH,1):
            speed = self.unit.arm.get_motor_states(j).msg.velocity
            check(abs(speed*1000 - struct.unpack_from(">h",frames[k])[0]) < .0001,
                  "SDK 与原始速度不一致")
        self.last_q = struct.unpack(">7i",b"".join(frames[k] for k in PARTS)[:28])
        self.report.update(groups=self.report["groups"]+1, last_mdeg=self.last_q)
        return self.last_activity is None

    def fresh(self):
        self.require_rest()
        self.identity()
        now = self.port.now()
        check(0 <= now-self.last <= .008 and all(
            0 <= now-self.times[k] <= (DRIVER if k in LOW else FAST) for k in REQUIRED),
            "发送前反馈过期")

    def wait_still(self, span):
        """Receive only. At most one bounded proof window before any control."""
        start = self.port.now()
        end = start + LIMITS["baseline_timeout_ms"]/1000
        until = start + span
        self.anchor = self.last_q
        try:
            while True:
                check(not self.cancel(), "已取消")
                clean = self.sample(end)
                if self.rest_review is not None and not self.rest_review.verified:
                    # Fixed once at the pulse timestamp. Later data cannot
                    # postpone this deadline or cause another submission.
                    end=max(end,self.rest_review.by)
                if not clean or self.anchor is None:
                    self.anchor = self.last_q
                    if not clean:
                        until = self.last + QUIET
                until = max(until, self.quiet_after)
                check(until <= end, "静止窗口内速度或角度持续波动，未发下一组")
                if clean and self.last >= until and (self.rest_review is None or self.rest_review.verified):
                    self.fresh()
                    return
        finally:
            self.anchor = None

    def request(self, pairs, end):
        """Ordered echo verification, no retry. A USB echo does not prove execution."""
        pending = deque()
        for k,d in pairs:
            wire = FRAME.pack(self.sent % 8,k,8,0,0,0,d)
            self.event("intent",self.port.now(),wire)
            self.fresh()
            check(not self.dead and not self.cancel() and self.port.now()<end, "发送取消或超时")
            self.sent += 1
            self.report["control_tx_attempts"] += 1
            if k==MODE:
                self.report["speed_percent_requested"]=self.percent
            check(self.port.send(wire)==FRAME.size, "提交结果未知，禁止重发")
            if k == LEADER[0]:
                # Anchor cadence after the actual first transfer. Time spent
                # logging, checking foreground status etc. is not travel time.
                self.last_tx = self.port.now()
            self.event("usb",self.port.now(),wire)
            pending.append(wire)
        while pending:
            raw = self.read(end)
            if raw == pending[0]:
                pending.popleft()
                self.report["control_echoes"] += 1
            else:
                self.telemetry(raw)

    def observe_stop(self, goal, result, end):
        """Passive verification only. Missing feedback never implies standstill."""
        self.dead = True
        since = self.anchor = None
        while True:
            quiet = self.sample(end)
            if not quiet or distance(self.last_q,goal)>TOL:
                since = self.anchor = None
                continue
            if since is None:
                since,self.anchor = self.last,self.last_q
            if self.last-since>=STILL and (self.rest_review is None or self.rest_review.verified):
                if all(k in self.pose_parts and 0 <= self.last-self.pose_parts[k][0] <= FAST
                       for k in POSE):
                    self.unit.inject({k:self.pose_parts[k][1] for k in POSE})
                    self.report["flange"] = list(self.unit.arm.get_flange_pose().msg)
                self.report.update(result=result,stopped_observed=True,stable_s=self.last-since)
                return

    def execute(self, *, mode):
        check(not self.used and mode in ("meter","trial","zero","target"), "无效或重复会话")
        check(mode != "zero" or self.destination == ZERO, "回零目标必须全零")
        self.used = True
        self.report["mode"] = mode
        try:
            self._run(mode)
        except BaseException as exc:
            self.report.update(result="unknown" if self.report["control_tx_attempts"] else "rejected",
                               error=str(exc) or type(exc).__name__,stopped_observed=False)
            raise
        finally:
            self.dead = True

    def preflight(self):
        start = self.port.now()
        for phase in range(2):
            self.wait_still(QUIET)
            if not phase:
                # Inherited method only submits a single exact V121 version query.
                self.identify()
                self.unit.trace.packets.clear()
        origin = self.last_q
        self.report["origin_mdeg"] = origin
        if self.reference is not None:
            check(distance(origin,self.reference)<=20, "与现场确认的静止姿态不符")
        return start, origin

    def check_motion_position(self, q, a, ref):
        raise NotImplementedError
