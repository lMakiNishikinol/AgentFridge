"""Zone state machine.

Contract rules encoded here (no opinion beyond them):
  * a direction is only confirmed after a *real* observation sequence
    outside -> gate -> inside (or the reverse); predictions never count;
  * reaching the gate and coming back is a retreat, not an event;
  * teleporting across zones (occlusion, reconnect) is never an event;
  * one candidate publishes at most once per completed crossing, and a second
    event needs an independent complete reverse crossing;
  * anything incomplete expires as ``uncertain`` with a reason, so the local
    record still explains what was seen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .config import ZoneConfig
from .geometry import direction_for
from .types import Observation, Zone, ZoneAction


@dataclass(frozen=True, slots=True)
class Decision:
    action: ZoneAction
    track_id: str
    direction: str
    zones_path: tuple[Zone, ...]
    occurred_at: datetime
    reason: str = ""

    @property
    def confirmed(self) -> bool:
        return self.action == "confirmed"


@dataclass(slots=True)
class _TrackState:
    track_id: str
    stable: Zone | None = None
    pending: Zone | None = None
    pending_count: int = 0
    path: list[Zone] = field(default_factory=list)
    origin: Zone | None = None
    origin_at: datetime | None = None
    gate_seen: bool = False
    last_seen: datetime | None = None
    resumed_after_gap: bool = False


class ZoneStateMachine:
    def __init__(self, config: ZoneConfig) -> None:
        self._config = config
        self._tracks: dict[str, _TrackState] = {}

    # -- introspection ---------------------------------------------------
    def active_tracks(self) -> tuple[str, ...]:
        return tuple(self._tracks)

    def state_of(self, track_id: str) -> _TrackState | None:
        return self._tracks.get(track_id)

    def transfer_origin(self, previous: str, current: str) -> bool:
        """Move only a geometrically matched origin. Re-observe the gate."""
        state = self._tracks.get(previous)
        if current in self._tracks or state is None or state.origin is None:
            return False
        self._tracks[current] = _TrackState(
            track_id=current,
            stable=state.origin,
            origin=state.origin,
            origin_at=state.origin_at,
            last_seen=state.last_seen,
            path=[state.origin],
        )
        del self._tracks[previous]
        return True

    # -- observations ----------------------------------------------------
    def observe(self, observation: Observation) -> Decision | None:
        if not observation.motion_observed:
            # No motion evidence, no zone evidence: a static blob is not a crossing.
            return None
        state = self._tracks.get(observation.track_id)
        if state is None:
            state = _TrackState(track_id=observation.track_id)
            self._tracks[observation.track_id] = state
        self._apply_gap(state, observation.captured_at)
        state.last_seen = observation.captured_at

        zone = observation.zone
        if state.stable is None:
            self._bump_pending(state, zone)
            if state.pending_count >= self._config.min_stable_obs:
                return self._accept(state, zone, observation.captured_at, initial=True)
            return None

        if zone == state.stable:
            state.pending = None
            state.pending_count = 0
            return None

        self._bump_pending(state, zone)
        if state.pending_count < self._config.min_stable_obs:
            return None
        return self._accept(state, zone, observation.captured_at, initial=False)

    def sweep(self, now: datetime) -> list[Decision]:
        """Expire stale tracks; incomplete attempts are reported, not dropped."""
        expired: list[Decision] = []
        for track_id, state in list(self._tracks.items()):
            if state.last_seen is None:
                continue
            if (now - state.last_seen).total_seconds() <= self._config.expire_s:
                continue
            incomplete = state.gate_seen or (
                state.stable is not None and state.origin is not None and state.stable != state.origin
            )
            if incomplete:
                expired.append(
                    Decision(
                        action="uncertain",
                        track_id=track_id,
                        direction="ambiguous",
                        zones_path=tuple(state.path[-8:]),
                        occurred_at=state.origin_at or state.last_seen,
                        reason="trajectory_expired",
                    )
                )
            elif state.stable is not None:
                # A stable object that never attempted a crossing. Reported so a
                # silent "no events today" is explainable; pipeline only logs it.
                expired.append(
                    Decision(
                        action="uncertain",
                        track_id=track_id,
                        direction="ambiguous",
                        zones_path=tuple(state.path[-8:]),
                        occurred_at=state.last_seen,
                        reason="no_crossing",
                    )
                )
            del self._tracks[track_id]
        return expired

    # -- internals -------------------------------------------------------
    def _apply_gap(self, state: _TrackState, now: datetime) -> None:
        if state.last_seen is None:
            return
        gap = (now - state.last_seen).total_seconds()
        if gap <= self._config.max_gap_s:
            return
        # No side or gate before a long gap can establish the new crossing.
        state.resumed_after_gap = state.stable == "gate"
        state.stable = None
        state.pending = None
        state.pending_count = 0
        state.gate_seen = False
        state.origin = None
        state.origin_at = None
        state.path.clear()

    @staticmethod
    def _bump_pending(state: _TrackState, zone: Zone) -> None:
        if state.pending == zone:
            state.pending_count += 1
        else:
            state.pending = zone
            state.pending_count = 1

    def _accept(
        self,
        state: _TrackState,
        zone: Zone,
        at: datetime,
        *,
        initial: bool,
    ) -> Decision | None:
        previous = state.stable
        state.stable = zone
        state.pending = None
        state.pending_count = 0
        state.path.append(zone)
        if len(state.path) > 128:
            del state.path[:-64]

        if initial or previous is None:
            state.origin = zone if zone != "gate" else None
            state.origin_at = at
            state.gate_seen = zone == "gate"
            if state.resumed_after_gap and zone != "gate":
                state.resumed_after_gap = False
                return Decision("cancelled", state.track_id, "ambiguous", (zone,), at, "gate_missing")
            return None

        if zone == "gate":
            state.gate_seen = True
            return None

        if state.origin is None:
            state.origin = zone
            state.origin_at = at
            had_gate = state.gate_seen
            state.gate_seen = False
            resumed = state.resumed_after_gap
            state.resumed_after_gap = False
            if resumed:
                # The only gate observation predates the gap, so it cannot
                # support this move; record it instead of silently accepting.
                return Decision(
                    action="cancelled",
                    track_id=state.track_id,
                    direction="ambiguous",
                    zones_path=tuple(state.path),
                    occurred_at=at,
                    reason="gate_missing",
                )
            if had_gate:
                # The track first became stable inside the gate band: the start
                # was never observed, so the move cannot be confirmed. Recording
                # it keeps "no events today" explainable.
                return Decision(
                    action="cancelled",
                    track_id=state.track_id,
                    direction="ambiguous",
                    zones_path=tuple(state.path),
                    occurred_at=at,
                    reason="origin_unknown",
                )
            return None

        if zone == state.origin:
            # Went toward the gate and came back: retreat, never an event.
            reason = "retreat" if state.gate_seen else "same_side"
            state.gate_seen = False
            occurred_at = state.origin_at or at
            state.origin_at = at
            return Decision(
                action="cancelled",
                track_id=state.track_id,
                direction="ambiguous",
                zones_path=tuple(state.path),
                occurred_at=occurred_at,
                reason=reason,
            )

        if not state.gate_seen:
            # Crossed without any gate observation: occlusion or reconnect.
            state.origin = zone
            state.origin_at = at
            return Decision(
                action="cancelled",
                track_id=state.track_id,
                direction="ambiguous",
                zones_path=tuple(state.path),
                occurred_at=at,
                reason="gate_missing",
            )

        # Observation.zone already contains the mount inversion applied by zone_of.
        # Both values here are semantic inside/outside, not raw image coordinates.
        direction = direction_for(state.origin, zone)
        if direction == "ambiguous":
            state.origin = zone
            state.origin_at = at
            state.gate_seen = False
            return None

        # No cooldown here on purpose: a same-track same-direction repeat cannot
        # be produced by this machine (origin flips on every confirm), and a fast
        # complete reverse crossing is a real second event, not a bounce.
        decision = Decision(
            action="confirmed",
            track_id=state.track_id,
            direction=direction,
            zones_path=_crossing_window(state.path, state.origin, zone),
            occurred_at=state.origin_at or at,
            reason="crossing_complete",
        )
        state.origin = zone
        state.origin_at = at
        state.gate_seen = False
        return decision


def _crossing_window(path: list[Zone], origin: Zone | None, target: Zone) -> tuple[Zone, ...]:
    """Slice the zone history down to the crossing that just completed.

    ``state.path`` keeps the whole life of the track, so a second event would
    otherwise report the previous crossing too (and eventually exceed the
    contract's 64-entry limit).
    """
    if origin is None:
        return (target,)
    start: int | None = None
    for index in range(len(path) - 2, -1, -1):
        if path[index] == origin:
            start = index
            break
    window = path[start:] if start is not None else path[-4:]
    return tuple(window[-64:])
