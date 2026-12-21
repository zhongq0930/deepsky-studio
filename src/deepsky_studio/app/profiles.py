"""设备画像 YAML 加载（app 层 IO）。差异全在数据，代码零硬编码。"""
from __future__ import annotations

from pathlib import Path

import yaml

from ..domain.model import DeviceProfile


def load_device_profile(yaml_path: str | Path, site_id: int = 1) -> DeviceProfile:
    p = Path(yaml_path)
    with open(p, "r", encoding="utf-8") as f:
        d = yaml.safe_load(f)
    return DeviceProfile(
        id=d["id"],
        display_name=d.get("display_name", d["id"]),
        mount_type=d.get("mount_type", "ALTAZ"),
        sensor_type=d.get("sensor_type", "OSC"),
        focal_length_mm=float(d["focal_length_mm"]),
        aperture_mm=float(d["aperture_mm"]),
        pixel_size_um=float(d["pixel_size_um"]),
        res_x=int(d["res_x"]),
        res_y=int(d["res_y"]),
        site_id=int(d.get("site_id", site_id)),
        wide_focal_mm=d.get("wide_focal_mm"),
        wide_res_x=d.get("wide_res_x"),
        wide_res_y=d.get("wide_res_y"),
        bit_depth=int(d.get("bit_depth", 16)),
        can_darks=bool(d.get("can_darks", False)),
        can_flats=bool(d.get("can_flats", False)),
        can_bias=bool(d.get("can_bias", False)),
        internal_dark=bool(d.get("internal_dark", True)),
        needs_software_flat=bool(d.get("needs_software_flat", True)),
        max_sub_exposure_s=float(d.get("max_sub_exposure_s", 60.0)),
        siril_sensor_preset=d.get("siril_sensor_preset"),
    )
