"""滤镜别名归一（resources/rules/filter_alias.yaml）。

不同设备/软件对同一通道的写法不一致（LP / LP- / 光害）。本适配器把原始
FILTER 头值归一到稳定通道名，供 frame.filter 与 target_channel.channel 使用。
未收录的滤镜保留大写原名，空值归 UNKNOWN。
"""
from __future__ import annotations

import unicodedata
from pathlib import Path

import yaml

from .frame_reader import UNKNOWN_FILTER


def normalize_key(value: object) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).strip()
    return " ".join(text.upper().split())


class FilterAliasNormalizer:
    def __init__(self, rules_path: str | Path):
        self._rules_path = Path(rules_path)
        with open(self._rules_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        channels = data.get("channels") or {}
        self._alias_to_channel: dict[str, str] = {}
        for channel, aliases in channels.items():
            canonical = str(channel).strip().upper()
            self._alias_to_channel[normalize_key(canonical)] = canonical
            for alias in aliases or []:
                key = normalize_key(alias)
                if key:
                    self._alias_to_channel[key] = canonical

    def normalize(self, value: object) -> str:
        key = normalize_key(value)
        if not key:
            return UNKNOWN_FILTER
        if key in self._alias_to_channel:
            return self._alias_to_channel[key]
        # 容忍设备写成 "LP-" / "HA " 之类的尾部空白与连字符
        stripped = key.rstrip("- ")
        if stripped and stripped in self._alias_to_channel:
            return self._alias_to_channel[stripped]
        return key
