# -*- coding: utf-8 -*-
"""中文标点恢复: 让转写文本按句子分段"""
import os
import threading

import sherpa_onnx

APP_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.environ.get("VOICE_INPUT_PUNCT_MODEL") or os.path.join(
    APP_DIR, "models",
    "sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8",
    "model.int8.onnx",
)

_punctuator = None
_lock = threading.Lock()
_loaded = False
_failed = False
_failure_logged = False


def _get():
    global _punctuator, _loaded, _failed, _failure_logged
    if _failed:
        return None
    if not _loaded:
        with _lock:
            if not _loaded and not _failed:
                try:
                    cfg = sherpa_onnx.OfflinePunctuationConfig(
                        model=sherpa_onnx.OfflinePunctuationModelConfig(
                            ct_transformer=MODEL_PATH, num_threads=1
                        )
                    )
                    _punctuator = sherpa_onnx.OfflinePunctuation(cfg)
                    _loaded = True
                except Exception as exc:
                    _failed = True
                    if not _failure_logged:
                        print(f"(标点模型不可用: {type(exc).__name__}, 本次运行不再重试)")
                        _failure_logged = True
                    return None
    return _punctuator


def add_punctuation(text: str) -> str:
    """给无标点的转写文本加分句标点; 模型缺失时回退原文(只提示一次)"""
    if not text:
        return text
    model = _get()
    if model is None:
        return text
    try:
        result = model.add_punctuation(text)
        if isinstance(result, str) and result.strip():
            return result.strip()
        return text
    except Exception:
        return text
