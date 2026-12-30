#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""state_files.py —— 工具自身状态文件的识别规则（扫描/去重/搬运统一排除）。

背景：网盘工具的状态文件（`staging.db`、`index.db`、计划 CSV、审计日志、`.env`）
都放在 `<数据根>/cloud/<网盘>/`。一旦数据根被指到网盘同步目录或扫描目标内部，
它们就会落进扫描范围，被 size+md5 判重后搬进 `_dedupe_trash`（见 CHANGELOG 0.7.4）。

这里的规则只认**明确的工具文件名/扩展名**，不做「*.db」「*.json」这类宽泛匹配，
避免误伤用户素材（用户的 `light.db`、`backup.json` 仍然参与去重）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# 工具写出的数据库（含 SQLite 的 -wal/-shm/-journal 旁路文件）
STATE_DB_NAMES = ("staging.db", "index.db", "library.db")
_SQLITE_SIDECARS = ("-wal", "-shm", "-journal")

# 其它明确的工具状态文件名
STATE_FILE_NAMES = frozenset({
    "staging.db", "index.db", "library.db",
    "apply_done.jsonl",          # local / baidu 的续传 journal
    "apply_failed.csv",          # 失败明细
    "dedupe_plan.csv",           # 去重计划
    "merge_plan.csv",            # 合并计划
    "seestar_ingest_audit.jsonl",  # seestar-ingest 审计
    ".env",                      # 网盘凭据
    ".tokens.json",              # OAuth token
} | {f"{name}{suffix}" for name in STATE_DB_NAMES for suffix in _SQLITE_SIDECARS})

# seestar-ingest 逐目录生成的合并计划：seestar_ingest_plan_<型号>.csv
_STATE_PATTERNS = (re.compile(r"^seestar_ingest_plan_.+\.csv$", re.IGNORECASE),)

# 去重回收时会改名为 <stem>__<md5 前 8 位>[_序号]<ext>，恢复原名的判定
_DEDUPE_RE = re.compile(r"^(?P<base>.+?)__[0-9a-f]{8}(?:_\d+)?(?P<tail>.*)$", re.IGNORECASE)
_DB_RESTORE_TAILS = {"", ".db", ".sqlite", ".sqlite3",
                     ".db-wal", ".db-shm", ".db-journal"}


def _basename(path: str) -> str:
    return (path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def strip_trash_suffix(name: str) -> str:
    """把回收目录里的 `<stem>__<md5>[_n]<tail>` 还原成原始文件名（尽力而为）。"""
    m = _DEDUPE_RE.match(name or "")
    return m.group("base") + m.group("tail") if m else (name or "")


def is_state_file(name: str) -> bool:
    """文件名是否为工具自身状态文件（含回收改名后的形态）。大小写不敏感。"""
    low = _basename(name).strip().lower()
    if not low:
        return False
    if low in STATE_FILE_NAMES or any(p.match(low) for p in _STATE_PATTERNS):
        return True
    m = _DEDUPE_RE.match(low)
    if not m:
        return False
    base, tail = m.group("base"), m.group("tail")
    restored = base + tail
    if restored in STATE_FILE_NAMES or any(p.match(restored) for p in _STATE_PATTERNS):
        return True
    # 带旁路扩展名的状态库（staging.db-wal 去重后是 staging.db__<md5>.db-wal）
    return base in STATE_DB_NAMES and tail in _DB_RESTORE_TAILS


def is_state_path(path: str | os.PathLike) -> bool:
    return is_state_file(os.fspath(path))


def find_state_files(root: str | os.PathLike) -> list[Path]:
    """递归列出 root 下的工具状态文件（只读，不动文件）。"""
    found: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if is_state_file(name):
                found.append(Path(dirpath) / name)
    return found
