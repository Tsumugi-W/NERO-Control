"""Rebuild the Apple Silicon local operator app without attached devices."""
import os, subprocess, sys, platform, shutil, sysconfig, importlib.metadata as meta
from pathlib import Path

root=Path(__file__).resolve().parents[1]
os.chdir(root)
assert sys.version_info[:2]==(3,13) and platform.machine()=="arm64" and sys.platform=="darwin"
out=root/"build/compiled"
out.mkdir(parents=True,exist_ok=True)
def run(*args):
    subprocess.run(args,check=True)

run("/usr/bin/clang","-fobjc-arc","-O2","-framework","Cocoa","-framework","WebKit",
    "native/window.m","-o",out/"NERO Panel")
run("/usr/bin/clang","-fobjc-arc","-O2","-framework","Cocoa","-dynamiclib",
    "native/foreground.m","-o",out/"foreground.dylib")
run("/usr/bin/clang++","-O3","-std=c++17","-dynamiclib","core/nero_rua/raster.cpp","-o",out/"raster.dylib")
notice=out/"licenses"
notice.mkdir(exist_ok=True)
shutil.copyfile(Path(sysconfig.get_path("stdlib"))/"LICENSE.txt",notice/"Python.txt")
for package in ("mujoco","numpy","python-can","typing_extensions","wrapt","packaging","pyinstaller"):
    dist=meta.distribution(package)
    for item in dist.files:
        if ".dist-info/" in str(item) and item.name.lower().startswith(("copying","license","notice")):
            shutil.copyfile(dist.locate_file(item),notice/(package+"-"+item.name))
args=[sys.executable,"-m","PyInstaller","--noconfirm","--windowed","--onedir","--name","NERO Control",
      "--specpath","build","--icon",str(root/"native/NERO.icns"),"--osx-bundle-identifier","io.github.tsumugi-w.nerocontrol",
      "--target-architecture","arm64","--log-level","WARN"]
for folder in ("ui","models","vendor"):
    args+=["--add-data",f"{root/folder}:{folder}"]
args+=["--add-data",f"{root}/config/left-motion.json:config","--add-data",f"{notice}:licenses"]
for f in (root/"core").rglob("*"):
    if f.is_file() and f.suffix in {".h",".m",".py",".json"}:
        args+=["--add-data",str(f)+":"+str(f.parent.relative_to(root))]
for name in ("foreground.dylib","raster.dylib","NERO Panel"):
    args+=["--add-binary",f"{out/name}:native"]
for name in ("can","can.interfaces.virtual","typing_extensions","contextvars","selectors","fcntl",
             "uuid","secrets","pkgutil","inspect","asyncio","struct","queue","signal","weakref","dataclasses"):
    args+=["--hidden-import",name]
for name in ("OpenGL","glfw","tkinter","matplotlib","PyQt5","PyQt6","IPython","pandas","scipy"):
    args+=["--exclude-module",name]
args+=["--collect-binaries","mujoco",str(root/"studio.py")]
os.environ['PYINSTALLER_CONFIG_DIR']=str(root/"build/cache")
run(*args)
app=root/"dist/NERO Control.app"
import plistlib
plist=app/"Contents/Info.plist"
info=plistlib.loads(plist.read_bytes())
info.update(CFBundleShortVersionString="1.0.3",CFBundleVersion="103",LSUIElement=True,
            CFBundleName="NERO Control 1.0.3",CFBundleDisplayName="NERO Control 1.0.3")
plist.write_bytes(plistlib.dumps(info))
run("/usr/bin/codesign","--force","--sign","-",app)
run("/usr/bin/codesign","--verify","--deep","--strict",app)
print(app)
