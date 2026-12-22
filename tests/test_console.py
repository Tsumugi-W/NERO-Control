"""All tests use memory only. No device enumeration, USB sessions or CAN."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import re
import shlex
import tempfile
import unittest
from unittest.mock import patch

import nero_control as api
from console import ROOT
from console.controller import Console, op, SCRIPTS, parse_line
from console.model import picture

JOINT="nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent 1"
POSITION="nero_ctrl_move_p.py --arm left --delta-mm 1 0 0 --percent 1"


class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(op.devices,"scan",side_effect=AssertionError("USB forbidden")))
        self.enterContext(patch.object(op.monitor,"capture",side_effect=AssertionError("CAN forbidden")))
        self.enterContext(patch.object(op,"SPEED_DIR",self.tmp))
        self.enterContext(patch.object(op.devices,"LOGS",self.tmp/"logs"))
        self.enterContext(patch.object(op,"LIVE",self.tmp/"test/live.json"))
        self.stream=self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.panel=api.rehearsal()

    def command(self,line,side="left"):
        return self.panel.handle(dict(kind="command",side=side,line=line))

    def test_parse_sdk_inputs(self):
        self.assertEqual(parse_line("python3 实机/"+JOINT,"left")[1].delta_deg,1)
        for line in (JOINT+"; ls", JOINT+"\nexit",JOINT+" --arm left",
                     "rm -r /","nero_ctrl_enable.py --arm right",JOINT.replace("1 --percent","nan --percent"),
                     JOINT.replace("1 --percent","170 --percent"),JOINT+"01",JOINT.rsplit(" --",1)[0],
                     "nero_ctrl_move_j.py --arm left --joint 1 --deg 0 --delta-deg 1 --percent 2"):
            with self.subTest(line=line),self.assertRaises(ValueError):
                self.command(line)

    def test_cancel_and_single_submit(self):
        origin=self.panel.arms["left"]["q"][0]
        r=self.command(JOINT)["preview"]
        self.assertAlmostEqual(r["q"][0],origin+1)
        self.panel.handle({"kind":"cancel"})
        with self.assertRaises(ValueError): self.panel.execute()
        self.assertEqual(self.panel.arms["left"]["q"][0],origin)
        self.command(JOINT)
        self.panel.execute()
        with self.assertRaises(ValueError): self.panel.execute()
        self.assertAlmostEqual(self.panel.arms["left"]["q"][0],origin+1)

    def test_right_only(self):
        left=self.panel.arms["left"]
        self.command("nero_ctrl_disable.py --arm right","right")
        self.panel.execute()
        self.assertEqual(self.panel.arms["right"]["bits"],[0]*7)
        self.assertIs(self.panel.arms["left"],left)
        with self.assertRaises(ValueError):
            self.command(JOINT.replace("left","right"),"right")
        self.command("nero_ctrl_enable.py --arm right","right")
        self.panel.execute()
        self.assertEqual(self.panel.arms["right"]["bits"],[1]*7)

    def test_ik(self):
        old=self.panel.arms["left"]["pose"]
        self.command(POSITION)
        self.panel.execute()
        new=self.panel.arms["left"]["pose"]
        self.assertAlmostEqual(new[0],old[0]+1,delta=.06)
        for a,b in zip(old[1:],new[1:]): self.assertAlmostEqual(a,b,delta=.06)
        absolute="nero_ctrl_move_p.py --arm left --xyz-mm {} {} {} --rpy-deg {} {} {} --percent 2"
        self.command(absolute.format(*old))
        self.panel.execute()
        self.assertAlmostEqual(self.panel.arms["left"]["pose"][0],old[0],delta=.06)

    def test_singularity_and_recovery(self):
        self.assertEqual(api.rank("left",[0]*7),4)
        self.command("nero_ctrl_go_zero.py --arm left --percent 1")
        self.panel.execute()
        self.assertTrue(self.panel.arms["left"]["singular"])
        with self.assertRaises(ValueError):self.command(POSITION)
        self.command(JOINT)
        self.command("nero_ctrl_go_initial.py --arm left --from-zero --percent 1")
        self.panel.execute()
        self.assertEqual(self.panel.arms["left"]["q"],[0,2,2,2,2,0,0])
        self.assertEqual(self.panel.arms["left"]["rank"],6)

    def test_trial_and_default_speed(self):
        a=api.NeroArm("left",percent=1)
        a.set_speed_percent(23,persist=True)
        self.assertEqual(op.load_speed("left"),23)
        with self.assertRaises(ValueError):a.set_speed_percent(101)
        start=self.panel.arms["left"]["q"][0]
        trial=self.command(JOINT+" --trial-only")["preview"]
        self.assertAlmostEqual(trial["q"][0]-start,.03)
        self.assertTrue(trial["trial"])

    def test_rehearsal_cannot_switch_live(self):
        with self.assertRaises(ValueError):self.panel.handle({"kind":"mode","mode":"live"})

    def test_preview_cleared_by_mode(self):
        self.panel=Console(allow_live=True)
        self.command(JOINT)
        self.panel.handle({"kind":"mode","mode":"live"})
        self.assertFalse(self.panel.arms)
        with self.assertRaises(ValueError): self.panel.execute()
        with self.assertRaises(ValueError): self.command(JOINT)

    def test_mocked_read_and_failed_operation_invalidate_snapshot(self):
        self.panel=Console(allow_live=True)
        self.panel.handle({"kind":"mode","mode":"live"})
        v=dict(q_deg=[0,2,2,2,2,0,0],enable=[1]*7,status_hex="0100010000000000",
               velocity_rad_s=[0]*7,version=None,usb_binding=op.USBLayout.ORIGINAL.key)
        with patch.object(op,"read_one",return_value=v):
            self.command("nero_read_status.py --arm left")
        self.command(JOINT)
        with patch.object(op,"runtime"),patch.object(op,"operator",side_effect=ValueError("模拟中断")) as mock:
            with self.assertRaises(ValueError): self.panel.execute()
            self.assertEqual(mock.call_args.kwargs["expected_origin"],(0,2000,2000,2000,2000,0,0))
        self.assertFalse(self.panel.arms)
        with self.assertRaises(ValueError): self.panel.execute()

    def test_model(self):
        q=[tuple(a["q"]) for a in self.panel.arms.values()]
        images={picture(*q,v) for v in ("iso","front","top")}
        self.assertEqual(len(images),3)
        self.assertTrue(all(x.startswith(b"\x89PNG") for x in images))

    def test_registered_layout(self):
        ports=op.devices.registered()
        found={p["serial"]:p["verified_rx_location"] for p in ports.values()}
        with patch.object(op.devices,"scan",return_value=found):
            self.assertEqual(op.layout()["right"]["location"],"71200000")
            found[ports["left"]["serial"]]="71200000"
            with self.assertRaises(ValueError):op.layout()

    def test_native_memory_only(self):
        native=op.build
        def memory(folder,side,phase,*,fixture,**opts):
            from tests.memory_clock import use_clock
            path,name=native(folder,side,phase,fixture=True,fixture_time=True,**opts)
            use_clock(self,path,name)
            self.assertIn("fixture",name)
            self.assertIn("_fixture.dylib",path.name)
            return path,name
        with (patch.object(op,"build",side_effect=memory),
              patch.object(op,"foreground",return_value=True),
              patch.object(op.devices,"scan",return_value={sn:op.USBLayout.ORIGINAL.paths[role] for role,sn in op.SERIALS.items()})):
            for side in op.ARM:
                a=api.NeroArm(side,percent=1)
                for fn in (a.enable,a.go_zero,a.disable):
                    r=fn()
                    self.assertTrue(r["closed"])
                    self.assertEqual(r["transaction"]["version_reply"],op.ARM[side].REPLY.hex())
                    self.assertIn(r["outcome"],["feedback_observed","zero_observed","disabled_observed"])

    def test_documented_commands(self):
        names={**SCRIPTS,"nero_set_speed.py":"speed"}
        lines=re.findall(r"^python3 实机/(nero_\w+\.py)(.*)$",(ROOT/"docs/命令集.md").read_text(),re.M)
        self.assertEqual(set(names),{name for name,_ in lines})
        with (patch.object(op,"foreground",return_value=True),patch.object(op,"read_one"),
              patch.object(op,"read_pair"),patch.object(op,"operator")):
            for filename,flags in lines:
                action=names[filename]
                self.assertIn(f'main("{action}")',(ROOT/"实机"/filename).read_text())
                with self.subTest(program=filename,args=flags):
                    self.assertEqual(op.main(action,shlex.split(flags)),0)
