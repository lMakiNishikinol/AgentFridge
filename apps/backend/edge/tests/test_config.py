"""Configuration parsing and eager validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from edge.config import Config, ConfigError, DetectorConfig, PublishConfig, default_config

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"


def test_example_config_loads():
    config = Config.from_toml(EXAMPLE)

    assert config.detector.input_size == 416
    assert config.zone.gate_top_norm < config.zone.gate_bottom_norm
    assert config.publish.ring_max_frames >= 2
    assert config.source.url is not None


def test_data_dir_override_keeps_everything_else():
    config = Config.from_toml(EXAMPLE).with_data_dir("/tmp/edge")

    assert config.publish.data_dir == "/tmp/edge"
    assert config.detector == Config.from_toml(EXAMPLE).detector


def test_defaults_are_valid():
    config = default_config("edge-data")

    assert config.thermal.warn_c < config.thermal.hot_c < config.thermal.critical_c


def test_direct_construction_also_rejects_conflicting_publication():
    with pytest.raises(ConfigError, match="review_only_class_ids"):
        Config(detector=DetectorConfig(review_only_class_ids=(26,)),
               publish=PublishConfig(publish_motion_only=True))


def test_review_only_classes_cannot_be_combined_with_motion_only_publication():
    with pytest.raises(ConfigError, match="review_only_class_ids"):
        Config.from_mapping({
            "detector": {"review_only_class_ids": [26]},
            "publish": {"publish_motion_only": True},
        })


@pytest.mark.parametrize(
    "mapping",
    [
        {"zone": {"gate_top_norm": 0.7, "gate_bottom_norm": 0.3}},
        {"zone": {"min_stable_obs": 0}},
        {"zone": {"max_gap_s": 5.0, "expire_s": 3.0}},
        {"detector": {"input_size": 400}},
        {"detector": {"confidence": 0.2, "low_confidence": 0.5}},
        {"detector": {"iou": 0.0}},
        {"select": {"jpeg_quality": 0}},
        {"select": {"min_side": 16}},
        {"thermal": {"warn_c": 60.0, "hot_c": 50.0, "critical_c": 70.0}},
        {"publish": {"max_queue_bytes": 1024}},
        {"log_level": "TRACE"},
    ],
)
def test_invalid_values_are_rejected(mapping):
    with pytest.raises(ConfigError):
        Config.from_mapping(mapping)


def test_bad_toml_and_missing_file_are_reported(tmp_path):
    broken = tmp_path / "broken.toml"
    broken.write_text("[zone\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        Config.from_toml(broken)

    with pytest.raises(ConfigError):
        Config.from_toml(tmp_path / "missing.toml")


def test_wrong_types_are_rejected():
    with pytest.raises(ConfigError):
        Config.from_mapping({"analysis": {"thumb_width": "wide"}})
    with pytest.raises(ConfigError):
        Config.from_mapping({"zone": {"invert": "yes"}})


def test_unknown_sections_are_ignored_but_known_ones_are_checked():
    config = Config.from_mapping({"future_section": {"x": 1}})

    assert config.zone.min_stable_obs >= 1
