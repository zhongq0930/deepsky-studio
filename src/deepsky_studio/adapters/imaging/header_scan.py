"""FITS 头扫描（adapters/imaging，做 IO；只读头，不读像素数据）。

organize / group / mosaic 只需要目标、夜、机身、滤镜、曝光、gain、binning 与尺寸，
这里用 astropy 只取头，避免像导入那样整帧读入和计算像素哈希。
"""
from __future__ import annotations

from pathlib import Path

from ...domain.device import detect_device
from ...domain.model import (
    ScannedFrame,
    canonical_target_name,
    night_of,
    split_panel,
    target_from_filename,
)
from ...domain.organize import UNKNOWN_DEVICE, normalize_device
from .frame_reader import detect_frame_type, extract_header_fields, normalize_filter_value

_FITS_SUFFIXES = {".fit", ".fits", ".fts"}
_EXPOSURE_KEYS = ("EXPTIME", "EXPOSURE", "EXPTIME_S")


def frames_in(root: str | Path, recursive: bool = True) -> list[Path]:
    base = Path(root)
    iterator = base.rglob("*") if recursive else base.glob("*")
    return sorted(p for p in iterator
                  if p.is_file() and p.suffix.lower() in _FITS_SUFFIXES)


class HeaderScanner:
    def __init__(self, device: str | None = None, timezone: str | None = None,
                 filter_normalizer=None):
        self._device = normalize_device(device) if device else None
        self._timezone = timezone
        self._filter_normalizer = filter_normalizer

    def _normalize_filter(self, value: object) -> str:
        normalizer = self._filter_normalizer
        if normalizer is None:
            return normalize_filter_value(value)
        if hasattr(normalizer, "normalize"):
            return normalizer.normalize(value)
        return normalizer(value)

    def scan(self, path: str | Path) -> ScannedFrame:
        try:
            from astropy.io import fits
        except ImportError as exc:  # pragma: no cover - 取决于运行环境
            raise RuntimeError(
                "扫描 FITS 头需要 astropy；请安装 imaging extra：pip install -e '.[imaging]'"
            ) from exc

        target_path = Path(path)
        if not target_path.is_file():
            raise FileNotFoundError(f"帧不存在：{target_path}")

        with fits.open(target_path, memmap=True) as hdul:
            header = dict(hdul[0].header)

        file_name = target_path.name
        object_name = str(header.get("OBJECT") or "").strip()
        raw_name = object_name or target_from_filename(file_name) or target_path.parent.name
        base, panel = split_panel(raw_name)
        target = canonical_target_name(base) or "UNKNOWN"

        fields = extract_header_fields(header, self._normalize_filter)
        identity = detect_device(header)
        device = self._device or identity.device_id or UNKNOWN_DEVICE

        exposure = 0.0
        for key in _EXPOSURE_KEYS:
            if header.get(key) is not None:
                try:
                    exposure = float(header[key])
                    break
                except (TypeError, ValueError):
                    continue

        def _int(key: str) -> int:
            try:
                return int(header.get(key) or 0)
            except (TypeError, ValueError):
                return 0

        gain = fields.get("gain")
        binning = fields.get("binning")
        return ScannedFrame(
            path=target_path,
            target=target,
            panel=panel,
            night=night_of(header.get("DATE-OBS"), file_name, tz=self._timezone),
            device=device or UNKNOWN_DEVICE,
            filter=fields["filter"],
            exposure_s=exposure,
            gain=gain,
            binning=binning,
            width=_int("NAXIS1"),
            height=_int("NAXIS2"),
            size_bytes=target_path.stat().st_size,
            date_obs=str(header.get("DATE-OBS") or "") or None,
            object_name=object_name or None,
            frame_type=detect_frame_type(header, file_name, target_path.parent.name),
            device_source=identity.source,
            device_evidence=identity.evidence,
        )

    def scan_tree(self, root: str | Path, recursive: bool = True) -> list[ScannedFrame]:
        base = Path(root)
        if not base.exists():
            raise FileNotFoundError(f"目录不存在：{base}")
        return [self.scan(path) for path in frames_in(base, recursive=recursive)]
