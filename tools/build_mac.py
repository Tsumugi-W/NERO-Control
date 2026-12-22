"""Rebuild the Apple Silicon macOS app bundle with precompiled native drivers."""
import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
assert platform.machine() == "arm64" and sys.platform == "darwin"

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

args = [
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
    "--name", "NERO Control", "--specpath", "build",
    "--icon", str(root / "native/NERO.icns"),
    "--osx-bundle-identifier", "io.github.tsumugi-w.nerocontrol",
    "--target-architecture", "arm64", "--log-level", "WARN",
]
for folder in ("ui", "models", "vendor/nero"):
    args += ["--add-data", f"{root / folder}:{folder}"]
args += ["--add-data", f"{root}/config/arms.json:config"]
for f in (root / "core").rglob("*.py"):
    args += ["--add-data", f"{f}:{f.parent.relative_to(root)}"]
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
    CFBundleShortVersionString="2.0.0",
    CFBundleVersion="200",
    LSUIElement=True,
    CFBundleName="NERO Control 2.0",
    CFBundleDisplayName="NERO Control 2.0",
)
plist.write_bytes(plistlib.dumps(info))
run("/usr/bin/codesign", "--force", "--sign", "-", app)
run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
print(app)
