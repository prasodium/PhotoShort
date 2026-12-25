"""Build the installer for this computer's system into dist/release/.

    pip install -r packaging/requirements.txt
    python packaging/build.py [--skip-pyinstaller] [--smoke-test]

macOS: ``Photo Sorter.app`` in a .dmg. Windows: an Inno Setup installer (if ``iscc`` is
installed) and a .zip. Linux: a .tar.gz with a .desktop file. A SHA256SUMS file lists the
results. Model weights are never bundled. ``--smoke-test`` runs the frozen app headless
(scan, export, undo of the synthetic demo) before packaging.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
RELEASE = DIST / "release"
sys.path.insert(0, str(ROOT / "src"))
from photo_sorter import APP_NAME, __version__  # noqa: E402


def run(*cmd: str | Path, **kw) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def arch() -> str:
    machine = platform.machine().lower()
    return {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)


def system() -> str:
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")


def frozen_executable() -> Path:
    if sys.platform == "darwin":
        return DIST / f"{APP_NAME}.app" / "Contents" / "MacOS" / "PhotoSorter"
    name = "PhotoSorter.exe" if sys.platform == "win32" else "PhotoSorter"
    return DIST / "PhotoSorter" / name


def smoke_test() -> None:
    exe = frozen_executable()
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        run(exe, "--version")
        run(exe, "make-demo", t / "demo")
        run(exe, "scan", t / "demo", "--no-cache")
        run(exe, "export", t / "demo", t / "out", "--no-visual", "--no-cache", "--yes")
        if not (t / "out" / "photo_sorter_manifest.json").is_file():
            raise SystemExit("smoke test: no manifest written")
        run(exe, "undo", t / "out", "--yes")


def package_macos(base: str) -> list[Path]:
    app = DIST / f"{APP_NAME}.app"
    dmg = RELEASE / f"{base}.dmg"
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / APP_NAME
        stage.mkdir()
        run("ditto", app, stage / app.name)
        (stage / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-volname", APP_NAME, "-srcfolder", stage, "-ov",
            "-format", "UDZO", dmg)  # fmt: skip
    return [dmg]


def package_windows(base: str) -> list[Path]:
    folder = DIST / "PhotoSorter"
    out = [RELEASE / f"{base}.zip"]
    with zipfile.ZipFile(out[0], "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            archive.write(path, Path("PhotoSorter") / path.relative_to(folder))
    iscc = shutil.which("iscc") or shutil.which(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")
    if iscc:
        run(iscc, f"/DAppVersion={__version__}", f"/DSourceDir={folder}",
            f"/DOutputDir={RELEASE}", f"/DOutputBase={base}-setup",
            ROOT / "packaging" / "windows" / "installer.iss")  # fmt: skip
        out.append(RELEASE / f"{base}-setup.exe")
    else:
        print("Inno Setup not found: only the .zip is built", flush=True)
    return out


def package_linux(base: str) -> list[Path]:
    folder = DIST / "PhotoSorter"
    shutil.copy(ROOT / "packaging" / "linux" / "photo-sorter.desktop", folder)
    shutil.copy(ROOT / "src" / "photo_sorter" / "ui" / "icon.png", folder / "photo-sorter.png")
    shutil.copy(ROOT / "packaging" / "linux" / "install.sh", folder)
    out = RELEASE / f"{base}.tar.gz"
    with tarfile.open(out, "w:gz") as archive:
        archive.add(folder, arcname=f"PhotoSorter-{__version__}")
    return [out]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-pyinstaller", action="store_true")
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args()
    if not args.skip_pyinstaller:
        run(sys.executable, "-m", "PyInstaller", ROOT / "packaging" / "photo_sorter.spec",
            "--noconfirm", "--distpath", DIST, "--workpath", ROOT / "build")  # fmt: skip
    if args.smoke_test:
        smoke_test()
    RELEASE.mkdir(parents=True, exist_ok=True)
    base = f"PhotoSorter-{__version__}-{system()}-{arch()}"
    files = {"macos": package_macos, "windows": package_windows, "linux": package_linux}[system()](
        base
    )
    sums = RELEASE / f"SHA256SUMS-{system()}-{arch()}.txt"
    with open(sums, "w", encoding="utf-8") as handle:
        for f in files:
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            handle.write(f"{digest}  {f.name}\n")
            print(f"{f.name}  {f.stat().st_size / 1e6:.0f} MB  {digest}")


if __name__ == "__main__":
    main()
