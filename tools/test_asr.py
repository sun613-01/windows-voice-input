import sys, time
sys.stdout.reconfigure(encoding='utf-8')
import sherpa_onnx, wave, numpy as np
import os

MODEL_DIR = os.environ.get("VOICE_INPUT_ASR_MODEL") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "models", "sherpa-onnx-paraformer-zh-small-2024-03-09")

def make_recognizer():
    return sherpa_onnx.OfflineRecognizer.from_paraformer(
        paraformer=f"{MODEL_DIR}/model.int8.onnx",
        tokens=f"{MODEL_DIR}/tokens.txt",
        num_threads=2,
        sample_rate=16000,
        feature_dim=80,
    )

def read_wav(path):
    with wave.open(path, 'rb') as w:
        sr = w.getframerate()
        n = w.getnframes()
        data = w.readframes(n)
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return sr, x

rec = make_recognizer()
for name in ["0.wav", "2-zh-en.wav"]:
    sr, x = read_wav(f"{MODEL_DIR}/test_wavs/{name}")
    assert sr == 16000, f"expect 16k, got {sr}"
    t0 = time.time()
    s = rec.create_stream()
    s.accept_waveform(sr, x)
    rec.decode_stream(s)
    dur = len(x)/sr
    print(f"{name}: [{dur:.1f}s audio] -> {s.result.text!r}  (推理 {time.time()-t0:.2f}s)")
