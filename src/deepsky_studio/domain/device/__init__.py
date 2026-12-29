"""机身识别（domain，纯函数、零 IO）。"""
from .identity import (
    SEESTAR_MODELS,
    DeviceIdentity,
    SeestarModel,
    detect_device,
    detect_device_id,
)

__all__ = [
    "SEESTAR_MODELS",
    "DeviceIdentity",
    "SeestarModel",
    "detect_device",
    "detect_device_id",
]
