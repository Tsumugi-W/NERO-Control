"""A strictly in-memory clock, archived feedback reader and native predicate probe."""
import ctypes as ct
from pathlib import Path
import struct
import subprocess
from collections import deque
from console.controller import op
from gsusb.left_motion import ZERO, PARTS, HIGH, LOW, STATUS, NORMAL, RX, FRAME, LEADER
from gsusb.left_sdk import LEFT_REPLY, VERSION, VERSION_WIRE
HERE=Path(__file__).resolve().parent
ORIGIN=(92000,90000,15000,2000,-3000,-18000,16000)
GOAL=(93000,)+ORIGIN[1:]
class GuardProbe:
    """Only the C predicates are compiled, with no transport or device code."""
    def __init__(self,directory,meter=False):
        out=Path(directory)/("proof-meter.dylib" if meter else "proof-jog.dylib")
        if not out.is_file():
            subprocess.run(["/usr/bin/clang","-std=c11","-dynamiclib","-O2","-Wall","-Wextra","-Werror",
                            *(["-DNERO_METER_ONLY"] if meter else []),str(HERE/"rest_guard.c"),"-o",str(out)],check=True)
        self.lib=ct.CDLL(str(out))
        for name in ("observe_only","approval_only"):
            getattr(self.lib,name).argtypes=(ct.c_uint,ct.c_char_p,ct.c_double)
        self.lib.reset_sample.restype=None
        self.lib.reset_sample()
    def state(self):
        return self.lib.proof_state()
    def receive(self,sent,p,t):
        code=self.lib.observe_only(sent,p,t)
        if code: raise ValueError(f"native {code}")
    def accept(self,sent,p,t):
        return self.lib.approval_only(sent,p,t)==1

def packet(k,data):
    return FRAME.pack(RX,k,8,0,0,0,data)
def cycle(q=ORIGIN,velocity=None,*,status=NORMAL,skip=(),bad_drive=False):
    a=struct.pack(">7i4x",*q)
    for k,d in [(STATUS,status),*((k,a[8*j:8*j+8]) for j,k in enumerate(PARTS)),
                *((k,struct.pack(">hhi",(velocity or {}).get(j+1,0),0,round(q[j]*3.14159265/180))) for j,k in enumerate(HIGH)),
                *((k,bytes.fromhex("00ed001b16000000" if bad_drive else "00ed001b16400000")) for k in LOW)]:
        if k not in skip:yield packet(k,d)

class Memory:
    role="left"
    usb_profile=op.USBLayout.DOCK
    serial,location=usb_profile.arms[role]
    bitrate=1000000
    exclusive=True
    def __init__(self,guard=None,make=None,history=(),tail=True):
        self.guard=guard
        self.make=make or (lambda i,n: {})
        self.q=ORIGIN
        self.clock=1.
        self.fifo=deque()
        self.trace=deque(history)
        self.tail=tail
        self.writes=[]
        self.i=0
        self.spikes=[]
        self.history_active=bool(self.trace)
    def now(self):
        return self.clock
    def send(self,wire):
        n=len(self.writes)
        if self.guard and not self.guard.accept(n,wire,self.clock):
            raise ValueError("native send refused")
        self.writes.append((self.clock,wire))
        if self.trace:
            assert wire==VERSION_WIRE
            return len(wire)
        self.fifo.append((self.clock+.00005,wire))
        if wire==VERSION_WIRE:
            self.fifo.append((self.clock+.0001,packet(VERSION,LEFT_REPLY)))
        if len(self.writes)==7:
            assert tuple(FRAME.unpack(w)[1] for _,w in self.writes[3:])==LEADER
            self.q=GOAL
        return len(wire)
    def read(self,deadline):
        if self.trace:
            t,p=self.trace.popleft()
        else:
            if not self.tail:raise ValueError("end of archived feedback")
            if not self.fifo:
                args=self.make(self.i,len(self.writes))
                self.i+=1
                q=args.pop("q",self.q)
                gap=args.pop("gap",0)
                for i,wire in enumerate(cycle(q,**args)):
                    self.fifo.append((self.clock+gap+.0014+i*.0002,wire))
            t,p=self.fifo.popleft()
        self.clock=t
        _,k,*_,d=FRAME.unpack(p)
        if k in HIGH and abs(struct.unpack_from(">h",d)[0])>20:
            self.spikes.append(t)
        if self.guard:self.guard.receive(len(self.writes),p,t)
        return t,p
    def session(self,*,left_delta=True,cancel=lambda:False):
        return op.SdkMotion(self,lambda *a:None,cancel,percent=1,direct_joint=True,
                            goal=GOAL,reference=ORIGIN,left_delta=left_delta)
