# PyInstaller spec: one folder app (and a .app bundle on macOS).
#
#     pyinstaller packaging/photo_sorter.spec --noconfirm
#
# Model weights are not bundled: the app downloads them once, with consent, and checks
# their SHA-256. Install the CPU build of PyTorch first on Windows and Linux to keep the
# bundle small.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).parent  # noqa: F821 - defined by PyInstaller
sys.path.insert(0, str(ROOT / "src"))
from photo_sorter import APP_NAME, __version__  # noqa: E402

datas = collect_data_files("photo_sorter")
datas += [(str(ROOT / "LICENSE"), "."), (str(ROOT / "docs" / "THIRD_PARTY_LICENSES.md"), ".")]
# Packages that read their own data files at run time.
for package in ("kernels", "transformers", "huggingface_hub", "safetensors", "tokenizers"):
    try:
        datas += collect_data_files(package)
    except Exception:  # noqa: BLE001 - optional dependency not installed
        pass
# transformers checks installed versions through package metadata at import time
for dist in ("transformers", "tokenizers", "huggingface-hub", "safetensors", "tqdm", "regex",
             "requests", "packaging", "filelock", "numpy", "pyyaml", "torch", "sentencepiece",
             "protobuf", "scikit-learn", "kernels"):
    try:
        datas += copy_metadata(dist)
    except Exception:  # noqa: BLE001 - optional dependency not installed
        pass

hiddenimports = (
    collect_submodules("transformers.models.siglip")
    + collect_submodules("transformers.models.dinov2")
    + ["sklearn.cluster._hdbscan.hdbscan", "pillow_heif", "send2trash"]
)

# torchvision 0.29 loads "_C_stable" and "image_stable" with torch.ops.load_library; the
# stock hook only knows the old "_C" name, so ship every compiled torchvision library.
binaries = collect_dynamic_libs("torchvision", search_patterns=["*.so", "*.pyd", "*.dll",
                                                                 "*.dylib"])

icon_dir = ROOT / "packaging" / "icons"
icon = str(icon_dir / ("icon.ico" if sys.platform == "win32" else "icon.icns"))

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "torch.utils.tensorboard",
              "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtQuick"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PhotoSorter",
    console=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PhotoSorter", upx=False)  # noqa: F821
if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name=f"{APP_NAME}.app",
        icon=icon,
        bundle_identifier="io.github.prasodium.photosorter",
        info_plist={
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )
