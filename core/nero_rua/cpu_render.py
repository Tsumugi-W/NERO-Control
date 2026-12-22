"""Headless CAD preview of visual group 1, using MuJoCo's computed world poses.

No graphics context is needed. This CPU illustration uses perspective cameras
and studio lighting. It is not a substitute for measurements or a camera model.
The small rasterizer is built once with the system C++ compiler.
"""
import ctypes as ct
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import os
import platform
import struct
import subprocess
import sys
import zlib

import numpy as np


@lru_cache(maxsize=1)
def _raster():
    src = Path(__file__).resolve().with_name("raster.cpp")
    out = src.parent.parent / ".cache"
    if not getattr(sys, "frozen", False):
        out.mkdir(exist_ok=True)
        digest = sha256(src.read_bytes() + platform.machine().encode()).hexdigest()[:16]
        dest = out / ("raster-" + digest + (".dylib" if sys.platform == "darwin" else ".so"))
    if getattr(sys, "frozen", False):
        dest = Path(sys._MEIPASS)/"native/raster.dylib"
    elif not dest.is_file():
        tmp = dest.with_name(dest.name + f".{os.getpid()}.tmp")
        flags = ["-dynamiclib"] if sys.platform == "darwin" else ["-shared", "-fPIC"]
        subprocess.run(["/usr/bin/clang++", "-O3", "-std=c++17", *flags, str(src), "-o", str(tmp)], check=True)
        tmp.replace(dest)
    f = ct.CDLL(str(dest)).raster
    f.argtypes = [ct.c_int] * 4 + [ct.c_void_p] * 5 + [ct.c_float]
    f.restype = ct.c_int
    return f


def render(m, d, cam_name, width, height):
    """Return uint8 HxWx3 RGB. Call mj_forward or mj_step before rendering."""
    import mujoco as mj
    cam = m.camera(cam_name).id
    vertices, faces, colors = [], [], []
    offset = 0
    for i in np.flatnonzero((m.geom_group == 1) & (m.geom_type == mj.mjtGeom.mjGEOM_MESH)):
        k = int(m.geom_dataid[i])
        if k < 0 or m.geom_rgba[i, 3] <= 0:
            continue
        iv, it = int(m.mesh_vertadr[k]), int(m.mesh_faceadr[k])
        v = m.mesh_vert[iv:iv + m.mesh_vertnum[k]]
        t = m.mesh_face[it:it + m.mesh_facenum[k]]
        if not len(t):
            continue
        if t.min() < 0 or t.max() >= len(v):
            raise ValueError(f"mesh {k} face indices exceed mesh vertex count")
        vertices.append(v @ d.geom_xmat[i].reshape(3, 3).T + d.geom_xpos[i])
        faces.append(t + offset)
        colors.append(np.broadcast_to(m.geom_rgba[i, :3], (len(t), 3)))
        offset += len(v)
    if not vertices:
        raise ValueError("no visible group=1 mesh geoms")
    xyz = np.ascontiguousarray(np.concatenate(vertices), dtype=np.float32)
    tri = np.ascontiguousarray(np.concatenate(faces), dtype=np.int32)
    rgb = np.ascontiguousarray(np.concatenate(colors), dtype=np.float32)
    pose = np.r_[d.cam_xpos[cam], d.cam_xmat[cam].reshape(3, 3).T.ravel()].astype(np.float32)
    fov = float(m.cam_fovy[cam])
    w, h = int(width), int(height)
    if not (0 < w and 0 < h and w*h <= 12_000_000 and 0 < fov < 180):
        raise ValueError("check render size or vertical field of view")
    if not np.isfinite(xyz).all() or not np.isfinite(pose).all():
        raise ValueError("nonfinite camera or mesh pose")
    out = np.empty((h, w, 3), dtype=np.uint8)
    status = _raster()(w, h, len(xyz), len(tri), *(a.ctypes.data for a in (xyz, tri, rgb, pose, out)), fov)
    if status:
        raise RuntimeError("CPU rasterization failed")
    return out


def png(array):
    """Encode RGB to PNG with no GUI or image-library dependencies."""
    a = np.ascontiguousarray(array, dtype=np.uint8)
    if a.ndim != 3 or a.shape[2] != 3:
        raise ValueError("expected H x W x 3 RGB data")
    h, w, _ = a.shape
    def chunk(name, raw):
        return struct.pack(">I", len(raw)) + name + raw + struct.pack(">I", zlib.crc32(name + raw))
    head = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    scanlines = b"".join(b"\x00" + row.tobytes() for row in a)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) +
                  chunk(b"IDAT", zlib.compress(scanlines, 2)) + chunk(b"IEND", b""))
