"""Zone state machine: the rules that decide how many events an action produces."""

from __future__ import annotations

from datetime import timedelta

from edge.config import ZoneConfig
from edge.types import Box, Observation
from edge.zones import ZoneStateMachine
from support import BASE

BOX = Box(10, 10, 50, 50)


def machine(**overrides) -> ZoneStateMachine:
    return ZoneStateMachine(
        ZoneConfig(min_stable_obs=2, max_gap_s=1.5, expire_s=3.0, **overrides)
    )


def obs(zone: str, seconds: float, *, track: str = "trk_1", motion: bool = True) -> Observation:
    return Observation(
        track_id=track,
        zone=zone,  # type: ignore[arg-type]
        box=BOX,
        captured_at=BASE + timedelta(seconds=seconds),
        motion_observed=motion,
    )


def feed(engine: ZoneStateMachine, zones: tuple[str, ...], *, step: float = 0.2):
    decisions = []
    for index, zone in enumerate(zones):
        decision = engine.observe(obs(zone, index * step))
        if decision is not None:
            decisions.append(decision)
    return decisions


def test_complete_in_crossing_confirms_once():
    engine = machine()
    decisions = feed(engine, ("outside", "outside", "gate", "gate", "inside", "inside"))

    confirmed = [d for d in decisions if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "in"
    assert confirmed[0].zones_path == ("outside", "gate", "inside")
    assert confirmed[0].occurred_at == BASE + timedelta(seconds=0.2)


def test_complete_out_crossing_confirms_once():
    engine = machine()
    decisions = feed(engine, ("inside", "inside", "gate", "gate", "outside", "outside"))

    confirmed = [d for d in decisions if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "out"


def test_retreat_to_the_same_side_publishes_nothing():
    engine = machine()
    decisions = feed(engine, ("outside", "outside", "gate", "gate", "outside", "outside"))

    assert not [d for d in decisions if d.confirmed]
    assert [d.reason for d in decisions if d.action == "cancelled"] == ["retreat"]


def test_occlusion_teleport_is_not_a_crossing():
    engine = machine()
    decisions = feed(engine, ("outside", "outside", "inside", "inside"))

    assert not [d for d in decisions if d.confirmed]
    assert [d.reason for d in decisions if d.action == "cancelled"] == ["gate_missing"]


def test_after_a_teleport_a_real_crossing_still_works():
    engine = machine()
    feed(engine, ("outside", "outside", "inside", "inside"))
    decisions = []
    for index, zone in enumerate(("gate", "gate", "outside", "outside")):
        decision = engine.observe(obs(zone, 2.0 + index * 0.2))
        if decision is not None:
            decisions.append(decision)

    confirmed = [d for d in decisions if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "out"


def test_a_second_complete_reverse_crossing_makes_a_second_event():
    engine = machine()
    first = feed(engine, ("outside", "outside", "gate", "gate", "inside", "inside"))
    assert len([d for d in first if d.confirmed]) == 1

    second = []
    for index, zone in enumerate(("inside", "inside", "gate", "gate", "outside", "outside")):
        decision = engine.observe(obs(zone, 5.0 + index * 0.2))
        if decision is not None:
            second.append(decision)

    confirmed = [d for d in second if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "out"


def test_bounce_across_the_gate_never_creates_an_event():
    """Returning to the same side is a retreat, however fast it happens."""
    engine = machine()
    decisions = feed(engine, ("outside", "outside", "gate", "inside", "gate", "inside"))

    assert not [d for d in decisions if d.confirmed]


def test_reverse_crossing_immediately_after_a_confirm_is_a_second_event():
    """A complete reverse crossing is real even when it is fast."""
    engine = machine()
    feed(engine, ("outside", "outside", "gate", "gate", "inside", "inside"))

    decisions = []
    for index, zone in enumerate(("gate", "gate", "outside", "outside")):
        decision = engine.observe(obs(zone, 1.2 + index * 0.2))
        if decision is not None:
            decisions.append(decision)

    confirmed = [d for d in decisions if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "out"


def test_track_starting_inside_the_gate_is_reported_as_origin_unknown():
    engine = machine()
    decisions = feed(engine, ("gate", "gate", "inside", "inside"))

    assert not [d for d in decisions if d.confirmed]
    assert [d.reason for d in decisions] == ["origin_unknown"]


def test_stable_object_that_never_crossed_is_reported_on_expiry():
    engine = machine()
    feed(engine, ("outside", "outside"))

    expired = engine.sweep(BASE + timedelta(seconds=6.0))

    assert [d.reason for d in expired] == ["no_crossing"]


def test_incomplete_attempt_expires_as_uncertain():
    engine = machine()
    feed(engine, ("outside", "outside", "gate", "gate"))

    expired = engine.sweep(BASE + timedelta(seconds=6.0))

    assert len(expired) == 1
    assert expired[0].action == "uncertain"
    assert expired[0].reason == "trajectory_expired"
    assert engine.active_tracks() == ()


def test_observation_without_motion_is_ignored():
    engine = machine()
    assert engine.observe(obs("outside", 0.0, motion=False)) is None
    assert engine.active_tracks() == ()


def test_long_gap_resets_the_trajectory_without_fabricating_direction():
    engine = machine()
    feed(engine, ("outside", "outside", "gate", "gate"))
    # 5s gap: the trajectory restarts on the inside with no gate evidence.
    decision = engine.observe(obs("inside", 6.0))
    assert decision is None
    decision = engine.observe(obs("inside", 6.2))
    assert decision is not None
    assert decision.action == "cancelled"
    assert decision.reason == "gate_missing"


def test_long_gap_before_gate_cannot_borrow_the_pre_gap_side():
    engine = machine()
    feed(engine, ("outside", "outside"))
    decisions = [
        decision
        for i, zone in enumerate(("gate", "gate", "inside", "inside"))
        if (decision := engine.observe(obs(zone, 5.0 + i * 0.2))) is not None
    ]
    assert [d.reason for d in decisions] == ["origin_unknown"]


def test_inverted_mount_does_not_invert_semantic_zones_twice():
    engine = machine(invert=True)
    decisions = feed(engine, ("outside", "outside", "gate", "gate", "inside", "inside"))

    confirmed = [d for d in decisions if d.confirmed]
    assert len(confirmed) == 1
    assert confirmed[0].direction == "in"
