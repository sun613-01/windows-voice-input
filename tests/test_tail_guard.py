import ast
import threading
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def _run_finish(tail_voiced):
    tree = ast.parse((ROOT / "voice_input.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_finish")
    module = ast.Module(body=[fn], type_ignores=[])
    ast.fix_missing_locations(module)
    calls = []
    tones = []

    class _Recorder:
        last_duration = 1.0
        last_voiced = 1.0
        def take(self):
            return np.zeros(16000, dtype=np.float32)
        def speech_gate_db(self):
            return -45.0

    class _Committer:
        typed_chars = 5
        parts = ["前文"]
        def submit(self, audio, tag):
            calls.append(("submit", tag, len(audio)))
        def wait_idle(self):
            calls.append(("wait",))

    ns = {
        "state": "recording", "active_key": 0x27, "hold_timer": None, "IDLE": "idle",
        "watchdog": None, "lock": threading.RLock(), "recorder": _Recorder(),
        "committer": _Committer(), "AUTO_COMMIT": True,
        "MIN_VOICED_SECONDS": 0.5, "TAIL_MIN_VOICED": 0.2, "SAMPLE_RATE": 16000,
        "TONE_CANCEL": 1, "TONE_FINISH": 2, "TONE_DONE": 3,
        "play_tones": lambda tone: tones.append(tone),
        "undo_typed": lambda: None, "voiced_seconds": lambda s, sr, thresh_db=None: tail_voiced,
        "polish": lambda t: t, "punctuate": lambda t: t, "transcribe": lambda s: "",
        "_ends_in_silence": lambda s: False, "_strip_tail_filler": lambda t: t,
        "CLICK_BEFORE_TYPE": False, "_io_lock": threading.RLock(), "_typed_text": "",
        "send_backspaces": lambda n: None, "type_text": lambda s: None, "time": time,
        "_set_polish_anchor": lambda t: None,
    }
    exec(compile(module, str(ROOT / "voice_input.py"), "exec"), ns)
    ns["_finish"](False)
    return calls, tones, ns


class SilentTailGuardTests(unittest.TestCase):
    def test_silent_tail_is_not_submitted(self):
        calls, tones, ns = _run_finish(tail_voiced=0.05)
        self.assertEqual(calls, [("wait",)])
        self.assertIn(3, tones)          # TONE_DONE
        self.assertEqual(ns["state"], "idle")

    def test_voiced_tail_is_submitted(self):
        calls, _, _ = _run_finish(tail_voiced=0.6)
        self.assertEqual(calls[0], ("submit", "尾段", 16000))
        self.assertEqual(calls[1], ("wait",))


if __name__ == "__main__":
    unittest.main()
