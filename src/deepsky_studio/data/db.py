"""SQLite 连接、事务、PRAGMA 与版本化迁移器（《工程实现设计》6）。

- PRAGMA foreign_keys=ON、WAL 模式（GUI 读 + 后台写并发）。
- 迁移：data/migrations/NNNN_*.sql，按 schema_version 顺序应用。从第一版就有。
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_VERSION_RE = re.compile(r"^(\d{4})_.+\.sql$")


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)"
        )
        self._conn.commit()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    @contextmanager
    def transaction(self):
        """一个用例一个事务（事务边界在 service）。"""
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def close(self):
        self._conn.close()

    # --- 迁移 ---
    def current_version(self) -> int:
        row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return int(row["v"] or 0)

    def migrate(self, migrations_dir: str | Path | None = None) -> list[int]:
        """按序应用未执行的迁移，返回本次应用的版本号列表。"""
        mdir = Path(migrations_dir) if migrations_dir else _MIGRATIONS_DIR
        applied = self.current_version()
        newly: list[int] = []
        for sql_file in sorted(mdir.glob("*.sql")):
            m = _VERSION_RE.match(sql_file.name)
            if not m:
                continue
            ver = int(m.group(1))
            if ver <= applied:
                continue
            script = sql_file.read_text(encoding="utf-8")
            with self.transaction() as conn:
                conn.executescript(script)
                conn.execute(
                    "INSERT INTO schema_version(version, applied_at) VALUES (?, datetime('now'))",
                    (ver,),
                )
            newly.append(ver)
            applied = ver
        return newly
