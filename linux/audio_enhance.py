# -*- coding: utf-8 -*-
"""录音后处理: 降噪 + 静音修剪 + 音量归一化, 提升 ASR 准确率"""
from typing import Optional

import numpy as np


def denoise(samples: np.ndarray, sr: int) -> np.ndarray:
    """谱减法降噪; 依赖缺失或失败时原样返回"""
    try:
        from noisereduce import reduce_noise
        out = reduce_noise(y=samples, sr=sr, stationary=True, prop_decrease=0.8)
        return np.asarray(out, dtype=np.float32)
    except Exception:
        return samples.astype(np.float32)


def trim_silence(samples: np.ndarray, sr: int, thresh_db: float = -42.0, pad: float = 0.06) -> np.ndarray:
    """按帧能量去掉首尾静音段; 全静音或过短输入原样返回"""
    frame = int(sr * 0.03)
    if len(samples) < frame * 3:
        return samples
    n = len(samples) // frame
    fr = samples[: n * frame].reshape(n, frame)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    db = 20 * np.log10(rms + 1e-10)
    idx = np.where(db > thresh_db)[0]
    if len(idx) == 0:
        return samples
    pad_n = int(sr * pad)
    start = max(0, idx[0] * frame - pad_n)
    end = min(len(samples), (idx[-1] + 1) * frame + pad_n)
    return samples[start:end].astype(np.float32)


def enhance(samples: np.ndarray, sr: int) -> np.ndarray:
    """降噪 -> 修剪静音 -> 音量归一化(限幅)"""
    x = denoise(samples, sr)
    x = trim_silence(x, sr)
    rms = np.sqrt((x ** 2).mean())
    if rms > 1e-6:
        x = x * min(0.12 / rms, 4.0)
    return np.clip(x, -1.0, 1.0).astype(np.float32)

def noise_floor_db(samples: np.ndarray, sr: int) -> float:
    """底噪电平(取各帧能量的 20 分位, dBFS)。"""
    frame = int(sr * 0.03)
    if len(samples) < frame * 3:
        return -60.0
    n = len(samples) // frame
    fr = samples[: n * frame].reshape(n, frame)
    db = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-10)
    return float(np.percentile(db, 20))


def voiced_seconds(samples: np.ndarray, sr: int, thresh_db: float = None, margin_db: float = 9.0) -> float:
    """有声音的帧总时长(秒), 用来判断“根本没说话”。
    thresh_db 不给时按本段录音自己的底噪自适应(底噪 + margin_db):
    老机器风扇轰鸣能把 -42dB 的固定门限全部越过, 固定门限等于没有。"""
    if thresh_db is None:
        thresh_db = max(-42.0, noise_floor_db(samples, sr) + margin_db)
    frame = int(sr * 0.03)
    if len(samples) < frame * 3:
        return 0.0
    n = len(samples) // frame
    fr = samples[: n * frame].reshape(n, frame)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    db = 20 * np.log10(rms + 1e-10)
    return float((db > thresh_db).sum()) * 0.03


def silence_gaps(samples: np.ndarray, sr: int, thresh_db: float = -38.0, min_gap: float = 0.20):
    """返回静音停顿的中点(样本下标)列表。"""
    frame = int(sr * 0.03)
    n = len(samples) // frame
    if n < 3:
        return []
    db = 20 * np.log10(np.sqrt((samples[: n * frame].reshape(n, frame) ** 2).mean(axis=1)) + 1e-10)
    speech = db > thresh_db
    out, i = [], 0
    while i < n:
        if speech[i]:
            i += 1
            continue
        j = i
        while j < n and not speech[j]:
            j += 1
        if (j - i) * 0.03 >= min_gap:
            out.append(((i + j) // 2) * frame)
        i = j
    return out


def split_for_asr(samples: np.ndarray, sr: int, max_sec: float = 20.0):
    """长口述切成若干段喂识别: 只在停顿处切, 并且每段尽量凑近 max_sec。
    paraformer-small 是短句模型: 一次喂 20 秒以上就开始丢字, 40 秒以上会直接报
    onnxruntime reshape 错误返回空; 反过来在每个停顿处乱切(每段 1 秒)也会因为丢上下文
    把字错误率从 0.026 抬到 0.26。两头都要避开。"""
    x = np.asarray(samples, dtype=np.float32)
    if max_sec <= 0 or len(x) / sr <= max_sec:
        return [x]
    gaps = [g for g in silence_gaps(x, sr) if g > 0]
    cuts, last = [], 0
    while True:
        limit = last + int(max_sec * sr)
        cand = [g for g in gaps if last < g < limit]
        if not cand:
            break
        pos = max(cand)
        if pos - last < int(1.0 * sr):        # 太短的段没意义
            break
        cuts.append(pos)
        last = pos
    bounds = [0] + cuts + [len(x)]
    segs = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]
    # 实在没有停顿可切的超长段: 硬切, 保证不会把超限音频整段喂进去
    out = []
    for a, b in segs:
        while (b - a) / sr > max_sec * 1.25:
            mid = a + int(max_sec * sr)
            out.append((a, mid))
            a = mid
        if (b - a) / sr > 0.2:
            out.append((a, b))
    return [x[a:b] for a, b in out] or [x]


def trim_tail(samples: np.ndarray, sr: int, keep: float = 0.12, margin: float = 8.0,
              floor_db: Optional[float] = None) -> np.ndarray:
    """只削掉末尾静音(保留开头 —— 削开头会吃掉第一个字)。
    小模型会把结尾那段静音幻觉成"我的没有。"这种句子, 松手补录的 0.5 秒也在里面。

    floor_db: 判静音的门限(dBFS)。一定要传环境底噪推出来的门限。
    默认那种"本段自身 p20 + margin"在长语音上会翻车: 一段里大部分是语音时 p20 就是语音电平,
    后半句稍微轻一点就被当成结尾静音砍掉(实测 9.6s 被削成 4.6s, 后半句整个丢失)。"""
    x = np.asarray(samples, dtype=np.float32)
    frame = int(sr * 0.03)
    n = len(x) // frame
    if n < 5:
        return x
    db = 20 * np.log10(np.sqrt((x[: n * frame].reshape(n, frame) ** 2).mean(axis=1)) + 1e-10)
    if floor_db is not None:
        thr = max(-55.0, float(floor_db) - 2.0)
    else:
        thr = max(-45.0, float(np.percentile(db, 20)) + margin)
    loud = np.where(db > thr)[0]
    if len(loud) == 0:
        return x
    end = min(len(x), int((loud[-1] + 1) * frame + keep * sr))
    return x[:end]
