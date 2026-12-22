"""Use the project's pinned SDK and native Mac USB transport."""
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(PROJECT))

from diagnostics.operator_sdk import NeroArm, main, status
