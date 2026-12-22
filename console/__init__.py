"""Local NERO operator. Importing the package never opens a device."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"core"))
