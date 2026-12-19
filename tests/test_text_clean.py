import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from text_clean import clean_spoken_text


class TextCleanTests(unittest.TestCase):
    def test_char_and_phrase_stutters_are_removed(self):
        cases = {
            "阅读习习惯": "阅读习惯",
            "我我觉得这个这个方案不错": "我觉得这个方案不错",
            "语音语音输入": "语音输入",
            "就是就是速度有点慢": "就是速度有点慢",
            "我们的我们的工具": "我们的工具",
            "这个这个这个方案": "这个方案",
            "他他说这个这个挺好": "他说这个挺好",
            "嗯我我觉得这个这个方案不错": "我觉得这个方案不错",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(clean_spoken_text(src), want)

    def test_fillers_removed_only_where_safe(self):
        cases = {
            "嗯，我觉得呃这个方案挺好的": "我觉得这个方案挺好的",
            "好，嗯，我们继续": "好，我们继续",
            "这个方案，额，我觉得": "这个方案，我觉得",
            "我呃我觉得": "我觉得",
            "好的。嗯，我们开始": "好的。我们开始",
            "额度": "额度",
            "嗯。": "嗯。",
            "规定嗯规定。不一定会好使": "规定不一定会好使",
            "规定嗯规定。": "规定",
            "我觉得嗯。": "我觉得。",
            "这个方案呃这个方案可以": "这个方案可以",
            "都是通过呃ai来纠正的话": "都是通过AI来纠正的话",
            "AI嗯模型": "AI模型",
            "ai模型": "AI模型",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(clean_spoken_text(src), want)

    def test_legitimate_reduplication_is_preserved(self):
        for text in (
            "高高兴兴", "认认真真", "看看", "谢谢", "妈妈", "慢慢", "说说",
            "借我用用", "一步一步来", "一个一个地进", "考虑考虑吧", "研究研究",
            "很多很多", "一一对应", "三三两两", "是是是，你说得对",
            "不不不，不是这样", "哈哈哈", "天天向上", "息息相关", "学习学习再学习",
            "来来往往", "来来来", "mail", "OpenAI",
        ):
            with self.subTest(text=text):
                self.assertEqual(clean_spoken_text(text), text)

    def test_more_stutter_cleanup_cases(self):
        cases = {
            "来来纠正": "来纠正",
            "这个收费一般占。占用整个费用": "这个收费一般占用整个费用",
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(clean_spoken_text(src), want)

    def test_cross_word_overlap_is_preserved(self):
        for text in (
            "今天天气不错", "明天天气怎么样", "中文文件", "语音音乐", "开发发现",
            "使用用户", "产品品牌", "服务务实", "这次次数不少", "项目目前进展",
            "内容容易理解", "安全全面", "形式式样", "公司司机",
        ):
            with self.subTest(text=text):
                self.assertEqual(clean_spoken_text(text), text)

    def test_duplicate_punctuation_is_collapsed(self):
        self.assertEqual(clean_spoken_text("今天天气很好，，我们去"), "今天天气很好，我们去")


if __name__ == "__main__":
    unittest.main()
