import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import llm_polish


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _chat(content):
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


class LlmPolishTests(unittest.TestCase):
    ENV = {
        "VOICE_INPUT_POLISH_API_URL": "https://example.invalid/v1/chat/completions",
        "VOICE_INPUT_POLISH_API_KEY": "test-key-not-real",
        "VOICE_INPUT_POLISH_MODEL": "test-fast-model",
    }

    def setUp(self):
        # 测试里忽略本机 polish_local.py，只用可控的环境变量
        self.local_patch = mock.patch.object(llm_polish, "_local_config", lambda: None)
        self.local_patch.start()
        self.env_patch = mock.patch.dict(os.environ, self.ENV, clear=True)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.local_patch.stop()

    def test_messages_mark_user_text_as_data(self):
        msgs = llm_polish.build_messages("嗯我觉得可以")
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        self.assertIn("嗯我觉得可以", msgs[1]["content"])
        self.assertIn("只作为待处理文本", msgs[1]["content"])
        # 忠实优先：不允许概括/删减信息/猜测补写
        self.assertIn("不得概括", msgs[0]["content"])
        self.assertIn("不能整句删掉或跳过", msgs[0]["content"])
        self.assertIn("不要猜、不要补写", msgs[0]["content"])
        self.assertIn("不要原样照抄", msgs[0]["content"])

    def test_clean_model_output_strips_common_wrappers(self):
        self.assertEqual(llm_polish.clean_model_output("```text\n好的，以下是整理后的文本：\n“我觉得可以。”\n```", "嗯我觉得可以"), "我觉得可以。")
        self.assertEqual(llm_polish.clean_model_output("整理结果：\n我觉得可以。", "嗯我觉得可以"), "我觉得可以。")
        self.assertEqual(llm_polish.clean_model_output("结果：成功", "结果：成功"), "结果：成功")
        self.assertEqual(llm_polish.clean_model_output("我觉得可以。", "嗯我觉得可以"), "我觉得可以。")

    def test_successful_call_sends_openai_compatible_payload(self):
        captured = {}

        def fake_post(url, headers, payload, timeout):
            captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
            return _Resp(_chat("  我觉得这个方案挺好的。\n"))

        with mock.patch.object(llm_polish, "_post", fake_post):
            out = llm_polish.polish_text("嗯我我觉得这个方案其实挺好的。")
        self.assertEqual(out, "我觉得这个方案挺好的。")
        self.assertEqual(captured["url"], self.ENV["VOICE_INPUT_POLISH_API_URL"])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-key-not-real")
        self.assertEqual(captured["payload"]["model"], "test-fast-model")
        self.assertEqual(captured["payload"]["temperature"], 0.0)
        self.assertFalse(captured["payload"]["stream"])
        self.assertEqual([m["role"] for m in captured["payload"]["messages"]], ["system", "user"])
        self.assertEqual(captured["timeout"][0], 3.0)

    def test_http_error_raises_safe_error_without_secrets(self):
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp({}, status=429)):
            with self.assertRaises(llm_polish.PolishError) as ctx:
                llm_polish.polish_text("嗯我觉得这个方案挺好的")
        msg = str(ctx.exception)
        self.assertEqual(msg, "HTTP 429")
        self.assertNotIn("test-key-not-real", msg)
        self.assertNotIn("example.invalid", msg)

    def test_network_error_raises_safe_error_without_secrets(self):
        def boom(*args, **kwargs):
            raise TimeoutError("secret-url-should-not-leak")

        with mock.patch.object(llm_polish, "_post", boom):
            with self.assertRaises(llm_polish.PolishError) as ctx:
                llm_polish.polish_text("嗯我觉得这个方案挺好的")
        self.assertEqual(str(ctx.exception), "network error: TimeoutError")

    def test_invalid_json_and_refusal_are_rejected(self):
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp(ValueError("bad json"))):
            with self.assertRaises(llm_polish.PolishError):
                llm_polish.polish_text("嗯我觉得这个方案挺好的")
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp(_chat("抱歉，我无法处理这段内容。"))):
            with self.assertRaises(llm_polish.PolishError) as ctx:
                llm_polish.polish_text("嗯我觉得这个方案挺好的")
        self.assertEqual(str(ctx.exception), "model output rejected")

    def test_abnormally_short_output_is_rejected(self):
        source = "我我觉得这个方案其实挺好的，就是速度可能稍微有一点慢，我们把它优化一下就可以了。"
        # 原文 39 字，输出只剩 12 字（约 31% < 45%），按过度概括拒绝
        over_summarized = "这个方案挺好，可以优化。"
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp(_chat(over_summarized))):
            with self.assertRaises(llm_polish.PolishError):
                llm_polish.polish_text(source)

    def test_over_expanded_output_is_rejected(self):
        source = "我觉得这个方案挺好，但速度稍慢，可以优化一下。"
        expanded = source + "另外我还建议增加缓存、重试机制、日志记录和监控告警，并且补充单元测试和性能测试。" * 4
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp(_chat(expanded))):
            with self.assertRaises(llm_polish.PolishError):
                llm_polish.polish_text(source)

    def test_unchanged_output_is_accepted(self):
        text = "我觉得这个方案挺好的。"
        with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp(_chat(text))):
            self.assertEqual(llm_polish.polish_text(text), text)

    def test_primary_dropped_clause_falls_back_to_secondary_model(self):
        source = ("那我实测实际测试一下，看看效果吧。规定不一定会好使，我觉得。就算让模型来纠正，我也不一定能。"
                  "他也不一定能纠正成多好，我现在不知道，就是说你送给模型的时候，是只把用户识别出的文字给。"
                  "你模型是吗？他不给，就是和AI对话最后输出内容的上下文嘛。就是如果没有上下文，它识别的效果会不会差很多。")
        dropped = ("那我实测一下，看看效果吧。规定不一定会好使，我觉得。就算让模型来纠正，我也不一定能纠正成多好，"
                   "我现在不知道，就是说你送给模型的时候，是只把用户识别出的文字给。如果没有上下文，它识别的效果会不会差很多。")
        good = ("那我实际测试一下，看看效果。规定不一定会好使，我觉得。就算让模型来纠正，也不一定能。"
                "他也不一定能纠正得多好，我现在不知道，就是说你。送给模型的时候，是只把用户识别的文字给模型吗？"
                "他不给，就是和AI对话最后输出内容的上下文。如果没上下文，它识别的效果会不会差很多。")
        seen = []

        def fake_post(url, headers, payload, timeout):
            seen.append(payload["model"])
            return _Resp(_chat(dropped if payload["model"] == "test-fast-model" else good))

        with mock.patch.dict(os.environ, {"VOICE_INPUT_POLISH_FALLBACK_MODEL": "test-fallback-model"}):
            with mock.patch.object(llm_polish, "_post", fake_post):
                out = llm_polish.polish_text(source)
        self.assertEqual(seen, ["test-fast-model", "test-fallback-model"])
        self.assertEqual(out, good)
        self.assertEqual(llm_polish.last_used_model(), "test-fallback-model")

    def test_fallback_used_when_primary_http_fails(self):
        source = "我觉得这个方案其实挺好的，就是速度可能稍微有一点慢，我们把它优化一下就可以了。"
        fixed = "我觉得这个方案其实挺好的，就是速度可能稍微有一点慢，我们把它优化一下就可以了。"
        seen = []

        def fake_post(url, headers, payload, timeout):
            seen.append(payload["model"])
            if payload["model"] == "test-fast-model":
                return _Resp({}, status=503)
            return _Resp(_chat(fixed))

        with mock.patch.dict(os.environ, {"VOICE_INPUT_POLISH_FALLBACK_MODEL": "test-fallback-model"}):
            with mock.patch.object(llm_polish, "_post", fake_post):
                out = llm_polish.polish_text(source)
        self.assertEqual(seen, ["test-fast-model", "test-fallback-model"])
        self.assertEqual(out, fixed)

    def test_both_models_failing_raises_last_error(self):
        source = "我觉得这个方案其实挺好的，就是速度可能稍微有一点慢，我们把它优化一下就可以了。"
        with mock.patch.dict(os.environ, {"VOICE_INPUT_POLISH_FALLBACK_MODEL": "test-fallback-model"}):
            with mock.patch.object(llm_polish, "_post", lambda *a, **k: _Resp({}, status=429)):
                with self.assertRaises(llm_polish.PolishError) as ctx:
                    llm_polish.polish_text(source)
        self.assertEqual(str(ctx.exception), "HTTP 429")

    def test_content_overlap_detects_dropped_clause(self):
        source = "甲说今天要去买苹果和香蕉，乙说明天再去买橘子和葡萄，丙说后天大家一起去公园散步。"
        good = "甲说今天要去买苹果和香蕉，乙说明天再去买橘子和葡萄，丙说后天大家一起去公园散步。"
        dropped = "甲说今天要去买苹果和香蕉，丙说后天大家一起去公园散步。"
        r_good, p_good = llm_polish.content_overlap(source, good)
        r_bad, _ = llm_polish.content_overlap(source, dropped)
        self.assertEqual((r_good, p_good), (1.0, 1.0))
        self.assertLess(r_bad, 0.72)

    def test_missing_config_is_reported(self):
        with mock.patch.object(llm_polish, "get_config", lambda: {
            "url": "", "model": "", "key": "", "connect_timeout": 3.0, "read_timeout": 12.0,
        }):
            self.assertFalse(llm_polish.is_configured())
            with self.assertRaises(llm_polish.PolishError) as ctx:
                llm_polish.polish_text("嗯我觉得可以")
        self.assertEqual(str(ctx.exception), "polish API is not configured")


if __name__ == "__main__":
    unittest.main()
