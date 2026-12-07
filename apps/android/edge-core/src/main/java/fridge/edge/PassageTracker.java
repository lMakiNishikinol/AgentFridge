package fridge.edge;

import java.util.HashMap;
import java.util.Map;
import java.util.Objects;

/** Determines crossings from pixels already associated to a stable object track. */
public final class PassageTracker {
    public enum Zone { OUTSIDE, GATE, INSIDE }
    public enum Direction { IN, OUT }
    public record Passage(String track, Direction direction, long startFrame, long endFrame) {}

    private static final int MAX_TRACKS = 128;
    private final long maxGapNanos;
    private final Map<String, State> tracks = new HashMap<>();
    private long lastFrame = -1;
    private long lastTime = -1;

    public PassageTracker(long maxGapNanos) {
        if (maxGapNanos < 1) throw new IllegalArgumentException("Expected positive maximum gap");
        this.maxGapNanos = maxGapNanos;
    }

    /** Call in frame order. Several different tracks may share a frame and timestamp. */
    public Passage observe(String track, Zone zone, long frame, long timeNanos) {
        Objects.requireNonNull(zone);
        if (track == null || track.isBlank() || frame < 0 || timeNanos < 0 || frame < lastFrame
                || timeNanos < lastTime || (frame == lastFrame && timeNanos != lastTime)
                || (frame > lastFrame && timeNanos == lastTime)) {
            throw new IllegalArgumentException("Invalid track or non-monotonic frame");
        }
        if (frame != lastFrame) {
            tracks.values().removeIf(state -> timeNanos - state.timeNanos > maxGapNanos);
        }
        lastFrame = frame;
        lastTime = timeNanos;
        State state = tracks.get(track);
        if (state == null) {
            if (tracks.size() >= MAX_TRACKS) throw new IllegalStateException("Track capacity reached");
            state = new State();
            tracks.put(track, state);
        }
        if (state.frame == frame) throw new IllegalArgumentException("Track repeated in one frame");
        state.frame = frame;
        state.timeNanos = timeNanos;
        if (zone == Zone.GATE) {
            state.sawGate = state.origin != null;
            return null;
        }
        Passage passage = null;
        if (state.sawGate && state.origin != zone) {
            Direction direction = zone == Zone.INSIDE ? Direction.IN : Direction.OUT;
            passage = new Passage(track, direction, state.originFrame, frame);
        }
        state.origin = zone;
        state.originFrame = frame;
        state.sawGate = false;
        return passage;
    }

    private static final class State {
        Zone origin;
        boolean sawGate;
        long originFrame;
        long timeNanos;
        long frame = -1;
    }
}
