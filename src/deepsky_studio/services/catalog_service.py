"""星表服务：加载/去重/自定义目标/进度（用例编排，事务边界）。"""
from __future__ import annotations

from ..data.repositories import CatalogRepo, TargetRepo
from ..domain.model import Target
from ..ports import CatalogProvider


class CatalogService:
    def __init__(self, catalog_repo: CatalogRepo, target_repo: TargetRepo):
        self._catalogs = catalog_repo
        self._targets = target_repo

    def import_provider(self, provider: CatalogProvider, display_name: str,
                        source_kind: str = "BUILTIN") -> int:
        """把一份星表导入库（去重靠 target 表 UNIQUE 约束）。返回导入/更新条数。"""
        # 先建 catalog 行，满足 target.catalog_id 外键
        self._catalogs.upsert(provider.id, display_name, source_kind)
        count = 0
        for t in provider.load():
            self._targets.upsert(t)
            count += 1
        self._catalogs.upsert(provider.id, display_name, source_kind, target_count=count)
        return count

    def add_custom_target(self, designation: str, ra_deg: float, dec_deg: float,
                          common_name: str | None = None, object_type: str = "",
                          angular_size_arcmin: float = 0.0,
                          angular_size_minor_arcmin: float | None = None,
                          magnitude: float | None = None,
                          surface_brightness: float | None = None) -> int:
        """需求 3：加星表外目标（如乌贼星云），归入虚拟星表 'custom'，与星表目标同权。"""
        self._catalogs.upsert("custom", "我的收藏 / 自定义", "VIRTUAL")
        t = Target(
            id=None, catalog_id="custom", source="CUSTOM", designation=designation,
            ra_deg=ra_deg, dec_deg=dec_deg, common_name=common_name, object_type=object_type,
            angular_size_arcmin=angular_size_arcmin,
            angular_size_minor_arcmin=angular_size_minor_arcmin,
            magnitude=magnitude, surface_brightness=surface_brightness,
        )
        return self._targets.upsert(t)

    def progress(self) -> list[dict]:
        return self._catalogs.progress()
