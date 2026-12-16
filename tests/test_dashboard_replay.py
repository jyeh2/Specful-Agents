import tempfile
import unittest
from pathlib import Path

from dashboard_replay import Tape, _post_key


class TapeTests(unittest.TestCase):
    def test_replays_runs_in_order_and_gets_by_step(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec = Tape(Path(tmp), "record")
            rec.record_get("/api/report", b"empty")
            key = _post_key("/api/run", b'{"problem": "p", "agents": ["a"]}')
            rec.record_post(key, b"run1", advances=True)
            rec.record_get("/api/report", b"one attempt")
            rec.record_post(key, b"run2", advances=True)

            play = Tape(Path(tmp), "replay", delay=0)
            self.assertEqual(play.replay_get("/api/report"), b"empty")
            same_key = _post_key("/api/run", b'{"agents": ["a"], "problem": "p"}')
            self.assertEqual(play.replay_post(same_key, advances=True), b"run1")
            self.assertEqual(play.replay_get("/api/report"), b"one attempt")
            self.assertEqual(play.replay_post(same_key, advances=True), b"run2")
            # step 2 has no report of its own: the latest earlier one is served
            self.assertEqual(play.replay_get("/api/report"), b"one attempt")
            self.assertIsNone(play.replay_get("/api/unknown"))
            self.assertIsNone(play.replay_post("/api/ask {}", advances=False))


if __name__ == "__main__":
    unittest.main()
