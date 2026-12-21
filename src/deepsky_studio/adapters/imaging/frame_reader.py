"""FITS 帧读取 + 像素哈希（adapters/imaging，做 IO）。

纪律（《开发方案》9.2）：
- 只用 astropy.io.fits 解析（不自己写解析器，避开 CONTINUE 截断坑）。
- 文件哈希会因重导出而变 → 用**像素数据哈希**（BLAKE2 over 数据体+形状+位深）。
- 关键字映射：EXPOSURE/EXPTIME 混用 → 逐个回退；原始头整体留档 header_json。
- 时刻入库一律 UTC（这里只原样读 DATE-OBS，转 UTC 在 service 层）。
- 通道维度（S2-8）：读 FILTER/GAIN/BINNING/XPIXSZ；无 FILTER 一律归 UNKNOWN，
  FILTER 别名由注入的归一器（resources/rules/filter_alias.yaml）处理。
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

UNKNOWN_FILTER = "UNKNOWN"

_EXPOSURE_KEYS = ("EXPTIME", "EXPOSURE", "EXPTIME_S", "STACKCNT")
_GAIN_KEYS = ("GAIN", "EGAIN")
_BINNING_KEYS = ("BINNING", "XBINNING", "YBINNING")
_PIXEL_SIZE_KEYS = ("XPIXSZ", "PIXSIZE", "PIXSIZUM")


@dataclass
class FrameData:
    path: str
    data: Any
    width: int
    height: int
    bit_depth: int
    content_hash: str
    exposure_s: float
    date_obs: str | None
    object_name: str | None
    filter: str = UNKNOWN_FILTER
    gain: float | None = None
    binning: int | None = None
    pixel_size_um: float | None = None
    header_json: str = field(default="{}")


def pixel_hash(data) -> str:
    """BLAKE2 over 数据体 + 形状 + 位深（跨重导出稳定）。"""
    import numpy as np

    h = hashlib.blake2b(digest_size=16)
    h.update(np.ascontiguousarray(data).tobytes())
    h.update(str(data.shape).encode())
    h.update(str(data.dtype).encode())
    return h.hexdigest()


def normalize_filter_value(value: object) -> str:
    """无规则表时的兜底归一：去空白、转大写；空值 → UNKNOWN。"""
    if value is None:
        return UNKNOWN_FILTER
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return UNKNOWN_FILTER
    return " ".join(text.upper().split())


def _first_float(header: dict, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in header and header[key] is not None:
            try:
                return float(header[key])
            except (TypeError, ValueError):
                continue
    return None


def _first_int(header: dict, keys: tuple[str, ...]) -> int | None:
    value = _first_float(header, keys)
    return int(value) if value is not None else None


def extract_header_fields(
    header: dict,
    filter_normalizer: Callable[[object], str] | None = None,
) -> dict:
    """从 FITS 头提取通道维度字段（纯函数，便于无 astropy 环境测试）。

    返回 {filter, gain, binning, pixel_size_um}。无 FILTER → UNKNOWN。
    """
    normalize = filter_normalizer or normalize_filter_value
    return {
        "filter": normalize(header.get("FILTER")),
        "gain": _first_float(header, _GAIN_KEYS),
        "binning": _first_int(header, _BINNING_KEYS),
        "pixel_size_um": _first_float(header, _PIXEL_SIZE_KEYS),
    }


class FrameReader:
    def __init__(self, filter_normalizer=None):
        # 允许传入 FilterAliasNormalizer（有 normalize 方法）或普通 callable
        self._filter_normalizer = filter_normalizer

    def _normalize_filter(self, value: object) -> str:
        normalizer = self._filter_normalizer
        if normalizer is None:
            return normalize_filter_value(value)
        if hasattr(normalizer, "normalize"):
            return normalizer.normalize(value)
        return normalizer(value)

    def read(self, path: str | Path) -> FrameData:
        try:
            import numpy as np
            from astropy.io import fits
        except ImportError as exc:  # pragma: no cover - 取决于运行环境
            raise RuntimeError(
                "读取 FITS 需要 astropy；请安装 imaging extra：pip install -e '.[imaging]'"
            ) from exc

        p = Path(path)
        with fits.open(p, memmap=False) as hdul:
            hdu = next((h for h in hdul if h.data is not None), None)
            if hdu is None:
                raise ValueError(f"{p} 无图像数据")
            data = np.asarray(hdu.data)
            header = dict(hdu.header)

        exposure = _first_float(header, _EXPOSURE_KEYS) or 0.0
        fields = extract_header_fields(header, self._normalize_filter)

        bitpix = int(header.get("BITPIX", 16))
        return FrameData(
            path=str(p),
            data=data,
            width=int(data.shape[1]) if data.ndim >= 2 else int(data.shape[0]),
            height=int(data.shape[0]),
            bit_depth=abs(bitpix),
            content_hash=pixel_hash(data),
            exposure_s=exposure,
            date_obs=header.get("DATE-OBS"),
            object_name=header.get("OBJECT"),
            filter=fields["filter"],
            gain=fields["gain"],
            binning=fields["binning"],
            pixel_size_um=fields["pixel_size_um"],
            header_json=json.dumps({k: str(v) for k, v in header.items()}, ensure_ascii=False),
        )
