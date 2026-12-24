"""首启/播种：建站点、装设备画像、导入星表（《开发方案》15.2 首次运行向导的最小版）。

站点是用户特定数据，这里给一个可覆盖的默认值，CLI/配置可传真实坐标与时区。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..domain.model import Site
from .composition import Container
from .profiles import load_device_profile


@dataclass
class SiteSpec:
    name: str = "默认站点"
    lat: float = 39.9
    lon: float = 116.4
    elevation_m: float = 50.0
    bortle: int = 7
    timezone: str = "Asia/Shanghai"


def seed_site(container: Container, spec: SiteSpec, site_id: int | None = None) -> int:
    site = Site(id=site_id or 1, name=spec.name, lat=spec.lat, lon=spec.lon,
                elevation_m=spec.elevation_m, bortle=spec.bortle, timezone=spec.timezone)
    return container.site_repo.upsert(site)


def seed_device(container: Container, profile_yaml, site_id: int) -> str:
    device = load_device_profile(profile_yaml, site_id=site_id)
    container.device_repo.upsert(device, yaml_path=str(profile_yaml))
    return device.id


def ensure_device(container: Container, device: str,
                  profile_yaml=None) -> int:
    """确保设备画像已播种（导入/入库需要 session 的设备外键）。返回 site_id。"""
    if container.device_repo.get(device) is not None:
        return 1
    site_id = seed_site(container, SiteSpec(), site_id=1)
    profile = profile_yaml or (container.resources_dir / "profiles" / f"{device}.yaml")
    seed_device(container, profile, site_id)
    return site_id


def seed_catalogs(container: Container, catalog_ids: list[str]) -> dict[str, int]:    # 不指定时自动发现 resources/catalogs 下全部 CSV（多个常规星表默认并入候选池）
    if not catalog_ids:
        cat_dir = container.resources_dir / "catalogs"
        catalog_ids = sorted(p.stem for p in cat_dir.glob("*.csv"))
    result = {}
    for cid in catalog_ids:
        try:
            provider = container.catalog_provider(cid)
        except FileNotFoundError:
            # custom 等非随包星表只存在于库内，不需要重新播种
            result[cid] = 0
            continue
        n = container.catalog_service.import_provider(provider, display_name=cid.capitalize())
        result[cid] = n
    return result
