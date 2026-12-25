"""Rebuild the Apple Silicon macOS app bundle with precompiled native drivers."""
import os
from importlib import metadata
import platform
import plistlib
import runpy
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
assert platform.machine() == "arm64" and sys.platform == "darwin"
version = runpy.run_path(str(root / "core/nero/version.py"))["__version__"]

out = root / "build/compiled"
out.mkdir(parents=True, exist_ok=True)


def run(*args):
    subprocess.run(args, check=True)


run("/usr/bin/clang", "-fobjc-arc", "-O2", "-framework", "Cocoa", "-framework", "WebKit",
    "native/window.m", "-o", out / "NERO Panel")
run("/usr/bin/clang", "-Wall", "-Wextra", "-Werror", "-O2", "-fobjc-arc", "-fvisibility=hidden",
    "-dynamiclib", "-framework", "IOKit", "-framework", "Foundation", "-framework", "IOUSBHost",
    "core/gsusb/gsusb_mac.m", "-o", out / "gsusb_mac.dylib")
run("/usr/bin/clang++", "-O3", "-std=c++17", "-dynamiclib",
    "core/nero_rua/raster.cpp", "-o", out / "raster.dylib")

licenses = out / "licenses"
licenses.mkdir(exist_ok=True)
shutil.copyfile("LICENSE", licenses / "NERO-Control.txt")
shutil.copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", licenses / "Python.txt")
for package in ("mujoco", "mujoco-core", "numpy", "typing_extensions", "pyinstaller"):
    try:
        dist = metadata.distribution(package)
    except metadata.PackageNotFoundError:
        continue
    for path in dist.files or ():
        if ".dist-info/" in str(path) and path.name.lower().startswith(("license", "notice", "copying")):
            shutil.copyfile(dist.locate_file(path), licenses / (package + "-" + path.name))

args = [
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
    "--name", "NERO Control", "--specpath", "build",
    "--icon", str(root / "native/NERO.icns"),
    "--osx-bundle-identifier", "io.github.tsumugi-w.nerocontrol",
    "--target-architecture", "arm64", "--log-level", "WARN", "--paths", str(root / "core"),
]
for folder in ("ui", "models", "vendor/nero"):
    args += ["--add-data", f"{root / folder}:{folder}"]
# Keep local USB serials and user poses out of the distributed application.
args += ["--add-data", f"{licenses}:licenses"]
for name in ("gsusb_mac.dylib", "raster.dylib", "NERO Panel"):
    args += ["--add-binary", f"{out / name}:native"]
for name in ("OpenGL", "glfw", "tkinter", "matplotlib", "PyQt5", "PyQt6", "IPython", "pandas", "scipy"):
    args += ["--exclude-module", name]
args += ["--collect-binaries", "mujoco", str(root / "studio.py")]

os.environ["PYINSTALLER_CONFIG_DIR"] = str(root / "build/cache")
run(*args)

app = root / "dist/NERO Control.app"
plist = app / "Contents/Info.plist"
info = plistlib.loads(plist.read_bytes())
info.update(
    CFBundleShortVersionString=version,
    CFBundleVersion=version,
    LSUIElement=True,
    CFBundleName="NERO Control",
    CFBundleDisplayName=f"NERO Control {version}",
)
plist.write_bytes(plistlib.dumps(info))
run("/usr/bin/codesign", "--force", "--sign", "-", app)
run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
archive = app.parent / f"NERO-Control-{version}-macOS-arm64.zip"
run("/usr/bin/ditto", "-c", "-k", "--norsrc", "--keepParent", app, archive)
print(archive)
