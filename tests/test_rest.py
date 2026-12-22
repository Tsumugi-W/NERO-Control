"""Real predicates, synthetic data and in-memory I/O only."""
import tempfile
import unittest
from unittest.mock import patch
from tests.rest_inputs import Memory,GuardProbe,op,cycle,packet,ORIGIN,GOAL,VERSION_WIRE,HIGH
from console.controller import Console,snapshot

class RestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        for obj,key in ((op.devices,'scan'),(op.monitor,'capture'),(op,'build'),(op,'operator')):
            self.enterContext(patch.object(obj,key,side_effect=AssertionError('no hardware')))
    def run_case(self,make,*,reject=False,jog=True,mode="target",cancel=None,native=True):
        guard=GuardProbe(self.tmp,meter=mode=="meter") if native else None
        port=Memory(guard,make)
        tx=port.session(left_delta=jog,cancel=(lambda: cancel(port)) if cancel else lambda:False)
        if reject:
            with self.assertRaises((OSError,ValueError)):
                tx.execute(mode=mode)
            self.assertEqual(tx.report['batches'],0)
            self.assertIsNone(tx.report["first_target_mdeg"])
        else:
            tx.execute(mode=mode)
        before=len(port.writes)
        with self.assertRaises(ValueError): tx.execute(mode=mode)
        self.assertEqual(before,len(port.writes))
        return port,tx.report
    def test_one_pulse_before_and_after_query(self):
        for step,val in ((15,23),(68,30),(70,-23),(70,34),(41,-21)):
            with self.subTest(step=step,val=val):
                m,t=self.run_case(lambda i,n:dict(velocity={3:val} if i==step else {}))
                self.assertTrue(t["rest_review"]["completed"])
                self.assertGreaterEqual(t["rest_review"]["observed_ms"],500)
                self.assertGreaterEqual(m.writes[1][0]-m.spikes[0],.500)
                self.assertEqual(t["rest_review"]["pulse_mrad_s"],val)
                self.assertEqual((t["batches"],t["control_tx_attempts"],t["control_echoes"]),(1,6,6))
                self.assertEqual(m.guard.state(),2)
                self.assertIn("七轴连续零速",op.messages.review_note(t["rest_review"]))
    def test_meter_no_control(self):
        m,t=self.run_case(lambda i,n:dict(velocity={3:30} if i==153 else {}),mode="meter")
        self.assertEqual([p for _,p in m.writes],[VERSION_WIRE])
        self.assertTrue(t["rest_review"]["completed"])
        self.assertEqual(t["control_tx_attempts"],0)
    def test_hard_or_recurrent_speed_and_faults(self):
        for name,sample in [
            ("repeat",dict(velocity={3:23})),("other",dict(velocity={7:1})),
            ("opposite",dict(velocity={3:-30})),("status",dict(status=bytes.fromhex("0100010001000000"))),
            ("error",dict(status=bytes.fromhex("0100010000000001"))),
            ("driver",dict(bad_drive=True)),("gap",dict(gap=.035)),
            ("drift",dict(q=ORIGIN[:2]+(ORIGIN[2]+4,)+ORIGIN[3:])),
            ("missing",dict(skip=(HIGH[5],)))]:
            for native in (True,False):
                with self.subTest(reason=name,native=native):
                    def make(i,n):
                        if i==60:return {"velocity":{3:23}}
                        if i>=71:return dict(sample)
                        return {}
                    m,t=self.run_case(make,reject=True,native=native)
                    self.assertEqual(t["control_tx_attempts"],0)
                    self.assertFalse(t["rest_review"]["completed"])
                    self.assertLessEqual(len(m.writes),1)
    def test_hard_trip_and_prior_motion(self):
        for native in (True,False):
            for val in (-43,35,32767,-32768):
                m,t=self.run_case(lambda i,n:dict(velocity={3:val} if i==60 else {}),reject=True,native=native)
                self.assertEqual(t["control_tx_attempts"],0)
                self.assertNotIn("rest_review",t)
            _,t=self.run_case(lambda i,n:dict(velocity={59:{1:7},60:{3:23}}.get(i,{})),reject=True,native=native)
            self.assertEqual(t["control_tx_attempts"],0)
    def test_cancel_during_proof(self):
        m,t=self.run_case(lambda i,n:dict(velocity={3:30} if i==60 else {}),cancel=lambda p:p.i>=93,reject=True)
        self.assertNotIn("completed",t)
        self.assertEqual(t["control_tx_attempts"],0)
        self.assertFalse(t["rest_review"]["completed"])
    def test_mode_submitted_keeps_existing_check(self):
        for native in (True,False):
            _,t=self.run_case(lambda i,n:dict(velocity={3:23} if n==2 else {}),reject=True,native=native)
            self.assertEqual(t["control_tx_attempts"],1)
            self.assertNotIn("rest_review",t)
    def test_original_policy_still_rejects(self):
        m,t=self.run_case(lambda i,n:dict(velocity={3:23} if i==68 else {}),jog=False,reject=True,native=False)
        self.assertEqual(t["control_tx_attempts"],0)
        self.assertNotIn("rest_review",t)
    def test_ordinary_motion_byte_identical(self):
        for val in (0,20):
            def f(i,n):return dict(velocity={3:val} if i==64 else {})
            old,a=self.run_case(f,jog=False,native=False)
            new,b=self.run_case(f)
            self.assertEqual(old.writes,new.writes)
            self.assertNotIn("rest_review",b)
    def test_scope(self):
        delta=op.Target("delta",(1,),1)
        self.assertTrue(op.left_jog("left","joints",delta,False,1))
        for args in (("left","joints",delta,False,2),("right","joints",delta,False,1),
                     ("left","joints",delta,True,1),("left","initial",None,False,1),
                     ("left","joints",op.Target("joint",(1,),1),False,1),
                     ("left","joints",op.Target("delta",(6,),1),False,1),
                     ("left","position",op.Target("offset",(1,0,0)),False,1)):
            self.assertFalse(op.left_jog(*args))
        with self.assertRaises(ValueError):
            op.exchange(None,"left","move",dict(action="joints",request=dict(kind="delta"),
                meter_review={"completed":True}),None,lambda:False,usb=op.USBLayout.DOCK,
                percent=1,direct_joint=True,left_delta=True)
    def test_native_gate_independent(self):
        g=GuardProbe(self.tmp)
        # A full, fresh group and 180ms of zeroes cannot substitute for 500ms.
        for i in range(130):
            for j,p in enumerate(cycle(velocity={3:23} if i==10 else {})):
                g.receive(0,p,2+i*.005+j*.0002)
            if i in (55,109):
                self.assertEqual(g.state(),1)
                self.assertFalse(g.accept(0,VERSION_WIRE,2+i*.005+.004))
        self.assertEqual(g.state(),2)
        self.assertTrue(g.accept(0,VERSION_WIRE,2.65))
    def test_named_preview(self):
        panel=Console(allow_live=True)
        panel.handle({"kind":"mode","mode":"live"})
        panel.hardware["left"]=snapshot("left",[x/1000 for x in ORIGIN],[1]*7,
            "0100010000000000",[0]*7,binding=op.USBLayout.DOCK.key)
        cmd="nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent "
        self.assertTrue(panel.prepare("left",cmd+"1")["rest_check"])
        self.assertFalse(panel.prepare("left",cmd+"2")["rest_check"])
        panel.handle({"kind":"cancel"})
        self.assertIsNone(panel.pending)
