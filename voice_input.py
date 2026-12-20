# -*- coding: utf-8 -*-
"""
voice_input.py — Windows 版语音输入（纯本机离线识别）

操作:
  长按 → 键 1 秒 → 滴声后说话 → 松开上屏
  长按 空格 或 ↓ 0.8 秒 → 把刚上屏的整段语音交给后台模型精简/美化并替换（需配置模型）
  录音/整理中按 Esc 取消 | 短按 → 键、空格、↓、Ctrl+→ 等组合键不受影响

实现要点:
  1. 实时预览打在光标处，用的是 Paraformer 大模型定时重算（每 0.4 秒一次），
     不再用 14M 流式小模型 —— 实测小模型预览 21 个字里 9 个是错的，看着就是"先打错再改对"。
  2. 不用悬浮窗显示预览文字（悬浮窗会盖住正文，也不显示真正要上屏的字）。
  3. 定稿只做最小差异修正：预览里对的前缀留着，只撤掉/重打不一致的尾巴，不再整段撤掉重打。
  4. 说到一半停顿够久，那一段就先识别先上屏（长口述不会等到松手才出字，也不会因为
     paraformer 是短句模型而丢字：单次喂 20 秒以上开始丢字，40 秒以上直接报错）。
  5. 静音修剪只削结尾，并且门限以环境底噪为准（"去首尾静音"会吃掉句首第一个字、
     也会把后半句偏轻的语音当结尾静音砍掉）。
  6. 识别结果已带标点时不再过本地标点模型（否则出现 。。 ，， ？？）。
  7. 中文数字转阿拉伯数字 + 个人热词纠错（热词表放在本地 hotwords_local.py）。

用法:
  python voice_input.py                     正常运行
  python voice_input.py --selftest [wav]    自检: 不装键盘钩子、不抢焦点, 用虚拟打字目标跑完整链路
"""
import ctypes
import ctypes.wintypes as w
import os
import re
import sys
import threading
import time
from collections import deque

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(APP_DIR, "voice_input.log")
SELFTEST = '--selftest' in sys.argv
if sys.stdout is None and not SELFTEST:      # pythonw 无控制台, 输出写入日志
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 2_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass
    try:
        sys.stdout = sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
else:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# 单实例保护: 重复启动时给出提示后退出
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_mutex_handle = _kernel32.CreateMutexW(None, False, "voice_input_single_instance_mutex")
if ctypes.get_last_error() == 183 and not SELFTEST:
    def _already_running_toast():
        try:
            import tkinter as tk
            root = tk.Tk()
            root.overrideredirect(True)
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"260x80+{sw-300}+{sh-160}")
            root.attributes("-topmost", True)
            tk.Label(root, text="语音输入已在运行中", font=("Microsoft Yahei", 12),
                     fg="white", bg="#5f6368").pack(expand=True, fill="both")
            root.after(2200, root.destroy)
            root.mainloop()
        except Exception:
            pass
    threading.Thread(target=_already_running_toast, daemon=True).start()
    print("(已在运行)")
    time.sleep(2.6)
    _kernel32.ExitProcess(0)                 # pythonw 下 sys.exit 会留下 5MB 空壳进程

import numpy as np
import sherpa_onnx
import sounddevice as sd
import winsound
from audio_enhance import enhance, split_for_asr, trim_tail, voiced_seconds
from hotwords import apply_hotwords
from text_clean import clean_spoken_text
from numconv import to_arabic
from punct import add_punctuation
import llm_polish

# ================= 配置 =================
HOLD_SECONDS = 1.0            # 长按多久触发录音
POLISH_HOLD_SECONDS = 0.8     # 长按触发键（空格 / ↓）多久触发“整段整理”
RULE_CLEAN = os.environ.get("VOICE_INPUT_RULE_CLEAN", "1") != "0"   # 纯规则清理口吃/重复/语气词
POLISH_ENABLED = (os.environ.get("VOICE_INPUT_NO_POLISH", "") != "1"
                  and llm_polish.is_configured())                  # 可选：长按空格/↓ 整段整理
SAMPLE_RATE = 16000
TYPE_CHAR_DELAY = 0.002       # 逐字独立按下/抬起，字间隔 2ms（原 4ms）
BACKSPACE_DELAY = 0.001       # 每个退格间隔 1ms
TONE_VOLUME = 0.55
TONE_START = [(1200, 170), (0, 70), (1200, 170)]              # 录音开始: 双滴
TONE_FINISH = [(1500, 90)]                                    # 停止录音: 单高音
TONE_DONE = [(900, 110)]                                      # 全部上屏
TONE_CANCEL = [(400, 160), (0, 90), (400, 160)]               # 取消/没听到声音
TONE_READY = [(900, 120), (0, 90), (1300, 120), (0, 90), (1700, 180)]
TONE_BUSY = [(700, 150), (0, 90), (700, 150)]
TONE_POLISH = [(1400, 80), (0, 60), (1700, 90)]               # 开始整段整理
CLICK_BEFORE_TYPE = False
ALLOW_ESC_CANCEL = True

# 实时预览: 每 LIVE_EVERY_BLOCKS 块(0.2 秒/块)用大模型把"当前这段"重算一遍
LIVE_TYPE = True
LIVE_EVERY_BLOCKS = 2         # 0.4 秒一次, 预览更快追上说话
LIVE_MIN_SECONDS = 0.8        # 这段音频攒够多久才开始出预览
LIVE_MIN_VOICED = 0.5         # 这段里的人声够多久才出预览: 没人说话时模型会把底噪幻觉成字
LIVE_PUNCTUATE = True         # 预览也加标点(和定稿同一种文本形态, 最小差异修正才省)
                              # 较慢的机器上标点模型可能拖慢预览, 可改 False
LIVE_PREVIEW_MAX_CHARS = 4000
PREVIEW_REVISE_TAIL = 6      # 预览只改末尾最多 6 个字: 防止"他/它"抖动把前面几十字整段退格重打

# 边说边定稿(长口述的关键): 停嘴够久就把这段交出去识别
AUTO_COMMIT = True
COMMIT_GAP_SECONDS = 0.8      # 停嘴多久算一段说完
COMMIT_MIN_SEG_SECONDS = 3.0   # 段达到这个长度就允许停顿定稿(短尾句也能及时出字)
COMMIT_MIN_VOICED = 0.8       # 切出来的段里至少要这么多人声, 否则留着等接着说
ASR_CHUNK_SECONDS = 20.0      # 一直在说时的强制切分长度
MAX_RECORD_SECONDS = 120.0    # 单次录音上限
TAIL_GRACE_SECONDS = 0.45     # 松手后补录(话没说完就撒手的情况)
MIN_VOICED_SECONDS = 0.5      # 整场里人声少于这个就算没说话
TAIL_MIN_VOICED = 0.2         # 尾段至少这么多秒人声才送识别(防静音尾段被模型幻觉成字)

# 识别链路（纯本机离线）
ENHANCE_AUDIO = False         # 降噪/归一化实测帮倒忙(字错误率 原始 0.027 < 全套 0.071)
HOTWORD_FIX = True            # 个人热词纠错（词表来自 hotwords_local.py）
ARABIC_NUMERALS = True        # 中文数字转阿拉伯，如 幺七零g x→170g x (星期几/成语/约数不动)
PUNCTUATE = True              # 本地标点模型；非中英文/不需要标点可设 False
MODEL_DIR = os.environ.get("VOICE_INPUT_ASR_MODEL") or os.path.join(
    APP_DIR, "models", "sherpa-onnx-paraformer-zh-small-2024-03-09")

# ================= 识别模型 =================
print("加载语音识别模型 ...")
_t0 = time.time()
recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
    paraformer=f"{MODEL_DIR}/model.int8.onnx",
    tokens=f"{MODEL_DIR}/tokens.txt",
    num_threads=4,                            # 本机四线程 16.8 秒音频只用 0.25 秒
    sample_rate=SAMPLE_RATE,
    feature_dim=80,
)
print(f"模型就绪 ({time.time()-_t0:.1f}s)")


def _local_asr(x):
    st = recognizer.create_stream()
    st.accept_waveform(SAMPLE_RATE, x)
    recognizer.decode_stream(st)
    return st.result.text.strip()


# ================= 上屏前处理 =================
_HAS_PUNCT = re.compile(r"[，。？！、；：,.?!;:]")
_FILLER_TAIL = re.compile(r"[，,、]?\s*[嗯呃哦唔哈呐]{1,2}[。，,、.!?？~]*\s*$")


def punctuate(text):
    """加标点。识别结果已有标点就不再过本地标点模型，避免出现 。。 ，， ？？"""
    if not PUNCTUATE or not text or _HAS_PUNCT.search(text):
        return text
    try:
        return add_punctuation(text)
    except Exception as e:
        print(f"(加标点失败: {type(e).__name__})")
        return text


def polish(text):
    """上屏前的后处理: 个人热词纠错 → 纯规则口误清理 → 中文数字转阿拉伯。"""
    if not text:
        return text
    if HOTWORD_FIX:
        text, _ = apply_hotwords(text)
    if RULE_CLEAN:
        text = clean_spoken_text(text)
    if ARABIC_NUMERALS:
        text, _ = to_arabic(text)
    return text


def transcribe(samples):
    """识别一段口述。先按停顿切成 ≤ASR_CHUNK_SECONDS 的段再逐段识别。"""
    if len(samples) == 0:
        return ""
    # 结尾静音会被模型幻觉成句子, 要削; 但门限必须用环境底噪 —— 用"本段自身 p20"
    # 会把后半句偏轻的语音当静音砍掉(实测 9.6 秒被削成 4.6 秒, 后半句整个丢)
    samples = trim_tail(samples, SAMPLE_RATE, floor_db=recorder.speech_gate_db())
    if ENHANCE_AUDIO:
        samples = enhance(samples, SAMPLE_RATE)
    segs = split_for_asr(samples, SAMPLE_RATE, ASR_CHUNK_SECONDS)
    if len(segs) > 1:
        print(f"  (长口述 {len(samples)/SAMPLE_RATE:.0f} 秒, 按停顿切成 {len(segs)} 段)")
    out = []
    for seg in segs:
        text = ""
        try:
            text = _local_asr(seg)
        except Exception as e:
            print(f"本机识别失败: {type(e).__name__}: {e}")
            text = ""
        if text:
            out.append(text)
    text = "".join(out).strip()
    if not text and len(segs) > 1:            # 分段全军覆没时再赌一次整段
        try:
            text = _local_asr(samples)
        except Exception:
            text = ""
    return text


def _ends_in_silence(audio, look=0.4):
    """这段音频结尾本来就是安静的 → 结尾那些语气字多半是模型幻觉出来的"""
    n = int(look * SAMPLE_RATE)
    if len(audio) < n * 2:
        return False
    tail = audio[-n:]
    return 20 * np.log10(float(np.sqrt((tail ** 2).mean())) + 1e-10) < recorder.speech_gate_db()


def _strip_tail_filler(text):
    cut = _FILLER_TAIL.sub("", text).strip("。，,、.!?？ ")
    if not cut or cut == text:
        return text
    return cut + ("。" if text[-1] in "。！？!?" else "")      # 句末标点别跟着语气字一起被吞


# ================= 打字(SendInput UNICODE) =================
PUL = ctypes.POINTER(ctypes.c_ulong)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                 ("time", w.DWORD), ("dwExtraInfo", PUL)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                 ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", PUL)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.BYTE), ("wParamH", w.BYTE)]


class _INPUTunion(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("union", _INPUTunion)]


SendInput = ctypes.windll.user32.SendInput
SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
SendInput.restype = w.UINT
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
VK_RIGHT = 0x27
VK_BACK = 0x08
VK_SPACE = 0x20
VK_ESC = 0x1B
VK_DOWN = 0x28

# 整段整理的长按触发键：两个键任选，判定与补发逻辑完全相同
POLISH_HOLD_KEYS = {VK_SPACE: "空格", VK_DOWN: "↓"}
POLISH_HOLD_LABEL = " / ".join(POLISH_HOLD_KEYS.values())


def _key_input(vk=0, scan=0, flags=0):
    return INPUT(type=INPUT_KEYBOARD, union=_INPUTunion(ki=KEYBDINPUT(
        wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)))


def _kbd_event(vk=0, scan=0, flags=0):
    inp = _key_input(vk=vk, scan=scan, flags=flags)
    return SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _utf16_units(text):
    for ch in text:
        u = ord(ch)
        if u > 0xFFFF:                                          # 代理对
            u -= 0x10000
            yield 0xD800 | (u >> 10)
            yield 0xDC00 | (u & 0x3FF)
        else:
            yield u


def _raw_type_text(text):
    # 逐字单独注入，不把上百个事件一次性塞进输入流，避免输入法/Electron 输入框卡住
    for u in _utf16_units(text):
        if not _kbd_event(scan=u, flags=KEYEVENTF_UNICODE):
            break
        if not _kbd_event(scan=u, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            _kbd_event(scan=u, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)  # 补一次抬起，别留卡键
        time.sleep(TYPE_CHAR_DELAY)


def _raw_backspace(n):
    for _ in range(n):
        if not _kbd_event(vk=VK_BACK):
            break
        if not _kbd_event(vk=VK_BACK, flags=KEYEVENTF_KEYUP):
            _kbd_event(vk=VK_BACK, flags=KEYEVENTF_KEYUP)
        time.sleep(BACKSPACE_DELAY)


_T0 = time.time()


def _io_log(what):
    # 始终记录: 事后有人说"字被打重了/被撤掉了", 这是唯一能还原现场的东西
    th = threading.current_thread().name.split("-")[-1] if '-' in threading.current_thread().name else ''
    print(f"  [io +{time.time()-_T0:6.2f}s{th}] {what}  state={state} "
          f"预览={len(_typed_text)}字 定稿={committer.typed_chars}字", flush=True)


def type_text(text):
    _io_log(f"打字 {len(text)} 字: {text[:10]!r}…")
    _raw_type_text(text)


def send_backspaces(n):
    _io_log(f"退格 {n} 个")
    _raw_backspace(n)


def click_at_mouse():
    import win32api
    x, y = win32api.GetCursorPos()
    ctypes.windll.user32.SetCursorPos(x, y)
    ctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)
    ctypes.windll.user32.mouse_event(4, 0, 0, 0, 0)


# ================= 状态机 =================
IDLE, WAITING, RECORDING = "idle", "waiting", "recording"
state = IDLE
_typed_text = ""                  # 已经打在光标处、还没被定稿替换的文字
_io_lock = threading.RLock()      # 打字/退格必须串行(预览线程 vs 定稿线程); 允许重入
lock = threading.RLock()
hold_timer = None
active_key = None
_busy = threading.Event()         # 上一句还在收尾/上屏或正在整理时置位, 新的长按要等它
watchdog = None
_tone_lock = threading.Lock()

# 整段整理（长按 空格 / ↓）状态：记录刚上屏的整段文字作为替换锚点
_last_session_text = ""           # 上一条语音最终上屏的文字（含自动定稿多段）
_last_session_valid = False       # 锚点是否仍有效：用户另敲了键/点鼠标/光标可能移动就作废
_anchor_hwnd = 0                  # 上屏时前台窗口句柄：整理替换前确认焦点没换到别的窗口
_anchor_epoch = 0                 # 每次锚点变化递增，防止整理期间文本被改还误替换
_polishing = False                # 后台整理请求进行中
_polish_cancel = None             # 取消事件（Esc 或用户另敲键时置位）
_polish_seq = 0                   # 整理请求代号：取消/新请求后旧线程结果作废
_polish_owns_busy = False         # _busy 是否由当前整理持有（取消时要负责释放）
_hold_vk = None                   # 当前被接管的触发键（空格 / ↓）；None 表示没有
_hold_down = False                # 物理触发键被我们接管中（未带修饰键）
_hold_triggered = False           # 已按住满阈值，松手时不再补发普通按键
_hold_gen = 0                     # 计时器代号，防止松手后旧计时器误触发
_hold_timer = None


def undo_typed():
    """把本次录音打过的字全部撤掉(取消/没听到声音时用)"""
    global _typed_text
    end_awaiting_commit()
    with _io_lock:
        n = min(len(_typed_text) + committer.typed_chars, 4000)
        _typed_text = ""
        committer.reset()
        if n:
            send_backspaces(n)
    _set_polish_anchor("")


def _commit_replace(final):
    """把预览替换成定稿文字: 只动不一致的那截尾巴, 不整段撤掉重打。"""
    global _typed_text
    with _io_lock:
        i = 0
        n = min(len(_typed_text), len(final))
        while i < n and _typed_text[i] == final[i]:
            i += 1
        back = len(_typed_text) - i
        if back:
            send_backspaces(back)
        delta = final[i:]
        if delta:
            type_text(delta)
        _typed_text = ""
        return back, len(delta)


def play_tones(steps, volume=TONE_VOLUME):
    """走声卡播提示音(系统声音禁用时也响); 失败回退 winsound.Beep"""
    def _play():
        try:
            parts = []
            for freq, dur in steps:
                t = np.linspace(0, dur / 1000, int(SAMPLE_RATE * dur / 1000), False)
                parts.append((np.sin(2 * np.pi * freq * t) * volume).astype(np.float32)
                             if freq > 0 else np.zeros(len(t), dtype=np.float32))
            with _tone_lock:
                sd.play(np.concatenate(parts), SAMPLE_RATE, blocking=True)
        except Exception:
            try:
                for freq, dur in steps:
                    if freq > 0:
                        winsound.Beep(freq, dur)
            except Exception:
                pass
    threading.Thread(target=_play, daemon=True).start()


# ================= 整段整理(长按 空格 / ↓) =================
def _foreground_hwnd():
    try:
        getter = getattr(user32, "GetForegroundWindow", None)
        return int(getter() or 0) if getter else 0
    except Exception:
        return 0


def _anchor_focus_ok():
    """前台窗口没换（0 表示测试/取不到句柄，不做限制）。"""
    cur = _foreground_hwnd()
    return not _anchor_hwnd or not cur or cur == _anchor_hwnd


def _set_polish_anchor(text):
    """记录刚上屏的整段文字，作为长按触发键替换的锚点。"""
    global _last_session_text, _last_session_valid, _anchor_epoch, _anchor_hwnd
    hwnd = _foreground_hwnd() if text else 0
    with lock:
        _last_session_text = text or ""
        _last_session_valid = bool(_last_session_text)
        _anchor_hwnd = hwnd
        _anchor_epoch += 1


def _cancel_polish_locked():
    """调用方需持有 lock。取消失败/在途整理并立即释放 _busy，旧线程结果按代号作废。"""
    global _polishing, _polish_cancel, _polish_seq, _polish_owns_busy
    if not _polishing:
        return False
    _polishing = False
    _polish_seq += 1
    if _polish_cancel is not None:
        _polish_cancel.set()
        _polish_cancel = None
    if _polish_owns_busy:
        _polish_owns_busy = False
        _busy.clear()
    return True


def _invalidate_polish_anchor():
    """用户另敲了键/点了鼠标（或开始新录音）：旧锚点作废；在途整理也一并取消。"""
    global _last_session_valid, _anchor_epoch, _anchor_hwnd
    with lock:
        if _last_session_valid:
            _last_session_valid = False
            _anchor_hwnd = 0
            _anchor_epoch += 1
        if _polishing:
            _cancel_polish_locked()


def cancel_polish():
    """Esc 取消在途的整段整理：原文还没动，直接丢弃结果即可。"""
    with lock:
        if not _polishing:
            return False
        _cancel_polish_locked()
    play_tones(TONE_CANCEL)
    print("✗ 已取消整理(Esc)")
    return True


def _polish_worker(text, epoch, token, cancel, model):
    global _polishing, _polish_cancel, _polish_owns_busy, _last_session_text, _anchor_epoch
    t0 = time.time()
    polished, err = "", ""
    try:
        polished = llm_polish.polish_text(text)
    except Exception as exc:
        msg = str(exc)
        err = msg if isinstance(exc, llm_polish.PolishError) and msg else type(exc).__name__
        if len(err) > 80:
            err = type(exc).__name__
    dt = time.time() - t0
    try:
        with lock:
            if _polish_seq != token or cancel.is_set():
                return
        if err or not polished:
            print(f"  [整理] 失败({err or '空结果'}, {dt:.2f}s)，保留原文")
            play_tones(TONE_CANCEL)
            return
        if polished == text:
            print(f"  [整理] 无需修改 ({dt:.2f}s)")
            play_tones(TONE_DONE)
            return
        with lock:
            ok = (_last_session_valid and _anchor_epoch == epoch
                  and _last_session_text == text and _polish_seq == token
                  and not cancel.is_set())
        if ok and not _anchor_focus_ok():
            ok = False
        if not ok:
            print("  [整理] 上屏文字已变化/光标或窗口已移动，放弃替换")
            play_tones(TONE_CANCEL)
            return
        # 只替换刚上屏的这一整段：退格等长原文后打入整理结果（和现有上屏同一条输入路径）
        with _io_lock:
            send_backspaces(len(text))
            type_text(polished)
        with lock:
            if _polish_seq == token and _last_session_valid and _anchor_epoch == epoch:
                _last_session_text = polished
                _anchor_epoch += 1
        used_model = llm_polish.last_used_model() or model
        print(f"  [整理] 完成: {len(text)}→{len(polished)}字 ({dt:.2f}s, {used_model})")
        print(f"     {polished[:120]}")
        play_tones(TONE_DONE)
    finally:
        owns_busy = False
        with lock:
            if _polish_seq == token:
                _polishing = False
                _polish_cancel = None
                if _polish_owns_busy:
                    _polish_owns_busy = False
                    owns_busy = True
        if owns_busy:
            _busy.clear()


def trigger_polish():
    """长按触发键达标：把上一条语音的整段文字交给后台模型整理并替换。"""
    global _polishing, _polish_cancel, _polish_seq, _polish_owns_busy
    if not POLISH_ENABLED:
        return False
    with lock:
        reason = ""
        if _polishing or state != IDLE or _busy.is_set():
            reason = "busy"
        elif not _last_session_valid or not _last_session_text:
            reason = "none"
        else:
            text = _last_session_text
            epoch = _anchor_epoch
            _polishing = True
            _polish_seq += 1
            token = _polish_seq
            cancel = threading.Event()
            _polish_cancel = cancel
            _polish_owns_busy = True
            _busy.set()
            model = llm_polish.model_name()
    if reason == "none":
        print(f"(长按 {POLISH_HOLD_LABEL}: 没有可整理的语音段)")
        play_tones(TONE_CANCEL)
        return False
    if reason == "busy":
        print("(正在收尾/整理中，稍后再试)")
        play_tones(TONE_BUSY)
        return False
    play_tones(TONE_POLISH)
    print(f"● 整段整理中 ({len(text)} 字) ...")
    threading.Thread(target=_polish_worker, args=(text, epoch, token, cancel, model),
                     daemon=True, name="voice-polish").start()
    return True


def _on_hold_timeout(gen):
    global _hold_triggered
    with lock:
        if not _hold_down or _hold_gen != gen:
            return
        _hold_triggered = True
    trigger_polish()


def inject_key_tap(vk):
    """把被吞掉的普通短按还给系统（带 INJECTED 标记）。"""
    flags = KEYEVENTF_EXTENDEDKEY if vk in (VK_RIGHT, VK_DOWN) else 0
    _kbd_event(vk=vk, flags=flags)
    time.sleep(0.01)
    _kbd_event(vk=vk, flags=flags | KEYEVENTF_KEYUP)


def _handle_hold_down(vk):
    global _hold_vk, _hold_down, _hold_triggered, _hold_gen, _hold_timer
    if not POLISH_ENABLED:
        return False
    with lock:
        if state != IDLE:                  # 录音/收尾期间不接管触发键
            return False
        if not _last_session_valid or not _last_session_text:
            return False                   # 只有刚说完、光标还停在段尾时才接管长按；平时按键完全不受影响
        if _hold_down:
            return _hold_vk == vk          # 同一个键的长按自动重复继续吞掉；换了另一个触发键就放行
        _hold_down = True
        _hold_vk = vk
        _hold_triggered = False
        _hold_gen += 1
        gen = _hold_gen
        _hold_timer = threading.Timer(POLISH_HOLD_SECONDS, _on_hold_timeout, args=(gen,))
        _hold_timer.daemon = True
        _hold_timer.start()
    return True


def _handle_hold_up(vk):
    global _hold_vk, _hold_down, _hold_triggered, _hold_gen, _hold_timer
    with lock:
        if not _hold_down or _hold_vk != vk:
            return False
        timer = _hold_timer
        _hold_timer = None
        _hold_down = False
        _hold_vk = None
        triggered = _hold_triggered
        _hold_triggered = False
        _hold_gen += 1
    if timer is not None:
        timer.cancel()
    if not triggered:
        # 短按是正常打字/移动光标：用户正在编辑，上一条语音的锚点不再保证在光标前
        _invalidate_polish_anchor()
        inject_key_tap(vk)
    return True


# ================= 定稿线程 =================
class Committer:
    """识别队列: 一段音频进来 -> 识别+标点+后处理 -> 打上去。单线程串行, 保证上屏顺序。
    session 递增后, 属于旧会话的在途/排队任务全部作废(取消录音/开始新录音时用)。"""

    def __init__(self):
        import queue
        self.q = queue.Queue()
        self.worker = None
        self.typed_chars = 0
        self.parts = []
        self.session = 0

    def submit(self, audio, tag=""):
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._loop, daemon=True)
            self.worker.start()
        self.q.put((audio, tag, self.session))

    def wait_idle(self, timeout=240):
        # 必须看 unfinished_tasks: 任务一取出来队列就空了, 但还在识别/打字
        deadline = time.time() + timeout
        while self.q.unfinished_tasks and time.time() < deadline:
            time.sleep(0.05)
        return self.q.unfinished_tasks == 0

    def reset(self):
        with _io_lock:
            self.session += 1
            self.typed_chars = 0
            self.parts = []

    def cancel_pending(self):
        """作废当前会话所有提交(在途的靠 session 校验, 排队的直接丢弃)。"""
        with _io_lock:
            self.session += 1
            while True:
                try:
                    self.q.get_nowait()
                except Exception:
                    break
                self.q.task_done()

    def _commit_for_session(self, text, session):
        with _io_lock:
            if session != self.session:
                return None
            back, added = _commit_replace(text)
            self.typed_chars += len(text)
            self.parts.append(text)
            return back, added

    def _loop(self):
        while True:
            audio, tag, session = self.q.get()
            try:
                t0 = time.time()
                text = polish(punctuate(transcribe(audio)))
                if session != self.session:          # 已被取消/已开始新会话, 结果作废
                    continue
                if text and _ends_in_silence(audio) and len(text) > 2:
                    cleaned = _strip_tail_filler(text)
                    if cleaned != text:
                        text = cleaned
                if text:
                    result = self._commit_for_session(text, session)
                    if result is None:
                        continue
                    back, added = result
                    print(f"  {tag}: 开口后 +{time.time()-recorder.t_begin:5.1f}s 上屏 "
                          f"(识别+改字 {time.time()-t0:.2f}s, 撤 {back} 补 {added}, 共 {self.typed_chars} 字)")
                    print(f"     {text}")          # 上屏的文字记进日志, 方便事后查哪个词听错了
                elif os.environ.get("VOICE_DEBUG"):
                    print(f"  {tag}: (空)")
            except Exception as e:
                print(f"  分段识别失败: {type(e).__name__}: {e}")
            finally:
                self.q.task_done()
                if self.q.unfinished_tasks == 0:      # 队列真正清空才放行预览
                    recorder._awaiting = False
                    end_awaiting_commit()


# ================= 录音器(常驻) =================
class Recorder:
    """麦克风从启动起就常开: 一是避开设备从挂起到工作那几百毫秒(否则开头几个字会丢),
    二是热键触发时才决定从哪一块开始收, 提示音不会被录进去。"""
    BLOCK = int(SAMPLE_RATE * 0.2)        # 0.2 秒一块
    PREROLL = 12                          # 触发前先留 2.4 秒(长按要 1 秒才达标, 这期间可能已经开口)
    SILENCE_DB = -38.0

    def __init__(self, on_partial=None, on_segment=None):
        self._on_partial = on_partial
        self._on_segment = on_segment
        self._raw = []
        self._rlock = threading.Lock()
        self._left = np.empty(0, dtype=np.float32)
        self._pre = deque(maxlen=self.PREROLL)
        self._pre_ts = deque(maxlen=self.PREROLL)
        self._amb = deque(maxlen=150)     # 没在录音时的环境底噪样本(近 30 秒)
        self._amb_skip_until = 0.0
        self._cap = []
        self._capturing = False
        self._live_text = ""
        self._live_n = 0
        self._live_thread = None
        self._live_dirty = False
        self._awaiting = False
        self._live_off = False            # 松手/取消后置 True: 预览不再往输入框打一个字
        self._gen = 0                     # 代数: 预览算到一半时若已定稿/已松手, 结果作废
        self._commit_on = False
        self._seg = []
        self._lvl = []
        self._voiced_total = 0.0
        self._seg_voiced = 0.0
        self.stream = None
        self._last_block = 0.0
        self._pumper_on = False
        self.last_duration = 0.0
        self.last_voiced = 0.0
        self.t_begin = 0.0

    # ---- 开流 + 把回调块攒成固定 0.2 秒块 ----
    def open_stream(self):
        if self.stream is not None:
            return
        def cb(ind, frames, t, status):
            with self._rlock:
                self._raw.append(np.asarray(ind, dtype=np.int16).copy())
        try:
            # blocksize 用 1024(64ms)而不是 0.2 秒: 本机实测 0.2 秒块 6 秒里会少 1 块,
            # 64ms 块 93/93 全到 —— 掉一块就是时间轴上少 0.2 秒, 停顿检测会跟着歪
            st = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=1024, callback=cb)
            st.start()
            self.stream = st
            self._last_block = time.time()
            if not self._pumper_on:
                self._pumper_on = True
                threading.Thread(target=self._pump, daemon=True).start()
        except Exception as e:
            print(f"(麦克风打开失败: {e})")
        # 不管首开成功与否都启动看门狗: 开机自启时声卡未就绪, 5 秒后自动重试
        if not getattr(self, "_watcher_on", False):
            self._watcher_on = True
            threading.Thread(target=self._watch_device, daemon=True).start()

    def _pump(self):
        while True:
            time.sleep(0.02)
            with self._rlock:
                blocks, self._raw = self._raw, []
            if not blocks:
                continue
            if len(blocks) > 160:                    # 掉进过卡顿: 丢掉最老的, 别越积越多
                print(f"(!) 麦克风积压 {len(blocks)*1024/SAMPLE_RATE:.1f}s 音频, 丢掉老的")
                blocks = blocks[-160:]
            self._last_block = time.time()
            self._left = np.concatenate((self._left,
                                         np.concatenate(blocks).astype(np.float32).reshape(-1) / 32768.0))
            while len(self._left) >= self.BLOCK:
                blk, self._left = self._left[:self.BLOCK], self._left[self.BLOCK:]
                self._on_block(blk)

    def _watch_device(self):
        """麦克风断了/被独占时音卡不会报错, 只是不再送数据 —— 这里把它逗出来重开"""
        while True:
            time.sleep(5.0)
            if self.stream is None:
                print("(!) 麦克风未打开, 重试 ...")
                self.open_stream()
            elif time.time() - getattr(self, "_last_block", 0) > 8.0:
                print("(!) 麦克风 8 秒没送数据, 尝试重开 ...")
                try:
                    st, self.stream = self.stream, None
                    st.stop()
                    st.close()
                except Exception:
                    pass
                self.open_stream()

    def _block_db(self, block):
        return 20 * np.log10(float(np.sqrt((block ** 2).mean())) + 1e-10)

    def _on_block(self, block):
        now = time.time()
        self._pre.append(block)
        self._pre_ts.append(now - 0.2)     # 块覆盖的是之前 0.2 秒
        if not self._capturing and now >= self._amb_skip_until:
            self._amb.append(self._block_db(block))
        if not self._capturing:
            return
        self._cap.append(block)
        self._seg.append(block)
        self._lvl.append(self._block_db(block))
        if self._block_db(block) > self.speech_gate_db():
            self._voiced_total += 0.2
            self._seg_voiced += 0.2
        if self._commit_on:
            self._maybe_commit(block)
        if self._on_partial is not None:
            self._live_n += 1
            if self._live_n >= LIVE_EVERY_BLOCKS:
                self._live_n = 0
                self._live_dirty = True    # 预览线程自己来取, 不在录音回调里跑识别

    # ---- 门限(都以"环境底噪"为基准, 不能用本段自身能量) ----
    def ambient_p99(self):
        if len(self._amb) < 10:
            return None
        a = np.array(self._amb, dtype=np.float32)
        p50 = float(np.percentile(a, 50))
        clean = a[a <= p50 + 12.0]         # 剔掉空闲时突然有人说话/放声音的块
        if len(clean) < 5:
            clean = a
        return float(np.percentile(clean, 99))

    def speech_gate_db(self):
        """判"有没有人说话": 底噪 p99, 夹在 [-50, -34]。门限太高会把小声的字判成静音。"""
        p = self.ambient_p99()
        return self.SILENCE_DB if p is None else max(-50.0, min(-34.0, p))

    def pause_gate_db(self):
        """找停顿: 底噪 p99 和"比说话典型响度轻 12dB"里取高的那个。
        句间换气往往不是全静音, 只是明显变轻, 只看底噪会切不出停顿。"""
        p = self.ambient_p99()
        base = self.SILENCE_DB if p is None else max(-40.0, min(-30.0, p))
        if len(self._lvl) >= 10:
            a = np.array(self._lvl, dtype=np.float32)
            sp = a[a > base]
            if len(sp) >= 5:
                base = max(base, min(-30.0, float(np.percentile(sp, 90)) - 12.0))
        return base

    def skip_ambient_until(self, ts):
        self._amb_skip_until = max(self._amb_skip_until, ts)

    # ---- 一次录音的开始/结束 ----
    def begin(self, commit_enabled=False, since=0.0):
        seed = [b for b, ts in zip(self._pre, self._pre_ts) if ts + 0.2 > since]
        self._cap = list(seed)
        self._seg = list(seed)
        self._lvl = [self._block_db(b) for b in seed]
        self._commit_on = bool(commit_enabled)
        self._voiced_total = sum(0.2 for b in seed if self._block_db(b) > self.speech_gate_db())
        self.t_begin = time.time()
        self._live_text = ""
        self._live_n = 0
        self._live_dirty = False
        self._awaiting = False
        self._live_off = False
        self._gen += 1
        self._seg_voiced = sum(0.2 for b in seed if self._block_db(b) > self.speech_gate_db())
        if self._on_partial is not None and (self._live_thread is None or not self._live_thread.is_alive()):
            self._live_thread = threading.Thread(target=self._live_decode, daemon=True)
            self._live_thread.start()
        self._capturing = True

    def take(self):
        """结束收: 返回还没定稿的那部分音频"""
        self._capturing = False
        self._commit_on = False
        self._awaiting = True
        self._live_off = True
        self._gen += 1
        blocks, self._cap = self._cap, []
        seg, self._seg = self._seg, []
        self.last_duration = len(blocks) * 0.2
        self.last_voiced = self._voiced_total
        return np.concatenate(seg) if seg else np.zeros(0, dtype=np.float32)

    # ---- 边说边定稿 ----
    def _maybe_commit(self, block):
        seg = self._seg
        if not seg:
            return
        if self._block_db(block) > self.pause_gate_db():
            if len(seg) * 0.2 >= ASR_CHUNK_SECONDS:      # 一直在说: 到长度就强制切一刀
                self._seg = []
                self._submit(seg, "中段")
            return
        gate = self.pause_gate_db()
        silent = 0
        for b in reversed(seg):
            if self._block_db(b) > gate:
                break
            silent += 1
        if silent * 0.2 < COMMIT_GAP_SECONDS:
            return
        if len(seg) * 0.2 < COMMIT_MIN_SEG_SECONDS:      # 段太短先不切, 攒长一点保住上下文
            return
        keep = seg                                       # 尾部静音不丢, 交给 trim_tail 精确裁
        self._seg = []
        if voiced_seconds(np.concatenate(keep), SAMPLE_RATE,
                          thresh_db=self.speech_gate_db()) < COMMIT_MIN_VOICED:
            self._seg = seg                              # 太碎, 连静音一起留着等接着说
            return
        self._submit(keep, "定稿")

    def _submit(self, blocks, tag):
        if self._on_segment is None:
            return
        self._live_text = ""                             # 下一段预览从头开始
        self._seg_voiced = 0.0
        self._awaiting = True
        self._live_dirty = False
        self._gen += 1                                   # 正在跑的预览作废, 否则会撞车
        begin_awaiting_commit()
        try:
            self._on_segment(np.concatenate(blocks), tag)
        except Exception as e:
            print(f"(分段提交失败: {e})")

    # ---- 实时预览 ----
    def _live_decode(self):
        while True:
            time.sleep(0.05)
            if not self._capturing or not self._live_dirty or self._awaiting or self._live_off:
                continue
            self._live_dirty = False
            gen = self._gen
            seg = list(self._seg)
            if len(seg) * 0.2 < LIVE_MIN_SECONDS or self._seg_voiced < LIVE_MIN_VOICED:
                continue                                 # 还没人说话: 不出预览, 也别白跑识别
            try:
                # 预览也带标点/数字/热词: 预览不带标点而定稿带, 最小差异修正会在
                # 第一个标点处断开, 等于整段重打(实测 撤47 补51)
                text = transcribe(np.concatenate(seg))
                text = polish(punctuate(text)) if LIVE_PUNCTUATE else polish(text)
            except Exception:
                continue
            if not self._capturing or self._awaiting or self._live_off or gen != self._gen:
                continue                                 # 期间已定稿/已松手: 结果作废, 别打字
            if text and text != self._live_text:
                self._live_text = text
                self._on_partial(text)


# ================= 装配 =================
committer = Committer()
recorder = Recorder(on_partial=(lambda t: _on_partial(t)) if LIVE_TYPE else None,
                    on_segment=lambda audio, tag: committer.submit(audio, tag))

_awaiting_commit = False


def begin_awaiting_commit():
    global _awaiting_commit
    with lock:
        _awaiting_commit = True


def end_awaiting_commit():
    global _awaiting_commit
    with lock:
        _awaiting_commit = False


def _on_partial(text):
    """录音期间把识别中的文字实时打在光标处; 定稿时只做最小差异修正。"""
    global _typed_text
    with _io_lock:
        if state != RECORDING:
            return
        if recorder._live_off:        # 已松手: 定稿是唯一写入者, 预览插手会把字打重/打串
            return
        if _awaiting_commit:          # 这段已交出去定稿, 等它上屏再接着打下一段
            return
        if len(_typed_text) >= LIVE_PREVIEW_MAX_CHARS:
            return
        text = text[:max(LIVE_PREVIEW_MAX_CHARS, len(_typed_text))]
        i, n = 0, min(len(_typed_text), len(text))
        while i < n and _typed_text[i] == text[i]:
            i += 1
        # 口述中模型对前面字（他/它、标点）会来回抖: 预览阶段只允许改末尾少量字,
        # 锁定前缀, 否则每 0.4 秒整段退格重打, 会把目标输入框的事件队列堵住
        if i < len(_typed_text) - PREVIEW_REVISE_TAIL:
            # 前面锁定的前缀和新预览不一致: 不回头改, 只把比已打文字多出来的新尾巴追加进去
            if len(text) > len(_typed_text):
                delta = text[len(_typed_text):]
                if delta:
                    type_text(delta)
                    _typed_text += delta
            return
        new_typed = _typed_text[:i] + text[i:]
        if new_typed == _typed_text:
            return
        back = len(_typed_text) - i
        if back:
            send_backspaces(back)
        delta = text[i:]
        if delta:
            type_text(delta)
        _typed_text = new_typed


# ================= 主流程 =================
def on_hold_timeout():
    """长按达标 → 开始录音。计时线程里的异常没人看, 所以兜底复位状态。"""
    try:
        _start_recording()
    except Exception:
        global state, active_key
        with lock:
            state = IDLE
            active_key = None
        import traceback
        print("(开录失败, 状态已复位)")
        traceback.print_exc()


def _start_recording():
    global state, _typed_text, active_key, watchdog
    # 上一句还在收尾(补录+识别+上屏)就先等: 两句的字交叉打进同一个输入框会乱
    deadline = time.time() + 20.0
    while _busy.is_set() and time.time() < deadline:
        with lock:
            if active_key is None:
                return                       # 等的过程中松开了, 不算长按
        time.sleep(0.03)
    with lock:
        if active_key is None:
            return
        if (state not in (WAITING, IDLE)) or _busy.is_set():
            state = IDLE
            active_key = None
            _io_log("上一句迟迟没上屏完, 这次长按作废")
            play_tones(TONE_CANCEL)
            return
        state = RECORDING
    watchdog = threading.Timer(MAX_RECORD_SECONDS, lambda: (print("(说太久了, 自动收尾)"), finish()))
    watchdog.daemon = True
    watchdog.start()
    commit_on = AUTO_COMMIT
    play_tones(TONE_START)
    tone_sec = sum(d for _, d in TONE_START) / 1000.0
    tone_end = time.time() + tone_sec        # 滴声完整放完再开录: 否则提示音被录进去变成文字
    recorder.skip_ambient_until(tone_end)
    time.sleep(tone_sec + 0.02)
    recorder.begin(commit_enabled=commit_on, since=tone_end)
    committer.reset()
    _invalidate_polish_anchor()
    end_awaiting_commit()
    _typed_text = ""
    print("● 录音中（松开上屏, Esc 取消）")


def finish(cancel=False):
    """停止录音并处理"""
    _busy.set()
    recorder._live_off = True                # 一松手预览就停
    recorder.skip_ambient_until(time.time() + 1.5)   # 收尾提示音别算进底噪
    try:
        _finish(cancel)
    finally:
        _busy.clear()


def _finish(cancel):
    global state, active_key, _typed_text, watchdog, hold_timer
    if watchdog:
        watchdog.cancel()
        watchdog = None
    with lock:
        if active_key is None or hold_timer is None:
            state = IDLE
            active_key = None
        else:
            state = WAITING                # 0.45 秒宽限期里用户已重新按住, 保留倒计时
    samples = recorder.take()
    duration, voiced = recorder.last_duration, recorder.last_voiced
    print(f"(录音 {duration:.1f}s, 有声 {voiced:.2f}s, 门限 {recorder.speech_gate_db():.0f}dB)")
    if voiced < MIN_VOICED_SECONDS:
        play_tones(TONE_CANCEL)
        undo_typed()
        print("(没听到声音, 取消。滴声之后再开口, 松开热键前说完)")
        return
    play_tones(TONE_FINISH)
    t0 = time.time()
    if AUTO_COMMIT:
        # 前面定稿的部分已经上屏, 这里只处理最后一段;
        # 尾段可能是自动定稿后剩下的纯静音/环境噪声, 直接送识别会被模型幻觉成短句
        tail_voiced = voiced_seconds(samples, SAMPLE_RATE, thresh_db=recorder.speech_gate_db())
        if len(samples) >= SAMPLE_RATE * 0.2 and tail_voiced >= TAIL_MIN_VOICED:
            committer.submit(samples, "尾段")
        elif len(samples) >= SAMPLE_RATE * 0.2:
            print(f"(尾段仅 {tail_voiced:.2f}s 人声, 视为静音跳过识别)")
        committer.wait_idle()
        if not committer.parts:
            play_tones(TONE_CANCEL)
            print("(没识别到内容: 请在滴声后再开始说话，松开前说完)")
            return
        _set_polish_anchor("".join(committer.parts))
        print(f"✓ 已上屏 ({committer.typed_chars} 字, 收尾 {time.time()-t0:.2f}s)")
        play_tones(TONE_DONE)
        return
    # 关了边说边定稿: 整段识别, 整段替换预览
    text = polish(punctuate(transcribe(samples)))
    if _ends_in_silence(samples) and len(text) > 2:
        text = _strip_tail_filler(text)
    print(f"  识别 ({time.time()-t0:.2f}s): {text}")
    if not text:
        play_tones(TONE_CANCEL)
        print("(没识别到内容: 请在滴声后再开始说话，松开前说完)")
        return
    if CLICK_BEFORE_TYPE:
        try:
            click_at_mouse()
        except Exception as e:
            print(f"(点击鼠标失败: {e})")
    with _io_lock:
        send_backspaces(len(_typed_text))
        _typed_text = ""
        type_text(text)
    _set_polish_anchor(text)
    print(f"✓ 已上屏 ({len(text)} 字, 收尾 {time.time()-t0:.2f}s)")
    play_tones(TONE_DONE)


def inject_right_tap():
    """把被吞掉的短按 → 还给系统(带 INJECTED 标记)"""
    _kbd_event(vk=VK_RIGHT, flags=KEYEVENTF_EXTENDEDKEY)
    time.sleep(0.015)
    _kbd_event(vk=VK_RIGHT, flags=KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)


# ================= 全局键盘钩子 =================
user32 = ctypes.windll.user32
user32.SetWindowsHookExW.restype = w.HANDLE
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, w.HINSTANCE, w.DWORD]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [w.HANDLE]
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
LLKHF_INJECTED = 0x10
LRESULT = ctypes.c_ssize_t
HC_ACTION = 0
_MODIFIER_VKS = frozenset((0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5))


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", PUL)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
WH_MOUSE_LL = 14
LLMHF_INJECTED = 0x01
_MOUSE_DOWN_MSGS = frozenset((0x0201, 0x0204, 0x0207, 0x020B))   # 左/右/中/X 键按下


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", w.POINT), ("mouseData", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", PUL)]


def _modifiers_pressed():
    for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            return True
    return False


def _handle_hotkey(is_down, key):
    global state, hold_timer, active_key
    if is_down:
        with lock:
            if state == IDLE:
                state = WAITING
            elif not (state == RECORDING and active_key is None):
                return                      # 正按着/正录着(含自动重复), 忽略
            # 另一种情况: 上一句刚松手还在收尾(state 还是 recording 但没有按住的键)
            # 连着说是常态 —— 照常计时, 等上一句上屏完再接着录
            active_key = key
        hold_timer = threading.Timer(HOLD_SECONDS, on_hold_timeout)
        hold_timer.start()
        _io_log("按下热键 → 开始计时")
    else:
        with lock:
            if active_key != key:
                return
            current = state
            if hold_timer:
                hold_timer.cancel()
                hold_timer = None
            if current == WAITING:
                state = IDLE
                active_key = None
            elif current == RECORDING:
                active_key = None           # 进入收尾; 再按住算下一句
            else:
                active_key = None
        if current == WAITING:
            if key == VK_RIGHT:
                inject_right_tap()
        elif current == RECORDING:
            recorder._live_off = True     # 一松手立刻停预览, 别再抢输入锁/打字
            _busy.set()
            threading.Timer(TAIL_GRACE_SECONDS, finish).start()   # 补录一小段, 话没说完也不丢


def cancel_recording():
    global state, watchdog, active_key, hold_timer
    with lock:
        if state != RECORDING:
            return False
        state = IDLE
        active_key = None
        if hold_timer:
            hold_timer.cancel()
            hold_timer = None
    if watchdog:
        watchdog.cancel()
        watchdog = None
    _busy.clear()
    committer.cancel_pending()       # 作废在途/排队的识别结果, 防止取消后仍上屏
    recorder.take()
    recorder._awaiting = False
    undo_typed()
    play_tones(TONE_CANCEL)
    print("✗ 已取消(Esc)")
    return True


def low_level_handler(nCode, wParam, lParam):
    if nCode < 0:
        return user32.CallNextHookEx(None, nCode, wParam, lParam)
    if nCode == HC_ACTION:
        try:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(kb.flags & LLKHF_INJECTED)
            vk = kb.vkCode
            # 长按触发键（空格 / ↓，不带修饰键）：短按松手时补发普通按键；按满阈值触发整段整理
            if not injected and wParam in (WM_KEYDOWN, WM_KEYUP) and vk in POLISH_HOLD_KEYS:
                if wParam == WM_KEYDOWN:
                    with lock:
                        held_vk = _hold_vk if _hold_down else None
                    if held_vk == vk:
                        return 1                # 长按自动重复：继续吞掉
                    if not _modifiers_pressed() and _handle_hold_down(vk):
                        return 1
                elif _handle_hold_up(vk):
                    return 1
            # Esc: 优先取消在途整理，其次取消录音
            if ALLOW_ESC_CANCEL and not injected and vk == VK_ESC and wParam == WM_KEYDOWN:
                if cancel_polish():
                    return 1
                if cancel_recording():
                    return 1
            # 任何其他物理键按下：光标/文本可能变了，旧的整段整理锚点作废
            if (not injected and wParam == WM_KEYDOWN
                    and vk not in _MODIFIER_VKS):
                _invalidate_polish_anchor()
            if not injected and vk == VK_RIGHT and wParam in (WM_KEYDOWN, WM_KEYUP):
                if wParam == WM_KEYDOWN:
                    if not _modifiers_pressed():
                        _handle_hotkey(True, vk)
                        return 1                # 吞掉触发键和它的自动重复
                else:
                    # keyup 只认内部 active_key: 录音中按过 Ctrl/Alt 也不能漏掉松手
                    with lock:
                        claimed = active_key == vk
                    if claimed:
                        _handle_hotkey(False, vk)
                        return 1
        except Exception as e:
            # 钩子回调异常绝不能吞键：放行给下一个钩子/目标窗口
            print(f"(键盘钩子异常，已放行: {type(e).__name__})")
    user32.CallNextHookEx(None, nCode, wParam, lParam)
    return 0                                    # 普通键显式放行，不把下游返回值传出去


def low_level_mouse_handler(nCode, wParam, lParam):
    """只观察、绝不拦截鼠标：用户点了一下（光标可能移走）就把整理锚点作废。"""
    if nCode == HC_ACTION and wParam in _MOUSE_DOWN_MSGS:
        try:
            ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if not (ms.flags & LLMHF_INJECTED):
                _invalidate_polish_anchor()
        except Exception as e:
            print(f"(鼠标钩子异常，已放行: {type(e).__name__})")
    return user32.CallNextHookEx(None, nCode, wParam, lParam)


# ================= 自检(不装钩子, 不抢焦点) =================
def _selftest(path=None):
    """把 wav 当成麦克风送进来的音频, 走完预览/分段定稿/收尾整条链路, 打字落到虚拟输入框。
    验的是逻辑, 不需要键盘和焦点。"""
    wav = path or f"{MODEL_DIR}/test_wavs/0.wav"
    import wave
    with wave.open(wav, "rb") as f:
        assert f.getframerate() == SAMPLE_RATE and f.getnchannels() == 1, "自检要 16k 单声道 wav"
        x = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    ref = polish(punctuate(transcribe(x)))   # 参考要走同一条加工链, 否则比的是两种文本形态
    print(f"自检音频 {wav}: {len(x)/SAMPLE_RATE:.1f}s\n  参考(整段直接识别): {ref!r}")

    tb = []

    def vt(s):
        tb.extend(list(s))

    def vb(n):
        del tb[max(0, len(tb) - n):]

    global type_text, send_backspaces, state, active_key
    type_text = lambda s: (_io_log(f"[虚拟] 打字 {len(s)} 字"), vt(s))
    send_backspaces = lambda n: (_io_log(f"[虚拟] 退格 {n} 个"), vb(n))
    state, active_key = RECORDING, VK_RIGHT
    recorder.begin(commit_enabled=True, since=time.time())
    n = int(np.ceil(len(x) / recorder.BLOCK))
    for i in range(n):                       # 按真实速度喂, 停顿检测才真实
        blk = x[i * recorder.BLOCK:(i + 1) * recorder.BLOCK]
        if len(blk) < recorder.BLOCK:
            blk = np.pad(blk, (0, recorder.BLOCK - len(blk)))
        recorder._on_block(blk)
        time.sleep(0.2)
    finish()
    got = "".join(tb)
    parts = "".join(committer.parts)          # 定稿真正上屏的文字
    ref = polish(punctuate(transcribe(x)))    # 参考走同一条加工链, 但一次喂整段
    stripped = lambda t: re.sub(r"[\s，。？！、；：,.?!;:]", "", t)

    def cer(a, b):                            # 编辑距离/参考长度(difflib 的 ratio 会被
        n, m = len(a), len(b)                 # 重复内容带偏, 别用)
        d = list(range(m + 1))
        for i in range(1, n + 1):
            prev, d[0] = d[0], i          # 每行第一个格子是 i (删 i 个字符)
            for j in range(1, m + 1):
                prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (a[i - 1] != b[j - 1]))
        return d[m] / max(1, m)

    dup = re.findall(r"[，。？！]{2,}", got)
    e = cer(stripped(got), stripped(parts))
    c = cer(stripped(got), stripped(ref))
    print(f"\n  虚拟输入框最终({len(got)}字): {got!r}")
    print(f"  定稿累计({len(parts)}字): {parts!r}")
    print(f"  整段直识别({len(ref)}字): {ref!r}")
    print(f"  ①打字守恒: 输入框 vs 定稿累计 差异 {e:.0f} 处")
    print(f"  ②内容 CER vs 整段直识别: {c:.3f}")
    print(f"  ③重复标点: {dup if dup else '无'}")
    ok = e == 0 and c <= 0.15 and not dup
    print("自检结果:", "OK" if ok else "FAIL")
    print("说明: ①=预览/定稿没有把字打重或漏撤;  ②=分段识别没丢内容(分段识别和整段识别本身略有差别)")

    # ---- 第二阶段: 话没说完就松手, 结尾正在说的那几个字不能丢 ----
    # 只喂 4.2 秒(说到句中)就 finish, 和"这段音频本身识别出来的字"比
    cut = x[:int(4.2 * SAMPLE_RATE)]
    tb2, state2 = [], state
    global_type, global_back = type_text, send_backspaces
    def _vt2(t):
        tb2.extend(list(t))

    def _vb2(n):
        del tb2[max(0, len(tb2) - n):]
    type_text = _vt2
    send_backspaces = _vb2
    committer.reset()
    with lock:
        state, active_key = RECORDING, VK_RIGHT
    recorder.begin(commit_enabled=True, since=time.time())
    for i in range(int(np.ceil(len(cut) / recorder.BLOCK))):
        blk = cut[i * recorder.BLOCK:(i + 1) * recorder.BLOCK]
        if len(blk) < recorder.BLOCK:
            blk = np.pad(blk, (0, recorder.BLOCK - len(blk)))
        recorder._on_block(blk)
        time.sleep(0.2)
    finish()                                  # 模拟松手: 里面会补录 TAIL_GRACE_SECONDS
    got2 = "".join(tb2)
    ref2 = polish(punctuate(transcribe(np.concatenate((cut, np.zeros(int(TAIL_GRACE_SECONDS * SAMPLE_RATE), dtype=np.float32))))))
    c2 = cer(stripped(got2), stripped(ref2))
    e2 = cer(got2, "".join(committer.parts))
    print(f"\n  [早松手] 输入框({len(got2)}字): {got2!r}")
    print(f"  [早松手] 参考: {ref2!r}")
    print(f"  ④早松手 CER: {c2:.3f}   ⑤打字守恒: {e2:.0f}")
    ok = ok and c2 <= 0.25 and e2 == 0
    print("最终自检结果:", "OK" if ok else "FAIL")
    type_text, send_backspaces, state = global_type, global_back, state2
    return 0 if ok else 1


# ================= 启动 =================
def main():
    print("=" * 60)
    print("语音输入已就绪  (停止: 双击桌面『语音输入-关闭』)")
    play_tones(TONE_READY)
    recorder.open_stream()                   # 麦克风常驻: 避开设备唤醒那几百毫秒, 也保住预滚
    _handler_ref = HOOKPROC(low_level_handler)
    globals()["_handler_ref"] = _handler_ref  # 钩子回调必须持有引用, 否则被 GC 掉会崩
    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, _handler_ref, None, 0)
    if not hook:
        print("键盘钩子安装失败!")
        sys.exit(1)
    _mouse_handler_ref = HOOKPROC(low_level_mouse_handler)
    globals()["_mouse_handler_ref"] = _mouse_handler_ref
    mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, _mouse_handler_ref, None, 0)
    if not mouse_hook:
        print(f"(鼠标钩子安装失败：点鼠标后长按 {POLISH_HOLD_LABEL} 整理的安全保护不可用)")
    print(f"  光标处实时预览={'开(定时 Paraformer)' if LIVE_TYPE else '关'} "
          f"| 边说边停顿定稿={'开' if AUTO_COMMIT else '关'} | 引擎=仅本机")
    print(f"  规则清理(口吃/重复/语气词)={'开' if RULE_CLEAN else '关'}")
    if POLISH_ENABLED:
        print(f"  长按 {POLISH_HOLD_LABEL} {POLISH_HOLD_SECONDS:.1f} 秒 → 整理上一条语音并替换 "
              f"({llm_polish.model_summary()}, Esc 取消)")
    else:
        print(f"  长按 {POLISH_HOLD_LABEL} 整理: 未配置模型(不影响按键正常输入)")
    print("  长按 → 键 1 秒 → 说话 → 松手上屏 | 录音/整理中按 Esc 取消")
    print("  说到一半停顿够久就先出那一段; 定稿只改不一致的尾巴(不整段重打)")
    print("=" * 60)
    msg = w.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
    except KeyboardInterrupt:
        pass
    finally:
        user32.UnhookWindowsHookEx(hook)
        if mouse_hook:
            user32.UnhookWindowsHookEx(mouse_hook)
        if recorder.stream is not None:
            try:
                recorder.stream.stop()
                recorder.stream.close()
            except Exception:
                pass
        print("已退出")


if __name__ == "__main__":
    if SELFTEST:
        i = sys.argv.index("--selftest")
        sys.exit(_selftest(sys.argv[i + 1]) if len(sys.argv) > i + 1 else _selftest())
    main()
