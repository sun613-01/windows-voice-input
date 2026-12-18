import contextlib
import ctypes
import io
import sys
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


class _FakeUser32:
    def __init__(self):
        self.next_hook_calls = []
        self.modifiers = False

    def CallNextHookEx(self, *args):
        self.next_hook_calls.append(args)
        return 12345

    def GetAsyncKeyState(self, vk):
        return 0x8000 if self.modifiers else 0


class KeyboardHookTests(unittest.TestCase):
    def setUp(self):
        self.old_user32 = vi.user32
        self.old_handler = vi._handle_hotkey
        self.old_active_key = vi.active_key
        self.calls = []
        self.fake = _FakeUser32()
        vi.user32 = self.fake
        vi.active_key = None
        vi._handle_hotkey = lambda *args: self.calls.append(args)

    def tearDown(self):
        vi.user32 = self.old_user32
        vi._handle_hotkey = self.old_handler
        vi.active_key = self.old_active_key

    def _dispatch(self, vk, msg=None, ncode=0):
        kb = vi.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=0, flags=0, time=0, dwExtraInfo=None)
        return vi.low_level_handler(ncode, msg or vi.WM_KEYDOWN, ctypes.addressof(kb))

    def test_right_shift_is_not_intercepted(self):
        result = self._dispatch(0xA1)
        self.assertEqual(result, 0)
        self.assertEqual(self.calls, [])
        self.assertTrue(self.fake.next_hook_calls)

    def test_right_arrow_still_triggers_hotkey(self):
        result = self._dispatch(0x27)
        self.assertEqual(result, 1)
        self.assertEqual(self.calls, [(True, 0x27)])

    def test_normal_letter_passes_through(self):
        result = self._dispatch(0x41)
        self.assertEqual(result, 0)
        self.assertEqual(self.calls, [])
        self.assertTrue(self.fake.next_hook_calls)

    def test_hotkey_exception_falls_back_to_next_hook(self):
        def boom(*args):
            raise RuntimeError("boom")
        vi._handle_hotkey = boom
        result = self._dispatch(0x27)
        self.assertEqual(result, 0)
        self.assertTrue(self.fake.next_hook_calls)

    def test_negative_ncode_returns_call_next_result(self):
        result = self._dispatch(0x41, ncode=-1)
        self.assertEqual(result, 12345)

    def test_keydown_with_modifier_passes_through(self):
        self.fake.modifiers = True
        result = self._dispatch(0x27)
        self.assertEqual(result, 0)
        self.assertEqual(self.calls, [])

    def test_keyup_claimed_even_if_modifier_pressed_during_recording(self):
        vi.active_key = 0x27
        self.fake.modifiers = True
        result = self._dispatch(0x27, msg=vi.WM_KEYUP)
        self.assertEqual(result, 1)
        self.assertEqual(self.calls, [(False, 0x27)])


if __name__ == "__main__":
    unittest.main()
