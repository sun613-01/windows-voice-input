# -*- coding: utf-8 -*-
"""复现 app 中的流式预览循环: 逐块喂入 0.wav 模拟麦克风回调"""
import os
import sys, time, threading, wave
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
import sherpa_onnx

SAMPLE_RATE = 16000
M = os.environ.get("VOICE_INPUT_MODELS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
SD = f"{M}/sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23"

state = "recording"
lock = threading.Lock()

# === 与 app 中完全一致的 Recorder ===
class Recorder:
    def __init__(self):
        self.frames = []
        self._flock = threading.Lock()
    def _cb(self, indata, frames, t, status):
        with self._flock:
            self.frames.append(indata.copy())
    def snapshot(self, from_idx):
        with self._flock:
            new = self.frames[from_idx:]
            if not new:
                return None, from_idx
            x = np.concatenate(new).astype(np.float32).reshape(-1) / 32768.0
            return x, from_idx + len(new)

recorder = Recorder()

_stream_rec = sherpa_onnx.OnlineRecognizer.from_transducer(
    tokens=f"{SD}/tokens.txt",
    encoder=f"{SD}/encoder-epoch-99-avg-1.int8.onnx",
    decoder=f"{SD}/decoder-epoch-99-avg-1.int8.onnx",
    joiner=f"{SD}/joiner-epoch-99-avg-1.int8.onnx",
    num_threads=1, sample_rate=SAMPLE_RATE, feature_dim=80)

def _preview_loop():
    try:
        stream = _stream_rec.create_stream()
        idx = 0
        pending = np.empty(0, dtype=np.float32)
        CHUNK = int(SAMPLE_RATE * 0.32)
        while True:
            with lock:
                if state != "recording":
                    return
            samples, new_idx = recorder.snapshot(idx)
            if samples is not None and len(samples):
                pending = np.concatenate((pending, samples))
                idx = new_idx
            usable = (len(pending) // CHUNK) * CHUNK
            for i in range(0, usable, CHUNK):
                stream.accept_waveform(SAMPLE_RATE, pending[i:i + CHUNK])
                while _stream_rec.is_ready(stream):
                    _stream_rec.decode_stream(stream)
            if usable:
                pending = pending[usable:]
            txt = _stream_rec.get_result(stream).strip()
            if txt:
                print(f"  [流式] {txt}")
            time.sleep(0.2)
    except Exception:
        import traceback
        print("(流式预览异常)")
        print(traceback.format_exc())

# 用 0.wav 模拟麦克风: 每 30ms 追加一块, 模拟 sd 回调
with wave.open(f"{M}/sherpa-onnx-paraformer-zh-small-2024-03-09/test_wavs/0.wav", 'rb') as w:
    x = np.frombuffer(w.readframes(w.getframerate()*8), dtype=np.int16).reshape(-1, 1)

def feeder():
    step = int(SAMPLE_RATE * 0.03)
    for i in range(0, len(x), step):
        if state != "recording":
            return
        recorder._cb(x[i:i+step], step, None, None)
        time.sleep(0.03)

threading.Thread(target=_preview_loop, daemon=True).start()
threading.Thread(target=feeder, daemon=True).start()
time.sleep(6)
state = "idle"
time.sleep(0.5)
print("=== 复现结束 ===")
