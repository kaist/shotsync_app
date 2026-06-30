# -*- mode: python ; coding: utf-8 -*-
# Build with:  pyinstaller packaging/shotsync.spec
# Mode is selected via the SHOTSYNC_BUILD_MODE env var: "portable" | "installer".
import os
import sys

from PyInstaller.utils.hooks import collect_data_files

REPO_ROOT = os.path.dirname(os.path.abspath(SPECPATH))
ICONS = os.path.join(SPECPATH, "icons")
MODE = os.environ.get("SHOTSYNC_BUILD_MODE", "installer").strip().lower()
if MODE not in ("portable", "installer"):
    MODE = "installer"

# Write the build-mode marker that main.py reads at runtime, and bundle it at the root.
marker = os.path.join(SPECPATH, "build_mode.txt")
with open(marker, "w", encoding="utf-8") as f:
    f.write(MODE)

datas = collect_data_files("customtkinter")
datas += [(marker, "."), (os.path.join(ICONS, "icon.png"), ".")]
# Bundle notification sounds
SOUNDS_DIR = os.path.join(REPO_ROOT, "app", "sounds")
if os.path.isdir(SOUNDS_DIR):
    datas += [(SOUNDS_DIR, "sounds")]
if sys.platform.startswith("win"):
    datas += [(os.path.join(ICONS, "icon.ico"), ".")]

excludes = [
    "tkinter.test", "test", "unittest", "pydoc", "doctest",
    "setuptools", "pip", "wheel",
    "numpy", "scipy", "pandas", "matplotlib",
    "torch", "tensorflow", "cv2", "sympy", "numba", "llvmlite",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "notebook",
    "pytest", "sqlite3",
]

block_cipher = None

a = Analysis(
    [os.path.join(REPO_ROOT, "main.py")],
    pathex=[REPO_ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=["PIL._tkinter_finder"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    icon = os.path.join(ICONS, "icon.icns")
elif sys.platform.startswith("win"):
    icon = os.path.join(ICONS, "icon.ico")
else:
    icon = os.path.join(ICONS, "icon.png")

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="ShotSync",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name="ShotSync.app",
        icon=os.path.join(ICONS, "icon.icns"),
        bundle_identifier="ru.ipano.shotsync",
        info_plist={
            "CFBundleName": "ShotSync",
            "CFBundleDisplayName": "ShotSync",
            "LSUIElement": False,
            "NSHighResolutionCapable": True,
        },
    )
