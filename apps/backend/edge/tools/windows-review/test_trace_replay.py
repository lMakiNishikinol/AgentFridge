"""Small in-memory regressions for the offline replay recording hooks."""

from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from types import SimpleNamespace
import unittest

from trace_replay import FrameTrace


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.stream = StringIO()
        self.trace = FrameTrace(self.stream)
        self.captured_at = datetime(2026, 12, 2, tzinfo=timezone.utc)
        self.frames = [
            SimpleNamespace(frame_id=f"frame_{index}", width=640, height=480,
                            captured_at=self.captured_at + timedelta(seconds=index / 2))
            for index in range(3)
        ]
        self.source_closed = False

    def source(self, source):
        try:
            yield from self.frames
        finally:
            self.source_closed = True

    def rows(self):
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def test_last_consumed_frame_is_written_when_replay_stops_early(self):
        frames = self.trace.wrap_source(self.source)(None)
        self.assertIs(next(frames), self.frames[0])
        self.assertIs(next(frames), self.frames[1])
        frames.close()
        self.assertTrue(self.source_closed)
        self.assertEqual([(row["frame"], row["media_time_s"]) for row in self.rows()], [(1, 0.0), (2, 0.5)])
        self.assertIsNone(self.trace.row)

    def test_stage_unrecorded_empty_and_failed_are_distinct(self):
        frames = self.trace.wrap_source(self.source)(None)
        stage = self.trace.wrap_stage(lambda instance: [], "detections", list)

        def fail(instance):
            raise ValueError("private implementation detail")

        failed_stage = self.trace.wrap_stage(fail, "detections", list)
        next(frames)
        next(frames)
        self.assertEqual(stage(None), [])
        next(frames)
        with self.assertRaisesRegex(ValueError, "private implementation detail"):
            failed_stage(None)
        frames.close()
        self.assertEqual([(row["detections"], row["errors"]) for row in self.rows()], [
            (None, {}), ([], {}), (None, {"detections": "ValueError"}),
        ])

    def test_outcome_distinguishes_formal_packet_and_local_candidate(self):
        decision = SimpleNamespace(track_id="track1", action="confirmed", direction="in",
                                   reason="crossing_complete", zones_path=("outside", "gate", "inside"))
        results = [SimpleNamespace(decision=decision, published=True, contract_mode=mode, error=None)
                   for mode in ("strict", None)]
        step = self.trace.wrap_pipeline(lambda instance: results, "step")
        frames = self.trace.wrap_source(self.source)(None)
        next(frames)
        self.assertIs(step(None), results)
        frames.close()
        row, = self.rows()
        self.assertEqual(row["zones"], [])
        self.assertEqual([entry["output_kind"] for entry in row["decisions"]], ["event", "candidate"])


if __name__ == "__main__":
    unittest.main()
