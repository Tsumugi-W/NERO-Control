"""Build the lightweight SDK wheel (requires only numpy at runtime)."""
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
version = runpy.run_path(str(root / "core/nero/version.py"))["__version__"]
out = root / "dist"
out.mkdir(exist_ok=True)

with tempfile.TemporaryDirectory() as tmp:
    stage = Path(tmp)
    package = stage / "nero_control"
    package.mkdir()
    shutil.copyfile(root / "nero_control.py", package / "__init__.py")
    # Installed SDK uses its own empty defaults until the operator binds a device.
    files = []
    for tree in ("console", "core"):
        for path in (root / tree).rglob("*"):
            if (
                path.is_file()
                and not {".cache", "__pycache__"}.intersection(path.parts)
                and path.name != ".DS_Store"
                and path.suffix not in (".so", ".dylib", ".pyc")
            ):
                files.append(path)
    resources = []
    for src in files:
        dst = package / src.relative_to(root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        resources.append(dst.relative_to(package).as_posix())

    (stage / "setup.py").write_text(
        "from setuptools import setup\nsetup(**"
        + repr(
            dict(
                name="nero-control",
                version=version,
                python_requires=">=3.10",
                description="Simplified AgileX NERO dual-arm SDK & CLI for macOS.",
                packages=["nero_control"],
                package_data={"nero_control": resources},
                install_requires=["numpy>=1.26"],
                entry_points={"console_scripts": ["nero-control=nero_control:main"]},
                zip_safe=False,
            )
        )
        + ")\n",
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps",
         "--no-build-isolation", "--wheel-dir", str(out), "."],
        cwd=tmp,
        check=True,
    )
