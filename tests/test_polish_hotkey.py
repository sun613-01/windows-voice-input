import contextlib
import ctypes
import io
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_orig_argv = sys.argv
sys.argv = [sys.argv[0], "--selftest"]
try:
    with contextlib.redirect_stdout(io.StringIO()):
        import voice_input as vi
finally:
    sys.argv = _orig_argv

# 导入时 stdout 是 StringIO，程序自带的 reconfigure 没生效；这里补一次，
# 否则 cp936/cp1252 控制台下程序打印的 ✗/● 会让用例报无关的 UnicodeEncodeError
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _wait_until(pred, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline and not pred():
        time.sleep(0.01)
    return pred()


class _FakeUser32:
    def __init__(self):
        self.next_calls = []

    def CallNextHookEx(self, *args):
        self.next_calls.append(args)
        return 0

    def GetAsyncKeyState(self, vk):
        return 0


class PolishHotkeyTests(unittest.TestCase):
    SAVED = (
        "POLISH_ENABLED", "POLISH_HOLD_SECONDS", "state", "_busy",
        "_last_session_text", "_last_session_valid", "_anchor_hwnd", "_anchor_epoch",
        "_polishing", "_polish_cancel", "_polish_seq", "_polish_owns_busy",
        "_hold_vk", "_hold_down", "_hold_triggered", "_hold_gen", "_hold_timer",
        "type_text", "send_backspaces", "play_tones", "inject_key_tap",
        "trigger_polish", "user32", "_handle_hold_down", "_handle_hold_up",
    )

    def setUp(self):
        self.saved = {name: getattr(vi, name) for name in self.SAVED}
        self.saved_model = (vi.llm_polish.polish_text, vi.llm_polish.model_name)
        self._reset_hold_and_polish()
        vi.POLISH_ENABLED = True
        vi.state = vi.IDLE
        vi._busy.clear()
        vi.play_tones = lambda steps, volume=None: None
        vi.llm_polish.model_name = lambda: "fake-model"
        vi.user32 = _FakeUser32()             # 无 GetForegroundWindow → 测试里不启用前台窗口限制

    def tearDown(self):
        timer = vi._hold_timer
        if timer is not None:
            timer.cancel()
        if vi._polishing:
            vi._cancel_polish_locked()
        for name, value in self.saved.items():
            setattr(vi, name, value)
        vi.llm_polish.polish_text, vi.llm_polish.model_name = self.saved_model

    def _reset_hold_and_polish(self):
        vi._hold_vk = None
        vi._hold_down = False
        vi._hold_triggered = False
        vi._hold_gen = 0
        vi._hold_timer = None
        vi._polishing = False
        vi._polish_cancel = None
        vi._polish_seq = 0
        vi._polish_owns_busy = False
        vi._last_session_text = ""
        vi._last_session_valid = False
        vi._anchor_hwnd = 0
        vi._anchor_epoch = 0

    def _install_slow_or_fast_model(self, fn):
        vi.llm_polish.polish_text = fn
        ops, tones = [], []
        vi.type_text = lambda s: ops.append(("type", s))
        vi.send_backspaces = lambda n: ops.append(("back", n))
        vi.play_tones = lambda steps, volume=None: tones.append(steps)
        return ops, tones

    def _stub_tap_and_trigger(self):
        injected, triggered = [], []
        vi.inject_key_tap = lambda vk: injected.append(vk)
        vi.trigger_polish = lambda: triggered.append(True) or True
        return injected, triggered

    def test_polish_hold_keys_cover_space_and_down(self):
        self.assertIn(vi.VK_SPACE, vi.POLISH_HOLD_KEYS)
        self.assertIn(vi.VK_DOWN, vi.POLISH_HOLD_KEYS)
        self.assertEqual(len(vi.POLISH_HOLD_KEYS), 2)

    def test_short_space_tap_is_reinjected_and_invalidates_anchor(self):
        vi.POLISH_HOLD_SECONDS = 5.0
        vi._set_polish_anchor("上一段话")
        injected, triggered = self._stub_tap_and_trigger()
        self.assertTrue(vi._handle_hold_down(vi.VK_SPACE))
        self.assertTrue(vi._handle_hold_up(vi.VK_SPACE))
        self.assertEqual(injected, [vi.VK_SPACE])
        self.assertEqual(triggered, [])
        self.assertFalse(vi._last_session_valid)

    def test_short_down_tap_is_reinjected_and_invalidates_anchor(self):
        vi.POLISH_HOLD_SECONDS = 5.0
        vi._set_polish_anchor("上一段话")
        injected, triggered = self._stub_tap_and_trigger()
        self.assertTrue(vi._handle_hold_down(vi.VK_DOWN))
        self.assertTrue(vi._handle_hold_up(vi.VK_DOWN))
        self.assertEqual(injected, [vi.VK_DOWN])       # 补发的必须是 ↓，不能被换成空格
        self.assertEqual(triggered, [])
        self.assertFalse(vi._last_session_valid)

    def test_long_space_press_triggers_polish_without_typing_space(self):
        vi.POLISH_HOLD_SECONDS = 0.05
        vi._set_polish_anchor("上一段话")
        injected, triggered = self._stub_tap_and_trigger()
        self.assertTrue(vi._handle_hold_down(vi.VK_SPACE))
        self.assertTrue(_wait_until(lambda: bool(triggered), 1.0))
        self.assertTrue(vi._handle_hold_up(vi.VK_SPACE))
        self.assertEqual(triggered, [True])
        self.assertEqual(injected, [])

    def test_long_down_press_triggers_polish_without_typing_down(self):
        vi.POLISH_HOLD_SECONDS = 0.05
        vi._set_polish_anchor("上一段话")
        injected, triggered = self._stub_tap_and_trigger()
        self.assertTrue(vi._handle_hold_down(vi.VK_DOWN))
        self.assertTrue(_wait_until(lambda: bool(triggered), 1.0))
        self.assertTrue(vi._handle_hold_up(vi.VK_DOWN))
        self.assertEqual(triggered, [True])
        self.assertEqual(injected, [])

    def test_trigger_keys_pass_through_when_disabled_recording_or_no_anchor(self):
        for vk in vi.POLISH_HOLD_KEYS:
            vi.POLISH_ENABLED = False
            self.assertFalse(vi._handle_hold_down(vk))
            self.assertFalse(vi._handle_hold_up(vk))
        vi.POLISH_ENABLED = True
        for vk in vi.POLISH_HOLD_KEYS:
            self.assertFalse(vi._handle_hold_down(vk))     # 没有刚说完的锚点：按键完全放行
        vi._set_polish_anchor("上一段话")
        vi.state = vi.RECORDING
        for vk in vi.POLISH_HOLD_KEYS:
            self.assertFalse(vi._handle_hold_down(vk))     # 录音/收尾期间不接管
        vi.state = vi.IDLE

    def test_second_trigger_key_during_hold_is_passed_through(self):
        vi.POLISH_HOLD_SECONDS = 5.0
        vi._set_polish_anchor("上一段话")
        injected, _ = self._stub_tap_and_trigger()
        self.assertTrue(vi._handle_hold_down(vi.VK_SPACE))
        self.assertFalse(vi._handle_hold_down(vi.VK_DOWN))  # 已按着空格，↓ 不该被抢走
        self.assertEqual(vi._hold_vk, vi.VK_SPACE)
        self.assertFalse(vi._handle_hold_up(vi.VK_DOWN))    # ↓ 的松手也不能结算空格
        self.assertTrue(vi._hold_down)
        self.assertTrue(vi._handle_hold_up(vi.VK_SPACE))
        self.assertEqual(injected, [vi.VK_SPACE])

    def test_inject_key_tap_replays_down_arrow_with_extended_flag(self):
        events = []
        orig = vi._kbd_event
        vi._kbd_event = lambda **kw: events.append(kw) or 1
        try:
            vi.inject_key_tap(vi.VK_DOWN)
        finally:
            vi._kbd_event = orig
        self.assertEqual([e["vk"] for e in events], [vi.VK_DOWN, vi.VK_DOWN])
        self.assertEqual(events[0]["flags"], vi.KEYEVENTF_EXTENDEDKEY)
        self.assertEqual(events[1]["flags"], vi.KEYEVENTF_EXTENDEDKEY | vi.KEYEVENTF_KEYUP)

    def test_inject_key_tap_replays_space_without_extended_flag(self):
        events = []
        orig = vi._kbd_event
        vi._kbd_event = lambda **kw: events.append(kw) or 1
        try:
            vi.inject_key_tap(vi.VK_SPACE)
        finally:
            vi._kbd_event = orig
        self.assertEqual([e["vk"] for e in events], [vi.VK_SPACE, vi.VK_SPACE])
        self.assertEqual(events[0]["flags"], 0)
        self.assertEqual(events[1]["flags"], vi.KEYEVENTF_KEYUP)

    def _dispatch(self, vk, msg, flags=0):
        kb = vi.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=0, flags=flags, time=0, dwExtraInfo=None)
        return vi.low_level_handler(0, msg, ctypes.addressof(kb))

    def test_hook_claims_trigger_keys_but_lets_injected_keys_through(self):
        fake = _FakeUser32()
        vi.user32 = fake
        calls = []
        vi._handle_hold_down = lambda vk: calls.append(("down", vk)) or True
        vi._handle_hold_up = lambda vk: calls.append(("up", vk)) or True

        self.assertEqual(self._dispatch(vi.VK_SPACE, vi.WM_KEYDOWN), 1)
        self.assertEqual(self._dispatch(vi.VK_SPACE, vi.WM_KEYUP), 1)
        self.assertEqual(self._dispatch(vi.VK_DOWN, vi.WM_KEYDOWN), 1)
        self.assertEqual(self._dispatch(vi.VK_DOWN, vi.WM_KEYUP), 1)
        self.assertEqual(calls, [("down", vi.VK_SPACE), ("up", vi.VK_SPACE),
                                 ("down", vi.VK_DOWN), ("up", vi.VK_DOWN)])
        # 我们自己补发的合成按键必须放行，否则目标窗口收不到普通按键
        for vk in (vi.VK_SPACE, vi.VK_DOWN):
            self.assertEqual(self._dispatch(vk, vi.WM_KEYDOWN, flags=vi.LLKHF_INJECTED), 0)
        self.assertTrue(fake.next_calls)

    def test_hook_passes_down_through_when_no_anchor(self):
        fake = _FakeUser32()
        vi.user32 = fake
        # 没有刚说完的锚点时，↓ 必须原样放行给目标窗口（正常移动光标）
        self.assertEqual(self._dispatch(vi.VK_DOWN, vi.WM_KEYDOWN), 0)
        self.assertEqual(self._dispatch(vi.VK_DOWN, vi.WM_KEYUP), 0)
        self.assertTrue(fake.next_calls)

    def test_mouse_click_invalidates_anchor_but_injected_click_is_ignored(self):
        vi._set_polish_anchor("上一段话")
        self.assertTrue(vi._last_session_valid)
        ms = vi.MSLLHOOKSTRUCT()
        vi.low_level_mouse_handler(0, 0x0201, ctypes.addressof(ms))
        self.assertFalse(vi._last_session_valid)
        # 我们自己注入的鼠标点击不算用户移动光标
        vi._set_polish_anchor("上一段话")
        ms.flags = vi.LLMHF_INJECTED
        vi.low_level_mouse_handler(0, 0x0201, ctypes.addressof(ms))
        self.assertTrue(vi._last_session_valid)

    def test_switch_window_aborts_replacement(self):
        original = "原文内容"
        ops, tones = self._install_slow_or_fast_model(lambda text: "整理后的内容")

        class _FocusUser32(_FakeUser32):
            fg = 111

            def GetForegroundWindow(self):
                return self.fg

        user32 = _FocusUser32()
        vi.user32 = user32
        vi._set_polish_anchor(original)
        self.assertEqual(vi._anchor_hwnd, 111)
        user32.fg = 222                 # 模型请求期间用户切到了别的窗口
        self.assertTrue(vi.trigger_polish())
        self.assertTrue(_wait_until(lambda: not vi._polishing and not vi._busy.is_set()))
        self.assertEqual(ops, [])
        self.assertIn(vi.TONE_CANCEL, tones)

    def test_trigger_and_worker_replace_last_session_text(self):
        original = "嗯我我觉得这个方案挺好的"
        polish_out = "我觉得这个方案挺好的。"
        ops, tones = self._install_slow_or_fast_model(lambda text: polish_out)
        vi._set_polish_anchor(original)
        self.assertTrue(vi.trigger_polish())
        self.assertTrue(_wait_until(lambda: not vi._polishing and not vi._busy.is_set()))
        self.assertEqual(ops, [("back", len(original)), ("type", polish_out)])
        self.assertEqual(vi._last_session_text, polish_out)
        self.assertTrue(vi._last_session_valid)
        self.assertIn(vi.TONE_POLISH, tones)
        self.assertIn(vi.TONE_DONE, tones)

    def test_worker_failure_keeps_original_text(self):
        original = "嗯我觉得这个方案挺好的"

        def boom(text):
            raise vi.llm_polish.PolishError("HTTP 500")

        ops, tones = self._install_slow_or_fast_model(boom)
        vi._set_polish_anchor(original)
        self.assertTrue(vi.trigger_polish())
        self.assertTrue(_wait_until(lambda: not vi._polishing and not vi._busy.is_set()))
        self.assertEqual(ops, [])
        self.assertEqual(vi._last_session_text, original)
        self.assertTrue(vi._last_session_valid)
        self.assertIn(vi.TONE_CANCEL, tones)

    def test_trigger_without_anchor_does_not_call_model(self):
        called, tones = [], []
        vi.llm_polish.polish_text = lambda text: called.append(text) or "整理"
        vi.play_tones = lambda steps, volume=None: tones.append(steps)
        self.assertFalse(vi.trigger_polish())
        self.assertEqual(called, [])
        self.assertFalse(vi._busy.is_set())
        self.assertIn(vi.TONE_CANCEL, tones)

    def test_typing_another_key_cancels_inflight_polish_without_replacing(self):
        started, gate = threading.Event(), threading.Event()

        def slow(text):
            started.set()
            gate.wait(2.0)
            return "整理后"

        ops, _ = self._install_slow_or_fast_model(slow)
        vi._set_polish_anchor("原文")
        self.assertTrue(vi.trigger_polish())
        self.assertTrue(started.wait(1.0))
        vi._invalidate_polish_anchor()          # 模拟用户又敲了别的键
        self.assertFalse(vi._busy.is_set())
        self.assertFalse(vi._polishing)
        gate.set()
        time.sleep(0.15)
        self.assertEqual(ops, [])
        self.assertFalse(vi._last_session_valid)

    def test_esc_cancel_polish_keeps_original_and_anchor(self):
        started, gate = threading.Event(), threading.Event()

        def slow(text):
            started.set()
            gate.wait(2.0)
            return "整理后"

        ops, tones = self._install_slow_or_fast_model(slow)
        vi._set_polish_anchor("原文")
        self.assertTrue(vi.trigger_polish())
        self.assertTrue(started.wait(1.0))
        self.assertTrue(vi.cancel_polish())
        self.assertFalse(vi._busy.is_set())
        self.assertTrue(vi._last_session_valid)
        self.assertEqual(vi._last_session_text, "原文")
        gate.set()
        time.sleep(0.15)
        self.assertEqual(ops, [])
        self.assertIn(vi.TONE_CANCEL, tones)


if __name__ == "__main__":
    unittest.main()