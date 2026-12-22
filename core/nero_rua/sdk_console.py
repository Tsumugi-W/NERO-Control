import math
from .nero_sdk import decode


def live_row(role,arm):
    group=arm.get("sdk_group")
    if not group:
        return None
    row=decode(role,{int(k):bytes.fromhex(v) for k,v in group["frames"].items()})
    if row["status"]!=arm["status"]["raw"] or row["q_deg"]!=[round(math.degrees(x),3) for x in arm["q_rad"]]:
        raise ValueError("SDK 与本地角度或状态不一致")
    return dict(row,age_ms=math.ceil(group["age_ms"]))
