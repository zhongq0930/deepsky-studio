"""WBPP 参数 YAML 读取（adapter，做 IO；校验在 domain/pi/params）。"""
from __future__ import annotations

from pathlib import Path

import yaml

from ...domain.pi import (
    ParamError,
    PiParams,
    SubframeParams,
    parse_params,
    parse_subframe_params,
)


def load_params(path: str | Path) -> PiParams:
    target = Path(path)
    if not target.is_file():
        raise ParamError(f"参数文件不存在：{target}")
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ParamError(f"参数文件不是合法 YAML：{target}（{exc}）") from exc
    return parse_params(data)


def load_subframe_params(path: str | Path) -> SubframeParams:
    target = Path(path)
    if not target.is_file():
        raise ParamError(f"参数文件不存在：{target}")
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ParamError(f"参数文件不是合法 YAML：{target}（{exc}）") from exc
    return parse_subframe_params(data)
