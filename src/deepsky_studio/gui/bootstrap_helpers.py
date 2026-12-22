"""首启播种（GUI 用）：复用 app.bootstrap，不依赖 CLI。"""
from __future__ import annotations

from ..app.bootstrap import SiteSpec, seed_catalogs, seed_device, seed_site


def seed_defaults(container, spec) -> dict:
    site_id = seed_site(container, SiteSpec(
        name=spec.site_name, lat=spec.lat, lon=spec.lon,
        elevation_m=spec.elevation_m, bortle=spec.bortle, timezone=spec.timezone,
    ), site_id=1)
    profile = container.resources_dir / "profiles" / f"{spec.device}.yaml"
    device_id = seed_device(container, profile, site_id)
    seeded = seed_catalogs(container, list(spec.catalogs))
    return {"site_id": site_id, "device": device_id, "catalogs": seeded}
