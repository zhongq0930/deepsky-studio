"""第九期：vault/workspace 选择器、保存配置与整理前置检查。"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from deepsky_studio.app.composition import build_container
from deepsky_studio.gui import GuiFacade, SetupSpec
from deepsky_studio.services.preflight_service import PreflightError, PreflightService


def write_fits(path: Path, value: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "HA"
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.writeto(path, overwrite=True)


def make_facade(tmp_path, roots=None):
    container = build_container(tmp_path / "data" / "library.db", roots=roots)
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    return facade


def test_save_storage_roots_updates_and_persists(tmp_path):
    facade = make_facade(tmp_path)
    assert facade.storage_configured() is False

    saved = facade.save_storage_roots(str(tmp_path / "vault"), str(tmp_path / "ws"))

    assert saved["configured"] is True
    assert facade.roots.vault_root == (tmp_path / "vault").resolve()
    assert facade.roots.workspace_root == (tmp_path / "ws").resolve()
    assert (tmp_path / "vault" / "targets").is_dir()

    # 同一个库重新打开 GUI：配置仍然生效
    again = GuiFacade(build_container(tmp_path / "data" / "library.db"))
    try:
        assert again.storage_settings()["vault_root"] == str((tmp_path / "vault").resolve())
    finally:
        again.close()
    facade.close()


def test_unwritable_vault_error_contains_path(tmp_path):
    facade = make_facade(tmp_path)
    vault = tmp_path / "readonly-vault"
    vault.mkdir()
    os.chmod(vault, 0o555)
    try:
        with pytest.raises(ValueError) as excinfo:
            facade.save_storage_roots(str(vault), str(tmp_path / "ws"))
        message = str(excinfo.value)
        assert str(vault.resolve()) in message
        assert "不可写" in message and "建议" in message
    finally:
        os.chmod(vault, 0o755)
        facade.close()


def test_source_equals_vault_blocks_move_and_offers_index_only(tmp_path):
    facade = make_facade(tmp_path)
    source = tmp_path / "shots"
    write_fits(source / "a.fit")
    facade.save_storage_roots(str(source), str(tmp_path / "ws"))

    preview = facade.organize_preview(str(source))
    assert preview["preflight"]["blocking"] is True
    codes = {issue["code"] for issue in preview["preflight"]["issues"]}
    assert "SOURCE_IS_VAULT" in codes
    assert str(source.resolve()) in preview["preflight"]["errors_text"]
    assert "仅入库/索引" in preview["preflight"]["errors_text"]

    with pytest.raises(PreflightError) as excinfo:
        facade.organize_apply(str(source), "seestar-s50")
    assert str(source.resolve()) in str(excinfo.value)

    # 阻止移动后，仍可仅入库（索引）——素材原地不动
    result = facade.index_material(str(source), "seestar-s50")
    assert result["new"] == 1 and (source / "a.fit").is_file()
    facade.close()


def test_vault_inside_source_blocks_move(tmp_path):
    facade = make_facade(tmp_path)
    source = tmp_path / "shots"
    write_fits(source / "a.fit")
    facade.save_storage_roots(str(source / "cloud"), str(tmp_path / "ws"))

    report = PreflightService().check(source, source / "cloud", tmp_path / "ws")

    assert report.blocking
    codes = {issue.code for issue in report.issues}
    assert "VAULT_INSIDE_SOURCE" in codes
    assert str((source / "cloud").resolve()) in report.errors_text()
    facade.close()


def test_readonly_and_cloud_placeholder_report_file_paths(tmp_path):
    facade = make_facade(tmp_path)
    source = tmp_path / "shots"
    write_fits(source / "good.fit")
    readonly = source / "readonly.fit"
    write_fits(readonly)
    placeholder = source / "cloud.fit.icloud"
    placeholder.write_text("placeholder", encoding="utf-8")
    os.chmod(readonly, 0o444)
    try:
        report = PreflightService().check(source, tmp_path / "vault", tmp_path / "ws")
        codes = {issue.code for issue in report.issues}
        assert {"FILE_READONLY", "FILE_CLOUD_PLACEHOLDER"} <= codes
        text = report.errors_text()
        assert str(readonly) in text and "只读" in text
        assert str(placeholder) in text and "云占位" in text
    finally:
        os.chmod(readonly, 0o644)
        facade.close()


def test_path_too_long_reports_full_path(tmp_path):
    facade = make_facade(tmp_path)
    long_source = tmp_path / ("x" * 260)
    report = PreflightService().check(long_source, tmp_path / "vault", tmp_path / "ws")
    codes = {issue.code for issue in report.issues}
    assert "PATH_TOO_LONG" in codes
    assert str(long_source) in report.errors_text()
    facade.close()
