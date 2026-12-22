"""Offline CAD visualisation. No I/O to a robot, no collision certification."""
from functools import lru_cache
from math import radians
import numpy as np
from . import ROOT
from nero_rua.cpu_render import render, png

EXAMPLE = {
    "left": (-3.55,44.24,-76.29,110.01,105.91,1.02,58.37),
    "right": (3.68,44.33,75.90,110.53,-106.64,0.07,58.29),
}

# Display-only estimate from the example hanging pose. This rotates
# the preview mount frame. Joint measurements and SDK coordinates stay raw.
LEFT_MOUNT_DEG = -90.0

@lru_cache(maxsize=2, typed=True)
def load(mount_corrected=False):
    import mujoco as mj
    m = mj.MjModel.from_xml_path(str(ROOT/"models/dual_nero.xml"))
    if type(mount_corrected) is not bool:
        raise ValueError("左肩显示修正仅支持开启或关闭")
    if mount_corrected:
        # Post-multiply the original mount by a rotation around its own +Z.
        # Two separately loaded models prevent cumulative drift when toggling.
        mount = m.body("left_base_link")
        offset = np.empty(4, dtype=float)
        mj.mju_axisAngle2Quat(offset, np.array([0., 0., 1.]), radians(LEFT_MOUNT_DEG))
        mj.mju_mulQuat(mount.quat, mount.quat.copy(), offset)
    for i in np.flatnonzero(m.geom_group == 1):
        body = m.body(m.geom_bodyid[i]).name
        link = m.mesh(m.geom_dataid[i]).name
        if link in ("link1","link4","link6"):
            color = (.18,.5,.99) if body.startswith("left") else (.08,.74,.67)
        elif link in ("mast", "wrist", "chassis", "link2", "link3", "link5"):
            color = (.79,.84,.92)
        elif link=="jaw":
            color = (.37,.46,.59)
        elif link=="pad":
            color = (.1,.14,.18)
        else:
            color = (.19,.24,.32)
        m.geom_rgba[i,:3] = color
    return m

def pose_data(left, right, mount_corrected=False):
    """Evaluate all 14 unmodified angles in the selected preview frame."""
    import mujoco as mj
    m=load(mount_corrected)
    d=mj.MjData(m)
    for side, q in (("left",left),("right",right)):
        for j,angle in enumerate(q,1):
            d.joint(f"{side}_joint{j}").qpos[0]=radians(angle)
        for jaw in ("positive","negative"):
            d.joint(f"{side}_{jaw}_slide").qpos[0]=.018
    mj.mj_forward(m,d)
    return m,d


@lru_cache(maxsize=8, typed=True)
def picture(left, right, view="iso", mount_corrected=False):
    m,d=pose_data(left, right, mount_corrected)
    cam=m.camera("overview").id
    eye=np.array({"iso":[-1.23,3.7,1.91],"front":[0,4,1.39],"top":[0,.29,4.6]}[view])
    center=np.array([0,.18,1.0])
    z=eye-center
    z/=np.linalg.norm(z)
    x=np.cross([0,0,1],z)
    x/=np.linalg.norm(x)
    y=np.cross(z,x)
    d.cam_xpos[cam]=eye
    d.cam_xmat[cam]=np.column_stack([x,y,z]).ravel()
    m.cam_fovy[cam]=18 if view!="top" else 22
    return png(render(m,d,"overview",1200,652))
