"""Edge capture + compute pipeline for AgentFridge.

The public surface is deliberately small: everything below ``pipeline`` is
pluggable (source, detector, tracker, cropper) and the core rules are pure
Python, so the same code path runs in tests, on a desktop replay and on the
phone.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .config import Config, ConfigError, default_config
from .contract import ContractViolation, EventMaterial, build_metadata, validate_packet
from .pipeline import Pipeline, StepOutcome
from .publish import DuplicateEvent, Publisher, QueueFull
from .types import Box, Detection, Frame, FrameQuality, Observation
from .zones import Decision, ZoneStateMachine

__all__ = [
    "__version__",
    "Box",
    "Config",
    "ConfigError",
    "ContractViolation",
    "Decision",
    "Detection",
    "DuplicateEvent",
    "EventMaterial",
    "Frame",
    "FrameQuality",
    "Observation",
    "Pipeline",
    "Publisher",
    "QueueFull",
    "StepOutcome",
    "ZoneStateMachine",
    "build_metadata",
    "default_config",
    "validate_packet",
]
