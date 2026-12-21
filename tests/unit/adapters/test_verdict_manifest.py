"""外部筛片清单读取：PI SubframeSelector CSV / AstroStack CSV。"""
from __future__ import annotations

from deepsky_studio.adapters.verdict import VerdictManifest


def test_pi_subframe_selector_approved_column(tmp_path):
    path = tmp_path / "pi.csv"
    path.write_text(
        "FileName,Approved,Weight,FWHM\n"
        "a.fit,1,0.5,3.2\n"
        "b.fit,0,0.5,5.0\n"
        "c.fit,1,0.5,3.4\n",
        encoding="utf-8",
    )
    manifest = VerdictManifest.load(path)
    assert manifest.source == "PI SubframeSelector"
    assert manifest.count == 3
    assert manifest.rejected_count == 1
    assert manifest.status_for("sub/a.fit").accepted is True
    assert manifest.status_for("sub/b.fit").accepted is False
    assert manifest.status_for("sub/b.fit").reason


def test_astrostack_report_with_comment_and_chinese_headers(tmp_path):
    path = tmp_path / "筛选报告.csv"
    path.write_text(
        "# AstroStack 筛选报告\n"
        "文件,判定,星点数\n"
        "a.fit,OK,120\n"
        "b.fit,BAD,20\n"
        "c.fit,拖尾,10\n",
        encoding="utf-8-sig",
    )
    manifest = VerdictManifest.load(path)
    assert manifest.source == "AstroStack"
    assert manifest.count == 3
    assert manifest.rejected_count == 2
    assert manifest.status_for("a.fit").accepted is True
    assert manifest.status_for("b.fit").accepted is False
    assert manifest.status_for("c.fit").accepted is False


def test_manifest_directory_picks_csv(tmp_path):
    (tmp_path / "筛选报告.csv").write_text(
        "文件,判定\na.fit,OK\nb.fit,BAD\n", encoding="utf-8")
    manifest = VerdictManifest.load(tmp_path)
    assert manifest.count == 2
    assert manifest.rejected_count == 1
