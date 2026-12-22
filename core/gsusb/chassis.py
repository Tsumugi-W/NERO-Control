"""Base has a separate CAN protocol. No arm fallback."""
class ChassisFeedback:
    def ingest_frame(self, ident, data, stamp):
        # The channel logger owns all raw frames, including extended IDs.
        pass

    def observe(self, now):
        return {"available": False, "velocity": None, "fault": None,
                "reason": "未核实底盘型号、接线和反馈协议，仅保留原始帧"}
