"""Single-owner command interpreter. The GUI cannot supply shell code or CAN bytes."""
from contextlib import redirect_stderr
from datetime import datetime
import io
import math
import shlex
import threading

from .model import EXAMPLE
from diagnostics import operator_sdk as op, terminal_messages as words
from gsusb.arm_targets import Target, fk, pretty_pose
from gsusb.initial_pose import INITIAL_MDEG, measure
from gsusb.left_motion import ZERO, BOUNDS, MAX_TRAVEL, distance, check, valid_angles, sdk_batch
from gsusb.sdk_motion import trial_goal, percentage
from nero_rua.nero_sdk import Instance

SCRIPTS = {
    "nero_read_status.py":"read", "nero_read_joint_angles.py":"angles",
    "nero_read_joints_enable_status_list.py":"bits", "nero_read_firmware.py":"firmware",
    "nero_ctrl_enable.py":"enable", "nero_ctrl_disable.py":"disable",
    "nero_ctrl_go_zero.py":"zero", "nero_ctrl_go_initial.py":"initial",
    "nero_ctrl_move_j.py":"joints", "nero_ctrl_move_p.py":"position",
}
READS = {"read","angles","bits","firmware"}
MOTION = {"zero","initial","joints","position"}
SIDES = ("left","right")


def parse_line(line, selected):
    check(type(line) is str and 0 < len(line) <= 512 and not any(c in line for c in "\r\n\x00"),"只接受一行项目命令")
    args = shlex.split(line)
    if args and args[0] in ("python","python3"):
        args.pop(0)
    check(args and args[0].removeprefix("实机/") in SCRIPTS,"只支持本项目的读数、使能或运动命令")
    name = args.pop(0).removeprefix("实机/")
    action = SCRIPTS[name]
    check(not {"--help","-h","--preview"}.intersection(args),"此处仅解析可执行的控制台命令")
    with redirect_stderr(io.StringIO()) as err:
        try:
            ns=op.parse(action,args)
        except SystemExit:
            raise ValueError(err.getvalue().strip().splitlines()[-1]) from None
    check(ns.arm in (selected,None),"命令侧别和所选手臂不同，请先切换手臂")
    if action in MOTION:
        check(ns.percent is not None,"上位机运动指令应明确填写 --percent")
        percentage(ns.percent)
    return action, ns, shlex.join(["python3","实机/"+name,*args])


def target_for(action, ns):
    if action == "joints":
        if ns.joints is not None:
            return Target("joints",ns.joints)
        if ns.delta_deg is not None:
            return Target("delta",(ns.delta_deg,),ns.joint)
        return Target("joint",(ns.deg,),ns.joint)
    if action == "position":
        if ns.delta_mm is not None:
            return Target("offset",ns.delta_mm)
        if ns.rpy_deg is not None:
            return Target("pose",ns.xyz_mm+ns.rpy_deg)
        return Target("xyz",ns.xyz_mm)


def usb_details(side, binding):
    usb = op.USBLayout.by_key(binding)
    return dict(usb_binding=usb.key, usb_label=usb.label, usb_location=usb.paths[side])


def snapshot(side, angles, bits, status, velocity=None, version=None, flange=None, *, binding=None):
    unit=Instance(side)
    _, rank=measure(unit,angles)
    raw=bytes.fromhex(status)
    check(len(raw)==8 and len(angles)==len(bits)==7,"反馈不完整")
    q=tuple(round(a*1000) for a in angles)
    pos=flange if flange is not None else fk(unit.arm,q)
    return dict(q=list(angles),bits=list(bits),velocity=velocity,version=version,
                code=status, state=words.label(words.STATE,raw[1]), detail=words.status_words(raw),
                singular=raw[1]==3,rank=rank,pose=pretty_pose(pos),measured=flange is not None,
                serial=op.ARM[side].SERIAL, time=datetime.now().strftime("%H:%M:%S"),
                **(usb_details(side,binding) if binding is not None else {}))


def example(side, q, enabled=True):
    rank=measure(Instance(side),q)[1]
    state=(3 if rank<6 else 0) if enabled else 6
    return snapshot(side,q,[int(enabled)]*7,bytes([1,state,1,0,0,0,0,0]).hex(),[0]*7)


def read_device(side, action):
    if side is None:
        pair=op.status()
        return {s:snapshot(s,v["q_deg"],v["enable_bits"],v["status"],
                           [m["velocity"] for m in v["motors"]],flange=v["flange"],binding=v["usb_binding"])
                for s,v in pair.items()}
    v=op.read_one(side,action)
    return {side:snapshot(side,v["q_deg"],v["enable"],v["status_hex"],v["velocity_rad_s"],v["version"],binding=v["usb_binding"])}


class Console:
    def __init__(self, *, allow_live=False):
        self.allow_live = allow_live
        self.live = False
        self.view = "iso"
        self.mount_corrected = False
        self.sim = {s:example(s,list(EXAMPLE[s])) for s in SIDES}
        self.hardware = {}
        self.pending = None

    @property
    def arms(self):
        return self.hardware if self.live else self.sim

    def prepare(self, selected, line):
        self.pending = None
        check(selected in SIDES,"请指定手臂")
        action, ns, cmd=parse_line(line,selected)
        check(action not in READS,"读数请直接读取")
        side=ns.arm
        row=self.arms.get(side)
        check(row is not None,"先读取该侧状态")
        origin=tuple(round(v*1000) for v in row["q"])
        target=target_for(action,ns)
        dest=None
        if action=="enable":
            check(row["bits"]==[0]*7,"七轴未全部失能，请核对状态")
        else:
            check(row["bits"]==[1]*7,"七轴未全部使能，请核对状态")
        if action in MOTION:
            check(valid_angles(origin),"起点超出关节范围")
            if action=="position":
                check(not row["singular"] and row["rank"]==6,"当前姿态奇异，不能进行位置控制")
            if action=="initial":
                if ns.from_zero:
                    check(distance(origin,ZERO)<=10,"当前不在零位附近")
                dest=INITIAL_MDEG
            elif action=="zero":
                dest=ZERO
            else:
                flange=[v/1000 for v in row["pose"][:3]]+[math.radians(v) for v in row["pose"][3:]]
                dest=target.resolve(side,origin,flange)["destination"]
            check(distance(origin,dest)<=MAX_TRAVEL,"目标行程过大")
            if ns.trial_only:
                dest=trial_goal(origin,dest)
            # The same SDK encoder must accept the proposed target in memory.
            sdk_batch(Instance(side),dest,True,ns.percent)
        binding=op.USBLayout.by_key(row.get("usb_binding")).key if self.live else None
        self.pending=(self.live,action,ns,cmd,origin,target,dest,binding)
        return dict(action=action,side=side,command=cmd,
                    rest_check=self.live and op.left_jog(side,action,target,getattr(ns,"trial_only",False),
                                                        getattr(ns,"percent",None)),
                    q=None if dest is None else [v/1000 for v in dest],
                    percent=getattr(ns,"percent",None),trial=getattr(ns,"trial_only",False))

    def execute(self):
        item,self.pending=self.pending,None
        check(item is not None and item[0]==self.live,"没有待提交的当前目标")
        _,action,ns,cmd,origin,target,dest,binding=item
        side=ns.arm
        if not self.live:
            q=self.sim[side]["q"] if dest is None else [v/1000 for v in dest]
            self.sim[side]=example(side,q,action!="disable")
            return "离线演练 · "+words.SIDE[side]+words.ACTION[action]+"完成，未连接设备"
        check(self.allow_live,"仅离线演练")
        op.runtime()
        # Never reuse a stale display as evidence after an exception.
        self.hardware.pop(side,None)
        try:
            rec=op.operator(side,action,threading.Event(),getattr(ns,"trial_only",False),
                            target=target,percent=getattr(ns,"percent",None),
                            from_zero=getattr(ns,"from_zero",False),
                            expected_origin=origin if action in MOTION else None,
                            expected_binding=binding)
        except Exception as exc:
            self.hardware.clear()
            raise ValueError(words.failure(side,action,exc,getattr(exc,"nero_record",None))) from exc
        tx=rec["transaction"]
        if action in MOTION:
            q=tx["last_mdeg"]
            bits,code=[1]*7,tx["last_status_hex"]
        else:
            after=tx["after"]
            q,bits,code=after["q_mdeg"],after["bits"],after["status"]
        self.hardware[side]=snapshot(side,[x/1000 for x in q],bits,code,version=tx.get("version"),binding=binding)
        return rec["message"]

    def handle(self, req):
        kind=req["kind"]
        if kind=="execute":
            return {"message":self.execute()}
        self.pending=None
        if kind=="start":
            return {"limits":BOUNDS,"message":"离线演练已就绪。使用虚拟关节，未连接 CAN。"}
        if kind=="mode":
            check(req["mode"] in ("live","sim"),"模式错误")
            check(req["mode"]!="live" or self.allow_live,"当前仅支持离线演练")
            self.live=req["mode"]=="live"
            self.hardware.clear()
            return {"message":"公开版使用示例设备绑定，未连接实机。" if self.live else "已切回离线演练"}
        if kind=="usb":
            check(self.allow_live and self.live, "离线演练不读取设备")
            try:
                op.runtime()
                ports=op.devices.receive_profile(op.devices.inventory())
                usb=op.devices.active_profile(ports)
            except Exception:
                self.hardware.clear()
                raise
            if any(d.get("usb_binding")!=usb.key for d in self.hardware.values()):
                self.hardware.clear()
            return {"message":f"{usb.label} · 三路 USB 匹配，未打开 CAN。",
                    "usb":{"label":usb.label, "ports":[
                        {"name":name,"serial":ports[r]["serial"],"path":ports[r]["location"]}
                        for r,name in op.devices.ROLES.items()]}}
        if kind=="mount":
            check(set(req)=={"kind","enabled"} and type(req["enabled"]) is bool,
                  "左肩显示修正仅支持开启或关闭")
            self.mount_corrected=req["enabled"]
            text="左肩安装方向已在预览中旋转 −90°（估计）" if self.mount_corrected else "已恢复原始安装预览"
            return {"message":text+"。仅改变画面，关节读数与指令不变。"}
        if kind=="view":
            check(req["view"] in ("iso","front","top"),"视图无效")
            self.view=req["view"]
            return {}
        if kind=="cancel":
            return {"message":"已取消，未提交指令"}
        check(kind=="command" and req["side"] in SIDES,"未知操作")
        action,ns,cmd=parse_line(req["line"],req["side"])
        if action not in READS:
            return {"preview":self.prepare(req["side"],cmd)}
        if self.live:
            check(self.allow_live,"仅离线演练")
            try:
                fresh=read_device(ns.arm,action)
                keys={d["usb_binding"] for d in fresh.values()}
                check(len(keys)==1, "三路 USB 布局不一致，请重新读取双臂")
            except Exception:
                self.hardware.clear()
                raise
            if ns.arm is None or any(row["usb_binding"] not in keys for row in self.hardware.values()):
                self.hardware.clear()
            self.hardware.update(fresh)
        prefix=next(iter(self.hardware.values()))["usb_label"]+" · 真机快照" if self.live else "离线演练"
        subject="双臂" if ns.arm is None else words.SIDE[ns.arm]
        detail="已读取"+subject+"反馈"
        if action=="firmware":
            detail=subject+"固件 "+(str(self.arms[ns.arm]["version"]) if self.live else "（未查询实机）")
        return {"message":prefix+" · "+detail,"command":cmd}
