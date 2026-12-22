"""Public API for a local Mac operator. Import, rank and preview do not use USB."""
import sys
if __package__:
    from .console.controller import Console, Instance, measure, op, BOUNDS, check, SCRIPTS
else:
    from console.controller import Console, Instance, measure, op, BOUNDS, check, SCRIPTS
from gsusb.arm_targets import numbers

__version__ = '1.0.3'
NeroArm = op.NeroArm
status = op.status
__all__ = ["NeroArm", "status", "rank", "rehearsal"]


def rank(side, angles_deg):
    """Numerical rank (0–6) of the model flange Jacobian, not a controller flag."""
    angles = numbers(angles_deg, 7)
    check(all(lo <= q <= hi for q, (lo, hi) in zip(angles, BOUNDS)), "角度超出模型范围")
    return measure(Instance(side), angles)[1]


def rehearsal():
    """Return a fresh offline console which cannot switch to a hardware session."""
    return Console(allow_live=False)


def main():
    """CLI aliases map only to the same operator actions as the shipped scripts."""
    commands={name.removesuffix(".py"): action for name,action in SCRIPTS.items()}
    commands["nero_set_speed"]="speed"
    if len(sys.argv)==1 or sys.argv[1] in ("-h","--help"):
        print("nero-control <命令名> [参数]   用 <命令名> --help 查看参数")
        for name,action in commands.items():
            print(f"{name:40s} {op.ACTIONS[action]}")
        return 0
    if sys.argv[1] not in commands:
        print("不支持该命令，请用 nero-control --help 查看列表",file=sys.stderr)
        return 2
    return op.main(commands[sys.argv[1]],sys.argv[2:])


if __name__=="__main__":
    raise SystemExit(main())
