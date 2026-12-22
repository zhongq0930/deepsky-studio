# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir 打包（第六期）。

在仓库根目录执行：
    pyinstaller --noconfirm --clean packaging/deepsky_studio.spec

产物：dist/deepsky-studio/deepsky.exe（同目录内含 resources/，可整目录拷走离线使用）。
"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "resources"), "resources"),
]

hiddenimports = [
    "deepsky_studio.cli.main",
    "deepsky_studio.gui.app",
    "yaml",
    "skyfield",
    "skyfield_data",
]

a = Analysis(
    [str(ROOT / "src" / "deepsky_studio" / "cli" / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="deepsky",
    debug=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="deepsky-studio",
)
