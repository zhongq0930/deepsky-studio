"""端口（抽象接口）。

依赖注入边界：services 通过这些 Protocol 依赖外部能力，具体实现在 adapters/。
domain/service 禁止 import 具体 adapter（《工程实现设计》1 约定 3）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Protocol, runtime_checkable

from ..domain.model import DeviceProfile, Site, Target


@dataclass(frozen=True)
class Assessment:
    """素材"够不够"的评估结论。"""

    sufficient: bool
    reason: str
    suggested_additional_h: float = 0.0


@dataclass(frozen=True)
class ReshootSuggestion:
    deficit_h: float
    reason: str
    best_night: str | None = None


@runtime_checkable
class AnalysisAdvisor(Protocol):
    """曝光/素材分析的可插拔分析器（需求 6 / 《开发方案》7）。

    RuleTableAdvisor 是离线兜底实现，LlmAdvisor 是 AI 增强实现。
    AI 是增强不是依赖：没有 AI 也要能跑（规则表兜底）。
    """

    def estimate_ideal(self, target: Target, device: DeviceProfile, site: Site) -> float:
        """估算理想总有效积分时间（小时）。"""
        ...

    def assess_sufficiency(self, target: Target, qc_summary: dict) -> Assessment:
        """评估当前素材能否出好片。"""
        ...

    def suggest_reshoot(self, target: Target, deficit_h: float, candidates: list) -> ReshootSuggestion:
        """补拍建议：还欠多少、哪晚补最好。"""
        ...


@runtime_checkable
class CatalogProvider(Protocol):
    """星表数据源（需求 1/3：可插拔多星表）。

    内置 CSV、astroquery 在线、用户导入 CSV 都是它的实现。
    代码里不允许 `if catalog == "Messier"`。
    """

    id: str

    def load(self) -> Iterator[Target]:
        """产出该星表的所有目标（未落库，id 为 None）。"""
        ...

    def resolve(self, query: str) -> list[Target]:
        """按名称/编号查询坐标（自定义目标补全用）。"""
        ...
