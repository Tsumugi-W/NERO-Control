"""Install a built wheel in a temporary directory and verify offline SDK paths."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

wheel = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as temp:
    dest = Path(temp) / "sdk"
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--no-index",
         "--no-compile", "--target", str(dest), str(wheel)],
        check=True,
        cwd=temp,
    )
    env = {**os.environ, "PYTHONPATH": str(dest), "PYTHONNOUSERSITE": "1"}
    subprocess.run(
        [
            sys.executable, "-B", "-c",
            """
import nero_control as sdk
assert sdk.rank("left", [0]*7) == 4
assert sdk.rank("right", [0, 2, 2, 2, 2, 0, 0]) == 6
sim = sdk.rehearsal()
before = sim.arms["left"]["q"][0]
sim.prepare("left", "nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent 10")
sim.execute()
assert abs(sim.arms["left"]["q"][0] - before - 1.0) < 1e-6
print("SDK WHEEL PASS", sdk.__version__)
""",
        ],
        check=True,
        cwd=temp,
        env=env,
    )
    subprocess.run(
        [str(dest / "bin/nero-control"), "initial", "--arm", "left", "--preview"],
        check=True,
        cwd=temp,
        env=env,
    )
