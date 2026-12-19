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

    def test_standalone_compound_numerals_convert(self):
        cases = {
            "撤三十二补三十二": "撤32补32",
            "三十二": "32",
            "一百二十三": "123",
            "第三十二": "第32",
            "大概十几天": "大概10几天",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(to_arabic(src)[0], want)

    def test_non_numeric_fixed_phrases_are_preserved(self):
        for text in ("千万不要", "万万没想到", "万一", "十分重要", "万分感谢", "百般无奈", "三十而立", "十万火急", "一五一十"):
            with self.subTest(text=text):
                self.assertEqual(to_arabic(text)[0], text)


if __name__ == "__main__":
    unittest.main()
