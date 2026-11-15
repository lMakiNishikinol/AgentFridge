"""Thermal degradation ladder.

8h survival is a degradation problem, not a raw-speed problem. The ladder turns
a temperature into an explicit action so a hot run still records *why* it saw
fewer detections instead of silently losing events.
"""

from __future__ import annotations

import glob
from dataclasses import dataclass, replace
from pathlib import Path

from .config import ThermalConfig


@dataclass(frozen=True, slots=True)
class DegradeAction:
    level: str  # normal | warm | hot | critical
    input_size: int
    detector_hz: float | None  # None keeps the configured budget
    inference: bool
    reason: str = ""


def action_for(temperature_c: float | None, config: ThermalConfig, *, baseline_input: int, baseline_hz: float) -> DegradeAction:
    if not config.enabled or temperature_c is None:
        return DegradeAction("normal", baseline_input, baseline_hz, True, "no_reading")
    if temperature_c < config.warn_c:
        return DegradeAction("normal", baseline_input, baseline_hz, True)
    if temperature_c < config.hot_c:
        # Smaller input first: it is the cheapest reliable knob.
        return DegradeAction(
            "warm",
            max(160, (baseline_input * 3 // 4) // 32 * 32),
            max(0.1, baseline_hz * 0.6),
            True,
            "input_reduced",
        )
    if temperature_c < config.critical_c:
        return DegradeAction("hot", 320, min(2.0, baseline_hz), True, "motion_gated_only")
    return DegradeAction("critical", baseline_input, 0.0, False, "inference_suspended")


def _read_zone(path: Path) -> float | None:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value > 1000:  # millidegrees
        value /= 1000.0
    if not -40.0 <= value <= 200.0:
        return None
    return value


class ThermalMonitor:
    """Reads the hottest thermal zone; returns None when unavailable."""

    def __init__(self, root: str = "/sys/class/thermal") -> None:
        self._root = root

    def hottest(self) -> float | None:
        readings: list[float] = []
        for zone in sorted(glob.glob(f"{self._root}/thermal_zone*/temp")):
            value = _read_zone(Path(zone))
            if value is not None:
                readings.append(value)
        return max(readings) if readings else None


def apply_to_config(config, action: DegradeAction):
    """Return a copy of ``Config`` adjusted for the current thermal level."""
    return replace(
        config,
        detector=replace(config.detector, input_size=action.input_size),
        analysis=replace(
            config.analysis,
            detector_hz=action.detector_hz if action.detector_hz is not None else config.analysis.detector_hz,
        ),
    )
