"""0.6.0 静态站点导出：schema、隐私、空数据与站点资源完整性。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from deepsky_studio import __version__
from deepsky_studio.adapters.imaging.frame_reader import FrameData
from deepsky_studio.app.bootstrap import ensure_device
from deepsky_studio.app.composition import build_container
from deepsky_studio.app.paths import DataRoots
from deepsky_studio.services.import_service import ImportService
from deepsky_studio.services.site_service import (
    SITE_ASSETS,
    SITE_SCHEMA,
    SiteService,
    default_site_dir,
)

_ABS_PATTERNS = (re.compile(r"^/"), re.compile(r"^[A-Za-z]:[\\/]"),
                 re.compile(r"^\\\\"))


class FakeReader:
    def __init__(self):
        self.calls: list[str] = []

    def read(self, path, keep_pixels: bool = False) -> FrameData:
        self.calls.append(str(path))
        name = Path(path).stem
        return FrameData(
            path=str(path), data=None, width=8, height=8, bit_depth=16,
            content_hash=f"hash-{name}", exposure_s=600.0,
            date_obs="2026-12-19T15:00:00+00:00", object_name="M42",
            filter="HA", gain=100.0, binning=1, pixel_size_um=2.9,
        )


def _site(roots, container) -> SiteService:
    return SiteService(
        roots, container.target_repo, container.channel_repo,
        container.session_repo, container.plan_repo, container.device_repo,
        container.artifact_repo, settings_repo=container.settings_repo,
    )


@pytest.fixture()
def library(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    container = build_container(roots.library_db, roots=roots)
    ensure_device(container, "seestar-s50",
                  Path(container.resources_dir) / "profiles" / "seestar-s50.yaml")
    group = roots.targets / "M42" / "seestar-s50" / "2026-12-19"
    group.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(6):
        path = group / f"f{index}.fit"
        path.write_bytes(b"")
        paths.append(str(path))
    ImportService(FakeReader(), container.session_repo, container.frame_repo,
                  container.target_repo, channel_repo=container.channel_repo,
                  catalog_repo=container.catalog_repo, timezone="Asia/Shanghai",
                  roots=roots).import_files(paths, device_id="seestar-s50",
                                            site_id=None, source_dir=group)
    yield roots, container
    container.db.close()


def _overview_all_paths(payload) -> list[str]:
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            found.append(node)

    walk(payload)
    return found


def test_export_writes_data_and_static_assets(library, tmp_path):
    roots, container = library
    exported = _site(roots, container).export(tmp_path / "site")

    assert set(SITE_ASSETS) <= set(exported.files)
    assert {"data.json", "data.js"} <= set(exported.files)
    out = tmp_path / "site"
    html = (out / "index.html").read_text(encoding="utf-8")
    for name in ("styles.css", "app.js", "data.js", "demo.js"):
        assert name in html, f"index.html 未引用 {name}"
    assert "window.DEEPSKY_DATA" in (out / "data.js").read_text(encoding="utf-8")

    payload = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert payload["schema"] == SITE_SCHEMA
    assert payload["version"] == __version__
    assert payload["generated_at"]
    for key in ("overview", "targets", "sessions", "plans", "artifacts",
                "screening", "privacy"):
        assert key in payload, f"缺少 {key}"

    overview = payload["overview"]
    assert overview["sessions"] == 1
    assert overview["frames"] == 6
    assert overview["unscreened"] == 6
    assert overview["accepted"] == 0
    assert payload["screening"]["pending_frames"] == 6
    assert payload["targets"][0]["designation"] == "M42"
    assert payload["targets"][0]["channels"][0]["channel"] == "HA"


def test_payload_has_no_absolute_paths_by_default(library):
    roots, container = library
    service = _site(roots, container)
    payload = service.payload()
    text = json.dumps(payload, ensure_ascii=False)

    assert str(roots.root) not in text
    assert str(roots.vault_root) not in text
    for value in _overview_all_paths(payload):
        for pattern in _ABS_PATTERNS:
            assert not pattern.match(value), f"泄漏绝对路径：{value}"
    session = payload["sessions"][0]
    assert session["source"] and not session["source"].startswith("/")
    assert "source_abs" not in session

    private = service.payload(include_paths=True)
    assert private["sessions"][0]["source_abs"].startswith("/")


def test_export_contains_plans_artifacts_and_channels(library):
    roots, container = library
    session = container.session_repo.list()[0]
    target_id = int(session["target_id"])
    container.channel_repo.upsert(target_id, "HA", ideal_h=2.0)
    with container.db.transaction() as conn:
        conn.execute(
            """INSERT INTO plan_night(id, device_profile_id, night_date, is_active)
               VALUES (1,'seestar-s50','2026-12-23',1)""")
        conn.execute(
            """INSERT INTO plan_slot(plan_night_id, target_id, start_utc, end_utc,
                 planned_exposure_min, status, filter, max_alt_deg)
               VALUES (1,?,'2026-12-23T13:20:00+00:00','2026-12-23T14:20:00+00:00',
                       60,'PLANNED','HA',62.4)""", (target_id,))
    artifact_id = container.artifact_repo.register(
        target_id, "FINAL", file_path=str(roots.finals / "M42.jpg"), file_format="JPG")
    container.artifact_repo.record_acceptance(artifact_id, target_id, "ACCEPTED")

    payload = _site(roots, container).payload()

    assert payload["plans"] and payload["plans"][0]["status"] == "PLANNED"
    assert payload["artifacts"][0]["decision"] == "ACCEPTED"
    assert payload["artifacts"][0]["file"] == "finals/M42.jpg"
    channel = payload["targets"][0]["channels"][0]
    assert channel["ideal_hours"] == 2.0
    assert channel["gap_hours"] == pytest.approx(1.0)
    assert payload["targets"][0]["gap_hours"] == pytest.approx(1.0)


def test_empty_library_exports_zero_overview(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    container = build_container(roots.library_db, roots=roots)
    try:
        payload = _site(roots, container).payload()
        assert payload["overview"]["targets"] == 0
        assert payload["overview"]["frames"] == 0
        assert payload["overview"]["effective_hours"] == 0
        assert payload["targets"] == [] and payload["sessions"] == []
        assert payload["screening"]["pending_frames"] == 0
    finally:
        container.db.close()


def test_site_sources_are_self_contained():
    site_dir = default_site_dir()
    for name in SITE_ASSETS:
        assert (site_dir / name).is_file(), f"缺少静态资源 {name}"
    app_js = (site_dir / "app.js").read_text(encoding="utf-8")
    css = (site_dir / "styles.css").read_text(encoding="utf-8")
    assert "window.DEEPSKY_DATA" in app_js
    assert "http://" not in app_js and "https://" not in app_js
    assert "http://" not in css and "https://" not in css
    assert "--bg" in css


def test_demo_payload_is_valid_and_matches_schema():
    demo = (default_site_dir() / "demo.js").read_text(encoding="utf-8")
    body = demo[demo.index("window.DEEPSKY_DATA"):]
    body = body.split("=", 1)[1].strip().rstrip(";").strip()
    payload = json.loads(body)
    assert payload["schema"] == SITE_SCHEMA
    assert payload["targets"] and payload["sessions"]
    for key in ("overview", "targets", "sessions", "plans", "artifacts", "screening"):
        assert key in payload
    assert payload["screening"]["csv_contract"]["status_column"]
