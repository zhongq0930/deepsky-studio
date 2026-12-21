"""天文引擎（skyfield 的薄封装，见《工程实现设计》4.2）。

domain 层零 IO 约定：Timescale 与 Ephemeris 由外部（app/ephemeris 加载器）预加载后注入，
本类只做纯几何计算。所有方法接收/返回 UTC datetime。

skyfield 1.55 API（已实测）：
- Star(ra_hours=ra_deg/15, dec_degrees=dec_deg)
- observer = eph['earth'] + wgs84.latlon(lat, lon, elev_m)
- 高度/方位：observer.at(t).observe(star).apparent().altaz() -> (alt, az, dist)
- 月角距：moon_pos.separation_from(star_pos).degrees
- 月面照明：almanac.fraction_illuminated(eph, 'moon', t) -> 0..1
- 晨昏：f = almanac.dark_twilight_day(eph, loc); almanac.find_discrete(t0, t1, f)
        状态码 0=Night 1=Astronomical 2=Nautical 3=Civil 4=Day
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date as _date, datetime, time as _time, timedelta, timezone
from typing import Sequence
from zoneinfo import ZoneInfo

from skyfield import almanac
from skyfield.api import Star, wgs84

from ..model import Site, Target


@dataclass(frozen=True)
class TrackSample:
    """夜窗内某一时刻的天文条件采样。"""

    t_utc: datetime
    alt_deg: float
    az_deg: float
    moon_sep_deg: float
    moon_illum: float


class AstroEngine:
    def __init__(self, ts, eph):
        self._ts = ts
        self._eph = eph
        self._earth = eph["earth"]
        self._moon = eph["moon"]
        self._star_cache: dict[tuple[float, float], Star] = {}

    # --- 内部工具 ---
    def _star(self, target: Target) -> Star:
        key = (round(target.ra_deg, 6), round(target.dec_deg, 6))
        s = self._star_cache.get(key)
        if s is None:
            s = Star(ra_hours=target.ra_deg / 15.0, dec_degrees=target.dec_deg)
            self._star_cache[key] = s
        return s

    def _observer(self, site: Site):
        return self._earth + wgs84.latlon(site.lat, site.lon, site.elevation_m)

    def _t(self, dt: datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return self._ts.from_datetime(dt.astimezone(timezone.utc))

    def _tz(self, site: Site):
        try:
            return ZoneInfo(site.timezone) if site.timezone else timezone.utc
        except Exception:
            return timezone.utc

    # --- 公开计算 ---
    def altitude(self, target: Target, site: Site, t: datetime) -> float:
        alt, _, _ = self._observer(site).at(self._t(t)).observe(self._star(target)).apparent().altaz()
        return float(alt.degrees)

    def altitude_azimuth(self, target: Target, site: Site, t: datetime) -> tuple[float, float]:
        alt, az, _ = self._observer(site).at(self._t(t)).observe(self._star(target)).apparent().altaz()
        return float(alt.degrees), float(az.degrees)

    def moon_separation(self, target: Target, site: Site, t: datetime) -> float:
        """目标与月亮的角距（度），从站点看。"""
        tt = self._t(t)
        obs = self._observer(site).at(tt)
        moon_pos = obs.observe(self._moon)
        star_pos = obs.observe(self._star(target))
        return float(moon_pos.separation_from(star_pos).degrees)

    def moon_illumination(self, t: datetime) -> float:
        """月面照明比例 0..1。"""
        return float(almanac.fraction_illuminated(self._eph, "moon", self._t(t)))

    def night_window(
        self, site: Site, night_date: _date, max_dark_state: int = 0
    ) -> tuple[datetime, datetime] | None:
        """当地 night_date 这一晚的可观测时段（天文昏影终—晨光始），返回 UTC。

        night_date 是"夜晚开始"的当地日历日；夜跨到次日早晨。
        max_dark_state: 0=天文黑暗（默认，最严）；找不到时自动放宽到航海(1)/民用(2)。
        返回 None 表示该晚无可用黑暗时段（如高纬夏季）。
        """
        tz = self._tz(site)
        local_start = datetime.combine(night_date, _time(12, 0), tzinfo=tz)
        local_end = datetime.combine(night_date + timedelta(days=1), _time(12, 0), tzinfo=tz)
        t0 = self._ts.from_datetime(local_start.astimezone(timezone.utc))
        t1 = self._ts.from_datetime(local_end.astimezone(timezone.utc))

        loc = wgs84.latlon(site.lat, site.lon, site.elevation_m)
        dark_fn = almanac.dark_twilight_day(self._eph, loc)

        for state in range(max_dark_state, 3):  # 0 → 1 → 2 逐级放宽
            times, states = almanac.find_discrete(t0, t1, dark_fn)
            interval = self._first_dark_interval(times, states, t1, allowed_max=state)
            if interval is not None:
                return interval
        return None

    def _first_dark_interval(self, times, states, t1, allowed_max: int):
        for i, s in enumerate(states):
            if s <= allowed_max:
                start = times[i].utc_datetime()
                end = times[i + 1].utc_datetime() if i + 1 < len(times) else t1.utc_datetime()
                if end > start:
                    return start, end
        return None

    def sample_track(
        self,
        target: Target,
        site: Site,
        window_start: datetime,
        window_end: datetime,
        step_min: int = 5,
    ) -> list[TrackSample]:
        """在夜窗内按步长采样 alt/az/moon_sep/moon_illum，供调度器用。"""
        if window_end <= window_start:
            return []
        step = timedelta(minutes=step_min)
        dts: list[datetime] = []
        cur = window_start
        while cur <= window_end:
            dts.append(cur)
            cur += step
        if dts[-1] != window_end:
            dts.append(window_end)

        tarr = self._ts.from_datetimes([d.astimezone(timezone.utc) for d in dts])
        obs = self._observer(site).at(tarr)
        star_app = obs.observe(self._star(target)).apparent()
        alt, az, _ = star_app.altaz()
        star_ast = obs.observe(self._star(target))
        moon_ast = obs.observe(self._moon)
        sep = moon_ast.separation_from(star_ast).degrees
        illum = almanac.fraction_illuminated(self._eph, "moon", tarr)

        alts = _as_list(alt.degrees)
        azs = _as_list(az.degrees)
        seps = _as_list(sep)
        illums = _as_list(illum)
        return [
            TrackSample(t_utc=d, alt_deg=a, az_deg=z, moon_sep_deg=s, moon_illum=i)
            for d, a, z, s, i in zip(dts, alts, azs, seps, illums)
        ]


def _as_list(x) -> Sequence[float]:
    try:
        return list(x)
    except TypeError:
        return [float(x)]
