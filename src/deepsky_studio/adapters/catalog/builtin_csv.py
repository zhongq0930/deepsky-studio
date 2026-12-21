"""内置 CSV 星表数据源（CatalogProvider 实现，需求 1/3）。

CSV 用天文习惯的「时:分 / 度:分」字符串存坐标，由本 provider 解析为十进制度，
避免手工换算出错。加一张新星表 = 加一个 CSV + 一个 provider 实例，不改主流程。
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterator

from ...domain.model import Target


def parse_ra_to_deg(value: str) -> float:
    """'HH:MM.m' / 'HH:MM:SS' / 十进制度 → 度。"""
    value = value.strip()
    if not value:
        raise ValueError("空 RA")
    if ":" in value:
        parts = [float(p) for p in value.split(":")]
        while len(parts) < 3:
            parts.append(0.0)
        h, m, s = parts[0], parts[1], parts[2]
        hours = h + m / 60.0 + s / 3600.0
        return hours * 15.0
    return float(value)  # 已是度


def parse_dec_to_deg(value: str) -> float:
    """'±DD:MM' / '±DD:MM:SS' / 十进制度 → 度。"""
    value = value.strip()
    if not value:
        raise ValueError("空 Dec")
    sign = -1.0 if value.startswith("-") else 1.0
    value = value.lstrip("+-")
    if ":" in value:
        parts = [float(p) for p in value.split(":")]
        while len(parts) < 3:
            parts.append(0.0)
        d, m, s = parts[0], parts[1], parts[2]
        return sign * (d + m / 60.0 + s / 3600.0)
    return sign * float(value)


def _to_float(value: str):
    value = (value or "").strip()
    return float(value) if value else None


class BuiltinCsvCatalog:
    """读取随包分发的 CSV 星表。"""

    def __init__(self, csv_path: str | Path, catalog_id: str, source_label: str):
        self._path = Path(csv_path)
        self.id = catalog_id
        self._source = source_label
        self._cache: list[Target] | None = None

    def _read_all(self) -> list[Target]:
        if self._cache is not None:
            return self._cache
        out: list[Target] = []
        with open(self._path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                desig = (row.get("designation") or "").strip()
                if not desig:
                    continue
                out.append(
                    Target(
                        id=None,
                        catalog_id=self.id,
                        source=self._source,
                        designation=desig,
                        common_name=(row.get("common_name") or "").strip() or None,
                        ra_deg=parse_ra_to_deg(row["ra"]),
                        dec_deg=parse_dec_to_deg(row["dec"]),
                        angular_size_arcmin=_to_float(row.get("size_major_arcmin")) or 0.0,
                        angular_size_minor_arcmin=_to_float(row.get("size_minor_arcmin")),
                        object_type=(row.get("object_type") or "").strip(),
                        magnitude=_to_float(row.get("magnitude")),
                        surface_brightness=_to_float(row.get("surface_brightness")),
                    )
                )
        self._cache = out
        return out

    def load(self) -> Iterator[Target]:
        yield from self._read_all()

    def resolve(self, query: str) -> list[Target]:
        q = query.strip().lower()
        return [
            t
            for t in self._read_all()
            if q in t.designation.lower() or (t.common_name and q in t.common_name.lower())
        ]

    def __len__(self) -> int:
        return len(self._read_all())
