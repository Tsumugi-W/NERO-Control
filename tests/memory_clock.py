"""Keep the fake transport and its Python caller on one synthetic clock."""
import ctypes
from unittest.mock import patch

def use_clock(case,path,name):
    from gsusb.left_bridge import _BoundPort
    if not path.name.endswith("_fixture.dylib") or "fixture" not in name:
        raise AssertionError("memory-only test")
    clock=ctypes.CDLL(str(path)).fixture_monotonic
    clock.argtypes=[]
    clock.restype=ctypes.c_double
    case.enterContext(patch.object(_BoundPort,"now",staticmethod(clock)))
