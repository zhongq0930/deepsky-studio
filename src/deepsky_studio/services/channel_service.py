"""通道进度服务：目标×通道的理想积分、通过帧累计与缺口查询。"""
from __future__ import annotations

from ..data.repositories import ChannelRepo, TargetRepo


class ChannelService:
    def __init__(self, channel_repo: ChannelRepo, target_repo: TargetRepo):
        self._channels = channel_repo
        self._targets = target_repo

    def set_ideal(self, target_id: int, channel: str, ideal_h: float,
                  ideal_source: str = "USER", note: str | None = None) -> None:
        """设置某目标某通道的理想积分（小时）。目标不存在时拒绝，避免悬空外键。"""
        if self._targets.get(target_id) is None:
            raise ValueError(f"目标不存在：{target_id}")
        self._channels.upsert(target_id, channel, ideal_h=ideal_h,
                              ideal_source=ideal_source, note=note)

    def ensure_from_frames(self, target_id: int) -> list[str]:
        return self._channels.ensure_from_frames(target_id)

    def progress(self, target_id: int | None = None) -> list[dict]:
        return self._channels.progress(target_id=target_id)

    def progress_detailed(self, target_id: int | None = None) -> list[dict]:
        return self._channels.progress_detailed(target_id=target_id)
