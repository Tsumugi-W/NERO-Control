"""Near-zero commissioning candidate. NOT calibration, homing or fault recovery."""
import numpy as np
from .arm_targets import Instance, matrix

INITIAL_DEG = (0, 2, 2, 2, 2, 0, 0)
INITIAL_MDEG = tuple(v*1000 for v in INITIAL_DEG)


def measure(unit, q_deg):
    """Flange position and geometric Jacobian rank, angles in degrees."""
    def transform(q):
        return matrix(unit.arm.fk(q.tolist()))
    q=np.deg2rad(q_deg)
    t=transform(q)
    h=1e-5
    columns=[]
    for step in h*np.eye(7):
        dt=(transform(q+step)-transform(q-step))/(2*h)
        omega=dt[:3,:3]@t[:3,:3].T
        columns.append(np.r_[dt[:3,3],omega[2,1],omega[0,2],omega[1,0]])
    rank=int(np.linalg.matrix_rank(np.array(columns).T,tol=1e-7))
    return t[:3,3],rank


def compare(side):
    """Local model only. Geometric Jacobian of the arm flange in base axes."""
    unit=Instance(side)
    p0,_=measure(unit, (0,)*7)
    result=[]
    for q in ((0,)*7,(5,0,0,0,0,0,0),(0,1,1,1,1,0,0),INITIAL_DEG,(0,5,5,5,5,0,0)):
        pos,rank=measure(unit, q)
        result.append((q,rank,float(np.linalg.norm(pos-p0)*1000)))
    if unit.trace.packets:
        raise RuntimeError("离线正运动学不应产生任何控制请求")
    return result
