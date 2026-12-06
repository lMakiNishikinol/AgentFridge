package fridge.edge;

import static fridge.edge.PassageTracker.Zone.*;

/** No Android SDK or test dependencies required. */
public final class PassageTrackerCheck {
    private static final long FRAME_NANOS = 100_000_000L;

    public static void main(String[] args) {
        PassageTracker tracker = new PassageTracker(250_000_000L);
        expect(tracker, 0, OUTSIDE, null);
        expect(tracker, 1, GATE, null);
        expect(tracker, 2, INSIDE, PassageTracker.Direction.IN);
        expect(tracker, 3, INSIDE, null);
        expect(tracker, 4, GATE, null);
        expect(tracker, 5, OUTSIDE, PassageTracker.Direction.OUT);
        expect(tracker, 6, GATE, null);
        expect(tracker, 7, OUTSIDE, null);
        expect(tracker, 8, INSIDE, null);
        expect(tracker, 9, GATE, null);
        expect(tracker, 12, OUTSIDE, null);
        PassageTracker separate = new PassageTracker(250_000_000L);
        separate.observe("a", OUTSIDE, 0, 0);
        separate.observe("a", GATE, 1, FRAME_NANOS);
        if (separate.observe("b", INSIDE, 2, 2 * FRAME_NANOS) != null) {
            throw new AssertionError("A and B observations cannot form one crossing");
        }
        try {
            separate.observe("b", GATE, 2, 2 * FRAME_NANOS);
            throw new AssertionError("Duplicate frame accepted");
        } catch (IllegalArgumentException expected) {
            // Expected for an ambiguous track observation.
        }
        System.out.println("PassageTracker checks passed");
    }

    private static void expect(PassageTracker tracker, long frame, PassageTracker.Zone zone,
                               PassageTracker.Direction direction) {
        PassageTracker.Passage passage = tracker.observe("object", zone, frame, frame * FRAME_NANOS);
        if ((passage == null ? null : passage.direction()) != direction) {
            throw new AssertionError("Unexpected crossing at frame " + frame);
        }
    }
}
