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


if __name__ == "__main__":
    unittest.main()
