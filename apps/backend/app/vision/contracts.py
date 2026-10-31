"""Compatibility exports; the shared package owns the transport-neutral models."""

from fridge_bridge.vision import (
    RecognitionImage as RecognitionImage,
)
from fridge_bridge.vision import (
    RecognizedFood as RecognizedFood,
)
from fridge_bridge.vision import (
    VisionObservation as VisionObservation,
)
from fridge_bridge.vision import (
    VisionRequest as VisionRequest,
)
from fridge_bridge.vision import (
    validate_observation as validate_observation,
)
from fridge_bridge.vision import (
    validate_observation_write as validate_observation_write,
)
