"""Bounded RGB-D frame reader for the dedicated SSH camera channel."""
import re


def wrist_bindings(data):
    """Both identities must be unique. Never infer a side from stream order."""
    if not isinstance(data, dict):
        return {}
    pair = {side: data.get(side) for side in ("left", "right")}
    if not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", s)
               for s in pair.values()) or pair["left"] == pair["right"]:
        return {}
    return pair


def frames(source):
    while True:
        line = source.readline(512)
        if not line:
            return
        fields = line.decode("ascii").strip().split()
        if len(fields) != 12 or fields[0] != "DC1" or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", fields[1]):
            raise ValueError("相机数据头错误")
        rgb, preview, raw, nrgb, nz, valid, good, tc, tz = map(int, fields[2:11])
        if not (0 < rgb <= 2000000 and 0 < preview <= 2000000 and 0 <= raw <= 2000000):
            raise ValueError("相机数据长度错误")
        data = source.read(rgb + preview + raw)
        if len(data) != rgb + preview + raw:
            raise EOFError("相机数据被截断")
        if data[:2] != b"\xff\xd8" or data[rgb:rgb+2] != b"\xff\xd8":
            raise ValueError("彩色或深度预览不是 JPEG")
        yield dict(serial=fields[1], rgb_frames=nrgb, depth_frames=nz, valid=valid, good=good,
                   color_time=tc, depth_time=tz, scale_mm=float(fields[-1]),
                   color=data[:rgb], depth=data[rgb:rgb+preview], raw=data[rgb+preview:])
