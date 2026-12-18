import contextlib
import io
import sys
import threading
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_orig_argv = sys.argv
sys.argv = [sys.argv[0], "--selftest"]
try:
    with contextlib.redirect_stdout(io.StringIO()):
        import voice_input as vi
finally:
    sys.argv = _orig_argv


class CommitterSessionTests(unittest.TestCase):
    def setUp(self):
        self.saved = {name: getattr(vi, name) for name in
                      ("transcribe", "punctuate", "polish", "type_text", "send_backspaces", "_ends_in_silence")}
        self.saved_tbegin = vi.recorder.t_begin
        vi.recorder.t_begin = time.time()
        vi.committer.reset()
        vi.committer.wait_idle(5)

    def tearDown(self):
        vi.committer.cancel_pending()
        vi.committer.wait_idle(5)
        for name, value in self.saved.items():
            setattr(vi, name, value)
        vi.recorder.t_begin = self.saved_tbegin
        vi.recorder._awaiting = False

    def _identity_post(self, typed):
        vi.punctuate = lambda t: t
        vi.polish = lambda t: t
        vi._ends_in_silence = lambda audio: False
        vi.type_text = lambda s: typed.append(s)
        vi.send_backspaces = lambda n: None

    def test_cancel_pending_discards_inflight_and_queued(self):
        typed = []
        self._identity_post(typed)
        started, release = threading.Event(), threading.Event()

        def slow_transcribe(audio):
            started.set()
            release.wait(3)
            return "迟到文字"

        vi.transcribe = slow_transcribe
        vi.committer.reset()
        vi.committer.submit(np.zeros(160, dtype=np.float32), "A")
        self.assertTrue(started.wait(2))
        vi.committer.submit(np.zeros(160, dtype=np.float32), "B")   # still queued
        vi.committer.cancel_pending()
        release.set()
        self.assertTrue(vi.committer.wait_idle(3))
        self.assertEqual(typed, [])

    def test_awaiting_stays_until_all_queued_segments_finish(self):
        typed, lock = [], threading.Lock()
        starts = [threading.Event(), threading.Event()]
        gates = [threading.Event(), threading.Event()]
        index = [0]
        self._identity_post(typed)

        def gated_transcribe(audio):
            with lock:
                i = index[0]
                index[0] += 1
            starts[i].set()
            gates[i].wait(3)
            return f"段{i}"

        vi.transcribe = gated_transcribe
        vi.committer.reset()
        vi.recorder._awaiting = True
        vi.begin_awaiting_commit()
        vi.committer.submit(np.zeros(160, dtype=np.float32), "A")
        self.assertTrue(starts[0].wait(2))
        vi.committer.submit(np.zeros(160, dtype=np.float32), "B")
        gates[0].set()
        deadline = time.time() + 2
        while time.time() < deadline:
            with lock:
                if typed:
                    break
            time.sleep(0.02)
        with lock:
            self.assertEqual(typed, ["段0"])
        self.assertTrue(vi.recorder._awaiting)      # B still queued: must not release preview
        gates[1].set()
        self.assertTrue(vi.committer.wait_idle(3))
        self.assertFalse(vi.recorder._awaiting)
        with lock:
            self.assertEqual(typed, ["段0", "段1"])


if __name__ == "__main__":
    unittest.main()
