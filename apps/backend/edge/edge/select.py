"""Candidate frame scoring.

Selection prefers the frame where the object is big, sharp, away from the frame
edge and least overlapped by a person. Weights are configuration, the score is
pure, so real recordings can be re-scored offline without a camera.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .types import FrameQuality


@dataclass(frozen=True, slots=True)
class SelectWeights:
    area: float = 1.0
    sharpness: float = 0.6
    margin: float = 0.2
    overlap: float = 0.5


def score(quality: FrameQuality, weights: SelectWeights) -> float:
    return (
        weights.area * min(max(quality.area_norm, 0.0), 1.0)
        + weights.sharpness * min(max(quality.sharpness, 0.0), 1.0)
        + weights.margin * min(max(quality.margin_norm, 0.0), 1.0)
        - weights.overlap * min(max(quality.overlap_norm, 0.0), 1.0)
    )


def choose(qualities: list[FrameQuality], weights: SelectWeights) -> FrameQuality | None:
    """Highest score wins; ties resolve to the later capture for determinism."""
    best: FrameQuality | None = None
    best_key: tuple[float, datetime] | None = None
    for quality in qualities:
        key = (score(quality, weights), quality.captured_at)
        if best_key is None or key > best_key:
            best, best_key = quality, key
    return best


def sharpness_score(laplacian_variance: float, scale: float) -> float:
    """Map a Laplacian variance to 0..1 without ever saturating on noise."""
    if scale <= 0:
        raise ValueError("SHARPNESS_SCALE_INVALID")
    return min(max(laplacian_variance / scale, 0.0), 1.0)
