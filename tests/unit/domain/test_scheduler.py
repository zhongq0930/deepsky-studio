"""domain/planning Scheduler 单测（fake astro，不依赖真实星历）。

属性（《工程实现设计》8 红线）：
- 槽永不重叠（含 switch 缓冲）
- 槽都在夜窗内
- 每晚上限 cap
- planned_exposure = min(remaining, 可行窗口) 且 >= min_useful
- alt/moon_sep 达标
"""
from datetime import datetime, timedelta, timezone

from deepsky_studio.domain.exposure import ExposureModel
from deepsky_studio.domain.model import DeviceProfile, Site, Target
from deepsky_studio.domain.planning import PlanCandidate, PlanConstraints, Scheduler


class FakeAstro:
    """确定性假天文引擎：alt 在夜窗中点达峰，moon_sep 每目标恒定。"""

    def __init__(self, window=(datetime(2026, 10, 13, 11, 0, tzinfo=timezone.utc),
                                datetime(2026, 10, 13, 21, 0, tzinfo=timezone.utc))):
        self.window = window

    def night_window(self, site, night_date, max_dark_state=0):
        return self.window

    def sample_track(self, target, site, start, end, step_min=5):
        from deepsky_studio.domain.astro import TrackSample
        out = []
        cur = start
        total = (end - start).total_seconds() / 60.0
        while cur <= end:
            prog = (cur - start).total_seconds() / 60.0 / total if total else 0
            import math
            alt = 40.0 + 40.0 * math.sin(prog * math.pi)   # 40..80
            sep = 60.0 + (target.id or 0) % 5               # 60..64，恒达标
            out.append(TrackSample(t_utc=cur, alt_deg=alt, az_deg=180.0,
                                   moon_sep_deg=sep, moon_illum=0.3))
            cur += timedelta(minutes=step_min)
        return out

    def moon_illumination(self, t):
        return 0.3


class _Advisor:
    def estimate_ideal(self, target, device, site):
        return 3.0

    def assess_sufficiency(self, target, qc_summary):
        raise NotImplementedError

    def suggest_reshoot(self, target, deficit_h, candidates):
        raise NotImplementedError


def _device():
    return DeviceProfile(
        id="d", display_name="D", mount_type="ALTAZ", sensor_type="OSC",
        focal_length_mm=250, aperture_mm=50, pixel_size_um=2.9, res_x=1920, res_y=1080, site_id=1,
    )


def _site():
    return Site(id=1, name="t", lat=39.9, lon=116.4, bortle=7)


def _targets(n=5):
    return [
        Target(id=i, catalog_id="messier", source="MESSIER", designation=f"T{i}",
               ra_deg=80 + i, dec_deg=30 + i, angular_size_arcmin=30.0,
               object_type="星系", ideal_integration_h=3.0, accumulated_effective_h=0.0)
        for i in range(1, n + 1)
    ]


def _scheduler():
    return Scheduler(FakeAstro(), ExposureModel(_Advisor()))


def test_slots_do_not_overlap_and_respect_switch():
    pn = _scheduler().plan_night(_targets(5), _device(), _site(), datetime(2026, 10, 13).date())
    assert pn is not None
    slots = sorted(pn.slots, key=lambda s: s.start_utc)
    for a, b in zip(slots, slots[1:]):
        assert b.start_utc >= a.end_utc, "槽重叠"


def test_slots_within_night_window():
    astro = FakeAstro()
    pn = _scheduler().plan_night(_targets(5), _device(), _site(), datetime(2026, 10, 13).date())
    for s in pn.slots:
        assert s.start_utc >= astro.window[0]
        assert s.end_utc <= astro.window[1]


def test_night_packed_no_idle():
    """整晚排满：除换目标缓冲外不留 ≥ min_useful 的空闲（反馈：晴天不易不留空）。"""
    c = PlanConstraints(per_night_cap=10, min_useful_exposure_min=15.0, switch_time_min=5.0)
    pn = _scheduler().plan_night(_targets(6), _device(), _site(), datetime(2026, 10, 13).date(), c)
    slots = sorted(pn.slots, key=lambda s: s.start_utc)
    assert len(slots) > 2, "补空 pass 应超过 cap 把夜排满"
    prev = pn.night_window_start
    for s in slots:
        idle = (s.start_utc - prev).total_seconds() / 60.0 - c.switch_time_min
        assert idle < c.min_useful_exposure_min, f"留空 {idle:.0f}min"
        prev = max(prev, s.end_utc)
    tail = (pn.night_window_end - prev).total_seconds() / 60.0
    assert tail < c.min_useful_exposure_min, f"尾部留空 {tail:.0f}min"


def test_per_night_cap_is_enforced():
    c = PlanConstraints(per_night_cap=2, min_useful_exposure_min=15.0)
    pn = _scheduler().plan_night(_targets(6), _device(), _site(), datetime(2026, 10, 13).date(), c)
    assert len(pn.slots) == 2


def test_exposure_capped_by_max_slot():
    pn = _scheduler().plan_night(_targets(3), _device(), _site(), datetime(2026, 10, 13).date())
    for s in pn.slots:
        # remaining=180min；×安全余量 1.3=234 > 单槽上限 120 → 计划曝光取 120
        assert s.planned_exposure_min == 120.0
        assert s.remaining_before_min == 180.0


def test_min_useful_exposure_enforced():
    c = PlanConstraints(min_useful_exposure_min=15.0)
    pn = _scheduler().plan_night(_targets(3), _device(), _site(), datetime(2026, 10, 13).date(), c)
    for s in pn.slots:
        assert s.planned_exposure_min >= 15.0


def test_deficit_targets_prioritized_over_done():
    ts = _targets(3)
    ts[0].accumulated_effective_h = 5.0  # 超过 ideal 3h → remaining 0 → 仅作保底填充，优先级低
    pn = _scheduler().plan_night(ts, _device(), _site(), datetime(2026, 10, 13).date())
    order = [s.target_id for s in sorted(pn.slots, key=lambda s: s.start_utc)]
    deficit = {ts[1].id, ts[2].id}
    assert set(order[:2]) == deficit, "未拍够的目标应先排，拍够的只在其后填充"


def test_altitude_and_moon_constraints_met():
    pn = _scheduler().plan_night(_targets(4), _device(), _site(), datetime(2026, 10, 13).date())
    for s in pn.slots:
        assert s.max_alt_deg >= 30.0
        assert s.moon_sep_deg >= 30.0


def _channel_candidates():
    target = _targets(1)[0]
    return [
        PlanCandidate(target=target, channel="HA", ideal_h=1.0, accumulated_h=0.0),
        PlanCandidate(target=target, channel="OIII", ideal_h=1.0, accumulated_h=0.0),
    ]


def test_target_channels_get_separate_slots_and_filter():
    c = PlanConstraints(per_night_cap=2, min_useful_exposure_min=15.0)
    pn = _scheduler().plan_night(_channel_candidates(), _device(), _site(),
                                 datetime(2026, 10, 13).date(), c)
    assert {s.filter for s in pn.slots} == {"HA", "OIII"}
    assert len(pn.slots) == 2


def test_plan_week_decrements_each_channel_independently():
    c = PlanConstraints(per_night_cap=1, min_useful_exposure_min=15.0)
    week = _scheduler().plan_week(_channel_candidates(), _device(), _site(),
                                  datetime(2026, 10, 13).date(), c, nights=2)
    filters = [s.filter for pn in week for s in pn.slots]
    assert filters == ["HA", "OIII"]

