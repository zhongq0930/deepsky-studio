"""机身识别（纯函数，零 IO）：FITS 主头 → 稳定的机身 id。

2026-12-29 三台真机实测（同滤镜 IRCUT、同 EQMODE/WIDECAM/BAYERPAT）：

| 机身 | CREATOR | TELESCOP | INSTRUME | FOCALLEN | 分辨率 | GAIN |
| --- | --- | --- | --- | --- | --- | --- |
| 老 S50 | ``ZWO Seestar S50`` | ``S50_6f05cb36`` | ``Seestar S50`` | 250 | 1080×1920 | 80 |
| S50 Pro | ``ZWO Seestar S50 Pro`` | ``S50 Pro_698546af`` | 无 | 260 | 2160×3840 | 200 |
| S30 Pro | ``ZWO Seestar S30 Pro`` | ``S30 Pro_2b592aed`` | 无 | 160 | 2160×3840 | 200 |
| 老 S30（无实测样本） | — | — | — | 150 | 1080×1920 | — |

判据顺序：``CREATOR``（首选，语义最明确）→ ``FOCALLEN``（三机互不相同）→
``TELESCOP`` 机型前缀（去掉序列号）→ ``INSTRUME``（非必填，老机才有）。

**分辨率与 GAIN 不参与判机型**：S50 Pro 与 S30 Pro 两者完全相同（2160×3840 / g200），
分辨率只能分代际，且会被 binning 改变；用它兜底必然把两台新机混成一批。

非 Seestar 机身（头里没有 seestar 字样）保留 0.7.1 的旧行为：用
``INSTRUME``/``TELESCOP``/``CAMERA``/``DEVICE`` 的第一个非空值归一成机身 id。
Seestar 头但型号未收录时**不猜**，返回 ``device_id=None`` 并带上原始证据，
由调用方落 ``unknown-device`` 或跳过告警。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..organize.layout import normalize_device

# FITS 里可能出现的机型字段（按旧实现的顺序，仅用于非 Seestar 兜底）。
_GENERIC_KEYS = ("INSTRUME", "TELESCOP", "CAMERA", "DEVICE")
_FOCAL_TOLERANCE_MM = 0.5
# TELESCOP 末尾的机身序列号（实测为 6~12 位十六进制，如 6f05cb36 / 2b592aed）。
_SERIAL_TOKEN = re.compile(r"^[0-9a-f]{6,}$")


@dataclass(frozen=True)
class SeestarModel:
    """一条机型判别规则；display/model 名只用于提示，不参与目录命名。"""

    device_id: str
    model: str
    creators: tuple[str, ...]
    focal_length_mm: float
    telescope_prefix: str
    instruments: tuple[str, ...]


# 设备 id 与 resources/profiles/<id>.yaml 一一对应；
# 云盘型号目录 S50P / S30P 分别对应 seestar-s50p / seestar-s30p。
SEESTAR_MODELS: tuple[SeestarModel, ...] = (
    SeestarModel(
        device_id="seestar-s50",
        model="S50",
        creators=("seestar s50",),
        focal_length_mm=250.0,
        telescope_prefix="s50",
        instruments=("seestar s50",),
    ),
    SeestarModel(
        device_id="seestar-s50p",
        model="S50 Pro",
        creators=("seestar s50 pro",),
        focal_length_mm=260.0,
        telescope_prefix="s50 pro",
        instruments=("seestar s50 pro",),
    ),
    SeestarModel(
        device_id="seestar-s30p",
        model="S30 Pro",
        creators=("seestar s30 pro",),
        focal_length_mm=160.0,
        telescope_prefix="s30 pro",
        instruments=("seestar s30 pro",),
    ),
    SeestarModel(
        device_id="seestar-s30",
        model="S30",
        creators=("seestar s30",),
        focal_length_mm=150.0,
        telescope_prefix="s30",
        instruments=("seestar s30",),
    ),
)


@dataclass(frozen=True)
class DeviceIdentity:
    """一次识别结果。

    - ``device_id``：命中的稳定机身 id（可直接作为 profile id 与目录名）；
    - ``source``：命中的判据字段（CREATOR/FOCALLEN/TELESCOP/INSTRUME 或非 Seestar 的字段）；
    - ``evidence``：头里实际存在的机型证据摘要；``None`` 表示头里没有任何机型字段；
    - ``serial``：TELESCOP 里的机身序列号（只用于提示，绝不进目录名）。
    """

    device_id: str | None = None
    model: str | None = None
    source: str | None = None
    evidence: str | None = None
    serial: str | None = None

    @property
    def recognized(self) -> bool:
        return self.device_id is not None


def _text(value: object) -> str:
    """头字段归一：下划线/连字符视同空格、压缩空白、转小写。"""
    if value is None:
        return ""
    text = str(value).replace("_", " ").replace("-", " ")
    return " ".join(text.split()).strip().lower()


def _creator_key(value: object) -> str:
    """去掉厂商前缀后的 CREATOR，例如 'ZWO Seestar S50 Pro' → 'seestar s50 pro'。"""
    text = _text(value)
    for vendor in ("zwo", "zwo astronomy"):
        if text.startswith(vendor + " "):
            return text[len(vendor) + 1 :].strip()
    return text


def _scope_key(value: object) -> str:
    """去掉 'Seestar ' 前缀与序列号后的 TELESCOP，例如 'S50 Pro_698546af' → 's50 pro'。"""
    text = _text(value)
    if text.startswith("seestar "):
        text = text[len("seestar ") :]
    parts = text.split()
    if len(parts) > 1 and _SERIAL_TOKEN.match(parts[-1]):
        parts = parts[:-1]
    return " ".join(parts)


def _serial_of(value: object) -> str | None:
    text = " ".join(str(value or "").split()).strip()
    _, sep, tail = text.rpartition("_")
    if sep and tail and all(ch.isalnum() for ch in tail):
        return tail
    return None


def _focal(value: object) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _match_focal(value: object) -> SeestarModel | None:
    focal = _focal(value)
    if focal is None:
        return None
    for model in SEESTAR_MODELS:
        if abs(focal - model.focal_length_mm) <= _FOCAL_TOLERANCE_MM:
            return model
    return None


def _match_telescope(value: object) -> SeestarModel | None:
    text = _scope_key(value)
    if not text:
        return None
    best: tuple[int, SeestarModel] | None = None
    for model in SEESTAR_MODELS:
        prefix = model.telescope_prefix
        if text == prefix or text.startswith(prefix + " "):
            if best is None or len(prefix) > best[0]:
                best = (len(prefix), model)
    return best[1] if best else None


def detect_device(header) -> DeviceIdentity:
    """按实测差异识别机身；无法可靠判定时返回 ``device_id=None``，绝不猜。"""
    creator = _text(header.get("CREATOR"))
    scope = _text(header.get("TELESCOP"))
    instrume = _text(header.get("INSTRUME"))
    focal_text = _text(header.get("FOCALLEN"))
    serial = _serial_of(header.get("TELESCOP"))

    evidence_parts: list[str] = []
    for key in ("CREATOR", "TELESCOP", "INSTRUME", "FOCALLEN"):
        raw = " ".join(str(header.get(key) or "").split())
        if raw:
            evidence_parts.append(f"{key}={raw}")
    evidence = "; ".join(evidence_parts) or None

    if creator:
        key = _creator_key(header.get("CREATOR"))
        for model in SEESTAR_MODELS:
            if key in model.creators:
                return DeviceIdentity(model.device_id, model.model, "CREATOR", evidence, serial)

    if focal_text:
        model = _match_focal(header.get("FOCALLEN"))
        if model is not None:
            return DeviceIdentity(model.device_id, model.model, "FOCALLEN", evidence, serial)

    if scope:
        model = _match_telescope(header.get("TELESCOP"))
        if model is not None:
            return DeviceIdentity(model.device_id, model.model, "TELESCOP", evidence, serial)

    if instrume:
        key = _creator_key(header.get("INSTRUME"))
        for model in SEESTAR_MODELS:
            if key in model.instruments:
                return DeviceIdentity(model.device_id, model.model, "INSTRUME", evidence, serial)

    # Seestar 头但型号没收录：明确告警，不拿分辨率/GAIN 猜。
    if evidence and "seestar" in evidence.lower():
        return DeviceIdentity(None, None, None, evidence, serial)

    # 非 Seestar 机身：保留旧行为，用原始头字段归一成 id（调用方可用 --device 覆盖）。
    for key in _GENERIC_KEYS:
        raw = " ".join(str(header.get(key) or "").split()).strip()
        if raw:
            return DeviceIdentity(normalize_device(raw), raw, key, evidence, serial)
    return DeviceIdentity(None, None, None, None, serial)


def detect_device_id(header) -> str | None:
    """只要 id 的便捷入口（无证据/未收录返回 None）。"""
    return detect_device(header).device_id
