"""domain/geometry 构图预警单测。"""
from deepsky_studio.domain.geometry import framing_warning


def test_point_source_is_ok():
    f = framing_warning(0.0, 1.28, 0.72)
    assert f.status == "刚好"


def test_too_small():
    # 目标长边 8' vs FOV 短边 43' → fill=0.19 < 0.30 → 太小
    f = framing_warning(8.0, 1.28, 0.72)
    assert f.status == "太小"


def test_fits():
    # 目标长边 30' vs FOV 短边 43' → fill=0.70 → 刚好
    f = framing_warning(30.0, 1.28, 0.72)
    assert f.status == "刚好"


def test_rotate():
    # 目标长边 60' > FOV 短边 43' 但 < 长边 77' → 旋转构图
    f = framing_warning(60.0, 1.28, 0.72)
    assert f.status == "旋转构图"


def test_mosaic():
    # 目标长边 178' > FOV 长边 77' → 需拼接
    f = framing_warning(178.0, 1.28, 0.72)
    assert f.status == "需拼接"
