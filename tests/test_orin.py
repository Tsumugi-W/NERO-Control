"""No SSH, device or hardware access. Only fixtures and in-memory buses."""
import io
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from console.controller import Console
from console.dc1 import frames, wrist_bindings
from console.orin import PanelSession, Preview
from console.orin_io import ArmBus, Chassis, Receiver, bindings, checked
from console.orin_server import OrinConsole
from gsusb.bus import MemoryBus, CanFrame
from nero.protocol import INITIAL_DEG, IDS_JOINT_CMD
from tests.test_arm import _inject_arm_state

PORTS = {"left": "left01", "right": "right02", "base": "base03"}


class OrinTests(unittest.TestCase):
    def test_operator_route_with_all_io_replaced_by_memory(self):
        from console.orin import OrinClient
        from nero.protocol import ID_GRIPPER_CMD, READY_DEG
        from tests.test_arm import PersistentArmTests
        create = PersistentArmTests()._make_simulated_bus
        left, ls = create(READY_DEG["left"])
        right, rs = create(READY_DEG["right"])
        server = OrinConsole(PORTS)
        self.addCleanup(server.close)
        client = OrinClient.__new__(OrinClient)
        client.proc = Mock()
        client.proc.stdin.write.side_effect = len
        client.ticket = client.preview = None
        client.wrists, client.camera_error = {}, ""
        client._receive = lambda timeout: server.exchange(json.loads(client.proc.stdin.write.call_args.args[0]))
        client.close = Mock()
        panel = PanelSession(Console(), factory=lambda:client)
        def send(kind, **kw):
            reply = panel.handle(dict(kind=kind, **kw))
            self.assertNotIn("error", reply, reply.get("error"))
            return reply
        with patch.object(server, "scan", return_value={}), patch("console.orin_server.ArmBus", side_effect=[left,right]):
            self.assertFalse(send("mode", mode="orin")["readOnly"])
            send("connect", side="all")
            self.assertFalse(left.sent or right.sent)
            send("power", side="left", enable=True)
            self.assertTrue(ls["enabled"])
            self.assertFalse(rs["enabled"])
            send("nudge_joint", target="left", joint=1, sign=1, step_deg=1, percent=5)
            self.assertAlmostEqual(ls["q"][0], READY_DEG["left"][0] + 1)
            self.assertFalse(right.sent)
            send("command", side="right", line="nero_gripper_ctrl.py --arm right open --force-n 1", direct=True)
            self.assertEqual(right.sent[-1].can_id, ID_GRIPPER_CMD)
            send("power", side="left", enable=False)
            self.assertFalse(ls["enabled"])

    def test_camera_identity_does_not_follow_usb_order(self):
        wrist = wrist_bindings({"left": "Left01", "right": "Right02"})
        preview = Preview.__new__(Preview)
        preview.lock = threading.Lock()
        preview.started = time.monotonic()
        preview.error = ""
        preview.recent = {sn: (preview.started, {"serial": sn})
                          for sn in ["Right02", "NotAssigned", "Left01"]}
        self.assertEqual(preview.snapshot(wrist)["frames"],
                         [{"serial": "Left01", "side": "left"}, {"serial": "Right02", "side": "right"}])
        preview.recent["Left01"] = (preview.started-3, {"serial": "Left01"})
        self.assertEqual(preview.snapshot(wrist)["frames"], [{"serial": "Right02", "side": "right"}])
        for bad in ({"left":"A","right":"A"}, {"left":"A"}, None, {"left":"a b","right":"B"}):
            self.assertFalse(preview.snapshot(wrist_bindings(bad))["frames"])
        preview.error = "closed"
        self.assertFalse(preview.snapshot(wrist)["frames"])

    def test_remote_handshake_binds_only_camera_and_never_arms(self):
        c = OrinConsole(PORTS)
        self.addCleanup(c.close)
        with tempfile.TemporaryDirectory() as directory, patch("console.orin_server.PORTS", Path(directory)/"ports.json"), \
                patch("console.orin_server.inventory", return_value={}), patch("console.orin_server.Chassis", side_effect=ValueError("no base")):
            p = Path(directory)/"wrists.json"
            for data in ("{", "{}", '{"left":"AAA","right":"BBB"}'):
                p.write_text(data)
                reply = c.exchange({"kind":"hello", "protocol":1})
                self.assertEqual(reply["connected"], [])
                self.assertEqual(reply["wrists"], {} if len(data) < 3 else json.loads(data))

    def test_role_guards(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"ports.json"
            p.write_text(json.dumps(dict(PORTS, left=PORTS["base"])))
            with self.assertRaises(ValueError):
                bindings(p)
        row = dict(up=True, iface="can2", state="ERROR-ACTIVE", bitrate=500000, listen=False)
        with self.assertRaises(ValueError):
            checked({"base": row}, "base")
        with self.assertRaises(ValueError):
            ArmBus(PORTS, "base", read_only=False)
        self.assertFalse(hasattr(Receiver, "send"))
        self.assertFalse(hasattr(Chassis, "send"))
        with self.assertRaises(ValueError):
            OrinConsole(PORTS).connect_arm("left", PORTS["right"])

    def test_read_only_guard(self):
        arm = ArmBus.__new__(ArmBus)
        arm.read_only = True
        with self.assertRaises(PermissionError):
            arm.send(123, b"")
        c = OrinConsole(PORTS, read_only=True)
        with patch.object(Console, "handle") as handle:
            for kind in ("power", "reset", "stop", "command", "bind_usb", "preset", "nudge_joint"):
                self.assertIn("error", c.exchange({"kind": kind}))
            handle.assert_not_called()

    def test_chassis_recorded_frames_and_expiry(self):
        mock = Chassis.__new__(Chassis)
        mock.error, mock.bus = "", Mock(iface="can2")
        ts = time.monotonic()
        mock.status = CanFrame(0x211, bytes.fromhex("0000010400000000"), timestamp=ts)
        mock.motion = CanFrame(0x221, struct.pack(">hhhh",100,-5,10,0), timestamp=ts)
        row = mock.snapshot()
        self.assertEqual((row["voltage"], row["vx"], row["omega"], row["vy"]), (26.0,.1,-.005,.01))
        mock.motion = CanFrame(0x221, bytes(8), timestamp=ts-3)
        self.assertNotIn("voltage", mock.snapshot())

    def test_only_explicit_selected_arm_receives_targets(self):
        c = OrinConsole(PORTS)
        self.addCleanup(c.close)
        buses = [MemoryBus(),MemoryBus()]
        for bus in buses:
            _inject_arm_state(bus, INITIAL_DEG)
        with patch("console.orin_server.ArmBus", side_effect=buses):
            result = c.exchange(dict(kind="connect", side="all"))
        self.assertEqual(result["connected"], ["left", "right"])
        self.assertFalse(any(b.sent for b in buses))
        move = dict(kind="nudge_joint", target="right", joint=1, sign=1, percent=5, step_deg=1)
        self.assertIn("error", c.exchange(move))
        self.assertFalse(any(b.sent for b in buses))
        token = c.exchange(dict(kind="poll"))["ticket"]
        req = dict(move, ticket=token)
        self.assertNotIn("error", c.exchange(req))
        self.assertFalse(buses[0].sent)
        self.assertTrue(any(f.can_id in IDS_JOINT_CMD for f in buses[1].sent))
        count = len(buses[1].sent)
        self.assertIn("error", c.exchange(req))
        self.assertEqual(count, len(buses[1].sent))
        c._live_arms["right"]._rx_error = "lost"
        result = c.exchange(dict(kind="poll"))
        self.assertIn("error", result)
        self.assertEqual(result["connected"], ["left"])
        self.assertFalse(c._undo_stack)

    def test_lost_remote_never_falls_back(self):
        remote = Mock()
        remote.call.side_effect = TimeoutError("lost")
        session = PanelSession(Console(), factory=lambda: remote)
        self.assertTrue(session.handle({"kind":"mode", "mode":"orin"})["lost"])
        with patch.object(session.local, "handle") as handle:
            r = session.handle(dict(kind="power", enable=True, side="left"))
            self.assertEqual(r["arms"], {})
            self.assertFalse(session.polling)
            handle.assert_not_called()
        remote.call.assert_called_once()
        self.assertFalse(session.handle(dict(kind="mode", mode="sim"))["live"])

    def test_ui_test_cannot_open_ssh(self):
        factory = Mock()
        panel = PanelSession(Console(allow_live=False), factory)
        self.assertIn("error", panel.handle(dict(kind="mode", mode="orin")))
        factory.assert_not_called()

    def test_colour_depth_stream(self):
        data = b"DC1 camera02 3 3 2 7 8 9 10 11 12 1.0\n\xff\xd8a\xff\xd8bzz"
        self.assertEqual([f["raw"] for f in frames(io.BytesIO(data*2))], [b"zz", b"zz"])
        with self.assertRaises(EOFError):
            list(frames(io.BytesIO(data[:-2])))
        with self.assertRaises(ValueError):
            list(frames(io.BytesIO(data.replace(b"camera02", b"../camera"))))
