"""TOML configuration with explicit, eager validation.

Every number that decides whether an event is published is validated here so a
bad config fails at start-up instead of at 3 a.m. during the 8h run.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

MEBIBYTE = 1024 * 1024


class ConfigError(ValueError):
    """Raised when a configuration file is unusable."""


def _table(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] 必须是表")
    return value


def _number(
    section: dict[str, Any],
    key: str,
    default: float,
    *,
    path: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{path}.{key} 必须是数字")
    result = float(value)
    if minimum is not None and result < minimum:
        raise ConfigError(f"{path}.{key} 不得小于 {minimum}")
    if maximum is not None and result > maximum:
        raise ConfigError(f"{path}.{key} 不得大于 {maximum}")
    return result


def _integer(
    section: dict[str, Any],
    key: str,
    default: int,
    *,
    path: str,
    minimum: int | None = None,
) -> int:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{path}.{key} 必须是整数")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{path}.{key} 不得小于 {minimum}")
    return value


def _boolean(section: dict[str, Any], key: str, default: bool, *, path: str) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{path}.{key} 必须是布尔值")
    return value


def _text(section: dict[str, Any], key: str, default: str, *, path: str) -> str:
    value = section.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{path}.{key} 必须是字符串")
    return value


def _optional_text(section: dict[str, Any], key: str, *, path: str) -> str | None:
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{path}.{key} 必须是非空字符串或省略")
    return value


def _int_list(section: dict[str, Any], key: str, default: tuple[int, ...], *, path: str) -> tuple[int, ...]:
    value = section.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, int) for v in value):
        raise ConfigError(f"{path}.{key} 必须是整数数组")
    return tuple(value)


@dataclass(frozen=True, slots=True)
class SourceConfig:
    url: str | None = None
    replay: str | None = None
    read_timeout_s: float = 5.0
    reconnect_backoff_s: float = 2.0
    max_reconnect_backoff_s: float = 30.0


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    thumb_width: int = 480
    thumb_height: int = 270
    detector_hz: float = 6.0
    idle_detector_hz: float = 1.0
    motion_min_area_norm: float = 0.004
    motion_coast_s: float = 0.6
    sharpness_scale: float = 500.0
    person_containment_threshold: float = 0.4
    tracker: str = "iou"


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    gate_top_norm: float = 0.42
    gate_bottom_norm: float = 0.58
    invert: bool = False
    min_stable_obs: int = 2
    max_gap_s: float = 1.5
    expire_s: float = 3.0


@dataclass(frozen=True, slots=True)
class DetectorConfig:
    model_path: str = "models/yolov8n-416.onnx"
    input_size: int = 416
    confidence: float = 0.25
    low_confidence: float = 0.10
    iou: float = 0.45
    person_class_ids: tuple[int, ...] = (0,)
    threads: int = 2
    review_only_class_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class SelectConfig:
    pad_ratio: float = 0.12
    min_side: float = 128.0
    jpeg_quality: int = 88
    w_area: float = 1.0
    w_sharpness: float = 0.6
    w_margin: float = 0.2
    w_overlap: float = 0.5


@dataclass(frozen=True, slots=True)
class PublishConfig:
    data_dir: str = "edge-data"
    max_queue_bytes: int = 2048 * MEBIBYTE
    ring_max_frames: int = 120
    ring_max_bytes: int = 300 * MEBIBYTE
    keep_acked_events: int = 200
    keep_candidates: int = 200
    keep_failed_packets: int = 50
    publish_motion_only: bool = False


@dataclass(frozen=True, slots=True)
class ThermalConfig:
    enabled: bool = True
    warn_c: float = 42.0
    hot_c: float = 48.0
    critical_c: float = 54.0


@dataclass(frozen=True, slots=True)
class Config:
    source: SourceConfig = SourceConfig()
    analysis: AnalysisConfig = AnalysisConfig()
    zone: ZoneConfig = ZoneConfig()
    detector: DetectorConfig = DetectorConfig()
    select: SelectConfig = SelectConfig()
    publish: PublishConfig = PublishConfig()
    thermal: ThermalConfig = ThermalConfig()
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        self.validate()

    # -- validation -----------------------------------------------------
    def validate(self) -> Config:
        zone = self.zone
        if not 0.0 <= zone.gate_top_norm < zone.gate_bottom_norm <= 1.0:
            raise ConfigError("[zone] 需满足 0 <= gate_top_norm < gate_bottom_norm <= 1")
        if zone.min_stable_obs < 1:
            raise ConfigError("[zone] min_stable_obs 至少为 1")
        if zone.max_gap_s <= 0 or zone.expire_s <= zone.max_gap_s:
            raise ConfigError("[zone] 需满足 0 < max_gap_s < expire_s")

        detector = self.detector
        if detector.input_size % 32 or detector.input_size < 160:
            raise ConfigError("[detector] input_size 需为不小于 160 的 32 的倍数")
        if not 0.0 < detector.low_confidence <= detector.confidence <= 1.0:
            raise ConfigError("[detector] 需满足 0 < low_confidence <= confidence <= 1")
        if not 0.0 < detector.iou <= 1.0:
            raise ConfigError("[detector] iou 需在 (0, 1]")
        if detector.threads < 1:
            raise ConfigError("[detector] threads 至少为 1")
        if any(class_id < 0 for class_id in detector.review_only_class_ids):
            raise ConfigError("[detector] review_only_class_ids 不接受负类别 ID")

        select = self.select
        if not 0.0 <= select.pad_ratio <= 1.0:
            raise ConfigError("[select] pad_ratio 需在 [0, 1]")
        if select.min_side < 32:
            raise ConfigError("[select] min_side 至少为 32")
        if not 1 <= select.jpeg_quality <= 100:
            raise ConfigError("[select] jpeg_quality 需在 1..100")
        if min(select.w_area, select.w_sharpness, select.w_margin, select.w_overlap) < 0:
            raise ConfigError("[select] 权重不得为负")

        publish = self.publish
        if publish.publish_motion_only and detector.review_only_class_ids:
            raise ConfigError(
                "[detector] review_only_class_ids 与 [publish] publish_motion_only=true 不能同时启用"
            )
        if not publish.data_dir.strip():
            raise ConfigError("[publish] data_dir 不得为空")
        if publish.max_queue_bytes < MEBIBYTE:
            raise ConfigError("[publish] max_queue_bytes 至少 1 MiB")
        if publish.ring_max_frames < 2 or publish.ring_max_bytes < MEBIBYTE:
            raise ConfigError("[publish] 环形缓冲上限过小")
        if publish.keep_acked_events < 0:
            raise ConfigError("[publish] keep_acked_events 不得为负")
        if publish.keep_candidates < 0 or publish.keep_failed_packets < 0:
            raise ConfigError("[publish] 保留数量不得为负")
        if self.analysis.tracker not in {"iou", "bytetrack"}:
            raise ConfigError("[analysis] tracker 只能是 iou 或 bytetrack")

        thermal = self.thermal
        if not thermal.warn_c < thermal.hot_c < thermal.critical_c:
            raise ConfigError("[thermal] 需满足 warn_c < hot_c < critical_c")

        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigError("log_level 需为 DEBUG/INFO/WARNING/ERROR")
        if not 0.0 < self.analysis.idle_detector_hz <= self.analysis.detector_hz:
            raise ConfigError("[analysis] 需满足 0 < idle_detector_hz <= detector_hz")
        return self

    # -- construction ---------------------------------------------------
    @classmethod
    def from_toml(cls, path: str | Path) -> Config:
        try:
            raw = Path(path).read_bytes()
        except OSError as exc:
            raise ConfigError(f"无法读取配置 {path}: {exc}") from exc
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise ConfigError(f"配置 TOML 解析失败 {path}: {exc}") from exc
        return cls.from_mapping(data)

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> Config:
        source = _table(data, "source")
        analysis = _table(data, "analysis")
        zone = _table(data, "zone")
        detector = _table(data, "detector")
        select = _table(data, "select")
        publish = _table(data, "publish")
        thermal = _table(data, "thermal")

        config = cls(
            source=SourceConfig(
                url=_optional_text(source, "url", path="source"),
                replay=_optional_text(source, "replay", path="source"),
                read_timeout_s=_number(source, "read_timeout_s", 5.0, path="source", minimum=0.5),
                reconnect_backoff_s=_number(
                    source, "reconnect_backoff_s", 2.0, path="source", minimum=0.1
                ),
                max_reconnect_backoff_s=_number(
                    source, "max_reconnect_backoff_s", 30.0, path="source", minimum=1.0
                ),
            ),
            analysis=AnalysisConfig(
                thumb_width=_integer(analysis, "thumb_width", 480, path="analysis", minimum=64),
                thumb_height=_integer(analysis, "thumb_height", 270, path="analysis", minimum=64),
                detector_hz=_number(analysis, "detector_hz", 6.0, path="analysis", minimum=0.1),
                idle_detector_hz=_number(
                    analysis, "idle_detector_hz", 1.0, path="analysis", minimum=0.01
                ),
                motion_min_area_norm=_number(
                    analysis, "motion_min_area_norm", 0.004, path="analysis", minimum=0.0
                ),
                motion_coast_s=_number(analysis, "motion_coast_s", 0.6, path="analysis", minimum=0.0),
                sharpness_scale=_number(
                    analysis, "sharpness_scale", 500.0, path="analysis", minimum=1.0
                ),
                person_containment_threshold=_number(
                    analysis, "person_containment_threshold", 0.4, path="analysis",
                    minimum=0.0, maximum=1.0,
                ),
                tracker=_text(analysis, "tracker", "iou", path="analysis"),
            ),
            zone=ZoneConfig(
                gate_top_norm=_number(zone, "gate_top_norm", 0.42, path="zone"),
                gate_bottom_norm=_number(zone, "gate_bottom_norm", 0.58, path="zone"),
                invert=_boolean(zone, "invert", False, path="zone"),
                min_stable_obs=_integer(zone, "min_stable_obs", 2, path="zone", minimum=1),
                max_gap_s=_number(zone, "max_gap_s", 1.5, path="zone", minimum=0.01),
                expire_s=_number(zone, "expire_s", 3.0, path="zone", minimum=0.02),
            ),
            detector=DetectorConfig(
                model_path=_text(detector, "model_path", "models/yolov8n-416.onnx", path="detector"),
                input_size=_integer(detector, "input_size", 416, path="detector", minimum=160),
                confidence=_number(detector, "confidence", 0.25, path="detector", maximum=1.0),
                low_confidence=_number(detector, "low_confidence", 0.10, path="detector", maximum=1.0),
                iou=_number(detector, "iou", 0.45, path="detector", maximum=1.0),
                person_class_ids=_int_list(detector, "person_class_ids", (0,), path="detector"),
                threads=_integer(detector, "threads", 2, path="detector", minimum=1),
                review_only_class_ids=_int_list(
                    detector, "review_only_class_ids", (), path="detector"
                ),
            ),
            select=SelectConfig(
                pad_ratio=_number(select, "pad_ratio", 0.12, path="select", minimum=0.0, maximum=1.0),
                min_side=_number(select, "min_side", 128.0, path="select", minimum=32.0),
                jpeg_quality=_integer(select, "jpeg_quality", 88, path="select", minimum=1),
                w_area=_number(select, "w_area", 1.0, path="select", minimum=0.0),
                w_sharpness=_number(select, "w_sharpness", 0.6, path="select", minimum=0.0),
                w_margin=_number(select, "w_margin", 0.2, path="select", minimum=0.0),
                w_overlap=_number(select, "w_overlap", 0.5, path="select", minimum=0.0),
            ),
            publish=PublishConfig(
                data_dir=_text(publish, "data_dir", "edge-data", path="publish"),
                max_queue_bytes=_integer(
                    publish, "max_queue_bytes", 2048 * MEBIBYTE, path="publish", minimum=MEBIBYTE
                ),
                ring_max_frames=_integer(publish, "ring_max_frames", 120, path="publish", minimum=2),
                ring_max_bytes=_integer(
                    publish, "ring_max_bytes", 300 * MEBIBYTE, path="publish", minimum=MEBIBYTE
                ),
                keep_acked_events=_integer(
                    publish, "keep_acked_events", 200, path="publish", minimum=0
                ),
                keep_candidates=_integer(
                    publish, "keep_candidates", 200, path="publish", minimum=0
                ),
                keep_failed_packets=_integer(
                    publish, "keep_failed_packets", 50, path="publish", minimum=0
                ),
                publish_motion_only=_boolean(
                    publish, "publish_motion_only", False, path="publish"
                ),
            ),
            thermal=ThermalConfig(
                enabled=_boolean(thermal, "enabled", True, path="thermal"),
                warn_c=_number(thermal, "warn_c", 42.0, path="thermal"),
                hot_c=_number(thermal, "hot_c", 48.0, path="thermal"),
                critical_c=_number(thermal, "critical_c", 54.0, path="thermal"),
            ),
            log_level=_text(data, "log_level", "INFO", path="root"),
        )
        config.validate()
        return config

    def with_data_dir(self, data_dir: str) -> Config:
        return replace(self, publish=replace(self.publish, data_dir=data_dir))


def default_config(data_dir: str = "edge-data") -> Config:
    return Config().validate().with_data_dir(data_dir)
