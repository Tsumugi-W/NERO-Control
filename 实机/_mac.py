"""Shared entrypoint for 实机/nero_*.py scripts."""
from pathlib import Path
import sys

CORE = Path(__file__).resolve().parents[1] / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from nero.arm import DualArm, NeroArm
from nero.cli import main, status

__all__ = ["NeroArm", "DualArm", "main", "status"]
