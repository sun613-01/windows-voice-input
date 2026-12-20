# windows-voice-input

[English](README.md) | 简体中文

Windows / Ubuntu（GNOME Wayland）语音输入工具：Windows 版**长按 `→` 1 秒 → 说话 → 松开上屏**；Ubuntu 版用 `Super+Alt+V` 快捷键切换开始/停止。本机识别（Paraformer），实时预览打在光标处，长口述结束后约 1 秒内完成上屏。口吃、重复词、语气词由本地保守规则自动清理；Windows 版还支持**可选的**“长按空格或 `↓` 整段整理”（需自行配置 OpenAI 兼容接口，默认关闭、不配置就不联网）。

本仓库是**可复现安装**的单一来源：代码 + 依赖清单 + 一键安装脚本 + 排障文档。公开仓库，可拉到任意 Windows 或 Ubuntu（GNOME Wayland）机器安装。

- 安装步骤（换机器必读）：[docs/安装说明.md](docs/安装说明.md)
- 出问题先看：[docs/故障排查.md](docs/故障排查.md)
- Ubuntu 版说明：[linux/README.md](linux/README.md)
- 设计取舍与行为细节：本文「现在的行为」一节

---

## 快速开始

```powershell
git clone <本仓库地址>
cd windows-voice-input
powershell -ExecutionPolicy Bypass -File install.ps1
```

装完桌面会多出三个快捷方式：**语音输入-启动** / **语音输入-关闭** / **筛选键-关闭**（一键关闭 Windows 筛选键）。

> 模型约 150MB，`install.ps1` 会自动从 sherpa-onnx 官方 release 下载；已有模型则跳过。
> 模型已就位时可用 `-SkipModels` 跳过下载。

### Ubuntu（GNOME Wayland）

```bash
git clone <本仓库地址>
cd windows-voice-input
bash linux/install_linux.sh
```

脚本会建 venv、装依赖、下载同样两个模型、安装 systemd 用户服务、注册 `Super+Alt+V`（开始/停止）和 `Super+Alt+X`（取消）快捷键并启动守护进程；无需 root。详见 [linux/README.md](linux/README.md)。

## 怎么用

| 操作 | 效果 |
|---|---|
| 长按 `→` 1 秒 → 说话 → 松开 | 转写并上屏 |
| 录音中按 `Esc` | 取消这次录音，撤回已打的预览字 |
| 说话中途停顿够久（≥0.8 秒） | 这一段先识别先上屏，不用等松手（段长 ≥3 秒才触发；一直说则每 20 秒强制切分） |
| 刚说完立刻长按 `空格` 或 `↓` 0.8 秒（Windows，可选） | 把刚上屏的整段语音交给配置好的对话模型精简/润色，再原位替换；整理中按 `Esc` 取消。未配置接口、或刚说完后已敲过别的键/点过鼠标/换过窗口时，这两个键完全不受影响 |
| 短按 `→`、`空格`、`↓`、`Ctrl+→` 等组合键 | 不受影响，正常打字 |
| 右 `Shift` | 普通 Shift 键，不再触发任何功能 |

实时预览直接打在**光标处**（每 0.4 秒重算一次），不是悬浮窗。

## 现在的行为

| 环节 | 做法 | 为什么 |
|---|---|---|
| 实时预览 | 每 0.4 秒把"当前这段"用 Paraformer 重算一遍，直接打在**光标处**；只退格/重打不一致的尾巴 | 不用悬浮窗（悬浮窗盖正文、还不显示真正要上屏的字）；也不用 14M 流式小模型（实测预览 21 字里 9 个错，看着就是"先打错再改对"） |
| 上屏速度 | 逐字独立按下/抬起，字间隔 1–2ms，不再一次塞入上百个注入事件 | 突发批量注入会让输入法/Electron 输入框失去响应；逐字间隔配合最小差异与纯本机识别，长语音松手后仍在 1 秒内上屏 |
| 停顿定稿 | 停嘴 ≥0.8 秒且这段 ≥3 秒就把这段交出去识别、上屏；一直在说则每 20 秒强制切一刀 | paraformer 是短句模型：单次喂 20 秒以上开始丢字，40 秒以上直接报 onnxruntime 错误；短尾句停顿也能及时出字 |
| 定稿改字 | 只撤掉/重打**不一致的尾巴**，对的前缀不动 | 预览和定稿用的是同一个模型、同一条后处理链 |
| 静音尾段 | 松手尾段人声不足 0.2 秒直接跳过，不送识别 | 防止自动定稿后剩余的静音/底噪被模型幻觉成“我就是为的作了。”这类短句 |
| 静音修剪 | 只削**结尾**静音，且门限取环境底噪 | "去首尾静音"会吃掉句首第一个字；用本段自身能量当门限会把后半句偏轻的语音当结尾静音砍掉 |
| 标点 | 识别结果已带标点就不再过本地标点模型 | 避免出现 `。。` `，，` `？？` |
| 后处理 | 个人热词纠错（词表来自本地 `hotwords_local.py`，不入库）→ 纯规则口误清理（`text_clean.py`）→ 中文数字转阿拉伯 | `三个问题→3个问题`、`幺七零g x→170g x`、`阅读习习惯→阅读习惯`；`星期一`、`七八层楼`、`有一点慢`、`十字路口` 这类不动；规则清理耗时不到 1ms |
| 识别引擎 | 纯本机离线 Paraformer（15 秒音频 0.17 秒、50 秒 0.59 秒） | 不联网、不排队、不上传音频，适合离线与隐私场景 |
| 可选整段整理 | 刚说完长按 `空格` 或 `↓` 0.8 秒 → 调用自行配置的 OpenAI 兼容对话接口 → 退格等长原文后打入整理结果（常见 1.8–2.3 秒，碎句多时回退备选模型约 3.5–4 秒）；失败/超时/用户敲键、点鼠标、切窗口时保留原文不替换 | 默认关闭，不配置接口时完全不联网、不接管这两个键；只把**当前这一段**口述送给模型（不发送更早的对话/文档上下文，实验表明给 7B 小模型塞前文反而更容易脑补）；提示词要求“忠实优先”：只去口吃重复、修标点和明显错字，保留全部分句、数字、英文和细节，不概括不猜写；`temperature=0`，并用长度 + 字符二元组召回/精确率校验拦截丢句和脑补，主模型不过关时可选备用模型 |
| 键盘/鼠标安全 | 键盘钩子只吞触发录音的右方向键、Esc，以及“刚说完且锚点有效”时的长按空格 / ↓；其他物理键调用下游后**显式返回 0 放行**，钩子异常也放行。鼠标钩子只观察点击使整理锚点失效，始终放行 | 避免下游钩子返回值连带吞键；普通打字和鼠标操作永远不受影响 |

## 性能实测（纯 CPU）

测试机：11 代 Intel Core i7-1195G7（4 核 8 线程，2.90 GHz），16 GB 内存（可用 15.8 GB），Windows 11（build 26300），纯 CPU（无 GPU），Python 3.13。数据来自 50 秒中英混述自检音频 `selftest.wav` 和近期实测会话。

| 指标 | 结果 |
|---|---|
| 松手 → 最终完整上屏 | **约 0.5–0.6 秒**（19.4 秒口述实测 **0.55 秒**：0.45 秒尾部补录 + 0.10 秒识别/差异改字；50 秒尾段收尾 0.15 秒 + 补录 ≈ 0.60 秒） |
| 停顿自动定稿（按住热键时） | 停嘴 0.8 秒触发 + **0.08–0.15 秒**处理（50 秒自检各段 0.03–0.13 秒） |
| 纯本机 ASR（Paraformer-small int8，4 线程） | 15 秒音频 **0.17 秒**；50 秒音频 **0.59 秒** |
| 标点模型 | 已加载约 0.01–0.02 秒；首次调用约 0.26 秒（懒加载） |
| 数字 / 热词后处理 | 约 0.002 秒 |
| 实时预览刷新 | 每 0.4 秒 |
| 运行内存（常驻 Python 进程） | 使用后工作集约 **296 MB**、峰值约 **327 MB**、私有内存约 **498 MB**；venv 转发进程约 6 MB |
| 模型磁盘占用 | 两个默认模型合计约 150 MB |

说明：数据随 CPU 单核性能变化；较慢的机器主要会增加预览刷新和停顿定稿的处理耗时。

## 默认模型与下载地址（中文 / 中英混说）

| 用途 | 模型 | 语言 | 下载地址 |
|---|---|---|---|
| ASR（默认） | `sherpa-onnx-paraformer-zh-small-2024-03-09`（约 78MB，int8，纯 CPU） | 普通话 + 中英混说（可识别常见英文，不是专门英文/多语言模型） | https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-paraformer-zh-small-2024-03-09.tar.bz2 |
| 标点（默认） | `sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8` | 中文 / 英文 | https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8.tar.bz2 |

`install.ps1` 会自动把这两个压缩包下载解压到 `models/`；已有目录会跳过。手工安装时解压到 `models/<模型目录>/`，保持 `model.int8.onnx`、`tokens.txt` 等原始目录结构即可。模型不随仓库分发，使用请遵守 sherpa-onnx / 上游模型的许可证。

## 语言支持与可选模型（其他语言用户）

默认模型面向中文和中英混说；其他语言用户需要自行更换模型。**当前 `voice_input.py` 只内置了 `OfflineRecognizer.from_paraformer(...)`**，`VOICE_INPUT_ASR_MODEL` / `VOICE_INPUT_PUNCT_MODEL` 只覆盖模型路径；Whisper、SenseVoice、Zipformer 等其他模型族需要先增加对应 recognizer 适配，不是改个环境变量就能直接跑。

| 主要语言 | 推荐模型（sherpa-onnx 官方 `asr-models` release） | 当前代码兼容性 |
|---|---|---|
| 中文 / 中英混说 | 默认 `sherpa-onnx-paraformer-zh-small-2024-03-09` | 直接可用 |
| 英文为主（更准） | Whisper 英文版：`sherpa-onnx-whisper-tiny.en` / `base.en` / `small.en`（小→大） | 需适配 Whisper recognizer |
| 多语言（近百种语言） | Whisper 多语言版：`sherpa-onnx-whisper-tiny` / `base` / `small` / `large-v3` | 需适配 Whisper recognizer |
| 中 / 英 / 日 / 韩 / 粤 | `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09`（或 2024-07-17） | 需适配 SenseVoice recognizer |
| 中英双语（离线 Zipformer） | `sherpa-onnx-zipformer-zh-en-2023-11-22` | 需适配 Zipformer transducer recognizer |
| 英文（离线 Zipformer） | `sherpa-onnx-zipformer-en-2023-04-01` | 需适配 Zipformer transducer recognizer |

以下文件名均已在官方 release 资产中核对（入口：https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models ）：

- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.en.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-zh-en-2023-11-22.tar.bz2
- https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-en-2023-04-01.tar.bz2

替换模型时还要注意：

- 默认标点模型 `punct-ct-transformer-zh-en` 只覆盖中文/英文；其他语言需换标点方案，或在 `voice_input.py` 顶部设 `PUNCTUATE = False`。
- 非中文场景可在 `voice_input.py` 顶部关闭 `HOTWORD_FIX`、`ARABIC_NUMERALS`（中文热词 / 中文数字转阿拉伯）。
- 标点模型加载或推理失败时 `punctuate()` 会自动回退为无标点原文（只提示一次）。
- 界面提示、日志和文档目前以中文为主；欢迎补英文文档 / recognizer 适配 PR。

## 开关（都在 `voice_input.py` 顶部）

- `LIVE_TYPE / LIVE_EVERY_BLOCKS / LIVE_PUNCTUATE` — 预览开关、节奏（2 块 = 0.4 秒）、预览是否加标点
- `AUTO_COMMIT` — 关掉就回到"松手后整段识别、整段替换"
- `ASR_CHUNK_SECONDS / MAX_RECORD_SECONDS / COMMIT_GAP_SECONDS / TAIL_GRACE_SECONDS` — 分段与补录
- `HOTWORD_FIX / ARABIC_NUMERALS / PUNCTUATE / ENHANCE_AUDIO` — 后处理与标点；`ENHANCE_AUDIO` 实测帮倒忙，别开
- `RULE_CLEAN` — 纯规则清理口吃、相邻重复短语和语气词（默认 `True`）
- `POLISH_HOLD_SECONDS` — 长按触发键（空格 / ↓）多久触发可选整段整理（默认 `0.8` 秒）

环境变量（不改代码也能调）：

| 变量 | 作用 |
|---|---|
| `VOICE_INPUT_ASR_MODEL` | 覆盖 ASR 模型目录 |
| `VOICE_INPUT_PUNCT_MODEL` | 覆盖标点模型文件 |
| `VOICE_INPUT_MODELS` | 覆盖 `tools/` 脚本的 models 根目录（默认是 `<仓库>/models`） |
| `VOICE_INPUT_RULE_CLEAN` | 设为 `0` 关闭纯规则清理 |
| `VOICE_INPUT_POLISH_API_URL` | 可选整段整理使用的 OpenAI 兼容 chat-completions 地址；不配置则完全不启用、不接管空格 / ↓ |
| `VOICE_INPUT_POLISH_API_KEY` | 可选整段整理接口的密钥 |
| `VOICE_INPUT_POLISH_MODEL` | 可选整段整理的主模型名 |
| `VOICE_INPUT_POLISH_FALLBACK_MODEL` | 可选备用模型：仅当主模型失败或输出未通过校验时尝试；设为 `none`/`off` 可禁用 |
| `VOICE_INPUT_NO_POLISH` | 设为 `1` 可在已配置的情况下仍禁用长按空格 / ↓ 整理 |

> 可选整段整理**默认关闭**。也可以在同目录放一个本地私有 `polish_local.py`（已 gitignore、不进仓库），提供 `API_URL`、`MODEL`、`FALLBACK_MODEL` 和返回密钥的 `get_api_key()`；环境变量优先。密钥不会写进日志或仓库。

> `tools/benchmark_stream.py`、`tools/repro_preview.py` 还需要流式 Zipformer / 流式 Paraformer 模型（`install.ps1` 不下载），需自备并用 `VOICE_INPUT_MODELS` 指向模型目录；`tools/test_asr.py` 用默认离线 Paraformer 即可。

## 个人热词（不入库）

个人词表放在同目录的 `hotwords_local.py`（已被 `.gitignore` 忽略，不会随仓库公开）：

```python
HOTWORDS = [
    ('识别错词', '正确词', None),          # 总是替换
    ('识别错词', '正确词', r'后缀正则'),    # 后面接这些词时不替换
]
```

`hotwords.py` 会自动加载它；仓库默认不包含任何个人词条。

## Windows 筛选键（键盘突然打不了字）

如果出现"普通键快速敲都没反应、Caps Lock 灯不亮、必须按住 1 秒以上才生效、右方向键长按却正常"，通常是 Windows **筛选键（Filter Keys）** 被打开了（长按右 Shift 8 秒是系统热键）。长按右方向键不会触发它。

- 一键关闭：运行 `disable_filter_keys.py`（可建桌面快捷方式，指向 `<venv>\Scripts\pythonw.exe` + 本脚本），会关闭筛选键并清除热键位。
- 详见 [docs/故障排查.md](docs/故障排查.md)。

## 目录结构

```
voice_input.py          主程序: 键盘钩子、录音、预览、定稿、上屏（纯本机）
audio_enhance.py        降噪、静音修剪、分段
hotwords.py             个人热词纠错（自动加载本地 hotwords_local.py）
hotwords_local.py       个人词表（本地自建，已 gitignore，不入库）
text_clean.py           纯规则清理口吃、重复短语、语气词
llm_polish.py           可选整段整理：OpenAI 兼容对话接口调用与结果校验
polish_local.py         可选本地接口配置（本地自建，已 gitignore，不入库）
numconv.py              中文数字转阿拉伯数字
punct.py                本机标点恢复
disable_filter_keys.py  一键关闭 Windows 筛选键 + 清除热键位
stop_voice_input.ps1    停止脚本(杀进程 + 日志 + 退出码)
stop_voice_input.vbs    桌面『关闭』快捷方式的入口(弹窗反馈)
make_shortcuts.ps1      生成桌面快捷方式
make_autostart.ps1      开机自启项
install.ps1             一键安装
requirements.txt        Python 依赖
LICENSE                 MIT 许可证
selftest.wav            自检音频(50秒, 6句口述)
tests/                  单元测试
tools/                  调试用小脚本(模型对比、预览复现、ASR 快测)
docs/                   安装说明、故障排查
linux/                  Ubuntu（GNOME Wayland）移植版：守护进程、安装脚本、systemd 服务与快捷键
.github/workflows/      Windows CI（单测 + 精简自检）
```

## 自检（不装键盘钩子、不抢焦点，用虚拟打字目标跑完整链路）

```powershell
venv\Scripts\python.exe voice_input.py --selftest selftest.wav
```

看最后五项：①打字守恒（输入框 == 定稿累计，验预览/定稿没把字打重或漏撤）②内容 CER ③重复标点 ④早松手 CER（话没说完就撒手，结尾的字不能丢）⑤早松手守恒。

## 单元测试

```powershell
venv\Scripts\python.exe -m unittest discover -s tests
```

## 隐私、日志与安全说明

- **默认本地运行**：识别、标点、规则清理和上屏全部在本机完成，无遥测、不上传音频；只有安装脚本会从 sherpa-onnx 官方 release 下载一次模型。仅当你自行配置了可选整理接口并主动长按空格 / ↓ 时，才会通过 HTTPS 把刚上屏的这一段文字发给该接口。
- **本地日志**：用 `pythonw.exe` 启动时输出写入项目目录的 `voice_input.log`，其中包含启动信息和识别出的文本（用于排查问题）；超过约 2MB 自动轮转为 `voice_input.log.1`，不会上传，可随时删除。接口密钥、请求头和接口地址不会写入日志。
- **全局键盘/鼠标钩子**：键盘钩子用于识别右方向键触发、`Esc` 和可选的长按空格 / ↓ 整理，其他物理键显式放行；鼠标钩子只观察按下事件让整理锚点失效，始终原样放行。与所有模拟输入工具一样，可能被杀毒/反作弊软件提示，部署到受管环境前请先审阅源码。
- **许可证**：MIT，见 [LICENSE](LICENSE)。

## 已知环境前提

- 根目录 Windows 版需要 **Windows 10/11**（键盘钩子走 `ctypes` + `SetWindowsHookEx`）。
- `linux/` 版需要 **Ubuntu 桌面版（GNOME Wayland）**（systemd 用户服务 + GNOME 快捷键 + Mutter RemoteDesktop 注入，无需 root），详见 [linux/README.md](linux/README.md)。
- 必须**登录桌面会话**才有效：SSH 起的进程在非交互会话里键盘钩子不生效（Windows）。
- Windows 装完会看到**两个** `pythonw.exe`：venv 的 `pythonw.exe` 是转发启动器，真解释器是它的子进程，不是重复启动。
