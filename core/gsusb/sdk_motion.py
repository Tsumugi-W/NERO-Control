"""Mac terminal V121 profile. The controller plans a single MOVE_J segment.
No activation, limit writes, queued follow-up, speed conversion or retries.
"""
from .left_motion import (LIMITS, MAX_TRAVEL, MotionSession, TOL, ZERO, distance,
                          sdk_batch, valid_angles)
from .left_sdk import check

TRIAL_MDEG = 30


def percentage(value):
    check(type(value) is int and 0 <= value <= 100, "SDK 速度百分比须为 0–100 的整数")
    return value


def trial_goal(origin, destination):
    """One direction-preserving short goal in mdeg, independently bounded in C."""
    span = distance(origin, destination)
    if span <= TRIAL_MDEG:
        return destination
    return tuple(q + round((g-q)*TRIAL_MDEG/span) for q,g in zip(origin,destination,strict=True))


class SdkMotion(MotionSession):
    def __init__(self, port, event, cancel, *, reference=None, goal=ZERO, percent,
                 direct_joint=False, from_zero=False, left_delta=False):
        check(type(left_delta) is bool and (not left_delta or
              (self.ROLE=="left" and direct_joint and not from_zero and percent==1)), "点动复核与操作不符")
        self.left_delta=left_delta
        check(type(direct_joint) is bool and type(from_zero) is bool and
              (not from_zero or direct_joint), "无效的关节运动选项")
        self.direct_joint = direct_joint
        self.from_zero = from_zero
        self.percent = percentage(percent)
        super().__init__(port, event, cancel, reference=reference, goal=goal)
        self.report.update(profile="sdk_move_j", selected_percent=self.percent,
                           direct_joint=direct_joint, from_zero=from_zero, singularity_seen=False,
                           settings={k:LIMITS[k] for k in (
                               "tolerance_mdeg", "stable_ms", "fast_feedback_ms",
                               "driver_feedback_ms", "baseline_timeout_ms", "meter_window_ms")})

    def check_motion_position(self, q, a, ref):
        # Mid-trajectory feedback must be between start and endpoint, not
        # within the terminal tolerance of the endpoint on the first sample.
        for i,v in enumerate(q,a):
            start, end = self.report["origin_mdeg"][i], self.target[i]
            check(min(start,end)-50 <= v <= max(start,end)+50,
                  f"J{i+1} 实测角越出预期行程，目标可能仍在执行")

    def sample(self, end):
        check(not self.cancel(), "已取消监测，已提交的目标可能仍在执行")
        return super().sample(end)

    def _run(self, mode):
        check(not self.left_delta or mode in ("meter","target","zero"), "试走不可使用点动复核")
        start, origin = self.preflight()
        if self.from_zero:
            check(distance(origin,ZERO)<=TOL, "当前不在零位附近，未发运动目标")
        if mode == "meter":
            return self.observe_stop(origin, "baseline_only", start+LIMITS["meter_window_ms"]/1000)
        dest = self.destination
        check(distance(origin,dest)<=MAX_TRAVEL, "单次关节行程超过 160°")
        if distance(origin,dest)<=TOL:
            result = "already_zero" if dest == ZERO else "already_at_target"
            return self.observe_stop(dest, result, start+LIMITS["meter_window_ms"]/1000)

        trial = mode == "trial"
        goal = trial_goal(origin,dest) if trial else dest
        check(valid_angles(goal), "目标超出关节范围")
        # Stage the exact vendor output once. Independently match both mode
        # frames (including percent) and all seven encoded joint angles.
        packet = sdk_batch(self.unit,goal,True,self.percent)
        for item in packet[:2]:
            self.request([item],self.port.now()+.020)
            self.wait_still(.050)
        check(distance(self.last_q,origin)<=TOL, "设置模式期间位置变化，未发位置目标")
        if self.from_zero:
            check(distance(self.last_q,ZERO)<=TOL, "已偏离零位，未发运动目标")
        if self.reference is not None:
            check(distance(self.last_q,self.reference)<=20, "静止起点已变化，未发位置目标")
        delta = distance(self.last_q,goal)
        check(TOL < delta <= (TRIAL_MDEG if trial else MAX_TRAVEL), "行程变化，未发位置目标")
        self.fresh()
        self.target = goal
        self.report.update(first_step_mdeg=delta, first_target_mdeg=goal)
        self.request(packet[2:],self.port.now()+.020)
        self.report.update(batches=1, last_target_mdeg=goal, max_step_mdeg=delta)
        result = "trial_stationary" if trial else ("zero_observed" if dest==ZERO else "target_observed")
        # Closing the port or an observation timeout cannot stop an accepted move.
        self.observe_stop(goal, result, start+(5.4 if trial else 300.))
