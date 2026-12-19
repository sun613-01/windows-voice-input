import ast
import contextlib
import ctypes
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


def _capture_inputs():
    calls = []

    def fake_send_input(count, ptr, size):
        arr = ctypes.cast(ptr, ctypes.POINTER(vi.INPUT))
        calls.append([(arr[i].union.ki.wVk, arr[i].union.ki.wScan,
                       arr[i].union.ki.dwFlags) for i in range(count)])
        return count

    return calls, fake_send_input


class PacedInputTests(unittest.TestCase):
    def test_long_unicode_text_is_injected_one_event_per_call(self):
        calls, fake = _capture_inputs()
        old = vi.SendInput
        vi.SendInput = fake
        try:
            started = time.perf_counter()
            vi._raw_type_text("测a😀" * 40)  # 160 UTF-16 units -> 320 single-event calls
            elapsed = time.perf_counter() - started
        finally:
            vi.SendInput = old
        self.assertEqual(len(calls), 160 * 2)
        self.assertTrue(all(len(c) == 1 for c in calls))
        self.assertFalse(calls[0][0][2] & vi.KEYEVENTF_KEYUP)
        self.assertTrue(calls[1][0][2] & vi.KEYEVENTF_KEYUP)
        self.assertLess(elapsed, 0.8)

    def test_backspaces_are_injected_one_event_per_call(self):
        calls, fake = _capture_inputs()
        old = vi.SendInput
        vi.SendInput = fake
        try:
            started = time.perf_counter()
            vi._raw_backspace(120)
            elapsed = time.perf_counter() - started
        finally:
            vi.SendInput = old
        self.assertEqual(len(calls), 240)
        self.assertTrue(all(len(c) == 1 for c in calls))
        self.assertFalse(calls[0][0][2] & vi.KEYEVENTF_KEYUP)
        self.assertTrue(calls[1][0][2] & vi.KEYEVENTF_KEYUP)
        self.assertLess(elapsed, 0.5)


class PostProcessTests(unittest.TestCase):
    def test_chinese_numerals_are_converted(self):
        self.assertEqual(vi.polish("总共一千二百三十四元"), "总共1234元")
        self.assertEqual(vi.polish("幺七零g x"), "170g x")

    def test_rule_cleanup_runs_before_numeral_conversion(self):
        self.assertEqual(vi.polish("嗯我我觉得这个这个方案不错"), "我觉得这个方案不错")
        self.assertEqual(vi.polish("阅读习习惯很重要"), "阅读习惯很重要")
        self.assertEqual(vi.polish("今天天气不错"), "今天天气不错")


class PreviewDiffTests(unittest.TestCase):
    def test_partial_preview_only_rewrites_changed_tail(self):
        old_state = vi.state
        old_off = vi.recorder._live_off
        old_awaiting = vi._awaiting_commit
        old_typed = vi._typed_text
        old_type, old_back = vi.type_text, vi.send_backspaces
        ops = []
        vi.state = vi.RECORDING
        vi.recorder._live_off = False
        vi._awaiting_commit = False
        vi._typed_text = "今天天气很好，我们去"
        vi.type_text = lambda s: ops.append(("type", s))
        vi.send_backspaces = lambda n: ops.append(("back", n))
        try:
            vi._on_partial("今天天气很好，我们要出发")
            self.assertEqual(ops, [("back", 1), ("type", "要出发")])
            self.assertEqual(vi._typed_text, "今天天气很好，我们要出发")
        finally:
            vi.state, vi.recorder._live_off = old_state, old_off
            vi._awaiting_commit, vi._typed_text = old_awaiting, old_typed
            vi.type_text, vi.send_backspaces = old_type, old_back

    def test_partial_preview_does_not_retype_prefix_when_first_char_flips(self):
        old_state = vi.state
        old_off = vi.recorder._live_off
        old_awaiting = vi._awaiting_commit
        old_typed = vi._typed_text
        old_type, old_back = vi.type_text, vi.send_backspaces
        ops = []
        vi.state = vi.RECORDING
        vi.recorder._live_off = False
        vi._awaiting_commit = False
        old_text = "它识别错了内容，但是他在调用智能体的时候会等结果"
        new_text = "他" + old_text[1:]
        vi._typed_text = old_text
        vi.type_text = lambda s: ops.append(("type", s))
        vi.send_backspaces = lambda n: ops.append(("back", n))
        try:
            vi._on_partial(new_text)
            self.assertEqual(ops, [])              # 前缀抖动不改已打文字，也不产生事件
            self.assertEqual(vi._typed_text, old_text)

            # 前缀抖动 + 末尾确实变长：只允许改末尾 PREVIEW_REVISE_TAIL 个字
            longer = "他" + old_text[1:] + "，不再等待"
            vi._on_partial(longer)
            self.assertEqual(ops, [("type", "，不再等待")])   # 只追加新尾巴，不回头退格重打
            self.assertEqual(vi._typed_text, old_text + "，不再等待")
        finally:
            vi.state, vi.recorder._live_off = old_state, old_off
            vi._awaiting_commit, vi._typed_text = old_awaiting, old_typed
            vi.type_text, vi.send_backspaces = old_type, old_back


class FallbackFinishTests(unittest.TestCase):
    def test_finish_without_auto_commit_updates_typed_text_global(self):
        tree = ast.parse((ROOT / "voice_input.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_finish")
        module = ast.Module(body=[fn], type_ignores=[])
        ast.fix_missing_locations(module)
        ops = []

        class _Recorder:
            last_duration = 1.0
            last_voiced = 1.0
            def take(self):
                return np.zeros(16000, dtype=np.float32)
            def speech_gate_db(self):
                return -45.0

        ns = {
            "state": "recording", "active_key": 0x27, "hold_timer": None, "IDLE": "idle", "watchdog": None,
            "lock": threading.RLock(), "recorder": _Recorder(),
            "MIN_VOICED_SECONDS": 0.5, "SAMPLE_RATE": 16000, "TONE_CANCEL": 1,
            "TONE_FINISH": 2, "TONE_DONE": 3, "play_tones": lambda tones: None,
            "undo_typed": lambda: None, "AUTO_COMMIT": False,
            "polish": lambda t: t, "punctuate": lambda t: t,
            "transcribe": lambda samples: "定稿", "_ends_in_silence": lambda s: False,
            "_strip_tail_filler": lambda t: t, "CLICK_BEFORE_TYPE": False,
            "_io_lock": threading.Lock(), "_typed_text": "预览",
            "send_backspaces": lambda n: ops.append(("back", n)),
            "type_text": lambda s: ops.append(("type", s)),
            "time": time,
            "_set_polish_anchor": lambda t: None,
        }
        exec(compile(module, str(ROOT / "voice_input.py"), "exec"), ns)
        ns["_finish"](False)
        self.assertEqual(ops, [("back", 2), ("type", "定稿")])
        self.assertEqual(ns["_typed_text"], "")
        self.assertEqual(ns["state"], "idle")


if __name__ == "__main__":
    unittest.main()
