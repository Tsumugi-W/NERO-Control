"""In-memory tests only. Replace all enumeration, collection, USB and CAN paths."""
import contextlib
import io
import itertools
import json
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from console.controller import Console, op
from gsusb import devices, monitor, telemetry
from gsusb.usb_profiles import USBLayout, SERIALS
from gsusb.left_bridge import _scoped_visit
from nero_rua.feedback import PARTS, HIGH, LOW, read_live

ORIGINAL = {"DEAD00000000000000000001":"71100000",
            "DEAD00000000000000000002":"71200000",
            "DEAD00000000000000000003":"71300000"}
DOCK = {"DEAD00000000000000000001":"72100000",
        "DEAD00000000000000000002":"72200000",
        "DEAD00000000000000000003":"72300000"}
LAYOUTS = [(ORIGINAL, USBLayout.ORIGINAL), (DOCK, USBLayout.DOCK)]
READ = dict(kind="command",side="left",line="nero_read_status.py")
JOINT = dict(kind="command",side="left",line="nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 0.1 --percent 1")


def summary(ports, *, complete=True):
    """Decode synthetic packets through the real telemetry and vendor parsers."""
    channels = {}
    now,wall=time.monotonic(),time.time()
    for role in ("left","right"):
        ch=telemetry.Channel(ports[role],warmup=.5)
        channels[role]=ch
        ch.line("START requested NORMAL_ACK_RX",now,wall)
        ch.line(f'BEGIN {now-1} {ports[role]["location"]} 1000000',now,wall)
        joints=struct.pack(">7i4x",1000 if role=="left" else -1000,2000,2000,2000,2000,0,0)
        frames={0x2A1:bytes.fromhex("0100010000000000")}
        frames.update({i:joints[v*8:v*8+8] for v,i in enumerate(PARTS)})
        frames.update({i:bytes(8) for i in HIGH})
        frames.update({i:bytes.fromhex("00ef000000400000") for i in LOW})
        for k,v in frames.items():
            raw=struct.pack("<IIBBBB8s",0xffffffff,k,8,0,0,0,v)
            ch.line(f"RX {now-.005} {raw.hex()}",now,wall)
        if complete:
            ch.line(f"END {now} packets={len(frames)}", now,wall)
            ch.line("STOP accepted",now,wall)
    return dict(telemetry.build_snapshot(channels,"fake",now,wall),link_mode="normal_ack_rx")


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(op,"foreground",return_value=True))
        self.enterContext(patch.object(op,"LIVE",self.tmp/"run/real.json"))
        self.enterContext(patch.object(monitor,"LIVE",op.LIVE))
        self.enterContext(patch.object(devices,"LOGS",self.tmp/"logs"))
        self.enterContext(patch.object(monitor,"LOGS",devices.LOGS))
        self.scan=self.enterContext(patch.object(devices,"scan",side_effect=AssertionError("no USB enumeration")))
        self.build=self.enterContext(patch.object(op,"build",side_effect=AssertionError("no live build")))
        self.probe=self.enterContext(patch.object(monitor,"build",side_effect=AssertionError("no live probe")))
        self.capture=self.enterContext(patch.object(monitor,"collect",side_effect=AssertionError("no CAN")))
        self.gui=Console(allow_live=True)
        self.gui.handle(dict(kind="mode",mode="live"))

    def use(self,rows):
        self.scan.side_effect=None
        self.scan.return_value=rows

    def test_whole_layouts_all_permutations(self):
        for rows,expected in LAYOUTS:
            for order in itertools.permutations(rows):
                self.use({sn:rows[sn] for sn in order})
                self.assertIs(devices.active_profile(op.layout()),expected)
                result=self.gui.handle(dict(kind="usb"))["usb"]
                self.assertEqual(result["label"],expected.label)
                self.assertEqual([p["path"] for p in result["ports"]],list(rows.values()))
                self.assertEqual([p["serial"] for p in result["ports"]],list(rows))
                self.assertFalse(self.gui.hardware)
        self.probe.assert_not_called()
        self.capture.assert_not_called()
        self.build.assert_not_called()

    def test_offline_never_enumerates(self):
        self.gui.handle(dict(kind="mode",mode="sim"))
        with self.assertRaises(ValueError):self.gui.handle(dict(kind="usb"))
        self.gui.handle(READ)
        self.scan.assert_not_called()

    def test_incomplete_mixed_and_swapped(self):
        # Product of both layouts, missing, and historical ports for every role.
        old=["70100000","70200000","70300000"]
        accepted=[]
        for a in itertools.product(*[(*pair,o,None) for pair,o in zip(zip(ORIGINAL.values(),DOCK.values()),old)]):
            mapping={sn:port for sn,port in zip(ORIGINAL,a) if port}
            self.use(mapping)
            try:op.layout()
            except ValueError:pass
            else:accepted.append(mapping)
        self.assertEqual(accepted,[ORIGINAL,DOCK])
        for rows,_ in LAYOUTS:
            for order in itertools.permutations(rows.values()):
                bad=dict(zip(rows,order))
                if bad==rows:continue
                self.use(bad)
                with self.assertRaises(ValueError):op.layout()
            for sn in rows:
                bad=rows.copy()
                bad[sn[:8]+"F"*16]=bad.pop(sn)
                self.use(bad)
                with self.assertRaises(ValueError):self.gui.handle(READ)
        self.capture.assert_not_called()

    def test_tampered_config_and_rate(self):
        raw=json.loads(devices.CONFIG.read_text())
        for field,value in [("bitrate",500000),("dock_location","72200000"),
                            ("role","right"),("verified_rx_location","72100000")]:
            copy=json.loads(json.dumps(raw))
            copy[next(iter(DOCK))][field]=value
            p=self.tmp/"bad.json"
            p.write_text(json.dumps(copy))
            with self.assertRaises(ValueError):devices.registered(p)
        self.use(DOCK)
        for key,value in (("usb","missing"),("location","71100000"),("binding",USBLayout.ORIGINAL.key)):
            ports=op.layout()
            ports["left"][key]=value
            with self.assertRaises(ValueError):devices.active_profile(ports)

    def mock_pair(self):
        self.probe.side_effect=None
        self.capture.side_effect=lambda _p,ports,*args,**kwargs:summary(ports)
        return self.gui.handle(READ)

    def test_pair_two_layouts_and_feedback(self):
        for rows,usb in LAYOUTS:
            self.use(rows)
            self.assertIn(usb.label,self.mock_pair()["message"])
            self.assertIs(self.probe.call_args.kwargs["usb"],usb)
            self.assertEqual(set(self.capture.call_args.args[1]),{"left","right"})
            for side,q in [("left",1.),("right",-1.)]:
                snap=self.gui.arms[side]
                self.assertEqual(snap["q"][0],q)
                self.assertEqual(snap["usb_location"],rows[SERIALS[side]])
                self.assertEqual(snap["bits"],[1]*7)
            ports=op.layout()
            frame=summary(ports,complete=False)
            f=self.tmp/"mock.json"
            f.write_text(json.dumps(frame))
            self.assertTrue(read_live(f)["available"])
            other=USBLayout.DOCK if usb is USBLayout.ORIGINAL else USBLayout.ORIGINAL
            for key in ("arms","channels"):
                frame[key]["left"]["location"]=other.paths["left"]
            f.write_text(json.dumps(frame))
            self.assertFalse(read_live(f)["available"])
            invalid=summary(ports)
            invalid["arms"]["right"]["location"]=other.paths["right"]
            with self.assertRaises(ValueError):op.pair_rows(invalid,usb)
            invalid=summary(ports)
            invalid["channels"]["left"]["stop_accepted"]=False
            with self.assertRaises(ValueError):op.pair_rows(invalid,usb)
            invalid=summary(ports)
            invalid["arms"]["left"]["joint_age_ms"]=800
            with self.assertRaises(ValueError):op.pair_rows(invalid,usb)

    def test_hotplug_before_collection(self):
        for stream in ([DOCK,ORIGINAL],[DOCK,DOCK,ORIGINAL],[DOCK,DOCK,{}]):
            self.scan.side_effect=stream
            self.probe.side_effect=None
            with self.assertRaises((RuntimeError,ValueError)):self.gui.handle(READ)
            self.capture.assert_not_called()
            self.assertFalse(self.gui.arms)

    def test_changed_after_preview_consumes_target(self):
        self.use(ORIGINAL)
        self.mock_pair()
        self.gui.handle(JOINT)
        self.use(DOCK)
        with self.assertRaisesRegex(ValueError,"布局已变化"):self.gui.execute()
        self.assertFalse(self.gui.arms)
        self.assertIsNone(self.gui.pending)
        self.build.assert_not_called()

    def test_missing_after_preview_clears_both(self):
        self.use(DOCK)
        self.mock_pair()
        self.gui.handle(JOINT)
        self.use({})
        with self.assertRaises(ValueError):self.gui.handle(dict(kind="usb"))
        self.assertFalse(self.gui.arms)
        self.assertIsNone(self.gui.pending)
        self.build.assert_not_called()

    def test_reject_wrong_port_before_callback(self):
        for _,usb in LAYOUTS:
            for role in ("left","right","base"):
                for loc in set(ORIGINAL.values())|set(DOCK.values()):
                    if role!="base" and loc==usb.paths[role]:continue
                    with self.assertRaises(ValueError):
                        _scoped_visit(None,loc,None,None,role=role,usb=usb)

    def memory_builds(self):
        # No live dylib is ever invoked in this test. Only native fake pipes are callable.
        native=_fixture_compiler
        def fixture_build(folder,side,phase,*,fixture,**kwargs):
            self.assertIsInstance(kwargs.get("usb"),USBLayout)
            if phase in ("meter","move","trial"):
                kwargs["seed"]=(2000,2000,2000,2000,2000,0,0)
            from tests.memory_clock import use_clock
            path,name=native(folder,side,phase,fixture=True,fixture_time=True,**kwargs)
            use_clock(self,path,name)
            self.assertTrue(path.name.endswith("_fixture.dylib") and "fixture" in name)
            return path,name
        self.build.side_effect=fixture_build

    def test_native_arm_reads_and_firmware(self):
        self.memory_builds()
        for rows,usb in LAYOUTS:
            self.use(rows)
            for side in op.ARM:
                for action in ("read","firmware"):
                    with self.subTest(usb=usb,side=side,action=action):
                        d=op.read_one(side,action)
                        self.assertEqual(d["usb_binding"],usb.key)
                        self.assertEqual(d["serial"],SERIALS[side])
                        self.assertEqual(d["tx"],int(action=="firmware"))
                        self.assertEqual(d["version"],"1.22" if action=="firmware" else None)
                        self.assertEqual(len(d["q_deg"]),7)
                        self.assertTrue(self.build.call_args.kwargs["usb"] is usb)

    def test_native_dock_in_memory(self):
        self.memory_builds()
        self.use(DOCK)
        for side in op.ARM:
            arm=op.NeroArm(side,percent=1)
            for action in (arm.enable,arm.disable,lambda:arm.move_joint(1,.1,relative=True),
                           lambda:arm.move_joint(1,.1,relative=True,trial_only=True)):
                with self.subTest(side=side,action=action):
                    result=action()
                    self.assertTrue(result["closed"])
                    self.assertEqual(result["device"]["binding"],USBLayout.DOCK.key)
                    self.assertEqual(result["device"]["location"],DOCK[SERIALS[side]])
                    self.assertEqual(result["transaction"]["version_reply"],op.ARM[side].REPLY.hex())
                    self.assertIn(result["outcome"],("feedback_observed","disabled_observed",
                                                  "target_observed","trial_stationary"))

    def test_changed_during_build_never_enters_native(self):
        self.memory_builds()
        with patch.object(op,"_scoped_visit",side_effect=AssertionError("no visit")) as visit:
            self.scan.side_effect=[DOCK, ORIGINAL]
            with self.assertRaisesRegex(ValueError,"设备或前台"):
                op.read_one("left","read")
            self.scan.side_effect=[DOCK, ORIGINAL]
            with self.assertRaisesRegex(ValueError,"设备变化"):
                op.NeroArm("right",percent=1).go_zero()
            visit.assert_not_called()

    def test_no_unknown_compile_profile(self):
        for cfg in (None,"72100000",True):
            with self.assertRaises(ValueError):_fixture_compiler(self.tmp,"left","status",fixture=False,usb=cfg)
            with self.assertRaises(ValueError):_probe_compiler(self.tmp/"invalid",ack_rx=True,usb=cfg)

    def test_nested_ioreg_text_serial_match_and_duplicates(self):
        # Recreate the nested registry from the Mac diagnostic with unrelated hubs.
        from unittest.mock import patch
        lines=["+-o Root", "    +-o USB2.1 Hub@7f000000", '        "idVendor" = 1507',
               '        "idProduct" = 1552', "      +-o USB2.0 HUB@7f010000"]
        for serial,path in reversed(DOCK.items()):
            lines.extend([f"        +-o candleLight USB to CAN adapter@{path}  <class IOUSBHostDevice>",
                          '          "idVendor" = 7504', '          "idProduct" = 24687',
                          f'          "USB Serial Number" = "{serial}"',
                          f'          "locationID" = {int(path,16)}'])
        with patch.object(devices.subprocess,"check_output",return_value="\n".join(lines)) as fixture:
            self.assertEqual(_read_test_registry(),DOCK)
            fixture.return_value="\n".join(lines + lines[-5:])
            with self.assertRaisesRegex(ValueError,"重复序列号"):_read_test_registry()

    def test_hotplug_at_second_phase_aborts(self):
        self.memory_builds()
        self.scan.side_effect=[DOCK,DOCK,ORIGINAL]
        with self.assertRaisesRegex(ValueError,"设备变化"):
            op.NeroArm("left",percent=1).move_joint(1,.1,relative=True)
        self.assertEqual(len(list(devices.LOGS.glob("SDK-*-meter-*.json"))),1)
        self.assertFalse(list(devices.LOGS.glob("SDK-*-move-*.json")))

# References saved before setUp replaces the live paths.
_fixture_compiler=op.build
_probe_compiler=monitor.build
_read_test_registry=devices.scan
