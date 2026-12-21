"""目标名归一、马赛克面板拆分与天文夜归属（纯函数，零 IO）。

约定：
- 目录/帧头里同一目标的不同写法统一到规范名：M 16 / M16 → M16；
- 只有 `_数字` 下划线后缀视为马赛克面板：M16_1 → 目标 M16、面板 1；
  IC 1318B 这类字母后缀属于目标名本身，必须保留；
- 天文夜以当地中午为界：DATE-OBS 转本地后小时 <12 归前一天。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_FILENAME_TARGET = re.compile(r"^\s*Light[_\s](.+?)_\d+(?:\.\d+)?s_", re.IGNORECASE)
_FILENAME_NIGHT = re.compile(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})")
_PANEL_SUFFIX = re.compile(r"^(?P<base>.+?)_(?P<panel>\d{1,3})$")


def clean_text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(unicodedata.normalize("NFKC", str(value)).strip().split())


def split_panel(name: object) -> tuple[str, str | None]:
    """把 'M16_1' 拆成 ('M16', '1')；'IC 1318B' 不拆。"""
    text = clean_text(name)
    m = _PANEL_SUFFIX.match(text)
    if m:
        return m.group("base").strip(), str(int(m.group("panel")))
    return text, None


def canonical_target_name(name: object) -> str:
    """规范目标名：拆面板后去掉所有空白并转大写。"""
    base, _ = split_panel(name)
    return "".join(base.split()).upper()


def target_from_filename(filename: object) -> str:
    """从 Seestar 文件名 Light_<目标>_10.0s_... 提取目标名。"""
    m = _FILENAME_TARGET.match(Path(str(filename or "")).name)
    return clean_text(m.group(1)) if m else ""


def night_of(date_obs: object, filename: object = None, tz: str | None = None) -> str:
    """返回拍摄夜 YYYY-MM-DD；无法解析返回空串。

    DATE-OBS 无时区时按 UTC 处理（Seestar 实测如此）；转本地后小时 <12 归前一天。
    filename 中的 20260901-010135 时间戳按本地时间兜底。
    """
    dt: datetime | None = None
    text = str(date_obs or "").strip()
    if text:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            dt = None

    if dt is None and filename:
        m = _FILENAME_NIGHT.search(Path(str(filename)).name)
        if m:
            try:
                dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                              int(m.group(4)), int(m.group(5)), int(m.group(6)))
            except ValueError:
                dt = None

    if dt is None:
        return ""
    try:
        local_tz = ZoneInfo(tz) if tz else None
    except Exception:
        local_tz = None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz or datetime.now().astimezone().tzinfo)
    elif local_tz is not None:
        dt = dt.astimezone(local_tz)
    else:
        dt = dt.astimezone()
    if dt.hour < 12:
        dt -= timedelta(days=1)
    return dt.strftime("%Y-%m-%d")
