import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from numconv import to_arabic


class NumconvTests(unittest.TestCase):
    def test_false_positive_phrases_are_preserved(self):
        for text in ("十分重要", "万分感谢", "一部分", "这是十分重要的一步", "进一步", "十分之一"):
            with self.subTest(text=text):
                self.assertEqual(to_arabic(text)[0], text)

    def test_real_numbers_still_convert(self):
        cases = {
            "十分钟": "10分钟",
            "第一部分": "第1部分",
            "总共一千二百三十四元": "总共1234元",
            "幺七零g x": "170g x",
            "三个问题": "3个问题",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(to_arabic(src)[0], want)


if __name__ == "__main__":
    unittest.main()
