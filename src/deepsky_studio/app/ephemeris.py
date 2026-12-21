"""星历加载器（app 层做 IO，domain 保持零 IO）。

解析顺序：
1. 环境变量 DEEPSKY_EPHEMERIS_DIR 指定的目录
2. 项目 resources/ephemeris（开发期 / 随包分发）
3. skyfield_data 包内置 de421.bsp（避免联网下载——JPL 主机常被墙）
4. skyfield Loader 默认联网下载（最后兜底，离线会失败）

返回 (ts, eph) 供 AstroEngine 注入。
"""
from __future__ import annotations

import os
from pathlib import Path

from skyfield.api import Loader

_EPHEMERIS_FILE = "de421.bsp"


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("DEEPSKY_EPHEMERIS_DIR")
    if env:
        dirs.append(Path(env))
    # src/deepsky_studio/app/ephemeris.py → parents[3] = 项目根
    repo_root = Path(__file__).resolve().parents[3]
    dirs.append(repo_root / "resources" / "ephemeris")
    try:
        import skyfield_data

        dirs.append(Path(skyfield_data.__file__).parent / "data")
    except Exception:
        pass
    return dirs


def load_ephemeris(ephemeris_dir: str | Path | None = None):
    """加载 timescale + de421 星历。"""
    search: list[Path] = []
    if ephemeris_dir:
        search.append(Path(ephemeris_dir))
    search.extend(_candidate_dirs())

    for d in search:
        if (d / _EPHEMERIS_FILE).exists():
            load = Loader(str(d), verbose=False)
            return load.timescale(), load(_EPHEMERIS_FILE)

    # 兜底：联网下载到 resources/ephemeris（离线环境会抛错）
    fallback = _candidate_dirs()[1] if len(_candidate_dirs()) > 1 else Path("resources/ephemeris")
    fallback.mkdir(parents=True, exist_ok=True)
    load = Loader(str(fallback), verbose=False)
    return load.timescale(), load(_EPHEMERIS_FILE)
