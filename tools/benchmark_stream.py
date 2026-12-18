# -*- coding: utf-8 -*-
"""流式 vs 离线模型对比: 同一批测试音频, 逐块喂入模拟实时说话"""
import os
import sys, time, wave
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
import sherpa_onnx

M = os.environ.get("VOICE_INPUT_MODELS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")

def read_wav(path):
    with wave.open(path, 'rb') as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)/32768
    return sr, x

zip_m = f"{M}/sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23"
par_m = f"{M}/sherpa-onnx-streaming-paraformer-bilingual-zh-en"
off_m = f"{M}/sherpa-onnx-paraformer-zh-small-2024-03-09"

rec_zip = sherpa_onnx.OnlineRecognizer.from_transducer(
    tokens=f"{zip_m}/tokens.txt",
    encoder=f"{zip_m}/encoder-epoch-99-avg-1.int8.onnx",
    decoder=f"{zip_m}/decoder-epoch-99-avg-1.int8.onnx",
    joiner=f"{zip_m}/joiner-epoch-99-avg-1.int8.onnx",
    num_threads=2, sample_rate=16000, feature_dim=80)
rec_par = sherpa_onnx.OnlineRecognizer.from_paraformer(
    tokens=f"{par_m}/tokens.txt",
    encoder=f"{par_m}/encoder.int8.onnx",
    decoder=f"{par_m}/decoder.int8.onnx",
    num_threads=2, sample_rate=16000, feature_dim=80)
rec_off = sherpa_onnx.OfflineRecognizer.from_paraformer(
    paraformer=f"{off_m}/model.int8.onnx", tokens=f"{off_m}/tokens.txt",
    num_threads=2, sample_rate=16000, feature_dim=80)

def stream_asr(rec, sr, x, chunk_s=0.32):
    """模拟实时: 逐块喂入, 返回 (最终文本, 首字延迟s, 总耗时s)"""
    stream = rec.create_stream()
    chunk = int(sr*chunk_s)
    t0 = time.time(); first = None
    for i in range(0, len(x), chunk):
        stream.accept_waveform(sr, x[i:i+chunk])
        while rec.is_ready(stream):
            rec.decode_stream(stream)
        if first is None:
            txt = rec.get_result(stream)
            if txt.strip():
                first = time.time()-t0
    txt = rec.get_result(stream).strip()
    return txt, (first if first else -1), time.time()-t0

def offline_asr(rec, sr, x):
    t0 = time.time()
    s = rec.create_stream(); s.accept_waveform(sr, x); rec.decode_stream(s)
    return s.result.text.strip(), None, time.time()-t0

wavs = ["0.wav", "3-sichuan.wav", "4-tianjin.wav", "5-henan.wav", "8k.wav"]
names = ["zipformer14M(流式)", "paraformer(流式)", "paraformer-small(现用离线)"]
recs  = [(rec_zip, True), (rec_par, True), (rec_off, False)]

for wav in wavs:
    sr, x = read_wav(f"{M}/sherpa-onnx-paraformer-zh-small-2024-03-09/test_wavs/{wav}")
    dur = len(x)/sr
    print("="*70)
    print(f"{wav}  ({dur:.1f}s)")
    for (rec, streaming), name in zip(recs, names):
        txt, first, cost = (stream_asr(rec, sr, x) if streaming else offline_asr(rec, sr, x))
        extra = f" 首字{first:.1f}s" if first and first > 0 else ""
        print(f"  {name}: {txt}  [耗时{cost:.2f}s, 实时率{cost/dur:.2f}{extra}]")
