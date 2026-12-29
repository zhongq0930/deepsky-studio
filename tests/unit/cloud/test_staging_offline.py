#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deepsky cloud 素材暂存 / 备份状态管理离线测试（不访问百度 API）。

从 pan-cleaner 迁移；另覆盖 0.7.0 的 staging-refresh 对账（手动搬动）。
"""

import contextlib
import hashlib
import io
import posixpath
import tempfile
import unittest
from pathlib import Path

from deepsky_studio.cloud.providers import baidu, baidu_staging as staging


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _quiet(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn(*args, **kwargs)
    return result, buf.getvalue()


class FakeRemote(staging.RemoteBackend):
    """内存版网盘：只实现 staging 需要的最小语义。"""

    def __init__(self):
        self.items = {}
        self.next_fs_id = 1000
        self.move_calls = []
        self.delete_calls = []

    def add_dir(self, path):
        p = staging.norm_path(path)
        if p == "/":
            return
        parent = posixpath.dirname(p)
        if parent and parent != "/" and parent not in self.items:
            self.add_dir(parent)
        if p in self.items and int(self.items[p].get("isdir") or 0) != 1:
            raise RuntimeError(f"路径已是文件: {p}")
        self.items.setdefault(p, {
            "path": p, "fs_id": self.next_fs_id, "size": 0, "md5": "",
            "isdir": 1, "mtime": 0,
        })
        self.next_fs_id += 1

    def add_file(self, path, data: bytes, fs_id=None):
        p = staging.norm_path(path)
        self.add_dir(posixpath.dirname(p))
        fid = int(fs_id if fs_id is not None else self.next_fs_id)
        if fs_id is None:
            self.next_fs_id += 1
        self.items[p] = {
            "path": p, "fs_id": fid, "size": len(data), "md5": _md5(data),
            "isdir": 0, "mtime": 0,
        }
        return fid

    def list_tree(self, root):
        r = staging.norm_path(root)
        return [dict(v) for p, v in sorted(self.items.items())
                if p != r and (r == "/" or p.startswith(r + "/"))]

    def filemetas(self, fs_ids):
        want = {int(x) for x in fs_ids}
        return {int(v["fs_id"]): dict(v) for v in self.items.values()
                if int(v["fs_id"]) in want}

    def ensure_dir(self, path):
        self.add_dir(path)

    def move_batch(self, items):
        confirmed, failed = [], []
        for it in items:
            src = self.items.get(it["path"])
            if not src or int(src.get("isdir") or 0) == 1:
                failed.append((it, "源文件不存在"))
                continue
            if it.get("fs_id") and int(src["fs_id"]) != int(it["fs_id"]):
                failed.append((it, "fs_id 不匹配"))
                continue
            if it["dest"] not in self.items:
                failed.append((it, "目标目录不存在"))
                continue
            if it["target_path"] in self.items:
                failed.append((it, "目标已存在"))
                continue
            self.move_calls.append(it["path"])
            del self.items[it["path"]]
            src = dict(src, path=it["target_path"])
            self.items[it["target_path"]] = src
            confirmed.append(it)
        return confirmed, failed

    def delete_batch(self, items):
        confirmed, failed = [], []
        for it in items:
            src = self.items.get(it["path"])
            if not src:
                failed.append((it, "源文件不存在"))
                continue
            if it.get("fs_id") and int(src["fs_id"]) != int(it["fs_id"]):
                failed.append((it, "fs_id 不匹配"))
                continue
            self.delete_calls.append(it["path"])
            del self.items[it["path"]]
            confirmed.append(it)
        return confirmed, failed


class StagingTestBase(unittest.TestCase):
    target = "/seestar/项目A"
    pending = target + "/待下载"
    downloaded = target + "/已下载"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.remote = FakeRemote()
        self.store = staging.StagingStore(self.dir / "staging.db")
        self.svc = staging.StagingService(self.remote, self.store)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def run_quiet(self, fn, *a, **kw):
        return _quiet(fn, *a, **kw)

    def statuses(self):
        return {r["cloud_path"]: r["status"] for r in self.store.list_files(self.target)}


class InitTest(StagingTestBase):
    def test_dry_run_no_side_effect_then_init_moves_existing(self):
        self.remote.add_file("/seestar/项目A/raw/a.jpg", b"A")
        self.remote.add_file(self.pending + "/p.jpg", b"P")
        self.remote.add_file(self.downloaded + "/d.jpg", b"D")
        before = {p: dict(v) for p, v in self.remote.items.items()}

        _, out = self.run_quiet(self.svc.init_target, self.target, dry_run=True)
        self.assertIn("dry-run", out)
        self.assertEqual(self.remote.items, before)
        self.assertEqual(self.store.list_files(self.target), [])
        self.assertEqual(self.store.targets(), [])
        self.assertEqual(self.remote.move_calls, [])

        self.svc.init_target(self.target)
        self.assertIn(self.downloaded + "/raw/a.jpg", self.remote.items)
        self.assertNotIn("/seestar/项目A/raw/a.jpg", self.remote.items)
        st = self.statuses()
        self.assertEqual(st[self.pending + "/p.jpg"], staging.STATUS_PENDING)
        self.assertEqual(st[self.downloaded + "/d.jpg"], staging.STATUS_DOWNLOADED)
        self.assertEqual(st[self.downloaded + "/raw/a.jpg"], staging.STATUS_DOWNLOADED)
        row = self.store.get_file(self.target, cloud_path=self.downloaded + "/raw/a.jpg")
        self.assertEqual(row["confirmed"], 1)
        self.assertGreater(row["confirmed_at"], 0)

    def test_init_is_idempotent(self):
        self.remote.add_file("/seestar/项目A/raw/a.jpg", b"A")
        self.svc.init_target(self.target)
        calls = len(self.remote.move_calls)
        snap = self.statuses()

        self.svc.init_target(self.target)
        self.assertEqual(len(self.remote.move_calls), calls)
        self.assertEqual(self.statuses(), snap)

        # 已初始化后，状态目录之外新出现的文件不再自动移动（只提示人工归位）
        self.remote.add_file("/seestar/项目A/late.jpg", b"LATE")
        self.svc.init_target(self.target)
        self.assertEqual(len(self.remote.move_calls), calls)
        self.assertIn("/seestar/项目A/late.jpg", self.remote.items)

    def test_init_conflict_does_not_overwrite(self):
        self.remote.add_file("/seestar/项目A/a.jpg", b"NEW")
        self.remote.add_file(self.downloaded + "/a.jpg", b"OLD")
        _, out = self.run_quiet(self.svc.init_target, self.target)
        self.assertIn("CONFLICT", out)
        self.assertEqual(self.remote.items[self.downloaded + "/a.jpg"]["md5"], _md5(b"OLD"))
        self.assertEqual(self.remote.items["/seestar/项目A/a.jpg"]["md5"], _md5(b"NEW"))
        self.assertNotIn(self.downloaded + "/a.jpg", self.remote.move_calls)


    def test_status_counts_and_print(self):
        self.remote.add_file("/seestar/项目A/raw/a.jpg", b"A")
        self.remote.add_file(self.pending + "/p.jpg", b"P")
        self.svc.init_target(self.target)
        data = self.svc.sync_status(self.target)
        counts = data["targets"][0]["counts"]
        self.assertEqual(counts[staging.STATUS_DOWNLOADED], 1)
        self.assertEqual(counts[staging.STATUS_PENDING], 1)
        _, out = self.run_quiet(self.svc.print_status, data)
        self.assertIn("状态统计", out)
        self.assertIn(self.pending + "/p.jpg", out)


class ScanTest(StagingTestBase):
    def test_scan_dedupe_dry_run_and_idempotent(self):
        self.remote.add_file(self.pending + "/a/x.jpg", b"X")
        self.remote.add_file(self.pending + "/b/x.jpg", b"X")
        self.remote.add_file(self.pending + "/c/y.jpg", b"Y")
        self.svc.init_target(self.target)

        before = {p: dict(v) for p, v in self.remote.items.items()}
        snap = self.statuses()
        _, out = self.run_quiet(self.svc.scan_pending, self.target, dry_run=True)
        self.assertIn("TRASH", out)
        self.assertEqual(self.remote.items, before)
        self.assertEqual(self.statuses(), snap)
        self.assertEqual(self.remote.move_calls, [])

        self.svc.scan_pending(self.target)
        self.assertIn(self.pending + "/a/x.jpg", self.remote.items)
        self.assertIn(self.pending + "/c/y.jpg", self.remote.items)
        self.assertNotIn(self.pending + "/b/x.jpg", self.remote.items)
        trashed = [p for p, v in self.remote.items.items()
                   if "/_dedupe_trash/" in p and int(v.get("isdir") or 0) == 0]
        self.assertEqual(len(trashed), 1)
        self.assertIn("/b/x.jpg", trashed[0])
        st = self.statuses()
        self.assertEqual(st[self.pending + "/a/x.jpg"], staging.STATUS_PENDING)
        self.assertEqual(st[self.pending + "/c/y.jpg"], staging.STATUS_PENDING)
        deduped = [p for p in st if p.endswith("x.jpg__fsid1006")]
        self.assertEqual(len(deduped), 1)
        self.assertEqual(st[deduped[0]], staging.STATUS_DEDUPED)

        calls = len(self.remote.move_calls)
        self.svc.scan_pending(self.target)
        self.assertEqual(len(self.remote.move_calls), calls)

    def test_identical_tree_is_detected_and_recursively_deduped(self):
        self.remote.add_file(self.pending + "/batch1/seestar/one.jpg", b"1")
        self.remote.add_file(self.pending + "/batch1/seestar/two.jpg", b"2")
        self.remote.add_file(self.pending + "/batch2/seestar/one.jpg", b"1")
        self.remote.add_file(self.pending + "/batch2/seestar/two.jpg", b"2")
        self.svc.init_target(self.target)
        result, _ = self.run_quiet(self.svc.scan_pending, self.target)
        self.assertEqual(len(result["identical"]), 1)
        self.assertEqual(len(result["confirmed"]), 2)   # 两个重复文件都进回收目录

    def test_trash_goes_to_target_root_and_empty_dirs_are_pruned(self):
        self.remote.add_file(self.pending + "/S30P/2024/b.fit", b"B")
        self.remote.add_file(self.pending + "/S30P/b_dup.fit", b"B")
        self.svc.scan_pending(self.target)

        trashed = [p for p, v in self.remote.items.items()
                   if "/_dedupe_trash/" in p and int(v.get("isdir") or 0) == 0]
        self.assertEqual(len(trashed), 1)
        self.assertTrue(trashed[0].startswith(self.target + "/_dedupe_trash/"))
        self.assertFalse(any("/待下载/_dedupe_trash" in p for p in self.remote.items))

        # 重复文件搬走后，空的 2024 目录应清理；型号一级目录保留
        self.assertNotIn(self.pending + "/S30P/2024", self.remote.items)
        self.assertIn(self.pending + "/S30P", self.remote.items)


class MatchTest(StagingTestBase):
    def test_match_dry_run_then_move_and_idempotent(self):
        self.remote.add_file(self.pending + "/proj/p.jpg", b"PHOTO")
        self.svc.init_target(self.target)
        local = self.dir / "downloads" / "p.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"PHOTO")

        _, out = self.run_quiet(self.svc.match_local, self.target, [str(local.parent)],
                                dry_run=True)
        self.assertIn("MOVE", out)
        self.assertIn(self.pending + "/proj/p.jpg", self.remote.items)
        self.assertEqual(self.statuses()[self.pending + "/proj/p.jpg"],
                         staging.STATUS_PENDING)

        self.svc.match_local(self.target, [str(local.parent)])
        dest = self.downloaded + "/proj/p.jpg"
        self.assertIn(dest, self.remote.items)
        row = self.store.get_file(self.target, cloud_path=dest)
        self.assertEqual(row["status"], staging.STATUS_DOWNLOADED)
        self.assertEqual(row["local_path"], str(local))
        self.assertEqual(row["local_md5"], _md5(b"PHOTO"))
        self.assertEqual(row["confirmed"], 0)

        calls = len(self.remote.move_calls)
        result, _ = self.run_quiet(self.svc.match_local, self.target, [str(local.parent)])
        self.assertEqual(result["matched"], [])
        self.assertEqual(len(self.remote.move_calls), calls)

    def test_match_works_without_prior_scan(self):
        # 用户上传后直接 match：云端待下载文件尚未进状态库，也应能匹配
        self.remote.add_file(self.pending + "/fresh/p.jpg", b"FRESH")
        local = self.dir / "downloads" / "p.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"FRESH")
        result, _ = self.run_quiet(self.svc.match_local, self.target, [str(local.parent)])
        self.assertEqual(result["moved"], 1)
        row = self.store.get_file(self.target, cloud_path=self.downloaded + "/fresh/p.jpg")
        self.assertEqual(row["status"], staging.STATUS_DOWNLOADED)
        self.assertEqual(row["local_path"], str(local))

    def test_match_skips_file_whose_size_not_in_pending(self):
        self.remote.add_file(self.pending + "/p.jpg", b"PHOTO")
        self.svc.init_target(self.target)
        local = self.dir / "downloads" / "other.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"OTHER-LONGER")
        result, _ = self.run_quiet(self.svc.match_local, self.target, [str(local.parent)])
        self.assertEqual(result["matched"], [])

    def test_match_prunes_empty_pending_subdir(self):
        self.remote.add_file(self.pending + "/S50P/sub/p.jpg", b"PHOTO")
        local = self.dir / "downloads" / "p.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"PHOTO")
        self.svc.match_local(self.target, [str(local.parent)])

        self.assertIn(self.downloaded + "/S50P/sub/p.jpg", self.remote.items)
        self.assertNotIn(self.pending + "/S50P/sub", self.remote.items)
        self.assertIn(self.pending + "/S50P", self.remote.items)


class ConfirmTest(StagingTestBase):
    def _seed_downloaded(self, name, data, local_path):
        path = self.downloaded + "/" + name
        fid = self.remote.add_file(path, data)
        self.store.upsert_file(
            self.target, path, fs_id=fid, size=len(data), md5=_md5(data),
            status=staging.STATUS_DOWNLOADED, local_path=local_path,
            local_size=len(data), local_md5=_md5(data),
        )
        return path

    def test_confirm_dry_run_delete_and_local_missing(self):
        good = self.dir / "downloads" / "good.jpg"
        good.parent.mkdir(parents=True)
        good.write_bytes(b"GOOD")
        p_good = self._seed_downloaded("good.jpg", b"GOOD", str(good))
        p_missing = self._seed_downloaded("missing.jpg", b"MISS", str(self.dir / "nope.jpg"))

        _, out = self.run_quiet(self.svc.confirm_delete, self.target, dry_run=True)
        self.assertIn("DELETE", out)
        self.assertIn("MARK-已删", out)
        self.assertIn(p_good, self.remote.items)
        self.assertIn(p_missing, self.remote.items)
        self.assertEqual(self.statuses()[p_good], staging.STATUS_DOWNLOADED)
        self.assertEqual(self.remote.delete_calls, [])

        self.svc.confirm_delete(self.target)
        self.assertNotIn(p_good, self.remote.items)
        self.assertIn(p_missing, self.remote.items)   # 本地缺失不删云端
        st = self.statuses()
        self.assertEqual(st[p_good], staging.STATUS_CLOUD_DELETED)
        self.assertEqual(st[p_missing], staging.STATUS_LOCAL_DELETED)

        calls = len(self.remote.delete_calls)
        self.svc.confirm_delete(self.target)
        self.assertEqual(len(self.remote.delete_calls), calls)

    def test_confirm_skips_changed_local_file(self):
        local = self.dir / "downloads" / "changed.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"CHANGED")
        path = self._seed_downloaded("changed.jpg", b"ORIGINAL", str(local))
        result, _ = self.run_quiet(self.svc.confirm_delete, self.target)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(len(result["changed"]), 1)
        self.assertIn(path, self.remote.items)
        self.assertEqual(self.statuses()[path], staging.STATUS_DOWNLOADED)

    def test_confirm_prunes_empty_downloaded_subdir(self):
        good = self.dir / "downloads" / "good.jpg"
        good.parent.mkdir(parents=True)
        good.write_bytes(b"GOOD")
        self._seed_downloaded("S50P/sub/good.jpg", b"GOOD", str(good))
        self.svc.confirm_delete(self.target)

        self.assertNotIn(self.downloaded + "/S50P/sub", self.remote.items)
        self.assertIn(self.downloaded + "/S50P", self.remote.items)

    def test_sync_status_marks_local_deleted_without_touching_cloud(self):
        local = self.dir / "gone.jpg"
        path = self._seed_downloaded("gone.jpg", b"GONE", str(local))
        result, _ = self.run_quiet(self.svc.sync_status, self.target, check_local=True)
        self.assertEqual(len(result["marked"]), 1)
        self.assertEqual(self.statuses()[path], staging.STATUS_LOCAL_DELETED)
        self.assertIn(path, self.remote.items)
        self.assertEqual(self.remote.delete_calls, [])


class BackupTest(StagingTestBase):
    def test_backup_dedupe_dry_run_and_idempotent(self):
        self.remote.add_file("/合格素材/项目A/a.jpg", b"A")
        self.remote.add_file("/合格素材/项目A/sub/copy.jpg", b"A")
        self.remote.add_file("/合格素材/项目A/b.jpg", b"B")
        before = {p: dict(v) for p, v in self.remote.items.items()}

        _, out = self.run_quiet(staging.backup_merge, self.svc, "/合格素材/项目A",
                                dry_run=True)
        self.assertIn("TRASH", out)
        self.assertEqual(self.remote.items, before)
        self.assertEqual(self.remote.move_calls, [])

        result, _ = self.run_quiet(staging.backup_merge, self.svc, "/合格素材/项目A")
        self.assertEqual(len(result["trash"]), 1)
        self.assertIn("/合格素材/项目A/a.jpg", self.remote.items)
        self.assertIn("/合格素材/项目A/b.jpg", self.remote.items)
        self.assertNotIn("/合格素材/项目A/sub/copy.jpg", self.remote.items)
        self.assertTrue(any("/_dedupe_trash/sub/copy.jpg" in p for p in self.remote.items))

        calls = len(self.remote.move_calls)
        self.run_quiet(staging.backup_merge, self.svc, "/合格素材/项目A")
        self.assertEqual(len(self.remote.move_calls), calls)

    def test_backup_source_conflict_report_and_rename(self):
        self.remote.add_file("/合格素材/项目A/a.jpg", b"OLD")
        self.remote.add_file("/合格素材/_incoming/项目A/a.jpg", b"NEW")
        self.remote.add_file("/合格素材/_incoming/项目A/b.jpg", b"B")

        result, out = self.run_quiet(
            staging.backup_merge, self.svc, "/合格素材/项目A",
            ["/合格素材/_incoming/项目A"], "report",
        )
        self.assertEqual(len(result["conflicts"]), 1)
        self.assertIn("CONFLICT", out)
        self.assertIn("/合格素材/_incoming/项目A/a.jpg", self.remote.items)
        self.assertIn("/合格素材/项目A/b.jpg", self.remote.items)

        # 第二次改用 rename：同名不同内容改名保留两份
        self.remote.add_file("/合格素材/_incoming2/项目A/a.jpg", b"NEW2")
        result, _ = self.run_quiet(
            staging.backup_merge, self.svc, "/合格素材/项目A",
            ["/合格素材/_incoming2/项目A"], "rename",
        )
        self.assertIn("/合格素材/项目A/a__merged.jpg", self.remote.items)
        self.assertIn("/合格素材/项目A/a.jpg", self.remote.items)
        self.assertEqual(self.remote.items["/合格素材/项目A/a.jpg"]["md5"], _md5(b"OLD"))

    def test_backup_planned_move_deduped_uses_source_path(self):
        # 计划移动到 root/sub/a.jpg 后，发现 root/a.jpg 已同内容；应撤销 MOVE，
        # 从真实源路径直接入回收目录（不能去移动尚未存在的目标路径）。
        self.remote.add_file("/合格素材/项目A/a.jpg", b"A")
        self.remote.add_file("/合格素材/_incoming/项目A/sub/a.jpg", b"A")
        result, _ = self.run_quiet(
            staging.backup_merge, self.svc, "/合格素材/项目A",
            ["/合格素材/_incoming/项目A"],
        )
        self.assertEqual(len(result["moves"]), 0)
        self.assertEqual(len(result["trash"]), 1)
        self.assertIn("/合格素材/项目A/a.jpg", self.remote.items)
        self.assertNotIn("/合格素材/_incoming/项目A/sub/a.jpg", self.remote.items)
        self.assertTrue(any("/_dedupe_trash/sub/a.jpg" in p for p in self.remote.items))

    def test_backup_rejects_nested_or_root(self):
        with self.assertRaises(staging.StagingError):
            staging.backup_merge(self.svc, "/", dry_run=True)
        with self.assertRaises(staging.StagingError):
            staging.backup_merge(self.svc, "/合格素材/项目A",
                                 ["/合格素材/项目A/sub"], dry_run=True)


class RefreshTest(StagingTestBase):
    """0.7.0：云端 → 状态库对账，覆盖手动搬动。"""

    def test_refresh_registers_cloud_tree(self):
        self.remote.add_file(self.pending + "/S50P/a.fit", b"A")
        self.remote.add_file(self.downloaded + "/S50P/b.fit", b"B")
        result, out = self.run_quiet(self.svc.refresh_status, self.target)
        self.assertEqual((result["pending"], result["downloaded"]), (1, 1))
        self.assertEqual(result["registered"], 2)
        self.assertEqual(result["missing"], [])   # 新登记项不能被误报为云端未找到
        st = self.statuses()
        self.assertEqual(st[self.pending + "/S50P/a.fit"], staging.STATUS_PENDING)
        self.assertEqual(st[self.downloaded + "/S50P/b.fit"], staging.STATUS_DOWNLOADED)
        self.assertIn("staging-refresh", out)

    def test_refresh_detects_manual_move_same_fsid(self):
        fid = self.remote.add_file(self.pending + "/S50P/a.fit", b"A")
        self.svc.refresh_status(self.target)
        item = self.remote.items.pop(self.pending + "/S50P/a.fit")
        item["path"] = self.downloaded + "/S50P/a.fit"
        self.remote.items[item["path"]] = item

        result, _ = self.run_quiet(self.svc.refresh_status, self.target)
        self.assertEqual(len(result["moved"]), 1)
        row = self.store.get_file(self.target, fs_id=fid)
        self.assertEqual(row["status"], staging.STATUS_DOWNLOADED)
        self.assertEqual(row["cloud_path"], self.downloaded + "/S50P/a.fit")

    def test_refresh_detects_move_with_new_fsid_by_content(self):
        self.remote.add_file(self.pending + "/S50P/a.fit", b"AAA")
        self.svc.refresh_status(self.target)
        item = self.remote.items.pop(self.pending + "/S50P/a.fit")
        item["path"] = self.downloaded + "/S50P/a.fit"
        item["fs_id"] = 99999
        self.remote.items[item["path"]] = item

        result, _ = self.run_quiet(self.svc.refresh_status, self.target)
        self.assertEqual(len(result["moved"]), 1)
        row = self.store.get_file(self.target, fs_id=99999)
        self.assertEqual(row["status"], staging.STATUS_DOWNLOADED)

    def test_refresh_reports_missing_without_changing_status(self):
        path = self.pending + "/gone.fit"
        self.remote.add_file(path, b"G")
        self.svc.refresh_status(self.target)
        del self.remote.items[path]

        result, out = self.run_quiet(self.svc.refresh_status, self.target)
        self.assertEqual(len(result["missing"]), 1)
        self.assertEqual(self.statuses()[path], staging.STATUS_PENDING)
        self.assertIn("云端未找到", out)

    def test_refresh_dry_run_does_not_write(self):
        self.remote.add_file(self.pending + "/a.fit", b"A")
        result, _ = self.run_quiet(self.svc.refresh_status, self.target, dry_run=True)
        self.assertEqual(result["registered"], 1)
        self.assertEqual(self.store.list_files(self.target), [])


class ParserTest(unittest.TestCase):
    def test_new_commands_are_registered(self):
        parser = baidu.build_parser()
        cases = [
            ["staging-init", "--target", "/seestar"],
            ["staging-scan", "--target", "/seestar"],
            ["staging-match", "--target", "/seestar", "--download-dir", "/tmp/dl"],
            ["staging-confirm", "--target", "/seestar"],
            ["staging-status", "--target", "/seestar", "--check-local"],
            ["staging-refresh", "--target", "/seestar"],
            ["backup-merge", "--root", "/合格素材/项目A", "--on-conflict", "rename"],
        ]
        for argv in cases:
            args = parser.parse_args(argv)
            self.assertEqual(args.cmd, argv[0])
            if argv[0] != "staging-status":
                self.assertTrue(hasattr(args, "dry_run"))

    def test_staging_target_defaults_to_seestar(self):
        parser = baidu.build_parser()
        for command in ("staging-init", "staging-scan", "staging-confirm",
                        "staging-status", "staging-refresh"):
            self.assertEqual(parser.parse_args([command]).target, "/seestar")
        args = parser.parse_args(["staging-status", "--all"])
        self.assertTrue(args.all)


if __name__ == "__main__":
    unittest.main()
