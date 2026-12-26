# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir 打包（第六期）。

在仓库根目录执行：
    pyinstaller --noconfirm --clean packaging/deepsky_studio.spec

产物：dist/deepsky-studio/deepsky.exe（同目录内含 resources/、site/，可整目录拷走离线使用）。

0.6.1：只打一个入口 `deepsky`。GUI 只保留在源码（`src/deepsky_studio/gui/`），
不进发布物：不打包 GUI 入口，也不把 PySide6 拉进依赖图。

0.5.2：只允许 64 位 Python 打包。32 位进程地址空间仅 ~2GB，4K 帧批量入库
（单帧 15.8MiB）会直接 MemoryError，因此在 spec 阶段就拦下。
"""
import sys
from pathlib import Path

if sys.maxsize <= 2**32:  # pragma: no cover - 打包期检查
    raise SystemExit(
        "打包失败：当前是 32 位 Python，DeepSky Studio 必须用 64 位 Python 打包"
        "（4K 帧批量入库需要 >2GB 地址空间）。"
    )

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "resources"), "resources"),
    # 0.6.0：静态站点源码随包，`deepsky site export` 复制到输出目录。
    (str(ROOT / "site"), "site"),
]

hiddenimports = [
    "deepsky_studio.cli.main",
    # 0.7.0：cloud 子命令按需 importlib 加载 Provider，静态分析发现不了。
    # 只带 Provider 代码；requests 仍是可选依赖（不装时 deepsky cloud 给提示）。
    "deepsky_studio.cloud.providers.baidu",
    "deepsky_studio.cloud.providers.baidu_staging",
    "deepsky_studio.cloud.providers.local",
    "deepsky_studio.cloud.providers.p115",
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
    excludes=["tkinter", "matplotlib", "scipy", "PySide6", "shiboken6"],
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
