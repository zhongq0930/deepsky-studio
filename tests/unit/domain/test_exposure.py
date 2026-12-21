"""domain/exposure 动态曝光模型单测。"""
from deepsky_studio.domain.exposure import ExposureModel
from deepsky_studio.domain.model import DeviceProfile, Site, Target


class _FixedAdvisor:
    def __init__(self, ideal=4.0):
        self._ideal = ideal

    def estimate_ideal(self, target, device, site):
        return self._ideal

    def assess_sufficiency(self, target, qc_summary):
        raise NotImplementedError

    def suggest_reshoot(self, target, deficit_h, candidates):
        raise NotImplementedError


def _target(ideal=4.0, accumulated=0.0):
    return Target(
        id=1, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4, ideal_integration_h=ideal,
        accumulated_effective_h=accumulated,
    )


def _device():
    return DeviceProfile(
        id="seestar-s50", display_name="S50", mount_type="ALTAZ", sensor_type="OSC",
        focal_length_mm=250, aperture_mm=50, pixel_size_um=2.9, res_x=1920, res_y=1080, site_id=1,
    )


def _site():
    return Site(id=1, name="t", lat=39.9, lon=116.4, bortle=7)


def test_remaining_is_ideal_minus_accumulated():
    m = ExposureModel(_FixedAdvisor())
    d = m.decide(_target(ideal=4.0, accumulated=1.5), _device(), _site())
    assert d.remaining_h == 2.5
    assert d.ideal_h == 4.0
    assert d.accumulated_h == 1.5


def test_remaining_never_negative():
    m = ExposureModel(_FixedAdvisor())
    d = m.decide(_target(ideal=4.0, accumulated=9.0), _device(), _site())
    assert d.remaining_h == 0.0


def test_uses_advisor_when_no_stored_ideal():
    m = ExposureModel(_FixedAdvisor(ideal=6.0))
    d = m.decide(_target(ideal=0.0), _device(), _site())
    assert d.ideal_h == 6.0
    assert d.remaining_h == 6.0


def test_decision_has_reason():
    m = ExposureModel(_FixedAdvisor())
    d = m.decide(_target(ideal=4.0, accumulated=1.0), _device(), _site())
    assert d.reason and len(d.reason) > 0
