# windows-voice-input

English | [简体中文](README.zh-CN.md)

A local, offline voice input tool for **Windows** and **Ubuntu (GNOME Wayland)**: Windows uses **hold `→` (Right Arrow) for 1 second → speak → release to type**; Ubuntu uses the `Super+Alt+V` toggle shortcut. Real-time preview is typed at the cursor, and a long dictation is finalized within about 1 second after you finish.

Speech recognition runs locally on CPU with sherpa-onnx; no network access, no API key, and no audio upload are needed. Speech disfluencies (stutters, duplicated words, filler sounds) are cleaned by conservative local rules. On Windows, an **optional** long-press `Space` or `↓` polish feature is available when you configure an OpenAI-compatible chat endpoint; it is disabled by default and never touches the network unless configured and triggered.

- Installation guide (Chinese): [docs/安装说明.md](docs/安装说明.md)
- Troubleshooting (Chinese): [docs/故障排查.md](docs/故障排查.md)
- Ubuntu / Linux port (GNOME Wayland): [linux/README.md](linux/README.md)

---

## Quick start

```powershell
git clone <this-repository-url>
cd windows-voice-input
powershell -ExecutionPolicy Bypass -File install.ps1
```

`install.ps1` creates a venv, installs the dependencies, downloads the two default models into `models/`, and creates three desktop shortcuts: **语音输入-启动** (start), **语音输入-关闭** (stop), and **筛选键-关闭** (turn Windows Filter Keys off with one click).

### Ubuntu (GNOME Wayland)

```bash
git clone <this-repository-url>
cd windows-voice-input
bash linux/install_linux.sh
```

The installer sets up a venv, installs the dependencies, downloads the same two models, installs a systemd user service, registers the `Super+Alt+V` (start/stop) and `Super+Alt+X` (cancel) shortcuts, and starts the daemon. No root required. See [linux/README.md](linux/README.md) for details and Wayland notes.

## Usage

| Action | Result |
|---|---|
| Hold `→` for 1 second → speak → release | Transcribe and type into the focused input box |
| Press `Esc` while recording | Cancel recording and remove the preview text |
| Pause while speaking (≥0.8 s) | That segment is recognized and committed immediately (for segments ≥3 s; continuous speech is split every 20 s) |
| Hold `Space` **or** `↓` for 0.8 s right after dictating (Windows, optional) | Send the just-typed dictation to the configured chat endpoint to trim/polish, then replace it in place; press `Esc` while polishing to cancel. Disabled when no endpoint is configured, and those keys are untouched unless a fresh dictation anchor is active |
| Short tap `→`, `Space`, `↓`, `Ctrl+→`, etc. | Passed through normally — normal typing/navigation is unaffected |
| Right `Shift` | Normal Shift key; no special action |

Live preview is typed directly at the cursor every 0.4 s. The text is finalized with a minimal-diff update (only the mismatching tail is replaced).

## How it works

- **100% local ASR**: Paraformer int8 model on CPU. In local tests, 15 s of audio takes ~0.17 s and 50 s takes ~0.59 s.
- **Incremental preview**: Every 0.4 s the current segment is re-decoded and only the changed tail is retyped.
- **Pause-based commit**: 0.8 s of silence with a ≥3 s segment commits that segment immediately.
- **Silent-tail guard**: a trailing segment with less than 0.2 s of voiced audio is skipped instead of sent to ASR, preventing hallucinated short phrases after a pause auto-commit.
- **Safe keyboard hook**: Only the trigger `→` key, `Esc`, and (right after dictation) a long-held `Space` or `↓` are consumed; every other physical key is explicitly passed through (`return 0`), and hook errors also fall through. A mouse hook only observes clicks to invalidate the polish anchor; it never blocks input.
- **Paced synthetic input**: Characters are injected one key event at a time (2 ms between characters, 1 ms for Backspace) to avoid overwhelming IMEs/Electron inputs.
- **Conservative rule cleanup**: `text_clean.py` removes adjacent stutters and duplicated short phrases (e.g. `阅读习习惯` → `阅读习惯`, `这个这个方案` → `这个方案`), strips standalone filler sounds, and protects legitimate reduplication (`看看`, `高高兴兴`, `考虑考虑`, `一步一步`), cross-word overlaps (`今天天气`, `中文文件`), and fixed phrases.
- **Chinese post-processing**: optional personal hotword replacement, rule cleanup, and Chinese-numeral-to-Arabic conversion (e.g. `幺七零g x` → `170g x`; `有一点慢` stays unchanged while `一点钟` → `1点钟`).
- **Optional whole-utterance polish (Windows, off unless configured)**: holding `Space` or `↓` for 0.8 s after a dictation replaces the just-typed text with a faithful light cleanup from an OpenAI-compatible chat endpoint. Only the current utterance is sent (no prior conversation/document context); the prompt requires preserving every informative clause, numbers, English terms, and all details, and forbids summarizing or guessing. The request uses `temperature=0`; length and character-bigram overlap checks reject outputs that drop clauses or add content, optionally retrying a fallback model. Replacement is aborted on failure, timeout, typing, mouse click, or window switch, leaving the original text intact.

## Performance (measured on CPU)

Test machine: 11th Gen Intel Core i7-1195G7 (4 cores / 8 threads, 2.90 GHz), 16 GB RAM (15.8 GB usable), Windows 11 (build 26300), CPU-only (no GPU), Python 3.13. Numbers come from the 50 s `selftest.wav` (Chinese/English dictation) and recent live sessions.

| Metric | Result |
|---|---|
| Release key → complete final text | **~0.5–0.6 s** (measured **0.55 s** for a 19.4 s dictation: 0.45 s tail capture + 0.10 s decode/diff typing; 50 s tail finalize 0.15 s + 0.45 s capture ≈ 0.60 s) |
| Pause auto-commit (while holding the key) | 0.8 s silence trigger + **0.08–0.15 s** processing (50 s self-test commits: 0.03–0.13 s) |
| Pure local ASR (Paraformer-small int8, 4 threads) | 15 s audio: **0.17 s**; 50 s audio: **0.59 s** |
| Punctuation model | ~0.01–0.02 s once warm; ~0.26 s on first call (lazy model load) |
| Numeral / hotword post-processing | ~0.002 s |
| Live preview refresh | every 0.4 s |
| Runtime memory (live Python process) | **~296 MB working set, ~327 MB peak, ~498 MB private bytes** after use; venv launcher ~6 MB |
| Disk (default models) | ~150 MB total |

Numbers are machine-dependent; slower CPUs mainly increase preview refresh and pause-commit processing time.

## Default models and download URLs

| Purpose | Model | Language | Download URL |
|---|---|---|---|
| ASR (default) | `sherpa-onnx-paraformer-zh-small-2024-03-09` (~78 MB, int8, CPU) | Mandarin Chinese + Chinese-English mixed speech (handles common English words; not a dedicated English or multilingual model) | https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-paraformer-zh-small-2024-03-09.tar.bz2 |
| Punctuation (default) | `sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8` | Chinese / English | https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8.tar.bz2 |

`install.ps1` downloads and extracts both archives into `models/` (and skips them if the directories already exist). For a manual install, extract each archive into `models/<model-directory>/` keeping its original layout (`model.int8.onnx`, `tokens.txt`, etc.).

Models are not redistributed in this repository; they are downloaded from the official [sherpa-onnx releases](https://github.com/k2-fsa/sherpa-onnx/releases). Check the upstream licenses before use.

## Language support and alternative models

The default model targets **Chinese and Chinese-English mixed speech**. Users who mainly speak English or other languages should replace the model.

> **Important compatibility note**: `voice_input.py` currently constructs the recognizer with `OfflineRecognizer.from_paraformer(...)` only. `VOICE_INPUT_ASR_MODEL` / `VOICE_INPUT_PUNCT_MODEL` only override model paths — other model families (Whisper, SenseVoice, Zipformer, etc.) require adding a matching recognizer adapter in code; they are not drop-in replacements.

| Main language | Suggested model (official sherpa-onnx `asr-models` release) | Works with current code? |
|---|---|---|
| Chinese / mixed Chinese-English | Default `sherpa-onnx-paraformer-zh-small-2024-03-09` | Yes, built in |
| English (higher accuracy) | Whisper English: `sherpa-onnx-whisper-tiny.en` / `base.en` / `small.en` | Needs a Whisper recognizer adapter |
| Multilingual (about 100 languages) | Whisper multilingual: `sherpa-onnx-whisper-tiny` / `base` / `small` / `large-v3` | Needs a Whisper recognizer adapter |
| Chinese / English / Japanese / Korean / Cantonese | `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09` (or the 2024-07-17 build) | Needs a SenseVoice recognizer adapter |
| Bilingual Chinese-English (offline Zipformer) | `sherpa-onnx-zipformer-zh-en-2023-11-22` | Needs a Zipformer transducer recognizer adapter |
| English (offline Zipformer) | `sherpa-onnx-zipformer-en-2023-04-01` | Needs a Zipformer transducer recognizer adapter |

Example download URLs (asset names verified against the official [asr-models release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)):

- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-zh-en-2023-11-22.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-en-2023-04-01.tar.bz2

Additional notes when replacing models:

- The default punctuation model (`punct-ct-transformer-zh-en`) covers Chinese and English only. For other languages, replace it or set `PUNCTUATE = False` at the top of `voice_input.py`; if the punctuation model fails to load/run, `punctuate()` falls back to unpunctuated text automatically.
- For non-Chinese use, turn off `HOTWORD_FIX` and `ARABIC_NUMERALS` at the top of `voice_input.py`.
- UI messages, log messages, and docs are currently Chinese-first; English docs and recognizer-adapter PRs are welcome.

## Personal hotwords (not committed)

Put your own hotword corrections in `hotwords_local.py` in the project root. It is listed in `.gitignore` and is never committed. `hotwords.py` loads it automatically; the repository ships with an empty hotword list.

```python
HOTWORDS = [
    ('misrecognized word', 'correct word', None),          # always replace
    ('misrecognized word', 'correct word', r'suffix-regex'),  # skip if followed by this suffix
]
```

## Configuration

Top of `voice_input.py`:

- `LIVE_TYPE / LIVE_EVERY_BLOCKS / LIVE_PUNCTUATE` — live preview on/off, cadence (2 blocks = 0.4 s), punctuation in preview
- `AUTO_COMMIT` — set `False` to disable pause-based commits
- `ASR_CHUNK_SECONDS / MAX_RECORD_SECONDS / COMMIT_GAP_SECONDS / TAIL_GRACE_SECONDS` — chunking and tail capture
- `HOTWORD_FIX / ARABIC_NUMERALS / PUNCTUATE / ENHANCE_AUDIO` — post-processing and punctuation
- `RULE_CLEAN` — conservative rule-based cleanup of stutters, duplicated phrases, and filler sounds (default `True`)
- `POLISH_HOLD_SECONDS` — how long a trigger key (`Space` / `↓`) must be held after dictating to trigger optional polish (default `0.8`)

Environment variables:

| Variable | Purpose |
|---|---|
| `VOICE_INPUT_ASR_MODEL` | Override the ASR model directory (Paraformer layout) |
| `VOICE_INPUT_PUNCT_MODEL` | Override the punctuation model file |
| `VOICE_INPUT_MODELS` | Override the models root used by `tools/` scripts (defaults to `<repo>/models`) |
| `VOICE_INPUT_RULE_CLEAN` | Set to `0` to disable rule-based cleanup |
| `VOICE_INPUT_POLISH_API_URL` | OpenAI-compatible chat-completions URL for optional whole-utterance polish; leave unset to keep `Space`/`↓` untouched |
| `VOICE_INPUT_POLISH_API_KEY` | API key for the optional polish endpoint |
| `VOICE_INPUT_POLISH_MODEL` | Primary model name for the optional polish endpoint |
| `VOICE_INPUT_POLISH_FALLBACK_MODEL` | Optional fallback model used only when the primary fails or its output is rejected (`none`/`off` disables) |
| `VOICE_INPUT_NO_POLISH` | Set to `1` to disable the optional polish hotkey even if configured |

> Optional polish is **off by default**. You can also put a local private `polish_local.py` (gitignored, never committed) next to `voice_input.py` exposing `API_URL`, `MODEL`, `FALLBACK_MODEL`, and a `get_api_key()` helper; environment variables take precedence. Keys are never written to logs or the repository.

> `tools/benchmark_stream.py` and `tools/repro_preview.py` additionally require the streaming Zipformer / streaming Paraformer models (not downloaded by `install.ps1`); pass `VOICE_INPUT_MODELS` to point at a directory containing them. `tools/test_asr.py` uses the default offline Paraformer model.

## Windows Filter Keys (keyboard suddenly stops typing)

If quick key taps stop working, the Caps Lock LED does not toggle, keys only register after holding them for about 1 second, and only a long-held `→` still works, Windows **Filter Keys (SlowKeys)** has likely been enabled accidentally (its system hotkey is holding Right `Shift` for 8 seconds — not Right Arrow).

- Fix: run `disable_filter_keys.py` (create a desktop shortcut to `<venv>\Scripts\pythonw.exe` with this script as argument). It disables Filter Keys, clears its hotkey flag, writes the setting, shows a brief toast, and exits.
- More details: [docs/故障排查.md](docs/故障排查.md) (Chinese).

## Project layout

```
voice_input.py          main program: keyboard hook, recorder, preview, commit, typing
audio_enhance.py        silence trimming / splitting helpers
hotwords.py             hotword replacement (loads local hotwords_local.py if present)
hotwords_local.py       personal hotwords (create locally; gitignored, not in repo)
text_clean.py           conservative rule cleanup for stutters / duplicated phrases / fillers
llm_polish.py           optional OpenAI-compatible whole-utterance polish client
polish_local.py         optional local endpoint config (create locally; gitignored, not in repo)
numconv.py              Chinese numeral -> Arabic digit conversion
punct.py                local punctuation restoration
disable_filter_keys.py  one-shot script to turn Windows Filter Keys off
stop_voice_input.ps1    stop script (kills parent/child processes)
stop_voice_input.vbs    desktop stop-shortcut entry with popup feedback
make_shortcuts.ps1      create desktop shortcuts
make_autostart.ps1      manage startup shortcut
install.ps1             one-step installer
requirements.txt        Python dependencies
LICENSE                 MIT license
selftest.wav            50 s self-test audio
tests/                  unit tests
tools/                  small debugging scripts
docs/                   installation and troubleshooting docs (Chinese)
linux/                  Ubuntu (GNOME Wayland) port: daemon, installer, systemd service, shortcuts
.github/workflows/      Windows CI (unit tests + short self-test)
```

## Self-test and unit tests

```powershell
venv\Scripts\python.exe voice_input.py --selftest selftest.wav
venv\Scripts\python.exe -m unittest discover -s tests
```

`--selftest` does not install a keyboard hook or steal focus; it feeds `selftest.wav` through the full preview/commit/typing pipeline using a virtual typing target.

## Privacy, logs, and security notes

- **Local by default**: ASR, punctuation, cleanup, and typing run entirely on your machine; no telemetry, no audio upload, and no network calls unless you explicitly configure the optional polish endpoint. When configured, polish uploads only the just-typed text of that utterance over HTTPS, and only when you long-press `Space` or `↓`; the installer downloads models once from the official sherpa-onnx releases.
- **Local log**: when started with `pythonw.exe`, output goes to `voice_input.log` in the project directory. It contains startup details and the recognized text (useful for troubleshooting), is rotated at ~2 MB (`voice_input.log.1`), and is never uploaded. Delete it at any time. API keys, request headers, and endpoint URLs are never logged.
- **Global keyboard and mouse hooks**: the tool installs a low-level keyboard hook to detect the Right Arrow trigger, `Esc`, and the optional long-press `Space`/`↓` polish; all other physical keys are explicitly passed through. A low-level mouse hook only observes button-down events to invalidate the polish anchor and always forwards events untouched. Like any input-injection utility, it may be flagged by some security/anti-cheat software — review the source before deploying in managed environments.
- **License**: MIT — see [LICENSE](LICENSE).

## Requirements and limitations

- **Windows 10/11** for the root Windows tool (`voice_input.py` + `install.ps1`; keyboard hook via `ctypes` + `SetWindowsHookEx`).
- **Ubuntu desktop (GNOME Wayland)** for the Linux port in `linux/` (systemd user service + GNOME shortcuts + Mutter RemoteDesktop injection; no root required). See [linux/README.md](linux/README.md).
- Must run in an interactive desktop session; hooks do not work from a non-interactive SSH session (Windows).
- On Windows, two `pythonw.exe` processes are normal: the venv launcher and the real Python child.
