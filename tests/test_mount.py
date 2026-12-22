"""Regression tests for the display-only mounting correction. No CAN or USB."""
import copy
from math import radians
import unittest
from unittest.mock import patch

import numpy as np
from console.controller import Console,op,snapshot
from console.model import EXAMPLE, LEFT_MOUNT_DEG, picture, pose_data

# Synthetic hanging poses, degrees. Not motion targets.
LEFT=(92.,90.,15.,2.,-3.,-18.,16.)
RIGHT=(-2.,93.,6.,9.,-30.,1.,20.)
OLDER=((90.,89.,-9.,-1.,.5,-22.,-10.),
       (-.5,93.,.3,6.,-23.,-15.,6.))


class MountTests(unittest.TestCase):
    def setUp(self):
        for obj,func in ((op.devices,"scan"),(op.monitor,"capture"),(op,"operator"),(op,"build"),
                         (op,"read_one"),(op,"status")):
            self.enterContext(patch.object(obj,func,side_effect=AssertionError("device operation forbidden")))

    def test_two_hanging_poses(self):
        self.assertEqual(LEFT_MOUNT_DEG,-90)
        for left,right in ((LEFT,RIGHT),OLDER):
            _,before=pose_data(left,right,False)
            _,after=pose_data(left,right,True)
            for side in ("left","right"):
                shoulder=after.body(side+"_link1").xpos
                elbow=after.body(side+"_link4").xpos
                wrist=after.body(side+"_link7").xpos
                tip=after.site(side+"_tcp").xpos
                self.assertTrue(shoulder[2]>elbow[2]>wrist[2]>tip[2])
                self.assertLess(elbow[2]-shoulder[2],-.300)
                self.assertLess(tip[2]-shoulder[2],-.680)
            self.assertGreater(before.site('left_tcp').xpos[2]-before.body('left_link1').xpos[2],-.1)

    def test_only_left_installation_rotates(self):
        for left,right in ((LEFT,RIGHT),OLDER,(EXAMPLE["left"],EXAMPLE["right"]),((0,)*7,(0,)*7)):
            a,x=pose_data(left,right,False)
            b,y=pose_data(left,right,True)
            self.assertIsNot(a,b)
            np.testing.assert_array_equal(x.qpos,y.qpos)
            for side,joints in (("left",left),("right",right)):
                for j,value in enumerate(joints,1):
                    self.assertEqual(y.joint(f"{side}_joint{j}").qpos[0],radians(value))
            changed=np.flatnonzero((a.body_quat!=b.body_quat).any(axis=1))
            self.assertEqual(changed.tolist(),[a.body('left_base_link').id])
            np.testing.assert_array_equal(a.body_pos,b.body_pos)
            # A -90 degree local Z turn is +90 degrees around world X at this shoulder.
            rot=np.array([[1,0,0],[0,0,-1],[0,1,0]],float)
            origin=x.body("left_base_link").xpos
            for i in range(a.nbody):
                if not a.body(i).name.startswith("left_"):
                    np.testing.assert_array_equal(y.xpos[i],x.xpos[i])
                    np.testing.assert_array_equal(y.xmat[i],x.xmat[i])
                else:
                    np.testing.assert_allclose(y.xpos[i]-origin,rot@(x.xpos[i]-origin),atol=1.e-10,rtol=0)
                    np.testing.assert_allclose(y.xmat[i].reshape(3,3),rot@x.xmat[i].reshape(3,3),atol=1.e-10,rtol=0)

    def test_motion_is_still_visible(self):
        altered=(LEFT[0]+5,)+LEFT[1:]
        _,a=pose_data(LEFT,RIGHT,True)
        _,b=pose_data(altered,RIGHT,True)
        travel=np.linalg.norm(a.site("left_tcp").xpos-b.site("left_tcp").xpos)
        self.assertGreater(travel,.04)
        np.testing.assert_array_equal(a.site("right_tcp").xpos,b.site("right_tcp").xpos)

    def test_restore_all_views_without_drift(self):
        for view in ("iso","front","top"):
            before=picture(LEFT,RIGHT,view,False)
            after=picture(LEFT,RIGHT,view,True)
            self.assertNotEqual(before,after)
            for i in range(12):
                self.assertEqual(picture(LEFT,RIGHT,view,bool(i%2)),after if i%2 else before)
            picture.cache_clear()
            self.assertEqual(picture(LEFT,RIGHT,view,False),before)

    def test_snapshot_and_target_unchanged_in_both_modes(self):
        for live in (False,True):
            c=Console(allow_live=live)
            self.assertFalse(c.mount_corrected)
            if live:
                c.handle(dict(kind="mode",mode="live"))
                for side,angles in (("left",LEFT),("right",RIGHT)):
                    c.hardware[side]=snapshot(side,angles,[1]*7,"0100010000000000",
                                              [0]*7,binding=op.USBLayout.DOCK.key)
            original=copy.deepcopy(c.arms)
            line="nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 0.1 --percent 1"
            before=c.prepare("left",line)
            for enabled in (True,True,False,True):
                c.handle(dict(kind="mount",enabled=enabled))
                self.assertIsNone(c.pending)
                with self.assertRaises(ValueError):c.execute()
                self.assertEqual(c.arms,original)
                self.assertEqual(c.mount_corrected,enabled)
                self.assertEqual(c.prepare("left",line),before)
            c.handle(dict(kind="view",view="top"))
            self.assertTrue(c.mount_corrected)
            c.handle(dict(kind="mode",mode="sim"))
            self.assertTrue(c.mount_corrected)

    def test_no_hardware_snapshot_on_toggle_without_read(self):
        c=Console(allow_live=True)
        c.handle(dict(kind="mode",mode="live"))
        c.handle(dict(kind="mount",enabled=True))
        self.assertEqual(c.hardware,{})
        self.assertFalse(c.pending)

    def test_no_custom_angle_no_extra_action(self):
        c=Console()
        for req in (dict(kind="mount"),dict(kind="mount",enabled=-90),
                    dict(kind="mount",enabled="true"),dict(kind="mount",enabled=True,line="move")):
            with self.assertRaises(ValueError):c.handle(req)
            self.assertFalse(c.mount_corrected)
