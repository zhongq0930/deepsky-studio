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
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ...domain.model.scan import FRAME_TYPE_LIGHT, FRAME_TYPE_STACK

UNKNOWN_FILTER = "UNKNOWN"

# 0.7.1：STACKCNT 是叠加帧数，不是曝光时间，不再作为 EXPTIME 兜底
# （否则叠加件会被算成 30s 单帧，整理与入库的曝光还不一致）。
_EXPOSURE_KEYS = ("EXPTIME", "EXPOSURE", "EXPTIME_S")
_GAIN_KEYS = ("GAIN", "EGAIN")
_BINNING_KEYS = ("BINNING", "XBINNING", "YBINNING")
_PIXEL_SIZE_KEYS = ("XPIXSZ", "PIXSIZE", "PIXSIZUM")

# 帧类型识别（0.7.1）：头、文件名、所在目录三级证据，任一命中即视为叠加成品。
_IMAGETYP_STACK_MARKERS = ("STACK", "MASTERLIGHT")
_STACK_COUNT_KEYS = ("STACKCNT", "NCOMBINE", "NSTACK")
_STACK_NAME_RE = re.compile(r"(^|[_\-\s])stacked([_\-\s.]|$)", re.IGNORECASE)
_STACK_DIR_NAMES = {"stacked", "stack", "stacks"}


def _normalize_imagetyp(value: object) -> str:
    return "".join(unicodedata.normalize("NFKC", str(value or "")).split()).upper()


def _stack_count(header: dict) -> int:
    for key in _STACK_COUNT_KEYS:
        value = header.get(key)
        if value is None:
            continue
        try:
            if int(float(value)) > 1:
                return int(float(value))
        except (TypeError, ValueError):
            continue
    return 0


def detect_frame_type(header: dict, filename: object = None,
                      parent_name: object = None) -> str:
    """判断一帧是单帧（LIGHT）还是叠加成品（STACK）。纯函数，便于无 FITS 环境单测。

    证据顺序：FITS 头 IMAGETYP / 叠加帧数 → 文件名 `Stacked_*`、`*_stacked` →
    所在目录名 `stacked` / `stack` / `stacks`。校准帧（DARK/FLAT/BIAS）不在本约定内。
    """
    imagetyp = _normalize_imagetyp(header.get("IMAGETYP") or header.get("IMAGETYPE"))
    if any(marker in imagetyp for marker in _IMAGETYP_STACK_MARKERS):
        return FRAME_TYPE_STACK
    if _stack_count(header) > 1:
        return FRAME_TYPE_STACK
    if filename and _STACK_NAME_RE.search(str(filename)):
        return FRAME_TYPE_STACK
    if parent_name and str(parent_name).strip().lower() in _STACK_DIR_NAMES:
        return FRAME_TYPE_STACK
    return FRAME_TYPE_LIGHT


@dataclass
class FrameData:
    """一帧的元数据 + 可选像素。

    0.5.2：`data` 默认不再保留（入库只需要哈希/尺寸/头字段）；确需像素时
    `FrameReader.read(..., keep_pixels=True)` 或直接 `fits.open`。
    """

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
    frame_type: str = FRAME_TYPE_LIGHT


def pixel_hash(data) -> str:
    """BLAKE2 over 数据体 + 形状 + 位深（跨重导出稳定）。

    0.5.2：C 连续数组直接走 memoryview，不再 `tobytes()` 整幅拷贝；
    非连续数组才退回一次 `ascontiguousarray`（哈希结果与 0.5.1 完全一致）。
    """
    import numpy as np

    arr = data if isinstance(data, np.ndarray) else np.asarray(data)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    h = hashlib.blake2b(digest_size=16)
    h.update(memoryview(arr).cast("B"))
    h.update(str(arr.shape).encode())
    h.update(str(arr.dtype).encode())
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

    def read(self, path: str | Path, keep_pixels: bool = False) -> FrameData:
        """读一帧：默认只返回元数据 + 像素哈希，不保留整幅像素数组。

        0.5.2 内存修复：4K 帧（3840×2160 uint16 ≈ 15.8MiB）批量入库时，
        之前每帧数组都被 FrameData 持有到入库结束，整批常驻导致 MemoryError。
        现在哈希/尺寸/头字段都在 `with fits.open(...)` 内算完，句柄随即关闭，
        像素只在 `keep_pixels=True` 时才带回。
        """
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
            height = int(data.shape[0])
            width = int(data.shape[1]) if data.ndim >= 2 else int(data.shape[0])
            bit_depth = abs(int(header.get("BITPIX", 16)))
            content_hash = pixel_hash(data)
            pixels = data if keep_pixels else None

        exposure = _first_float(header, _EXPOSURE_KEYS) or 0.0
        fields = extract_header_fields(header, self._normalize_filter)

        return FrameData(
            path=str(p),
            data=pixels,
            width=width,
            height=height,
            bit_depth=bit_depth,
            content_hash=content_hash,
            exposure_s=exposure,
            date_obs=header.get("DATE-OBS"),
            object_name=header.get("OBJECT"),
            filter=fields["filter"],
            gain=fields["gain"],
            binning=fields["binning"],
            pixel_size_um=fields["pixel_size_um"],
            header_json=json.dumps({k: str(v) for k, v in header.items()}, ensure_ascii=False),
            frame_type=detect_frame_type(header, p.name, p.parent.name),
        )
