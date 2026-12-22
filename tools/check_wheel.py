"""Install a built wheel in an empty temporary target and verify only offline paths."""
import os
import sys
import tempfile
import subprocess
from pathlib import Path

wheel=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as temp:
    dest=Path(temp)/"sdk"
    subprocess.run([sys.executable,"-m","pip","install","--no-deps","--no-index","--no-compile",
                    "--target",str(dest),str(wheel)],check=True,cwd=temp)
    env={**os.environ,"PYTHONPATH":str(dest),"PYTHONNOUSERSITE":"1"}
    subprocess.run([sys.executable,"-B","-c",'''
from pathlib import Path
import nero_control as sdk
assert Path(sdk.__file__).resolve().is_relative_to(Path.cwd()/"sdk")
assert sdk.rank("left",[0]*7)==4
assert sdk.rank("right",[0,2,2,2,2,0,0])==6
assert sdk.op.devices.INSTALLED
sim=sdk.rehearsal()
s=sim.arms["left"]["q"][0]
sim.prepare("left","nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent 1")
sim.execute()
assert abs(sim.arms["left"]["q"][0]-s-1)<1e-6
sdk.op.build(Path.cwd(),"right","move",fixture=True,percent=1)
print("SDK WHEEL PASS",sdk.__version__)
'''],check=True,cwd=temp,env=env)
    subprocess.run([str(dest/"bin/nero-control"),"nero_ctrl_go_initial","--arm","left","--preview"],
                   check=True,cwd=temp,env=env)
