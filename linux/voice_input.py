#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
voice_input.py — Ubuntu (GNOME Wayland) 版语音输入（纯本机离线识别）

与 Windows 版同一套识别/分段/预览逻辑，平台相关部分替换为：
  - 音频采集：arecord 常驻子进程（16k 单声道 PCM）
  - 全局触发：GNOME 自定义快捷键调用 `voice_input.py --send toggle|cancel`
  - 文字上屏：GTK3 剪贴板 + org.gnome.Mutter.RemoteDesktop 注入 Ctrl+V / BackSpace

用法:
  python voice_input.py --daemon            后台守护进程（systemd 用户服务）
  python voice_input.py --send toggle       开始 / 停止（绑定 <Super><Alt>v）
  python voice_input.py --send cancel       取消本次录音（绑定 <Super><Alt>x）
  python voice_input.py --selftest [wav]    自检：虚拟打字目标跑完整链路
"""
import io
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import queue
import wave
from collections import deque

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(APP_DIR, "voice_input.log")
SELFTEST = "--selftest" in sys.argv
SEND_MODE = "--send" in sys.argv


def _socket_path():
    rid = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not os.path.isdir(rid):
        rid = "/tmp"
    return os.path.join(rid, "voice-input.sock")


def send_command(cmd):
    path = _socket_path()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(2.0)
    try:
        sock.connect(path)
        sock.sendall(cmd.encode("utf-8"))
        return True
    except Exception:
        return False
    finally:
        sock.close()


if SEND_MODE:
    idx = sys.argv.index("--send")
    command = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "toggle"
    if not send_command(command):
        try:
            subprocess.run(
                ["notify-send", "-t", "1800", "语音输入", "后台服务未运行：systemctl --user start voice-input"],
                timeout=2,
            )
        except Exception:
            pass
        sys.exit(1)
    sys.exit(0)

if not SELFTEST:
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

import numpy as np
import sherpa_onnx
from audio_enhance import enhance, split_for_asr, trim_tail, voiced_seconds
from hotwords import apply_hotwords
from numconv import to_arabic
from punct import add_punctuation

# ================= 配置 =================
SAMPLE_RATE = 16000
AUDIO_DEVICE = os.environ.get("VOICE_INPUT_AUDIO_DEVICE", "default")
ARECORD_BIN = shutil.which("arecord") or "arecord"
AUDIO_PLAYER = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")

LIVE_TYPE = True
LIVE_EVERY_BLOCKS = 2
LIVE_MIN_SECONDS = 0.8
LIVE_MIN_VOICED = 0.5
LIVE_PUNCTUATE = True
LIVE_PREVIEW_MAX_CHARS = 4000
PREVIEW_REVISE_TAIL = 6      # 预览只改末尾最多 6 个字: 防止"他/它"抖动把前面几十字整段退格重打

AUTO_COMMIT = True
COMMIT_GAP_SECONDS = 0.8
COMMIT_MIN_SEG_SECONDS = 3.0
COMMIT_MIN_VOICED = 0.8
ASR_CHUNK_SECONDS = 20.0
MAX_RECORD_SECONDS = 120.0
TAIL_GRACE_SECONDS = 0.45
MIN_VOICED_SECONDS = 0.5
TAIL_MIN_VOICED = 0.2
STARTUP_WARMUP_SECONDS = 2.0       # 声卡刚打开时的爆音/瞬态，直接忽略

ENHANCE_AUDIO = False
HOTWORD_FIX = True
ARABIC_NUMERALS = True
PUNCTUATE = True
MODEL_DIR = os.environ.get("VOICE_INPUT_ASR_MODEL") or os.path.join(
    APP_DIR, "models", "sherpa-onnx-paraformer-zh-small-2024-03-09"
)

TONE_VOLUME = 0.22
TONE_START = [(1200, 110)]
TONE_FINISH = [(1500, 70)]
TONE_DONE = [(900, 80)]
TONE_CANCEL = [(400, 110)]
TONE_READY = [(900, 80), (0, 50), (1300, 90)]

# ================= 识别模型 =================
print("加载语音识别模型 ...", flush=True)
_t0 = time.time()
recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
    paraformer=f"{MODEL_DIR}/model.int8.onnx",
    tokens=f"{MODEL_DIR}/tokens.txt",
    num_threads=4,
    sample_rate=SAMPLE_RATE,
    feature_dim=80,
)
print(f"模型就绪 ({time.time()-_t0:.1f}s)", flush=True)


def _local_asr(x):
    st = recognizer.create_stream()
    st.accept_waveform(SAMPLE_RATE, x)
    recognizer.decode_stream(st)
    return st.result.text.strip()


_HAS_PUNCT = re.compile(r"[，。？！、；：,.?!;:]")
_FILLER_TAIL = re.compile(r"[，,、]?\s*[嗯呃哦唔哈呐]{1,2}[。，,、.!?？~]*\s*$")


def punctuate(text):
    if not PUNCTUATE or not text or _HAS_PUNCT.search(text):
        return text
    try:
        return add_punctuation(text)
    except Exception as e:
        print(f"(加标点失败: {type(e).__name__})")
        return text


def polish(text):
    if not text:
        return text
    if HOTWORD_FIX:
        text, _ = apply_hotwords(text)
    if ARABIC_NUMERALS:
        text, _ = to_arabic(text)
    return text


def transcribe(samples):
    if len(samples) == 0:
        return ""
    samples = trim_tail(samples, SAMPLE_RATE, floor_db=recorder.speech_gate_db())
    if ENHANCE_AUDIO:
        samples = enhance(samples, SAMPLE_RATE)
    segs = split_for_asr(samples, SAMPLE_RATE, ASR_CHUNK_SECONDS)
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
    if not text and len(segs) > 1:
        try:
            text = _local_asr(samples)
        except Exception:
            text = ""
    return text


def _ends_in_silence(audio, look=0.4):
    n = int(look * SAMPLE_RATE)
    if len(audio) < n * 2:
        return False
    tail = audio[-n:]
    return 20 * np.log10(float(np.sqrt((tail ** 2).mean())) + 1e-10) < recorder.speech_gate_db()


def _strip_tail_filler(text):
    cut = _FILLER_TAIL.sub("", text).strip("。，,、.!?？ ")
    if not cut or cut == text:
        return text
    return cut + ("。" if text[-1] in "。！？!?" else "")


# ================= 音效 =================
def _tone_wav(steps, volume=TONE_VOLUME):
    parts = []
    for freq, dur in steps:
        n = int(SAMPLE_RATE * dur / 1000)
        if freq > 0:
            t = np.linspace(0, dur / 1000, n, False)
            parts.append((np.sin(2 * np.pi * freq * t) * volume).astype(np.float32))
        else:
            parts.append(np.zeros(n, dtype=np.float32))
    pcm = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm)
    return buf.getvalue()


def play_tones(steps, volume=TONE_VOLUME):
    if not AUDIO_PLAYER or SELFTEST:
        return

    def _play():
        path = None
        try:
            fd, path = tempfile.mkstemp(prefix="voice-tone-", suffix=".wav")
            os.write(fd, _tone_wav(steps, volume))
            os.close(fd)
            subprocess.run(
                [AUDIO_PLAYER, path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
        except Exception:
            pass
        finally:
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass

    threading.Thread(target=_play, daemon=True).start()


# ================= 桌面注入 (GTK 剪贴板 + Mutter RemoteDesktop) =================
XK_Control_L = 0xFFE3
XK_BackSpace = 0xFF08
XK_v = 0x76

_main_queue = queue.Queue()
injector = None


def run_in_main(fn, timeout=15.0):
    """把必须在 GTK 主线程执行的动作投递到主循环并等结果。"""
    done = threading.Event()
    box = {}

    def job():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e
        finally:
            done.set()

    _main_queue.put(job)
    if not done.wait(timeout):
        raise TimeoutError("main loop busy")
    if "error" in box:
        raise box["error"]
    return box.get("value")


class LinuxInjector:
    """通过 org.gnome.Mutter.RemoteDesktop 注入键盘和管理剪贴板（无需焦点/GTK 窗口）。"""

    DEST = "org.gnome.Mutter.RemoteDesktop"
    ROOT = "/org/gnome/Mutter/RemoteDesktop"
    RD_IFACE = "org.gnome.Mutter.RemoteDesktop"
    IFACE = "org.gnome.Mutter.RemoteDesktop.Session"
    MIME_TYPES = ["text/plain;charset=utf-8", "text/plain", "UTF8_STRING"]

    def __init__(self):
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        self.Gio = Gio
        self.GLib = GLib
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session_path = None
        self._sub_id = None
        self._clip_text = ""
        self._start_session()

    def _call(self, method, params=None, timeout=5000):
        return self.conn.call_sync(
            self.DEST, self.session_path, self.IFACE, method, params,
            None, self.Gio.DBusCallFlags.NONE, timeout, None,
        )

    def _call_fd(self, method, params=None, timeout=5000):
        return self.conn.call_with_unix_fd_list_sync(
            self.DEST, self.session_path, self.IFACE, method, params,
            None, self.Gio.DBusCallFlags.NONE, timeout, None, None,
        )

    def _start_session(self):
        self.session_path = None
        try:
            res = self.conn.call_sync(
                self.DEST, self.ROOT, self.RD_IFACE, "CreateSession",
                None, None, self.Gio.DBusCallFlags.NONE, 5000, None,
            )
            self.session_path = res.unpack()[0]
            self._call("Start")
            # 启用剪贴板（不传 mime-types 表示先不抢占，等 paste_text 时 SetSelection）
            self._call("EnableClipboard", self.GLib.Variant("(a{sv})", ({},)))
            self._sub_id = self.conn.signal_subscribe(
                self.DEST, self.IFACE, "SelectionTransfer", self.session_path,
                None, self.Gio.DBusSignalFlags.NONE, self._on_selection_transfer,
            )
            print(f"(RemoteDesktop 会话已启动: {self.session_path})", flush=True)
        except Exception as e:
            self.session_path = None
            print(f"(RemoteDesktop 会话启动失败: {type(e).__name__}: {e})", flush=True)

    def _on_selection_transfer(self, connection, sender, object_path, iface, signal, params):
        serial = None
        try:
            _mime, serial = params.unpack()
            variant, fd_list = self._call_fd("SelectionWrite", self.GLib.Variant("(u)", (serial,)))
            fd = fd_list.get(variant.unpack()[0])
            data = self._clip_text.encode("utf-8")
            while data:
                n = os.write(fd, data)
                if n <= 0:
                    break
                data = data[n:]
            os.close(fd)
            self._call("SelectionWriteDone", self.GLib.Variant("(ub)", (serial, True)))
        except Exception as e:
            print(f"(剪贴板传输失败: {type(e).__name__}: {e})", flush=True)
            if serial is not None:
                try:
                    self._call("SelectionWriteDone", self.GLib.Variant("(ub)", (serial, False)))
                except Exception:
                    pass

    def _ensure(self):
        if self.session_path is None:
            self._start_session()
        if self.session_path is None:
            raise RuntimeError("RemoteDesktop session unavailable")

    def pump(self, seconds):
        ctx = self.GLib.MainContext.default()
        end = time.time() + seconds
        while True:
            while ctx.pending():
                ctx.iteration(False)
            if time.time() >= end:
                break
            time.sleep(0.002)

    def pump_once(self):
        ctx = self.GLib.MainContext.default()
        while ctx.pending():
            ctx.iteration(False)

    def _keys(self, seq, gap=0.004):
        self._ensure()
        for ks, down in seq:
            self._call("NotifyKeyboardKeysym", self.GLib.Variant("(ub)", (int(ks), bool(down))))
            self.pump(gap)

    def paste_text(self, text):
        if not text:
            return
        self._clip_text = text
        try:
            self._ensure()
            self._call(
                "SetSelection",
                self.GLib.Variant("(a{sv})", ({"mime-types": self.GLib.Variant("as", self.MIME_TYPES)},)),
            )
            self._keys([
                (XK_Control_L, True), (XK_v, True), (XK_v, False), (XK_Control_L, False)
            ])
        except Exception as e:
            print(f"(粘贴失败, 重建会话: {e})", flush=True)
            self._start_session()
            self._ensure()
            self._call(
                "SetSelection",
                self.GLib.Variant("(a{sv})", ({"mime-types": self.GLib.Variant("as", self.MIME_TYPES)},)),
            )
            self._keys([
                (XK_Control_L, True), (XK_v, True), (XK_v, False), (XK_Control_L, False)
            ])
        # 目标应用粘贴时会触发 SelectionTransfer，这里泵事件把文字写进管道
        self.pump(0.2)

    def backspaces(self, n):
        if n <= 0:
            return
        try:
            self._ensure()
            for i in range(n):
                self._keys([(XK_BackSpace, True), (XK_BackSpace, False)], gap=0.002)
                if i % 8 == 7:
                    self.pump_once()
                    time.sleep(0.002)
        except Exception as e:
            print(f"(退格失败, 重建会话: {e})", flush=True)
            self._start_session()
        self.pump(0.03)


# ================= 打字/退格 =================
_T0 = time.time()


def _io_log(what):
    th = threading.current_thread().name.split("-")[-1] if "-" in threading.current_thread().name else ""
    print(f"  [io +{time.time()-_T0:6.2f}s{th}] {what}  state={state} "
          f"预览={len(_typed_text)}字 定稿={committer.typed_chars}字", flush=True)


def type_text(text):
    _io_log(f"粘贴 {len(text)} 字: {text[:10]!r}…")
    if injector is not None:
        run_in_main(lambda: injector.paste_text(text))


def send_backspaces(n):
    _io_log(f"退格 {n} 个")
    if injector is not None and n > 0:
        run_in_main(lambda: injector.backspaces(n))


# ================= 状态机 =================
IDLE, WAITING, RECORDING = "idle", "waiting", "recording"
state = IDLE
_typed_text = ""
_io_lock = threading.RLock()
lock = threading.RLock()
_busy = threading.Event()
watchdog = None
_tail_timer = None
_running = True


def undo_typed():
    global _typed_text
    end_awaiting_commit()
    with _io_lock:
        n = min(len(_typed_text) + committer.typed_chars, 4000)
        _typed_text = ""
        committer.reset()
        if n:
            send_backspaces(n)


def _commit_replace(final):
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


# ================= 定稿线程 =================
class Committer:
    def __init__(self):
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
                if session != self.session:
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
                          f"(识别+改字 {time.time()-t0:.2f}s, 撤 {back} 补 {added}, 共 {self.typed_chars} 字)",
                          flush=True)
                    print(f"     {text}", flush=True)
                elif os.environ.get("VOICE_DEBUG"):
                    print(f"  {tag}: (空)", flush=True)
            except Exception as e:
                print(f"  分段识别失败: {type(e).__name__}: {e}", flush=True)
            finally:
                self.q.task_done()
                if self.q.unfinished_tasks == 0:
                    recorder._awaiting = False
                    end_awaiting_commit()


# ================= 录音器 (arecord 常驻) =================
def ensure_mic_gain():
    """部分 Realtek ALC274 声卡默认增益拉满会削顶；先校验控件名再校正到安全值（控件名不匹配的声卡自动跳过）。"""
    if os.environ.get("VOICE_INPUT_SET_GAIN", "1") == "0":
        return
    amixer = shutil.which("amixer")
    if not amixer:
        return
    card = os.environ.get("VOICE_INPUT_MIC_CARD", "1")
    cap_id = os.environ.get("VOICE_INPUT_MIC_CAPTURE_NUMID", "6")
    boost_id = os.environ.get("VOICE_INPUT_MIC_BOOST_NUMID", "8")
    cap_val = os.environ.get("VOICE_INPUT_MIC_CAPTURE", "38")
    boost_val = os.environ.get("VOICE_INPUT_MIC_BOOST", "0")

    def cget(numid):
        try:
            r = subprocess.run([amixer, "-c", card, "cget", f"numid={numid},iface=MIXER"],
                               capture_output=True, text=True, timeout=2)
            return r.stdout if r.returncode == 0 else ""
        except Exception:
            return ""

    def cset(numid, val):
        try:
            subprocess.run([amixer, "-c", card, "cset", f"numid={numid},iface=MIXER", val],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        except Exception:
            pass

    if "Capture Volume" in cget(cap_id):
        cset(cap_id, cap_val)
    if "Internal Mic Boost" in cget(boost_id):
        cset(boost_id, boost_val)


class ArecordStream:
    def __init__(self, device, on_chunk):
        self._stop = False
        self._proc = subprocess.Popen(
            [ARECORD_BIN, "-q", "-D", device, "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1", "-t", "raw"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self._thread = threading.Thread(target=self._run, args=(on_chunk,), daemon=True)
        self._thread.start()

    def _run(self, on_chunk):
        buf = b""
        try:
            while not self._stop:
                data = self._proc.stdout.read(4096)
                if not data:
                    break
                buf += data
                while len(buf) >= 2048:
                    chunk, buf = buf[:2048], buf[2048:]
                    on_chunk(np.frombuffer(chunk, dtype="<i2").copy())
        except Exception:
            pass

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def close(self):
        self._stop = True
        try:
            self._proc.terminate()
        except Exception:
            pass
        try:
            self._proc.wait(timeout=1)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        try:
            if self._proc.stdout:
                self._proc.stdout.close()
        except Exception:
            pass


class Recorder:
    BLOCK = int(SAMPLE_RATE * 0.2)
    PREROLL = 12
    SILENCE_DB = -38.0

    def __init__(self, on_partial=None, on_segment=None):
        self._on_partial = on_partial
        self._on_segment = on_segment
        self._raw = []
        self._rlock = threading.Lock()
        self._left = np.empty(0, dtype=np.float32)
        self._pre = deque(maxlen=self.PREROLL)
        self._pre_ts = deque(maxlen=self.PREROLL)
        self._amb = deque(maxlen=150)
        self._amb_skip_until = 0.0
        self._warm_until = 0.0
        self._cap = []
        self._capturing = False
        self._live_text = ""
        self._live_n = 0
        self._live_thread = None
        self._live_dirty = False
        self._awaiting = False
        self._live_off = False
        self._gen = 0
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

    def open_stream(self):
        if self.stream is not None:
            return

        def cb(block):
            with self._rlock:
                self._raw.append(np.asarray(block, dtype=np.int16).copy())

        try:
            ensure_mic_gain()
            self.stream = ArecordStream(AUDIO_DEVICE, cb)
            self._last_block = time.time()
            self._warm_until = time.time() + STARTUP_WARMUP_SECONDS
            if not self._pumper_on:
                self._pumper_on = True
                threading.Thread(target=self._pump, daemon=True).start()
            print(f"(麦克风已打开: {AUDIO_DEVICE})", flush=True)
        except Exception as e:
            print(f"(麦克风打开失败: {e})", flush=True)
            self.stream = None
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
            if len(blocks) > 160:
                print(f"(!) 麦克风积压 {len(blocks)*2048/SAMPLE_RATE:.1f}s 音频, 丢掉老的", flush=True)
                blocks = blocks[-160:]
            self._last_block = time.time()
            self._left = np.concatenate((self._left, np.concatenate(blocks).astype(np.float32).reshape(-1) / 32768.0))
            while len(self._left) >= self.BLOCK:
                blk, self._left = self._left[:self.BLOCK], self._left[self.BLOCK:]
                self._on_block(blk)

    def _watch_device(self):
        while True:
            time.sleep(5.0)
            if self.stream is None:
                print("(!) 麦克风未打开, 重试 ...", flush=True)
                self.open_stream()
            elif (not self.stream.alive()) or time.time() - self._last_block > 8.0:
                print("(!) 麦克风断开/8 秒无数据, 重开 ...", flush=True)
                try:
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
                self.open_stream()

    def _block_db(self, block):
        return 20 * np.log10(float(np.sqrt((block ** 2).mean())) + 1e-10)

    def _on_block(self, block):
        now = time.time()
        if now < self._warm_until:
            return
        self._pre.append(block)
        self._pre_ts.append(now - 0.2)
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
                self._live_dirty = True

    def ambient_p99(self):
        if len(self._amb) < 10:
            return None
        a = np.array(self._amb, dtype=np.float32)
        p50 = float(np.percentile(a, 50))
        clean = a[a <= p50 + 12.0]
        if len(clean) < 5:
            clean = a
        return float(np.percentile(clean, 99))

    def speech_gate_db(self):
        p = self.ambient_p99()
        return self.SILENCE_DB if p is None else max(-50.0, min(-34.0, p))

    def pause_gate_db(self):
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

    def _maybe_commit(self, block):
        seg = self._seg
        if not seg:
            return
        if self._block_db(block) > self.pause_gate_db():
            if len(seg) * 0.2 >= ASR_CHUNK_SECONDS:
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
        if len(seg) * 0.2 < COMMIT_MIN_SEG_SECONDS:
            return
        keep = seg
        self._seg = []
        if voiced_seconds(np.concatenate(keep), SAMPLE_RATE,
                          thresh_db=self.speech_gate_db()) < COMMIT_MIN_VOICED:
            self._seg = seg
            return
        self._submit(keep, "定稿")

    def _submit(self, blocks, tag):
        if self._on_segment is None:
            return
        self._live_text = ""
        self._seg_voiced = 0.0
        self._awaiting = True
        self._live_dirty = False
        self._gen += 1
        begin_awaiting_commit()
        try:
            self._on_segment(np.concatenate(blocks), tag)
        except Exception as e:
            print(f"(分段提交失败: {e})", flush=True)

    def _live_decode(self):
        while True:
            time.sleep(0.05)
            if not self._capturing or not self._live_dirty or self._awaiting or self._live_off:
                continue
            self._live_dirty = False
            gen = self._gen
            seg = list(self._seg)
            if len(seg) * 0.2 < LIVE_MIN_SECONDS or self._seg_voiced < LIVE_MIN_VOICED:
                continue
            try:
                text = transcribe(np.concatenate(seg))
                text = polish(punctuate(text)) if LIVE_PUNCTUATE else polish(text)
            except Exception:
                continue
            if not self._capturing or self._awaiting or self._live_off or gen != self._gen:
                continue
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
    global _typed_text
    with _io_lock:
        if state != RECORDING:
            return
        if recorder._live_off:
            return
        if _awaiting_commit:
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


# ================= 触发 / 状态流程 =================
def _start_recording():
    global state, _typed_text, watchdog
    deadline = time.time() + 20.0
    while _busy.is_set() and time.time() < deadline:
        with lock:
            if state != WAITING:
                return
        time.sleep(0.03)
    with lock:
        if state != WAITING or _busy.is_set():
            if state == WAITING:
                state = IDLE
            print("(上一句迟迟没上屏完, 这次触发作废)", flush=True)
            return
        state = RECORDING
    watchdog = threading.Timer(MAX_RECORD_SECONDS, _auto_finish)
    watchdog.daemon = True
    watchdog.start()
    play_tones(TONE_START)
    tone_sec = sum(d for _, d in TONE_START) / 1000.0
    tone_end = time.time() + tone_sec
    recorder.skip_ambient_until(tone_end)
    time.sleep(tone_sec + 0.02)
    recorder.begin(commit_enabled=AUTO_COMMIT, since=tone_end)
    committer.reset()
    end_awaiting_commit()
    _typed_text = ""
    print("● 录音中（再按 Super+Alt+V 停止，Super+Alt+X 取消）", flush=True)


def _auto_finish():
    print("(说太久了, 自动收尾)", flush=True)
    finish()


def trigger_toggle():
    global state, _tail_timer
    with lock:
        if state == RECORDING:
            state = IDLE
            recorder._live_off = True
            _busy.set()
            t = threading.Timer(TAIL_GRACE_SECONDS, finish)
            t.daemon = True
            _tail_timer = t
            t.start()
            print("(停止录音, 补录收尾...)", flush=True)
            return
        if state == IDLE and not _busy.is_set():
            state = WAITING
        else:
            print("(上一句还在收尾, 稍后再按)", flush=True)
            return
    threading.Thread(target=_start_recording, daemon=True).start()


def finish(cancel=False):
    _busy.set()
    recorder._live_off = True
    recorder.skip_ambient_until(time.time() + 1.5)
    try:
        _finish(cancel)
    finally:
        _busy.clear()


def _finish(cancel):
    global state, _typed_text, watchdog, _tail_timer
    if watchdog:
        watchdog.cancel()
        watchdog = None
    _tail_timer = None
    with lock:
        state = IDLE
    samples = recorder.take()
    duration, voiced = recorder.last_duration, recorder.last_voiced
    print(f"(录音 {duration:.1f}s, 有声 {voiced:.2f}s, 门限 {recorder.speech_gate_db():.0f}dB)", flush=True)
    if voiced < MIN_VOICED_SECONDS:
        play_tones(TONE_CANCEL)
        undo_typed()
        print("(没听到声音, 取消。滴声之后再开口, 说完按 Super+Alt+V 结束)", flush=True)
        return
    play_tones(TONE_FINISH)
    t0 = time.time()
    if AUTO_COMMIT:
        tail_voiced = voiced_seconds(samples, SAMPLE_RATE, thresh_db=recorder.speech_gate_db())
        if len(samples) >= SAMPLE_RATE * 0.2 and tail_voiced >= TAIL_MIN_VOICED:
            committer.submit(samples, "尾段")
        elif len(samples) >= SAMPLE_RATE * 0.2:
            print(f"(尾段仅 {tail_voiced:.2f}s 人声, 视为静音跳过识别)", flush=True)
        committer.wait_idle()
        if not committer.parts:
            play_tones(TONE_CANCEL)
            print("(没识别到内容: 请在滴声后再开始说话)", flush=True)
            return
        print(f"✓ 已上屏 ({committer.typed_chars} 字, 收尾 {time.time()-t0:.2f}s)", flush=True)
        play_tones(TONE_DONE)
        return
    text = polish(punctuate(transcribe(samples)))
    if _ends_in_silence(samples) and len(text) > 2:
        text = _strip_tail_filler(text)
    print(f"  识别 ({time.time()-t0:.2f}s): {text}", flush=True)
    if not text:
        play_tones(TONE_CANCEL)
        print("(没识别到内容: 请在滴声后再开始说话)", flush=True)
        return
    with _io_lock:
        send_backspaces(len(_typed_text))
        _typed_text = ""
        type_text(text)
    print(f"✓ 已上屏 ({len(text)} 字, 收尾 {time.time()-t0:.2f}s)", flush=True)
    play_tones(TONE_DONE)


def cancel_recording():
    global state, watchdog, _tail_timer
    with lock:
        if state != RECORDING:
            return False
        state = IDLE
    if watchdog:
        watchdog.cancel()
        watchdog = None
    if _tail_timer:
        _tail_timer.cancel()
        _tail_timer = None
    _busy.clear()
    committer.cancel_pending()
    recorder.take()
    recorder._awaiting = False
    undo_typed()
    play_tones(TONE_CANCEL)
    print("✗ 已取消", flush=True)
    return True


# ================= 自检(虚拟打字目标) =================
def _selftest(path=None):
    wav_path = path or f"{MODEL_DIR}/test_wavs/0.wav"
    with wave.open(wav_path, "rb") as f:
        assert f.getframerate() == SAMPLE_RATE and f.getnchannels() == 1, "自检要 16k 单声道 wav"
        x = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    ref = polish(punctuate(transcribe(x)))
    print(f"自检音频 {wav_path}: {len(x)/SAMPLE_RATE:.1f}s\n  参考(整段直接识别): {ref!r}")

    tb = []

    def vt(s):
        tb.extend(list(s))

    def vb(n):
        del tb[max(0, len(tb) - n):]

    global type_text, send_backspaces, state
    orig_type, orig_back = type_text, send_backspaces
    type_text = lambda s: (_io_log(f"[虚拟] 打字 {len(s)} 字"), vt(s))
    send_backspaces = lambda n: (_io_log(f"[虚拟] 退格 {n} 个"), vb(n))
    state = RECORDING
    recorder.begin(commit_enabled=True, since=time.time())
    n = int(np.ceil(len(x) / recorder.BLOCK))
    for i in range(n):
        blk = x[i * recorder.BLOCK:(i + 1) * recorder.BLOCK]
        if len(blk) < recorder.BLOCK:
            blk = np.pad(blk, (0, recorder.BLOCK - len(blk)))
        recorder._on_block(blk)
        time.sleep(0.01)
    finish()
    got = "".join(tb)
    parts = "".join(committer.parts)
    ref = polish(punctuate(transcribe(x)))
    stripped = lambda t: re.sub(r"[\s，。？！、；：,.?!;:]", "", t)

    def cer(a, b):
        n, m = len(a), len(b)
        d = list(range(m + 1))
        for i in range(1, n + 1):
            prev, d[0] = d[0], i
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

    cut = x[:int(4.2 * SAMPLE_RATE)]
    tb2 = []

    def _vt2(t):
        tb2.extend(list(t))

    def _vb2(n):
        del tb2[max(0, len(tb2) - n):]

    type_text = _vt2
    send_backspaces = _vb2
    committer.reset()
    state = RECORDING
    recorder.begin(commit_enabled=True, since=time.time())
    for i in range(int(np.ceil(len(cut) / recorder.BLOCK))):
        blk = cut[i * recorder.BLOCK:(i + 1) * recorder.BLOCK]
        if len(blk) < recorder.BLOCK:
            blk = np.pad(blk, (0, recorder.BLOCK - len(blk)))
        recorder._on_block(blk)
        time.sleep(0.01)
    finish()
    got2 = "".join(tb2)
    ref2 = polish(punctuate(transcribe(np.concatenate((cut, np.zeros(int(TAIL_GRACE_SECONDS * SAMPLE_RATE), dtype=np.float32))))))
    c2 = cer(stripped(got2), stripped(ref2))
    e2 = cer(got2, "".join(committer.parts))
    print(f"\n  [早松手] 输入框({len(got2)}字): {got2!r}")
    print(f"  [早松手] 参考: {ref2!r}")
    print(f"  ④早松手 CER: {c2:.3f}   ⑤打字守恒: {e2:.0f}")
    ok = ok and c2 <= 0.25 and e2 == 0
    print("最终自检结果:", "OK" if ok else "FAIL")
    type_text, send_backspaces = orig_type, orig_back
    return 0 if ok else 1


# ================= 启动 =================
def _on_signal(signum, frame):
    global _running
    _running = False


def main():
    global injector, _running
    sock_path = _socket_path()
    if os.path.exists(sock_path):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.5)
        try:
            probe.connect(sock_path)
            probe.close()
            print("(语音输入已在运行)", flush=True)
            return
        except Exception:
            probe.close()
            try:
                os.unlink(sock_path)
            except OSError:
                pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    os.chmod(sock_path, 0o600)
    server.listen(8)
    server.settimeout(0.5)

    try:
        injector = LinuxInjector()
    except Exception as e:
        print(f"桌面注入初始化失败: {type(e).__name__}: {e}", flush=True)
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        sys.exit(1)

    def accept_loop():
        while _running:
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = conn.recv(64).decode("utf-8", errors="ignore").strip()
                if data == "toggle":
                    trigger_toggle()
                elif data == "cancel":
                    cancel_recording()
            except Exception as e:
                print(f"(指令处理失败: {type(e).__name__}: {e})", flush=True)
            finally:
                conn.close()

    threading.Thread(target=accept_loop, daemon=True).start()
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    print("=" * 60, flush=True)
    print("语音输入已就绪（Ubuntu/GNOME Wayland · 纯本机离线 Paraformer）", flush=True)
    print("  Super+Alt+V: 开始 / 停止录音   Super+Alt+X: 取消本次录音", flush=True)
    print("  状态: 再按一次停止；停顿 0.8s 自动定稿当前段；光标处实时预览", flush=True)
    print("=" * 60, flush=True)
    play_tones(TONE_READY)
    recorder.skip_ambient_until(time.time() + STARTUP_WARMUP_SECONDS)
    recorder.open_stream()

    try:
        while _running:
            injector.pump_once()
            try:
                while True:
                    job = _main_queue.get_nowait()
                    job()
            except queue.Empty:
                pass
            time.sleep(0.004)
    finally:
        try:
            server.close()
        except Exception:
            pass
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        if recorder.stream is not None:
            try:
                recorder.stream.close()
            except Exception:
                pass
        if injector is not None:
            try:
                injector.close()
            except Exception:
                pass
        print("已退出", flush=True)


if __name__ == "__main__":
    if SELFTEST:
        i = sys.argv.index("--selftest")
        sys.exit(_selftest(sys.argv[i + 1]) if len(sys.argv) > i + 1 else _selftest())
    main()
