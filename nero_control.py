"""Public Python SDK and CLI entry point for NERO Control."""
from __future__ import annotations

from pathlib import Path
import sys

_CORE = Path(__file__).resolve().parent / "core"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

if __package__:
    from .console.controller import Console, SCRIPTS
else:
    from console.controller import Console, SCRIPTS

from gsusb.devices import load_config, save_config, scan
from nero.arm import DualArm, NeroArm
from nero.protocol import PARK_DEG, READY_DEG
from nero.cli import ACTIONS, main as cli_main, status
from nero.kinematics import BOUNDS, INITIAL_DEG, ZERO_DEG, fk_deg, jacobian_rank, solve_ik
from nero.version import __version__

__all__ = [
    "NeroArm",
    "DualArm",
    "Console",
    "BOUNDS",
    "INITIAL_DEG",
    "PARK_DEG",
    "READY_DEG",
    "ZERO_DEG",
    "scan",
    "load_config",
    "save_config",
    "status",
    "rank",
    "fk_deg",
    "solve_ik",
    "rehearsal",
]


def rank(side: str, angles_deg) -> int:
    """Numerical rank (0–6) of the NERO flange geometric Jacobian."""
    if side not in ("left", "right"):
        raise ValueError("侧别须为 left 或 right")
    return jacobian_rank(angles_deg)


def rehearsal() -> Console:
    """Return an offline rehearsal console (in-memory model, no USB)."""
    return Console(allow_live=False)


def main() -> int:
    """CLI entry point supporting both short subcommands and legacy script aliases."""
    commands = {name.removesuffix(".py"): action for name, action in SCRIPTS.items()}
    commands["nero_set_speed"] = "speed"
    for action in ACTIONS:
        commands[action] = action
    if len(sys.argv) == 1 or sys.argv[1] in ("-h", "--help"):
        print("nero-control <命令> [参数]   用 nero-control <命令> --help 查看参数")
        for action, desc in ACTIONS.items():
            print(f"  {action:12s} {desc}")
        return 0
    cmd = sys.argv[1]
    if cmd not in commands:
        print(f"不支持命令 {cmd!r}，请运行 nero-control --help 查看列表", file=sys.stderr)
        return 2
    return cli_main(commands[cmd], sys.argv[2:])


if __name__ == "__main__":
    raise SystemExit(main())
