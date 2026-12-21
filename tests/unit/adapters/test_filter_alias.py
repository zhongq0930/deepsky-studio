"""滤镜别名归一测试（S2-8）。"""
from __future__ import annotations

from deepsky_studio.adapters.imaging import FilterAliasNormalizer
from deepsky_studio.app.paths import default_resources


def _normalizer() -> FilterAliasNormalizer:
    return FilterAliasNormalizer(default_resources() / "rules" / "filter_alias.yaml")


def test_lp_aliases_collapse_to_one_channel():
    n = _normalizer()
    for raw in ("LP", "LP-", "lp ", "光害", "Light Pollution"):
        assert n.normalize(raw) == "LP"


def test_hydrogen_and_oxygen_aliases():
    n = _normalizer()
    assert n.normalize("H-alpha") == "HA"
    assert n.normalize("Hα") == "HA"
    assert n.normalize("O3") == "OIII"
    assert n.normalize("S-II") == "SII"


def test_empty_filter_becomes_unknown():
    n = _normalizer()
    assert n.normalize(None) == "UNKNOWN"
    assert n.normalize("   ") == "UNKNOWN"


def test_unlisted_filter_keeps_uppercase_name():
    n = _normalizer()
    assert n.normalize("  sho  ") == "SHO"
