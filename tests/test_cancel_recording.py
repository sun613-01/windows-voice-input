import ast
import threading
import unittest
from pathlib import Path

VOICE_INPUT_PY = Path(__file__).resolve().parent.parent / "voice_input.py"


def _load_cancel_recording():
    tree = ast.parse(VOICE_INPUT_PY.read_text(encoding="utf-8"))
    fn = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "cancel_recording"
    )
    module = ast.Module(body=[fn], type_ignores=[])
    ast.fix_missing_locations(module)

    class _Busy:
        def __init__(self):
            self.cleared = False

        def clear(self):
            self.cleared = True

    class _Watchdog:
        def __init__(self):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    class _Committer:
        def __init__(self):
            self.cancelled = False

        def cancel_pending(self):
            self.cancelled = True

    class _Recorder:
        def __init__(self):
            self._awaiting = False
            self.took = False

        def take(self):
            self.took = True

    class _Undo:
        def __init__(self):
            self.called = False

        def __call__(self):
            self.called = True

    busy, watchdog, committer, recorder, undo = _Busy(), _Watchdog(), _Committer(), _Recorder(), _Undo()
    ns = {
        "lock": threading.RLock(),
        "state": "RECORDING",
        "active_key": 0x27,
        "hold_timer": None,
        "IDLE": "IDLE",
        "RECORDING": "RECORDING",
        "watchdog": watchdog,
        "_busy": busy,
        "committer": committer,
        "recorder": recorder,
        "undo_typed": undo,
        "play_tones": lambda tones: None,
        "TONE_CANCEL": "cancel",
    }
    exec(compile(module, str(VOICE_INPUT_PY), "exec"), ns)
    return ns, {"busy": busy, "watchdog": watchdog, "committer": committer, "recorder": recorder, "undo": undo}


class CancelRecordingTests(unittest.TestCase):
    def test_cancel_sets_module_level_state_to_idle(self):
        ns, _ = _load_cancel_recording()
        self.assertTrue(ns["cancel_recording"]())
        self.assertEqual(ns["state"], "IDLE")

    def test_cancel_returns_false_when_not_recording(self):
        ns, _ = _load_cancel_recording()
        ns["state"] = "IDLE"
        self.assertFalse(ns["cancel_recording"]())

    def test_cancel_aborts_watchdog_and_pending_commits(self):
        ns, fake = _load_cancel_recording()
        self.assertTrue(ns["cancel_recording"]())
        self.assertIsNone(ns["active_key"])
        self.assertTrue(fake["watchdog"].cancelled)
        self.assertTrue(fake["committer"].cancelled)
        self.assertTrue(fake["busy"].cleared)
        self.assertTrue(fake["recorder"].took)
        self.assertFalse(fake["recorder"]._awaiting)
        self.assertTrue(fake["undo"].called)


if __name__ == "__main__":
    unittest.main()
