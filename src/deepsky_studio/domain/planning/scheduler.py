"""周计划生成器（皇冠功能，《开发方案》第 5 章 / 《工程实现设计》4.4）。

纯计算：输入候选池（目标×通道）+ 设备 + 站点 + 夜窗 + 约束 + 曝光模型，
输出一晚的有序时间槽。v1 用"可行性过滤 → 打分 → 贪心装箱"，确定性、可解释、可复现。

依赖 astro（night_window/sample_track/moon_illumination）与 exposure（decide）两个协议，
测试可用 fake 注入，不依赖真实星历。第二期起候选与槽位分配均以 target×channel 为单位。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..astro import TrackSample
from ..geometry import framing_warning
from ..model import DeviceProfile, PlanNight, PlanSlot, Site, Target


@dataclass(frozen=True)
class ScoreWeights:
    altitude: float = 1.0        # w1 最高高度
    moon: float = 0.5            # w2 最长离月时间
    reshoot: float = 0.8         # w3 补拍优先级
    season: float = 0.3          # w4 季节中心度


@dataclass
class PlanConstraints:
    per_night_cap: int = 6       # 每晚最多安排的 target×channel 数；<=0 表示不限制
    switch_time_min: float = 5.0
    altitude_window: tuple[float, float] = (30.0, 85.0)
    moon_separation_min: float = 30.0
    min_useful_exposure_min: float = 30.0
    # 计划时长 = 还欠时长 × 安全余量（坏帧/剔除后仍够，反馈：适当长点避免坏帧）
    exposure_safety: float = 1.3
    # 单目标单晚时长上限：避免一个目标占满整晚，保证当晚目标数适中（反馈 2）
    max_slot_min: float = 120.0
    step_min: int = 5
    # 用户自定义观测时段（当地 时,分）；None=用天文夜窗全段（反馈 6）
    obs_start: tuple[int, int] | None = None
    obs_end: tuple[int, int] | None = None
    weights: ScoreWeights = field(default_factory=ScoreWeights)


@dataclass
class PlanCandidate:
    """调度候选：一个目标的一个通道（单通道项目退化为 channel='UNKNOWN'）。"""

    target: Target
    channel: str = "UNKNOWN"
    ideal_h: float = 0.0
    accumulated_h: float = 0.0
    ideal_source: str = "RULE_TABLE"

    @property
    def remaining_h(self) -> float:
        return max(0.0, self.ideal_h - self.accumulated_h)


@dataclass
class _Candidate:
    plan: PlanCandidate
    remaining_min: float
    window_start: datetime
    window_end: datetime
    max_alt: float
    min_alt: float
    best_alt_time: datetime
    moon_away_min: float
    min_moon_sep: float
    track: list = field(default_factory=list)
    true_remaining: float = 0.0
    score: float = 0.0

    @property
    def target(self) -> Target:
        return self.plan.target

    @property
    def channel(self) -> str:
        return self.plan.channel


class Scheduler:
    def __init__(self, astro, exposure):
        self._astro = astro
        self._exposure = exposure

    # --- 单晚 ---
    def plan_night(
        self,
        candidates: list[PlanCandidate | Target],
        device: DeviceProfile,
        site: Site,
        night_date,
        constraints: PlanConstraints | None = None,
    ) -> PlanNight | None:
        c = constraints or PlanConstraints()
        window = self._astro.night_window(site, night_date)
        if window is None:
            return None
        w_start, w_end = window
        w_start, w_end = self._clip_obs_window(w_start, w_end, site, night_date, c)
        if w_start is None or w_end is None or w_end <= w_start:
            return None
        night_min = (w_end - w_start).total_seconds() / 60.0
        midnight = w_start + (w_end - w_start) / 2

        # 空晚回退：约束逐级放宽，保证"每晚都安排上"（反馈 7）
        attempts = [
            (c.altitude_window[0], c.altitude_window[1], c.moon_separation_min),
            (max(15.0, c.altitude_window[0] - 10.0), c.altitude_window[1],
             max(15.0, c.moon_separation_min - 10.0)),
            (max(10.0, c.altitude_window[0] - 20.0), c.altitude_window[1],
             max(10.0, c.moon_separation_min - 20.0)),
        ]
        feasible: list[_Candidate] = []
        alt_lo, alt_hi = c.altitude_window
        moon_min = c.moon_separation_min
        for a_lo, a_hi, m_min in attempts:
            feasible = self._build_feasible(candidates, device, site, w_start, w_end,
                                            a_lo, a_hi, m_min, c, night_min, midnight)
            if feasible:
                alt_lo, alt_hi, moon_min = a_lo, a_hi, m_min
                break

        feasible.sort(key=lambda x: x.score, reverse=True)

        # 逐分钟连续打包：每段选"此刻可行且分最高"的 target×channel，
        # per_night_cap 限制当晚最多安排的候选数。
        slots: list[PlanSlot] = []
        used: set[tuple[int, str]] = set()
        cursor = w_start
        switch = timedelta(minutes=c.switch_time_min)
        while (w_end - cursor).total_seconds() / 60.0 >= c.min_useful_exposure_min:
            if c.per_night_cap > 0 and len(slots) >= c.per_night_cap:
                break
            avail = [cd for cd in feasible
                     if _key(cd.plan) not in used
                     and cd.window_start <= cursor <= cd.window_end]
            if not avail:
                upcoming = [cd.window_start for cd in feasible
                            if _key(cd.plan) not in used and cd.window_start > cursor]
                if not upcoming:
                    break
                cursor = min(upcoming)   # 此刻无目标在天上，跳到下一个升起点
                continue
            best = max(avail, key=lambda cd: cd.score)
            room = (w_end - cursor).total_seconds() / 60.0 - c.switch_time_min
            dur = min(best.remaining_min * c.exposure_safety, c.max_slot_min, room)
            if dur < c.min_useful_exposure_min:
                used.add(_key(best.plan))
                continue
            end = cursor + timedelta(minutes=dur)
            slots.append(self._make_slot(best, device, cursor, end, dur))
            used.add(_key(best.plan))
            cursor = end + switch

        slots.sort(key=lambda s: s.start_utc)
        moon_illum = self._astro.moon_illumination(w_start)

        return PlanNight(
            device_profile_id=device.id,
            night_date=night_date.isoformat(),
            version=1,
            night_window_start=w_start,
            night_window_end=w_end,
            slots=slots,
            per_night_cap=c.per_night_cap,
            switch_time_min=c.switch_time_min,
            altitude_min=alt_lo,
            altitude_max=alt_hi,
            moon_sep_min=moon_min,
            moon_illum_pct=round(moon_illum * 100.0, 1),
        )

    # --- 观测时段裁剪 / 候选构建 ---
    def _clip_obs_window(self, w_start, w_end, site, night_date, c: PlanConstraints):
        """把天文夜窗与用户自定义观测时段（当地 hm）求交（反馈 6）。"""
        if c.obs_start is None and c.obs_end is None:
            return w_start, w_end
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(site.timezone) if site and site.timezone else None
        except Exception:
            tz = None
        if tz is None:
            return w_start, w_end
        from datetime import timezone as _tz
        day = night_date
        if c.obs_start is not None:
            lh = datetime(day.year, day.month, day.day, c.obs_start[0], c.obs_start[1], tzinfo=tz)
            w_start = max(w_start, lh.astimezone(_tz.utc))
        if c.obs_end is not None:
            # 每日统一时段：结束时刻≤开始时刻视为跨到次日（如 20:00–05:00）
            nd = day + timedelta(days=1) if c.obs_end <= (c.obs_start or (0, 0)) else day
            lh = datetime(nd.year, nd.month, nd.day, c.obs_end[0], c.obs_end[1], tzinfo=tz)
            w_end = min(w_end, lh.astimezone(_tz.utc))
        return w_start, w_end

    def _build_feasible(self, candidates, device, site, w_start, w_end,
                        alt_lo, alt_hi, moon_min, c: PlanConstraints,
                        night_min: float, midnight) -> list[_Candidate]:
        feasible: list[_Candidate] = []
        for item in candidates:
            plan = _as_candidate(item)
            true_rem = self._remaining_min(plan, device, site)
            # 保底：深空多加积分永远有益，池不枯竭 → 每晚都能排满
            remaining_min = max(true_rem, c.min_useful_exposure_min)

            track = self._astro.sample_track(plan.target, site, w_start, w_end, step_min=c.step_min)
            if not track:
                continue

            run = self._longest_feasible_run(track, alt_lo, alt_hi, moon_min)
            if run is None:
                continue
            run_start, run_end, max_alt, best_t = run
            run_len_min = (run_end - run_start).total_seconds() / 60.0
            if run_len_min < c.min_useful_exposure_min:
                continue

            moon_away = sum(c.step_min for s in track if s.moon_sep_deg >= moon_min)
            planned_min = min(remaining_min, run_len_min)
            if planned_min < c.min_useful_exposure_min:
                continue

            in_win = [s.alt_deg for s in track if run_start <= s.t_utc <= run_end]
            cand = _Candidate(
                plan=plan,
                remaining_min=remaining_min,
                window_start=run_start,
                window_end=run_end,
                max_alt=max_alt,
                min_alt=min(in_win) if in_win else max_alt,
                best_alt_time=best_t,
                moon_away_min=float(moon_away),
                min_moon_sep=min((s.moon_sep_deg for s in track), default=0.0),
                track=track,
                true_remaining=true_rem,
            )
            cand.score = self._score(cand, c, night_min, midnight, device)
            feasible.append(cand)
        return feasible

    # --- 一周 ---
    def plan_week(
        self,
        candidates: list[PlanCandidate | Target],
        device: DeviceProfile,
        site: Site,
        week_start,
        constraints: PlanConstraints | None = None,
        nights: int = 7,
    ) -> list[PlanNight]:
        """连续排 nights 晚。已排 target×channel 不再重复排（remaining 在本轮内扣减）。"""
        c = constraints or PlanConstraints()
        result: list[PlanNight] = []
        pool = {_key(p): p for p in (_as_candidate(x) for x in candidates)}
        remaining_min = {key: self._remaining_min(p, device, site) for key, p in pool.items()}
        base = week_start.date() if isinstance(week_start, datetime) else week_start

        for i in range(nights):
            nd = base + timedelta(days=i)
            night_cands = []
            for key, plan in pool.items():
                if remaining_min[key] <= 0:
                    continue
                night_cands.append(_with_remaining(plan, remaining_min[key] / 60.0))
            pn = self.plan_night(night_cands, device, site, nd, c)
            if pn is None:
                continue
            for slot in pn.slots:
                key = (slot.target_id, slot.filter or "UNKNOWN")
                remaining_min[key] = max(0.0, remaining_min.get(key, 0.0) - slot.planned_exposure_min)
            pn.version = 1
            result.append(pn)
        return result

    # --- 打分 ---
    def _score(self, cand: _Candidate, c: PlanConstraints, night_min: float, midnight: datetime,
               device: DeviceProfile) -> float:
        w = c.weights
        alt_term = cand.max_alt / 90.0
        moon_term = (cand.moon_away_min / night_min) if night_min > 0 else 0.0
        reshoot_term = 1.0 if cand.target.plan_state == "需补拍" else 0.0
        span = abs((cand.best_alt_time - midnight).total_seconds() / 60.0)
        season_term = 1.0 - min(1.0, span / (night_min / 2.0)) if night_min > 0 else 0.0
        # 优先还没拍够的目标；已拍够的靠保底排后（填充用）
        deficit_term = 1.0 if cand.true_remaining > 0 else 0.0
        # 设备视场适配：宽镜拍大目标、长焦拍小目标，多设备自然分流（反馈 9）
        fit = framing_warning(cand.target.angular_size_arcmin, device.fov_x_deg, device.fov_y_deg,
                              cand.target.angular_size_minor_arcmin)
        fit_term = {"刚好": 0.6, "旋转构图": 0.3, "太小": 0.0, "需拼接": -0.4}.get(fit.status, 0.0)
        return (
            w.altitude * alt_term
            + w.moon * moon_term
            + w.reshoot * reshoot_term
            + w.season * season_term
            + 0.8 * deficit_term
            + fit_term
        )

    # --- 可行窗口 ---
    def _longest_feasible_run(self, track: list[TrackSample], alt_lo, alt_hi, moon_min):
        """返回最长连续满足 alt/moon_sep 的采样段 (start, end, max_alt, best_alt_time)。"""
        best = None
        cur: list[TrackSample] = []
        for s in track:
            ok = alt_lo <= s.alt_deg <= alt_hi and s.moon_sep_deg >= moon_min
            if ok:
                cur.append(s)
            else:
                if cur and (best is None or len(cur) > len(best)):
                    best = cur
                cur = []
        if cur and (best is None or len(cur) > len(best)):
            best = cur
        if not best:
            return None
        top = max(best, key=lambda s: s.alt_deg)
        return best[0].t_utc, best[-1].t_utc, top.alt_deg, top.t_utc

    def _make_slot(self, cand: _Candidate, device: DeviceProfile, start, end, planned_min) -> PlanSlot:
        t = cand.target
        framing = framing_warning(t.angular_size_arcmin, device.fov_x_deg, device.fov_y_deg,
                                  t.angular_size_minor_arcmin)
        in_slot = [s.alt_deg for s in cand.track if start <= s.t_utc <= end]
        min_alt = min(in_slot) if in_slot else cand.min_alt
        summary = (
            f"最高高度 {cand.max_alt:.0f}° · 最低高度 {min_alt:.0f}° · "
            f"最小月距 {cand.min_moon_sep:.0f}° · {cand.channel} 计划 {planned_min:.0f}min"
            f"（还欠 {cand.remaining_min:.0f}min）"
        )
        return PlanSlot(
            target_id=t.id,
            start_utc=start,
            end_utc=end,
            planned_exposure_min=round(planned_min, 1),
            remaining_before_min=round(cand.remaining_min, 1),
            max_alt_deg=round(cand.max_alt, 1),
            min_alt_deg=round(min_alt, 1),
            moon_sep_deg=round(cand.min_moon_sep, 1),
            astro_summary=summary,
            framing_warning=framing.status if framing.status != "刚好" else None,
            filter=cand.channel,
            status="PLANNED",
            designation=t.designation,
        )

    def _remaining_min(self, plan: PlanCandidate, device: DeviceProfile, site: Site) -> float:
        if plan.ideal_h > 0:
            return plan.remaining_h * 60.0
        return self._exposure.decide(plan.target, device, site).remaining_h * 60.0


def _key(plan: PlanCandidate) -> tuple[int, str]:
    return plan.target.id, plan.channel or "UNKNOWN"


def _as_candidate(item: PlanCandidate | Target) -> PlanCandidate:
    if isinstance(item, PlanCandidate):
        return item
    return PlanCandidate(
        target=item,
        channel="UNKNOWN",
        ideal_h=item.ideal_integration_h,
        accumulated_h=item.accumulated_effective_h,
        ideal_source=item.ideal_source,
    )


def _with_remaining(plan: PlanCandidate, remaining_h: float) -> PlanCandidate:
    """构造临时候选，使其 remaining_h == remaining_h（跨晚推演不改原对象）。"""
    return PlanCandidate(
        target=plan.target,
        channel=plan.channel,
        ideal_h=plan.accumulated_h + remaining_h,
        accumulated_h=plan.accumulated_h,
        ideal_source=plan.ideal_source,
    )
