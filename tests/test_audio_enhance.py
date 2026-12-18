import unittest

import numpy as np

from audio_enhance import denoise, enhance, trim_silence

SR = 16000


def tone(seconds, freq=440, volume=0.2):
    t = np.linspace(0, seconds, int(SR * seconds), False)
    return (np.sin(2 * np.pi * freq * t) * volume).astype(np.float32)


class TrimSilenceTests(unittest.TestCase):
    def test_leading_and_trailing_silence_removed(self):
        samples = np.concatenate([np.zeros(SR, dtype=np.float32), tone(1.0), np.zeros(SR, dtype=np.float32)])
        out = trim_silence(samples, SR)
        self.assertLess(len(out), 1.4 * SR)
        self.assertGreater(len(out), 0.7 * SR)

    def test_all_silence_returned_unchanged(self):
        samples = np.zeros(SR, dtype=np.float32)
        self.assertEqual(len(trim_silence(samples, SR)), len(samples))

    def test_short_input_returned_unchanged(self):
        samples = tone(0.05)
        self.assertEqual(len(trim_silence(samples, SR)), len(samples))


class EnhanceTests(unittest.TestCase):
    def test_output_is_finite_float32_and_clipped(self):
        samples = np.clip(np.concatenate([np.zeros(SR // 2, dtype=np.float32), tone(1.0) * 3.0]), -5, 5)
        out = enhance(samples, SR)
        self.assertEqual(out.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertLessEqual(float(np.abs(out).max()), 1.0)

    def test_denoise_returns_same_length_float_array(self):
        samples = tone(0.8)
        out = denoise(samples, SR)
        self.assertEqual(len(out), len(samples))
        self.assertEqual(out.dtype, np.float32)


if __name__ == "__main__":
    unittest.main()
