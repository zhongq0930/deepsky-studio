"""0.5.2：入库不再保留整批像素数组（`MemoryError: unable to allocate 15.8MiB` 回归）。

- 路径已在库中：第二次入库不再读文件；
- 流式入库：峰值 RSS 增量应远低于“帧数 × 帧大小”（对照修复前 1000 帧 ≈ +128MB）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from deepsky_studio.adapters.imaging.frame_reader import FrameData
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    ChannelRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.services.import_service import ImportService


class CountingReader:
    """假读取器：记录被读过的路径，返回不含像素的元数据。"""

    def __init__(self, dates: dict[str, str] | None = None):
        self.calls: list[str] = []
        self._dates = dates or {}

    def read(self, path, keep_pixels: bool = False) -> FrameData:
        assert keep_pixels is False, "入库不应请求像素"
        self.calls.append(str(path))
        name = Path(path).stem
        return FrameData(
            path=str(path), data=None, width=10, height=10, bit_depth=16,
            content_hash=f"hash-{name}", exposure_s=600.0,
            date_obs=self._dates.get(name, "2026-12-19T15:00:00+00:00"),
            object_name="M42", filter="HA", gain=100.0, binning=2,
            pixel_size_um=2.9,
        )


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    with database.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO device_profile(id, display_name) VALUES (?,?)",
                     ("seestar-s50", "S50"))
    yield database
    database.close()


def _service(db, reader) -> ImportService:
    return ImportService(
        reader, SessionRepo(db), FrameRepo(db), TargetRepo(db),
        channel_repo=ChannelRepo(db), catalog_repo=CatalogRepo(db),
        timezone="Asia/Shanghai",
    )


def test_second_import_skips_reading_existing_paths(tmp_path, db):
    for name in ("a.fit", "b.fit"):
        (tmp_path / name).write_bytes(b"")

    reader = CountingReader()
    service = _service(db, reader)

    first = service.import_tree(tmp_path, device_id="seestar-s50")
    assert first.new_frames == 2
    assert len(reader.calls) == 2

    reader.calls.clear()
    second = service.import_tree(tmp_path, device_id="seestar-s50")
    assert second.new_frames == 0
    assert second.duplicate_frames == 2
    assert second.session_ids == first.session_ids
    assert second.reused_sessions == 1      # 复用同一 session，但整批帧不再读盘
    assert reader.calls == []


def test_streamed_import_keeps_session_window(tmp_path, db):
    for name in ("a.fit", "b.fit"):
        (tmp_path / name).write_bytes(b"")
    reader = CountingReader({"a": "2026-12-19T15:00:00+00:00",
                             "b": "2026-12-19T17:30:00+00:00"})

    _service(db, reader).import_tree(tmp_path, device_id="seestar-s50")

    session = SessionRepo(db).list()[0]
    start = datetime.fromisoformat(session["date_start"])
    end = datetime.fromisoformat(session["date_end"])
    assert start < end
    assert session["total_frames"] == 2
    assert session["effective_exposure_h"] == pytest.approx(1200 / 3600)


def test_import_files_accepts_explicit_batch(tmp_path, db):
    """GUI 整理只入库本批落位文件：import_files 接受显式路径清单。"""
    for name in ("a.fit", "b.fit", "c.fit"):
        (tmp_path / name).write_bytes(b"")

    reader = CountingReader()
    result = _service(db, reader).import_files(
        [str(tmp_path / "b.fit")], device_id="seestar-s50", source_dir=tmp_path)

    assert result.scanned_frames == 1 and result.new_frames == 1
    assert [Path(p).name for p in reader.calls] == ["b.fit"]


_MEMORY_SCRIPT = r'''
import os, sys
from pathlib import Path


def status_mb(key):
    try:
        for line in open("/proc/self/status"):
            if line.startswith(key):
                return int(line.split()[1]) / 1024
    except OSError:
        return 0.0
    return 0.0


sys.path.insert(0, os.environ["DS_SRC"])
from deepsky_studio.app.bootstrap import ensure_device
from deepsky_studio.app.composition import build_container
from deepsky_studio.app.paths import DataRoots

work = Path(os.environ["DS_WORK"])
frames = Path(os.environ["DS_FRAMES"])
roots = DataRoots.resolve(work / "data")
roots.ensure()
container = build_container(work / "data" / "library.db", roots=roots)
ensure_device(container, "seestar-s50",
              Path(container.resources_dir) / "profiles" / "seestar-s50.yaml")
base = status_mb("VmRSS:")
result = container.import_service.import_tree(frames, device_id="seestar-s50", site_id=1)
peak = status_mb("VmHWM:")
container.db.close()
print(f"RESULT {result.new_frames} {base:.1f} {peak:.1f}")
'''


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="依赖 /proc 读取 RSS")
def test_import_1000_frames_peak_memory_is_bounded(tmp_path):
    """1000 帧 256×256（131KB/帧）入库：峰值增量必须远低于旧实现（≈+128MB）。"""
    fits = pytest.importorskip("astropy.io.fits")
    import numpy as np

    frames = tmp_path / "frames"
    frames.mkdir()
    data = np.zeros((256, 256), dtype=np.int16)
    for index in range(1000):
        hdu = fits.PrimaryHDU(data=data + index)
        hdu.header["EXPTIME"] = 10.0
        hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
        hdu.header["OBJECT"] = "M42"
        hdu.header["FILTER"] = "HA"
        hdu.writeto(frames / f"f{index:04d}.fit", overwrite=True)

    src = Path(__file__).resolve().parents[3] / "src"
    env = dict(os.environ)
    env["DS_SRC"] = str(src)
    env["DS_WORK"] = str(tmp_path)
    env["DS_FRAMES"] = str(frames)
    completed = subprocess.run([sys.executable, "-c", _MEMORY_SCRIPT],
                               capture_output=True, text=True, env=env, timeout=300)
    assert completed.returncode == 0, completed.stderr
    line = [ln for ln in completed.stdout.splitlines() if ln.startswith("RESULT")][-1]
    _, new_frames, base, peak = line.split()
    assert int(new_frames) == 1000
    growth = float(peak) - float(base)
    assert growth < 64, f"入库 1000 帧峰值增量 {growth:.1f}MB，超过 64MB 阈值"
