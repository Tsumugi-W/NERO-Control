"""Create the SDK-only wheel with an explicit file list and no machine state."""
from pathlib import Path
import subprocess
import sys
import shutil
import tempfile

root = Path(__file__).resolve().parents[1]
out = root/"dist"
out.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    stage=Path(tmp)
    package=stage/"nero_control"
    package.mkdir()
    shutil.copyfile(root/"nero_control.py",package/"__init__.py")
    files=[root/"config/left-motion.json",root/"vendor/pyAgxArm-LICENSE",root/"vendor/GPL-3"]
    for tree in ("console","core","vendor/pyAgxArm"):
        for path in (root/tree).rglob("*"):
            if (path.is_file() and not {".cache","__pycache__"}.intersection(path.parts)
                    and path.name!=".DS_Store" and path.suffix not in (".so",".dylib",".pyc")):
                files.append(path)
    resources=[]
    for src in files:
        dst=package/src.relative_to(root)
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
        resources.append(dst.relative_to(package).as_posix())
    deps=[v for v in (root/"requirements.txt").read_text().splitlines() if v and not v.startswith("mujoco")]
    (stage/"setup.py").write_text("from setuptools import setup\nsetup(**"+repr(dict(
        name="nero-control",version="1.0.3",python_requires=">=3.13,<3.14",
        description="NERO dual-arm local operator SDK for macOS. No network service.",
        packages=["nero_control"],package_data={"nero_control":resources},
        install_requires=deps,entry_points={"console_scripts":["nero-control=nero_control:main"]},
        zip_safe=False))+")\n")
    subprocess.run([sys.executable,"-m","pip","wheel","--no-index","--no-deps",
                    "--no-build-isolation","--wheel-dir",str(out),"."],cwd=tmp,check=True)
