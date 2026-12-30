#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0.7.4 回归：工具自身状态文件不得进入扫描/判重/搬运链路。

用户反馈「运行云盘同步时，会产生垃圾文件进入回收站。staging.db 文件」。
三种已复现的成因（见 CHANGELOG 0.7.4）：
1) 数据根被指到网盘/扫描目录内部，`<数据根>/cloud/<网盘>/staging.db` 落进扫描范围；
2) pan-cleaner 旧 `data/staging.db`、`.env` 留在网盘目录里，被新工具当素材；
3) 扫描/匹配/搬运逻辑没有排除工具状态文件。

本文件断言：状态文件不入索引、不参与判重、不被搬运、不被当重复；数据根与
扫描根重叠时 scan 直接拒绝；回收目录已混入 db 时只报告并给恢复提示。
"""
import builtins
import contextlib
import csv
import hashlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from deepsky_studio.cloud.providers import baidu, baidu_staging as staging, local
from deepsky_studio.cloud.state_files import (
    find_state_files,
    is_state_file,
    is_state_path,
    strip_trash_suffix,
)
from tests.unit.cloud.test_staging_offline import FakeRemote


def _quiet(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn(*args, **kwargs)
    return result, buf.getvalue()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _names(paths) -> set[str]:
    return {Path(p).name for p in paths}


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class StateFileRuleTest(unittest.TestCase):
    def test_explicit_tool_names(self):
        for name in ("staging.db", "STAGING.DB", "index.db", "library.db",
                     "index.db-wal", "staging.db-shm", "staging.db-journal",
                     "apply_done.jsonl", "apply_failed.csv", "dedupe_plan.csv",
                     "merge_plan.csv", "seestar_ingest_audit.jsonl", ".env",
                     ".tokens.json", "seestar_ingest_plan_S50P.csv"):
            self.assertTrue(is_state_file(name), name)

    def test_trash_renamed_state_files(self):
        for name in ("staging__1a2b3c4d.db", "staging__1a2b3c4d_1.db",
                     "index__abcdef12.db", "index__abcdef12.db-wal",
                     "apply_done__54578367.jsonl"):
            self.assertTrue(is_state_file(name), name)
        self.assertEqual(strip_trash_suffix("staging__1a2b3c4d_1.db"), "staging.db")
        self.assertEqual(strip_trash_suffix("apply_done__54578367.jsonl"),
                         "apply_done.jsonl")

    def test_user_material_not_matched(self):
        for name in ("light.db", "session.sqlite", "backup.json", "staging.fits",
                     "my.env", "index.db.bak", "M31_300s.fit", "plan.csv"):
            self.assertFalse(is_state_file(name), name)
        self.assertFalse(is_state_path("/data/targets/M31/a.fit"))

    def test_find_state_files_only_tool_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "a" / "staging.db", b"db")
            _write(root / "a" / "light.db", b"user")
            self.assertEqual(_names(find_state_files(root)), {"staging.db"})


class LocalScanStateFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._saved = (local.DATA, local.DB_FILE, local.JOURNAL_FILE,
                       local.FAILED_FILE, local.PLAN_FILE)

    def tearDown(self):
        (local.DATA, local.DB_FILE, local.JOURNAL_FILE,
         local.FAILED_FILE, local.PLAN_FILE) = self._saved
        self.tmp.cleanup()

    def _prepare(self):
        root = self.dir / "drive"
        data = self.dir / "deepsky-data"
        # 工具状态文件（含重复副本），模拟数据根/旧数据根落在扫描目录里
        for sub in ("a", "b"):
            _write(root / sub / "staging.db", b"SQLite format 3\x00" + b"s" * 4000)
            _write(root / sub / "index.db-wal", b"wal" * 1000)
            _write(root / sub / ".env", b"BD_APP_KEY=k\n")
            _write(root / sub / "apply_done.jsonl", b'{"path":"x"}\n' * 100)
            _write(root / sub / "photo.fit", b"FITS" * 2000)   # 用户素材（重复）
        local.configure(data)
        return root, data

    def test_scan_plan_apply_exclude_state_files(self):
        root, data = self._prepare()
        _, out = _quiet(local.cmd_scan, Namespace(root=[str(root)], min_size=0))
        self.assertIn("忽略工具状态文件", out)

        con_path = local.DB_FILE
        import sqlite3
        con = sqlite3.connect(con_path)
        indexed = [r[0] for r in con.execute("SELECT path FROM files ORDER BY path")]
        con.close()
        self.assertEqual(_names(indexed), {"photo.fit"})

        plan_path = self.dir / "plan.csv"
        _quiet(local.cmd_plan, Namespace(min_size=0, strategy="shallow",
                                         keep_paths="", out=str(plan_path),
                                         allow_partial=False))
        with open(plan_path, encoding="utf-8-sig") as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(_names(r["path"] for r in rows), {"photo.fit"})
        self.assertEqual([r["action"] for r in rows].count("DUPLICATE"), 1)

        with mock.patch.object(builtins, "input", lambda *_: "YES"):
            _quiet(local.cmd_apply, Namespace(plan=str(plan_path), mode="move",
                                              move_to=None, dry_run=False,
                                              verify_md5=False))

        # 状态文件原样保留，回收目录里只有用户素材
        for sub in ("a", "b"):
            for name in ("staging.db", "index.db-wal", ".env", "apply_done.jsonl"):
                self.assertTrue((root / sub / name).exists(), f"{sub}/{name}")
        trash = root / local.TRASH_DIRNAME
        self.assertTrue(trash.is_dir())
        self.assertEqual(_names(trash.iterdir()), {"photo__3aff4c59.fit"})

    def test_scan_refuses_when_data_root_inside_scan_root(self):
        root = self.dir / "BaiduNetdisk"
        _write(root / "seestar" / "a.fit", b"A")
        local.configure(root / "deepsky-data")   # 数据根在网盘目录内部
        with self.assertRaises(SystemExit) as ctx:
            _quiet(local.cmd_scan, Namespace(root=[str(root)], min_size=0))
        message = str(ctx.exception)
        self.assertIn("数据根", message)
        self.assertIn("重叠", message)

    def test_scan_refuses_when_scan_root_inside_data_root(self):
        data = self.dir / "deepsky-data"
        local.configure(data)
        nested = data / "vault"
        nested.mkdir(parents=True)
        with self.assertRaises(SystemExit):
            _quiet(local.cmd_scan, Namespace(root=[str(nested)], min_size=0))

    def test_apply_refuses_state_file_from_handwritten_plan(self):
        root = self.dir / "drive"
        f = _write(root / "b" / "staging.db", b"db" * 512)
        local.configure(self.dir / "deepsky-data")
        plan = self.dir / "handcat.csv"
        with open(plan, "w", newline="", encoding="utf-8-sig") as fp:
            w = csv.writer(fp)
            w.writerow(["group_id", "action", "path", "size", "md5", "mtime",
                        "keeper_path", "dup_count"])
            w.writerow(["1", "DUPLICATE", str(f), f.stat().st_size, "0", "0",
                        str(root / "a" / "staging.db"), "1"])
        _, out = _quiet(local.cmd_apply, Namespace(
            plan=str(plan), mode="move", move_to=str(self.dir / "trash"),
            dry_run=False, verify_md5=False))
        self.assertIn("跳过工具状态文件", out)
        self.assertTrue(f.exists())
        self.assertFalse((self.dir / "trash").exists())

    def test_check_reports_contaminated_trash_without_moving(self):
        root = self.dir / "drive"
        trash = root / local.TRASH_DIRNAME
        bad = _write(trash / "staging__1a2b3c4d.db", b"db")
        local.configure(self.dir / "deepsky-data")
        con = local.db()
        local._set_meta(con, "scan_roots", json.dumps([str(root)]))
        con.close()

        _, out = _quiet(local.cmd_check, Namespace())
        self.assertIn(str(bad), out)
        self.assertIn("move", out)
        self.assertIn("不会自动", out)
        self.assertTrue(bad.exists())          # 只报告，不动文件
        self.assertTrue(trash.is_dir())


class StagingStateFileTest(unittest.TestCase):
    target = "/seestar"
    pending = target + "/待下载"
    downloaded = target + "/已下载"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.remote = FakeRemote()
        self.store = staging.StagingStore(self.dir / "staging.db")
        self.svc = staging.StagingService(self.remote, self.store)
        self._saved_db = staging.STAGING_DB_FILE

    def tearDown(self):
        self.svc.close()
        staging.STAGING_DB_FILE = self._saved_db
        self.tmp.cleanup()

    def _files(self, root):
        return {p for p, v in self.remote.items.items()
                if p.startswith(root + "/") and int(v.get("isdir") or 0) == 0}

    def test_init_does_not_move_cloud_state_files(self):
        self.remote.add_file(self.target + "/staging.db", b"DB")
        self.remote.add_file(self.target + "/.env", b"KEY=1")
        self.remote.add_file(self.target + "/raw/a.fit", b"A")
        _, out = _quiet(self.svc.init_target, self.target)
        self.assertIn("跳过工具状态文件", out)
        self.assertIn(self.target + "/staging.db", self.remote.items)
        self.assertNotIn(self.downloaded + "/staging.db", self.remote.items)
        self.assertIn(self.downloaded + "/raw/a.fit", self.remote.items)
        registered = {r["cloud_path"] for r in self.store.list_files(self.target)}
        self.assertNotIn(self.target + "/staging.db", registered)
        self.assertNotIn(self.target + "/.env", registered)

    def test_scan_does_not_register_or_trash_state_files(self):
        self.remote.add_file(self.pending + "/staging.db", b"DB")
        self.remote.add_file(self.pending + "/S50P/staging.db", b"DB")   # 内容相同的副本
        self.remote.add_file(self.pending + "/S50P/a.fit", b"FITS")
        self.remote.add_file(self.pending + "/S50P/b.fit", b"FITS")       # 真正的重复素材
        result, out = _quiet(self.svc.scan_pending, self.target)
        self.assertIn("跳过工具状态文件", out)
        self.assertEqual(len(result["confirmed"]), 1)      # 只搬 b.fit
        self.assertIn(self.pending + "/staging.db", self.remote.items)
        self.assertIn(self.pending + "/S50P/staging.db", self.remote.items)
        registered = {r["cloud_path"] for r in self.store.list_files(self.target)}
        self.assertFalse(any(p.endswith("staging.db") for p in registered))
        trashed = [p for p in self._files(self.target + "/_dedupe_trash")]
        self.assertEqual(len(trashed), 1)
        self.assertTrue(trashed[0].rsplit("/", 1)[-1].startswith("b.fit__fsid"))

    def test_match_ignores_local_state_files(self):
        self.remote.add_file(self.pending + "/p.jpg", b"PHOTO")
        dl = self.dir / "dl"
        _write(dl / "staging.db", b"PHOTO")     # 本地状态库内容恰好与云端待下载相同
        result, out = _quiet(self.svc.match_local, self.target, [str(dl)])
        self.assertEqual(result["matched"], [])
        self.assertEqual(result["hashed"], 0)
        self.assertIn(self.pending + "/p.jpg", self.remote.items)
        self.assertNotIn("staging.db", out)

    def test_match_warns_when_data_root_inside_download_dir(self):
        self.remote.add_file(self.pending + "/p.jpg", b"PHOTO")
        dl = self.dir / "dl"
        _write(dl / "p.jpg", b"PHOTO")
        staging.STAGING_DB_FILE = dl / "data" / "staging.db"
        _, out = _quiet(self.svc.match_local, self.target, [str(dl)])
        self.assertIn("重叠", out)
        self.assertIn(self.downloaded + "/p.jpg", self.remote.items)

    def test_confirm_does_not_delete_cloud_state_files(self):
        local = _write(self.dir / "local" / "staging.db", b"DB")
        path = self.downloaded + "/staging.db"
        fid = self.remote.add_file(path, b"DB")
        self.store.upsert_file(
            self.target, path, fs_id=fid, size=2, md5=_md5(b"DB"),
            status=staging.STATUS_DOWNLOADED, local_path=str(local),
            local_size=2, local_md5=_md5(b"DB"),
        )
        result, out = _quiet(self.svc.confirm_delete, self.target)
        self.assertIn("跳过工具状态文件", out)
        self.assertEqual(result["deleted"], 0)
        self.assertIn(path, self.remote.items)


class BaiduScanStateFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._saved = (baidu.DB_FILE, baidu._check_scope, baidu._listall)
        baidu.DB_FILE = self.dir / "baidu.db"
        baidu._check_scope = lambda root: None

    def tearDown(self):
        baidu.DB_FILE, baidu._check_scope, baidu._listall = self._saved
        self.tmp.cleanup()

    def test_scan_skips_state_files(self):
        def fake(path, start=0, limit=1000):
            return {"list": [
                dict(path="/seestar/staging.db", fs_id=1, size=10, md5="m", isdir=0),
                dict(path="/seestar/index.db-wal", fs_id=2, size=10, md5="m", isdir=0),
                dict(path="/seestar/待下载/S50P/a.fit", fs_id=3, size=10, md5="m", isdir=0),
                dict(path="/seestar/_dedupe_trash/x.fit", fs_id=4, size=10, md5="m", isdir=0),
            ], "has_more": 0}

        baidu._listall = fake
        _, out = _quiet(baidu.cmd_scan, Namespace(root="/seestar"))
        self.assertIn("忽略工具状态文件 2 项", out)
        import sqlite3
        con = sqlite3.connect(baidu.DB_FILE)
        rows = {r[0] for r in con.execute("SELECT path FROM files")}
        meta = dict(con.execute("SELECT key, value FROM scan_meta").fetchall())
        con.close()
        self.assertEqual(rows, {"/seestar/待下载/S50P/a.fit"})
        self.assertEqual(meta["scan_state_skipped"], "2")

    def test_plan_excludes_state_files_from_old_index(self):
        con = baidu.db()
        for path, fs_id in (("/seestar/staging.db", 1), ("/seestar/index.db", 2),
                            ("/正常/a.fit", 3), ("/正常/b.fit", 4)):
            con.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?)",
                        (path, fs_id, 100, "m", 111, 0, 0))
        con.execute("INSERT OR REPLACE INTO scan_meta VALUES ('scan_status','done')")
        con.commit()
        con.close()
        out_csv = self.dir / "plan.csv"
        _, out = _quiet(baidu.cmd_plan, Namespace(
            strategy=None, out=str(out_csv), min_size=0, keep_paths=None,
            vs_local=False, local_db=None, allow_partial=False))
        self.assertIn("排除工具状态文件 2 个", out)
        with open(out_csv, encoding="utf-8-sig") as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(_names(r["path"] for r in rows), {"a.fit", "b.fit"})
        self.assertEqual([r["action"] for r in rows].count("DUPLICATE"), 1)


if __name__ == "__main__":
    unittest.main()
