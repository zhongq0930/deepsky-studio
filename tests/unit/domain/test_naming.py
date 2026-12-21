"""目标名归一、面板拆分与天文夜归属。"""
from __future__ import annotations

from deepsky_studio.domain.model.naming import (
    canonical_target_name,
    night_of,
    split_panel,
    target_from_filename,
)


def test_spaces_are_removed_for_catalog_names():
    assert canonical_target_name("M 16") == "M16"
    assert canonical_target_name("M16") == "M16"
    assert canonical_target_name("IC 1318B") == "IC1318B"


def test_numeric_underscore_suffix_is_panel():
    assert split_panel("M16_1") == ("M16", "1")
    assert split_panel("M 16_12") == ("M 16", "12")
    assert canonical_target_name("M16_1") == "M16"


def test_letter_suffix_is_not_panel():
    assert split_panel("IC 1318B") == ("IC 1318B", None)
    assert canonical_target_name("IC 1318B") == "IC1318B"


def test_target_from_seestar_filename():
    assert target_from_filename("Light_IC 1318B_10.0s_LP_20260901-010135.fit") == "IC 1318B"
    assert target_from_filename("Light_M 16_10.0s_LP_20260901-010135.fit") == "M 16"
    assert target_from_filename("random.fit") == ""


def test_night_of_uses_local_noon_boundary():
    # UTC 17:01 = 上海次日 01:01 → 归前一天
    assert night_of("2026-08-31T17:01:00", tz="Asia/Shanghai") == "2026-08-31"
    # 上海 23:00 仍属于当天夜
    assert night_of("2026-09-01T15:00:00Z", tz="Asia/Shanghai") == "2026-09-01"


def test_night_of_filename_fallback():
    assert night_of("", "Light_M 16_10.0s_LP_20260901-010135.fit",
                    tz="Asia/Shanghai") == "2026-08-31"
