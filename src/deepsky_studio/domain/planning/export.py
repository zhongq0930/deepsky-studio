"""计划导出（纯函数，零 IO）：CSV 行、JSON 负载与 PNG 甘特图字节。

PNG 用标准库 zlib + struct 手写（不引入 Pillow，保持离线与打包体积）。
"""
from __future__ import annotations

import struct
import zlib
from datetime import datetime

CSV_COLUMNS = (
    "night_date", "version", "device", "start_utc", "end_utc", "target",
    "designation", "common_name", "filter", "planned_exposure_min",
    "remaining_before_min", "max_alt_deg", "moon_sep_deg", "status",
    "framing_warning",
)

_STATUS_COLORS = {
    "PLANNED": (66, 133, 244),
    "DONE": (52, 168, 83),
    "PARTIAL": (251, 188, 5),
    "MISSED": (154, 160, 166),
    "SKIPPED": (95, 99, 104),
}


def slot_rows(nights, target_names: dict[int, str] | None = None) -> list[dict]:
    names = target_names or {}
    rows: list[dict] = []
    for night in nights:
        for slot in night.slots:
            rows.append({
                "night_date": night.night_date,
                "version": night.version,
                "device": night.device_profile_id,
                "start_utc": slot.start_utc.isoformat(),
                "end_utc": slot.end_utc.isoformat(),
                "target": names.get(slot.target_id) or slot.designation or str(slot.target_id),
                "designation": slot.designation,
                "common_name": slot.common_name or "",
                "filter": slot.filter or "UNKNOWN",
                "planned_exposure_min": round(float(slot.planned_exposure_min or 0.0), 1),
                "remaining_before_min": round(float(slot.remaining_before_min or 0.0), 1),
                "max_alt_deg": round(float(slot.max_alt_deg or 0.0), 1),
                "moon_sep_deg": round(float(slot.moon_sep_deg or 0.0), 1),
                "status": slot.status,
                "framing_warning": slot.framing_warning or "",
            })
    return rows


def plan_payload(nights, target_names: dict[int, str] | None = None) -> dict:
    names = target_names or {}
    return {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(),
        "device": nights[0].device_profile_id if nights else "",
        "nights": [
            {
                "night_date": night.night_date,
                "version": night.version,
                "night_window_start": night.night_window_start.isoformat(),
                "night_window_end": night.night_window_end.isoformat(),
                "moon_illum_pct": round(float(night.moon_illum_pct or 0.0), 1),
                "is_active": night.is_active,
                "slots": [
                    {**row, "target": names.get(slot.target_id) or row["target"]}
                    for slot, row in zip(night.slots, slot_rows([night], names))
                ],
            }
            for night in nights
        ],
    }


def render_png(rows: list[dict], width: int = 1000) -> bytes:
    """把槽位画成甘特图：每晚一段，按计划窗口等比定位，颜色表示状态。"""
    left, right, top = 150, 20, 16
    night_header = 22
    slot_height = 16
    gap = 2
    nights: dict[str, list[dict]] = {}
    for row in rows:
        nights.setdefault(row["night_date"], []).append(row)

    height = top + len(nights) * (night_header + gap) + len(rows) * (slot_height + gap) + top
    height = max(height, 120)
    pixels = [bytearray([255, 255, 255] * width) for _ in range(height)]

    def fill(x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]) -> None:
        x0, x1 = max(0, x0), min(width, x1)
        y0, y1 = max(0, y0), min(height, y1)
        chunk = bytes(color) * max(0, x1 - x0)
        for y in range(y0, y1):
            if chunk:
                pixels[y][x0 * 3:x1 * 3] = chunk

    fill(0, 0, width, height, (255, 255, 255))
    fill(left - 1, top - 1, width - right, top, (200, 200, 200))

    y = top
    for night_date, night_rows in sorted(nights.items()):
        fill(left, y + 4, left + 90, y + 6, (60, 60, 60))

        starts = [datetime.fromisoformat(r["start_utc"]) for r in night_rows]
        ends = [datetime.fromisoformat(r["end_utc"]) for r in night_rows]
        span_start = min(starts)
        span_end = max(ends)
        total_minutes = max(1.0, (span_end - span_start).total_seconds() / 60.0)
        bar_width = max(1, width - right - left - 100)

        y += night_header
        for row in night_rows:
            start = datetime.fromisoformat(row["start_utc"])
            end = datetime.fromisoformat(row["end_utc"])
            x0 = left + 100 + int(bar_width * (start - span_start).total_seconds() / 60.0 / total_minutes)
            x1 = left + 100 + int(bar_width * (end - span_start).total_seconds() / 60.0 / total_minutes)
            color = _STATUS_COLORS.get(row["status"], (120, 120, 120))
            fill(x0, y, max(x1, x0 + 2), y + slot_height, color)
            fill(left, y + 6, left + 6, y + 10, color)
            y += slot_height + gap
        y += gap
    return _png_bytes(width, height, pixels)


def _png_bytes(width: int, height: int, rows: list[bytearray]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
