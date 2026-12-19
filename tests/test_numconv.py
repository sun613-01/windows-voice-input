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

    def test_yidian_quantifier_is_preserved_but_clock_and_ordinal_convert(self):
        cases = {
            "有一点慢": "有一点慢",
            "快一点": "快一点",
            "稍微好一点": "稍微好一点",
            "一点点": "一点点",
            "一点儿都不": "一点儿都不",
            "一点一点地改": "一点一点地改",
            "第一点": "第1点",
            "第二点": "第2点",
            "一点钟": "1点钟",
            "一点半": "1点半",
            "一点整": "1点整",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(to_arabic(src)[0], want)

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

    def test_percent_words_are_not_turned_into_100_points(self):
        for text in ("百分比", "百分点", "百分数", "百分率", "百分制", "百分之几", "占整个费用的百分比是多少"):
            with self.subTest(text=text):
                self.assertEqual(to_arabic(text)[0], text)
        self.assertEqual(to_arabic("一百分")[0], "100分")
        self.assertEqual(to_arabic("涨了百分之三十")[0], "涨了30%")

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
