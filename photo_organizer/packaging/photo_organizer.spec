# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec. Needs nothing installed on the target PC.

    pyinstaller photo_organizer\\packaging\\photo_organizer.spec            -> one portable .exe
    set PO_ONEDIR=1 (then the same command)                               -> a folder, used by the installer
                                                                            (starts faster, fewer antivirus alarms)

Use packaging\\build.ps1 to build both plus the installer.
"""

import os
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

ONEDIR = os.environ.get("PO_ONEDIR") == "1"

block_cipher = None

REPO_ROOT = Path(SPECPATH).resolve().parent.parent  # packaging/ -> photo_organizer/ -> repo root

VERSION = re.search(r'"([\d.]+)"', (REPO_ROOT / "photo_organizer" / "__init__.py").read_text()).group(1)
_v = tuple(int(x) for x in VERSION.split(".")) + (0,)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=_v, prodvers=_v),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "Photo Organizer"),
            StringStruct("ProductName", "Photo Organizer"),
            StringStruct("FileVersion", VERSION),
            StringStruct("ProductVersion", VERSION),
            StringStruct("OriginalFilename", "PhotoOrganizer.exe"),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

hiddenimports = (
    collect_submodules("qfluentwidgets")
    + [
        "PySide6.QtSvg",
        "PySide6.QtNetwork",
        "PySide6.QtXml",
    ]
)

datas = collect_data_files("qfluentwidgets") + [
    (str(REPO_ROOT / "photo_organizer" / "app" / "resources"), "photo_organizer/app/resources"),
]

a = Analysis(
    [str(REPO_ROOT / "photo_organizer" / "app" / "main.py")],
    pathex=[str(REPO_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuick3D",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtBluetooth",
        "PySide6.QtMultimedia",
        "PySide6.QtNfc",
        "PySide6.QtPositioning",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "tkinter",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

common = dict(
    name="PhotoOrganizer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(REPO_ROOT / "photo_organizer" / "app" / "resources" / "icon.ico"),
    version=version_info,
)

if ONEDIR:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **common)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PhotoOrganizer")
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], upx_exclude=[], runtime_tmpdir=None, **common)
