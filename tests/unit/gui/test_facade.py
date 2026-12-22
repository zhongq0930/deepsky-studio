"""第五期：GuiFacade 五页数据与首启向导（无 Qt）。"""
from __future__ import annotations

from deepsky_studio.app.composition import build_container
from deepsky_studio.gui import GuiFacade, SetupSpec


def test_facade_setup_and_page_rows(tmp_path):
    container = build_container(tmp_path / "data" / "library.db")
    facade = GuiFacade(container)
    try:
        assert facade.needs_setup() is True

        result = facade.setup(SetupSpec(catalogs=("messier",)))
        assert result["device"] == "seestar-s50"
        assert result["catalogs"]["messier"] > 0
        assert facade.needs_setup() is False

        assert facade.plan_rows() == []
        assert facade.channel_rows() == []
        assert facade.library_rows() == []
        assert facade.reshoot_rows() == []

        config = facade.config_rows()
        assert any(row["kind"] == "设备" and row["name"] == "seestar-s50" for row in config)
        assert any(row["kind"] == "站点" for row in config)
        assert facade.catalog_ids() == ["messier"]
        assert facade.data_root() == tmp_path / "data"
    finally:
        facade.close()


def test_setup_spec_defaults():
    spec = SetupSpec()
    assert spec.device == "seestar-s50"
    assert spec.timezone == "Asia/Shanghai"
    assert spec.catalogs == ()
