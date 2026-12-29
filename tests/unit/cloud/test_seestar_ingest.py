"""0.7.0：seestar-ingest 落到 /seestar/待下载/<型号> 并登记 staging.db。"""
from __future__ import annotations

import posixpath
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from deepsky_studio.cloud.providers import baidu
from deepsky_studio.cloud.providers import baidu_staging as staging

from .test_staging_offline import FakeRemote


class _KeepOpenService:
    """测试用：让 cmd_seestar_ingest 的 close() 不关闭共享状态库。"""

    def __init__(self, inner):
        self.inner = inner

    def refresh_status(self, *args, **kwargs):
        return self.inner.refresh_status(*args, **kwargs)

    def prune_empty_dirs(self, *args, **kwargs):
        return self.inner.prune_empty_dirs(*args, **kwargs)

    def close(self):
        pass


class SeestarIngestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.remote = FakeRemote()
        self.remote.add_dir("/seestar")
        self.remote.add_dir("/seestar/待下载")
        self.remote.add_dir("/seestar/已下载")
        self.remote.add_file("/seestar/12-4-3paradox_S50P/sub/a.fit", b"AAA")
        self.remote.add_file("/seestar/15-3-4Paradox_S30P/sub/b.fit", b"BBB")
        self.remote.add_file("/seestar/随手文件夹/c.fit", b"CCC")

        self.store = staging.StagingStore(self.dir / "staging.db")
        self.svc = staging.StagingService(self.remote, self.store)

        self.pairs = []

        def fake_plan(args):
            self.pairs.append((args.source, args.target))

        def fake_apply(_args):
            source, target = self.pairs[-1]
            for path, item in list(self.remote.items.items()):
                if int(item.get("isdir") or 0) == 1 or not path.startswith(source + "/"):
                    continue
                rel = path[len(source) + 1:]
                dest_dir = staging.join_path(target, posixpath.dirname(rel))
                self.remote.add_dir(dest_dir)
                new_path = staging.join_path(dest_dir, posixpath.basename(rel))
                self.remote.items[new_path] = dict(item, path=new_path)
                del self.remote.items[path]

        self._patches = [
            mock.patch.object(baidu, "_request", lambda *a, **k: {"list": [
                {"path": "/seestar/12-4-3paradox_S50P", "isdir": 1},
                {"path": "/seestar/15-3-4Paradox_S30P", "isdir": 1},
                {"path": "/seestar/待下载", "isdir": 1},
                {"path": "/seestar/已下载", "isdir": 1},
                {"path": "/seestar/随手文件夹", "isdir": 1},
            ]}),
            mock.patch.object(baidu, "_ensure_dir", self.remote.ensure_dir),
            mock.patch.object(baidu, "_list_tree", self.remote.list_tree),
            mock.patch.object(baidu, "cmd_merge_plan", fake_plan),
            mock.patch.object(baidu, "cmd_merge_apply", fake_apply),
            mock.patch.object(baidu, "_seestar_cleanup_leftovers",
                              lambda *a, **k: 0),
            mock.patch.object(baidu, "_staging_service",
                              lambda dry_run=False: _KeepOpenService(self.svc)),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()
        self.svc.close()
        self.tmp.cleanup()

    def test_pending_target_path(self):
        self.assertEqual(baidu._seestar_pending_target("/seestar", "S50P"),
                         "/seestar/待下载/S50P")

    def test_ingest_moves_to_pending_and_registers_status(self):
        baidu.cmd_seestar_ingest(Namespace(
            target="/seestar", root=None, dry_run=False, on_conflict="rename"))

        pending_s50 = "/seestar/待下载/S50P/sub/a.fit"
        pending_s30 = "/seestar/待下载/S30P/sub/b.fit"
        self.assertIn(pending_s50, self.remote.items)
        self.assertIn(pending_s30, self.remote.items)
        self.assertNotIn("/seestar/12-4-3paradox_S50P/sub/a.fit", self.remote.items)
        # 无法识别型号的目录保持原样
        self.assertIn("/seestar/随手文件夹/c.fit", self.remote.items)

        rows = {r["cloud_path"]: r for r in self.store.list_files("/seestar")}
        self.assertEqual(rows[pending_s50]["status"], staging.STATUS_PENDING)
        self.assertEqual(rows[pending_s30]["status"], staging.STATUS_PENDING)

        # 状态统计与云端一致（待下载 2）
        data = self.svc.sync_status("/seestar")
        counts = data["targets"][0]["counts"]
        self.assertEqual(counts.get(staging.STATUS_PENDING), 2)

    def test_dry_run_does_not_move_or_register(self):
        baidu.cmd_seestar_ingest(Namespace(
            target="/seestar", root=None, dry_run=True, on_conflict="rename"))
        self.assertIn("/seestar/12-4-3paradox_S50P/sub/a.fit", self.remote.items)
        self.assertEqual(self.store.list_files("/seestar"), [])


class SeestarIngestRealMergeTest(unittest.TestCase):
    """真实 merge-plan/apply + staging 服务，跑完后断言网盘目录没有多余文件。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.remote = FakeRemote()
        self.remote.add_dir("/seestar")
        self.remote.add_dir("/seestar/待下载/S50P")
        self.remote.add_file("/seestar/待下载/S50P/existing.fit", b"D" * 400)
        self.remote.add_dir("/seestar/已下载/S50P")
        self.remote.add_file("/seestar/已下载/S50P/old.fit", b"E" * 500)
        # 带型号的转存目录：内容重复副本、非 FITS 文件、空目录
        self.remote.add_file("/seestar/12-4-3paradox_S50P/sub/a.fit", b"A" * 100)
        self.remote.add_file("/seestar/12-4-3paradox_S50P/sub/a_copy.fit", b"A" * 100)
        self.remote.add_file("/seestar/12-4-3paradox_S50P/sub/notes.txt", b"not fits")
        self.remote.add_dir("/seestar/12-4-3paradox_S50P/empty_leftover")
        self.remote.add_file("/seestar/15-3-4Paradox_S30P/2024/b.fit", b"B" * 200)
        self.remote.add_file("/seestar/15-3-4Paradox_S30P/b_dup.fit", b"B" * 200)
        self.remote.add_file("/seestar/misc/unknown.fit", b"C" * 300)

        self.data = self.dir / "cloud" / "baidu"
        self.data.mkdir(parents=True)
        self._saved = (baidu.DATA, baidu.ENV_FILE, baidu.TOKEN_FILE, baidu.DB_FILE,
                       baidu.JOURNAL_FILE, baidu.FAILED_FILE, baidu.MERGE_PLAN_FILE,
                       baidu.SEESTAR_AUDIT_FILE, staging.STAGING_DB_FILE,
                       baidu._authorized_paths)
        baidu.DATA = self.data
        baidu.ENV_FILE = self.data / ".env"
        baidu.TOKEN_FILE = self.data / ".tokens.json"
        baidu.DB_FILE = self.data / "index.db"
        baidu.JOURNAL_FILE = self.data / "apply_done.jsonl"
        baidu.FAILED_FILE = self.data / "apply_failed.csv"
        baidu.MERGE_PLAN_FILE = self.data / "merge_plan.csv"
        baidu.SEESTAR_AUDIT_FILE = self.data / "seestar_ingest_audit.jsonl"
        staging.configure(self.data)
        self.store = staging.StagingStore(staging.STAGING_DB_FILE)
        self.svc = staging.StagingService(self.remote, self.store)

        self.patches = [
            mock.patch.object(baidu, "_authorized_paths", lambda: []),
            mock.patch.object(baidu, "_request", self._fake_request),
            mock.patch.object(baidu, "_ensure_dir", self.remote.ensure_dir),
            mock.patch.object(baidu, "_list_tree", self.remote.list_tree),
            mock.patch.object(baidu, "_listall", self._fake_listall),
            mock.patch.object(baidu, "_filemetas", self.remote.filemetas),
            mock.patch.object(baidu, "_filemanager", self._fake_filemanager),
            mock.patch.object(baidu, "_confirm_merge_moves", self._fake_confirm_moves),
            mock.patch.object(baidu, "_confirm_applied", self._fake_confirm_applied),
            mock.patch.object(baidu.time, "sleep", lambda *_: None),
            mock.patch.object(baidu, "_staging_service",
                              lambda dry_run=False: _KeepOpenService(self.svc)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        (baidu.DATA, baidu.ENV_FILE, baidu.TOKEN_FILE, baidu.DB_FILE,
         baidu.JOURNAL_FILE, baidu.FAILED_FILE, baidu.MERGE_PLAN_FILE,
         baidu.SEESTAR_AUDIT_FILE, staging.STAGING_DB_FILE,
         baidu._authorized_paths) = self._saved
        self.svc.close()
        self.tmp.cleanup()

    def _children(self, path):
        path = staging.norm_path(path)
        return [v for p, v in self.remote.items.items()
                if posixpath.dirname(p) == path]

    def _fake_request(self, method, url, **kwargs):
        params = kwargs.get("params") or {}
        if params.get("method") == "list":
            return {"list": self._children(params["dir"])}
        raise AssertionError((method, url, kwargs))

    def _fake_listall(self, path, start=0, limit=1000):
        path = staging.norm_path(path)
        if path not in self.remote.items and path != "/":
            raise RuntimeError(f"not found: {path}")
        return {"list": self._children(path), "has_more": 0}

    def _fake_filemanager(self, opera, filelist, ondup=None):
        if opera == "move":
            return self.remote.move_batch(filelist)
        if opera == "delete":
            return self.remote.delete_batch(filelist)
        raise AssertionError(opera)

    def _fake_confirm_moves(self, items, waits=(0,)):
        confirmed = [it for it in items if it["target_path"] in self.remote.items]
        return confirmed, [it for it in items if it not in confirmed]

    def _fake_confirm_applied(self, opera, items, trash_roots, waits=(0,)):
        if opera == "delete":
            gone = [it for it in items
                    if staging.norm_path(it["path"]) not in self.remote.items]
            return gone, [it for it in items if it not in gone]
        return [], list(items)

    def test_ingest_and_dedupe_leave_no_junk_in_netdisk(self):
        baidu.cmd_seestar_ingest(Namespace(
            target="/seestar", root=None, dry_run=False, on_conflict="rename"))
        self.svc.scan_pending("/seestar")

        # 1) 型号一级目录保留，空的子目录（empty_leftover / 2024）不留下
        self.assertIn("/seestar/待下载/S50P", self.remote.items)
        self.assertIn("/seestar/待下载/S30P", self.remote.items)
        self.assertNotIn("/seestar/待下载/S50P/empty_leftover", self.remote.items)
        self.assertNotIn("/seestar/待下载/S30P/2024", self.remote.items)

        # 2) 去重回收目录在 target 根，不在 待下载 里
        self.assertFalse(any("/待下载/_dedupe_trash" in p for p in self.remote.items))
        trash = [p for p, v in self.remote.items.items()
                 if "/_dedupe_trash/" in p and int(v.get("isdir") or 0) == 0]
        self.assertEqual(len(trash), 2)
        self.assertTrue(all(p.startswith("/seestar/_dedupe_trash/") for p in trash))

        # 3) 待下载下除型号一级目录外，没有空目录
        for path, item in self.remote.items.items():
            if int(item.get("isdir") or 0) != 1:
                continue
            if not path.startswith("/seestar/待下载/"):
                continue
            if staging._rel_depth(path, "/seestar/待下载") < 2:
                continue
            self.assertTrue(self._children(path), f"空目录未清理: {path}")

        # 4) 网盘根下没有工具状态/临时/计划文件，只有素材、待下载、已下载和回收目录
        allowed = {"/seestar/待下载", "/seestar/已下载", "/seestar/_dedupe_trash"}
        for path, item in self.remote.items.items():
            if path == "/seestar":
                continue
            rel = staging.rel_path(path, "/seestar") or ""
            if int(item.get("isdir") or 0) == 1:
                top = "/seestar/" + rel.split("/")[0]
                self.assertIn(top, allowed | {"/seestar/misc"})
                continue
            self.assertNotIn(path, allowed)
            self.assertGreater(int(item.get("size") or 0), 0, f"零字节占位: {path}")
            name = posixpath.basename(path).lower()
            self.assertFalse(name.endswith((".part", ".tmp", ".download", ".csv")))
            self.assertNotIn(name, {".env", "staging.db", "index.db"})

        # 5) 非 FITS 文件仍随素材一起搬运（设计内，不按扩展名丢弃）
        self.assertIn("/seestar/待下载/S50P/sub/notes.txt", self.remote.items)
        # 6) 无法识别型号的目录原样保留
        self.assertIn("/seestar/misc/unknown.fit", self.remote.items)
        # 7) 状态登记成功，数据根只放工具状态
        self.assertTrue((self.data / "staging.db").is_file())
        self.assertTrue(list(self.data.glob("seestar_ingest_plan_*.csv")))


if __name__ == "__main__":
    unittest.main()
