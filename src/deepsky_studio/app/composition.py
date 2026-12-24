"""DI 组装根。

把 adapters 注入 services，domain 保持零 IO。CLI（以及后续 UI）都从这里拿
同一套装配好的服务。筛片由外部工具负责，因此本层不组装 QC 服务。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..adapters.analysis import RuleTableAdvisor
from ..adapters.catalog import BuiltinCsvCatalog
from ..adapters.imaging import FilterAliasNormalizer, FrameReader
from ..data import Database
from ..data.repositories import (
    ArtifactRepo,
    CatalogRepo,
    ChannelRepo,
    DeviceRepo,
    FrameRepo,
    PlanRepo,
    SessionRepo,
    SettingsRepo,
    SiteRepo,
    TargetRepo,
)
from ..domain.astro import AstroEngine
from ..domain.exposure import ExposureModel
from ..domain.planning import Scheduler
from ..services import (
    ArtifactService,
    CatalogService,
    ChannelService,
    ExposureService,
    ImportService,
    PlanExportService,
    PlanLifecycleService,
    PlanningService,
    ReshootService,
    SlotWritebackService,
)
from .ephemeris import load_ephemeris
from .paths import default_resources

DEFAULT_RESOURCES = default_resources()


@dataclass
class Container:
    db: Database
    roots: "DataRoots"
    resources_dir: Path
    catalog_repo: CatalogRepo
    target_repo: TargetRepo
    site_repo: SiteRepo
    device_repo: DeviceRepo
    plan_repo: PlanRepo
    session_repo: SessionRepo
    frame_repo: FrameRepo
    channel_repo: ChannelRepo
    settings_repo: SettingsRepo
    artifact_repo: ArtifactRepo
    astro: AstroEngine
    exposure_model: ExposureModel
    exposure_service: ExposureService
    scheduler: Scheduler
    catalog_service: CatalogService
    channel_service: ChannelService
    planning_service: PlanningService
    plan_lifecycle_service: PlanLifecycleService
    import_service: ImportService
    plan_export_service: PlanExportService
    slot_writeback_service: SlotWritebackService
    reshoot_service: ReshootService
    artifact_service: ArtifactService

    def catalog_provider(self, catalog_id: str) -> BuiltinCsvCatalog:
        csv_path = self.resources_dir / "catalogs" / f"{catalog_id}.csv"
        if not csv_path.exists():
            raise FileNotFoundError(f"未找到内置星表 CSV：{csv_path}")
        return BuiltinCsvCatalog(csv_path, catalog_id, catalog_id.upper())


def build_container(db_path: str | Path, resources_dir: str | Path | None = None,
                    ephemeris_dir: str | Path | None = None,
                    rules_path: str | Path | None = None,
                    filter_alias_path: str | Path | None = None,
                    roots: "DataRoots | None" = None) -> Container:
    from .paths import DataRoots

    resources = Path(resources_dir) if resources_dir else DEFAULT_RESOURCES
    if roots is None:
        roots = DataRoots.resolve(Path(db_path).parent)
    db = Database(db_path)
    db.migrate()

    catalog_repo = CatalogRepo(db)
    target_repo = TargetRepo(db)
    site_repo = SiteRepo(db)
    device_repo = DeviceRepo(db)
    plan_repo = PlanRepo(db)
    session_repo = SessionRepo(db)
    frame_repo = FrameRepo(db)
    channel_repo = ChannelRepo(db)
    settings_repo = SettingsRepo(db)
    artifact_repo = ArtifactRepo(db)

    ts, eph = load_ephemeris(ephemeris_dir)
    astro = AstroEngine(ts, eph)

    rules = Path(rules_path) if rules_path else resources / "rule_tables" / "exposure_rules.yaml"
    advisor = RuleTableAdvisor(rules)
    exposure_model = ExposureModel(advisor)
    exposure_service = ExposureService(exposure_model, target_repo)

    scheduler = Scheduler(astro, exposure_model)

    catalog_service = CatalogService(catalog_repo, target_repo)
    channel_service = ChannelService(channel_repo, target_repo)
    lifecycle_service = PlanLifecycleService(plan_repo, target_repo)
    planning_service = PlanningService(
        scheduler, exposure_service, target_repo, device_repo, site_repo,
        plan_repo, lifecycle_service=lifecycle_service, channel_repo=channel_repo,
    )

    alias_path = (Path(filter_alias_path) if filter_alias_path
                  else resources / "rules" / "filter_alias.yaml")
    normalizer = FilterAliasNormalizer(alias_path) if alias_path.exists() else None
    frame_reader = FrameReader(filter_normalizer=normalizer)
    import_service = ImportService(frame_reader, session_repo, frame_repo,
                                   target_repo, channel_repo=channel_repo,
                                   catalog_repo=catalog_repo, plan_repo=plan_repo,
                                   roots=roots)

    plan_export_service = PlanExportService(plan_repo, target_repo)
    slot_writeback_service = SlotWritebackService(plan_repo, frame_repo)
    reshoot_service = ReshootService(channel_repo, target_repo)
    artifact_service = ArtifactService(artifact_repo, target_repo)

    return Container(
        db=db, roots=roots, resources_dir=resources,
        catalog_repo=catalog_repo, target_repo=target_repo, site_repo=site_repo,
        device_repo=device_repo, plan_repo=plan_repo,
        session_repo=session_repo, frame_repo=frame_repo,
        channel_repo=channel_repo, settings_repo=settings_repo,
        artifact_repo=artifact_repo,
        astro=astro, exposure_model=exposure_model, exposure_service=exposure_service,
        scheduler=scheduler, catalog_service=catalog_service,
        channel_service=channel_service, planning_service=planning_service,
        plan_lifecycle_service=lifecycle_service, import_service=import_service,
        plan_export_service=plan_export_service,
        slot_writeback_service=slot_writeback_service,
        reshoot_service=reshoot_service,
        artifact_service=artifact_service,
    )
