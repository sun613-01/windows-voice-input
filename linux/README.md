# Ubuntu 版语音输入（GNOME Wayland · 纯本机离线）

Windows 语音输入工具的 Ubuntu/Linux 移植版：按住/按下快捷键说话，本地 Paraformer 识别后直接把文字打在光标处。纯 CPU、离线，无需云端 API Key。
已在 **Ubuntu 26.04 + GNOME 50.1（Wayland）+ Python 3.14** 上实测通过（纯 CPU：模型加载约 1.2 秒，50 秒自检 OK）。

## 和 Windows 版的差异（平台适配）

| 环节 | Windows 版 | Ubuntu 版 |
|---|---|---|
| 触发 | 长按右方向键 1 秒 | GNOME 全局快捷键 `Super+Alt+V`：按一下开始，再按一下停止 |
| 取消 | 录音中 `Esc` | `Super+Alt+X`（取消当前录音并撤回预览字） |
| 录音 | sounddevice | `arecord` 常驻子进程（16k 单声道 PCM） |
| 上屏 | Win32 SendInput | `org.gnome.Mutter.RemoteDesktop`：注入 `Ctrl+V` / `BackSpace`，剪贴板走会话的 `EnableClipboard`/`SetSelection`/`SelectionTransfer`/`SelectionWrite`（无需窗口焦点） |
| 提示音 | winsound/sounddevice | `pw-play` / `aplay` |
| 开机自启 | 启动文件夹脚本 | systemd 用户服务 `voice-input.service` |

识别与交互逻辑与 Windows 版一致：
- 说话过程中每 0.4 秒重算当前段，实时预览打在光标处；定稿只撤/补不一致的尾巴；
- 停嘴 ≥0.8 秒且当前段 ≥3 秒自动定稿这一段；一直说则每 20 秒强制切段；
- 松手（停止）后保留 0.45 秒补录尾音；尾段人声不足 0.2 秒跳过识别，防静音幻觉；
- 本地标点模型 + 中文数字转阿拉伯 + 个人热词。

> Wayland 下不拿 `/dev/input` 权限无法监听“长按右方向键 + 松开”，所以改成 GNOME 自定义快捷键 toggle。
> 如果以后愿意执行一次 `sudo usermod -aG input $USER` 并重新登录，可以再改成按住/松开模式。

## 一键安装（推荐）

要求：Ubuntu 桌面版（GNOME Wayland）、登录用户有图形会话（无需 root；`python3-gi` / `arecord` / `amixer` 桌面版默认自带）。

```bash
# 从本仓库的 linux/ 目录安装
git clone https://github.com/sun613-01/windows-voice-input.git ~/windows-voice-input
cd ~/windows-voice-input
bash linux/install_linux.sh
```

如果网络访问 GitHub 不稳定，也可以把本仓库的 `linux/` 目录（以及根目录的 `selftest.wav`）复制到 `~/voice-input/`，再运行 `bash ~/voice-input/install_linux.sh`。

`install_linux.sh` 会：
1. 把代码/脚本复制到 `~/voice-input`（可用 `--install-dir` 改目录）；
2. 建 venv（`--system-site-packages` 复用系统 PyGObject/Gio），从清华源装 `numpy` + `sherpa-onnx`；
3. 下载两个本地模型到 `models/`（GitHub 直连不可用时自动走 `gh-proxy.org` 镜像；已有则跳过）；
4. 写入并启用 `~/.config/systemd/user/voice-input.service`；
5. 注册 GNOME 快捷键 `Super+Alt+V` / `Super+Alt+X`；
6. 启动服务并打印状态。

常用参数：
- `--install-dir DIR` 装到指定目录
- `--models-src DIR` 从已有目录复用模型（软链，不重下）
- `--skip-models` 跳过模型下载
- `--no-service` 只装代码/依赖，不装 systemd 服务和快捷键
- `--no-start` 装但不立即启动

## 使用

- `Super+Alt+V`：开始录音（滴声后说话）→ 再按一次停止并上屏
- `Super+Alt+X`：取消本次录音并撤回已打预览字
- 停顿 0.8 秒会自动先定稿当前段，继续说不受影响

```bash
systemctl --user status voice-input        # 服务状态
tail -f ~/voice-input/voice_input.log       # 日志
systemctl --user restart voice-input        # 重启

~/voice-input/voice-hotkey.sh toggle        # 命令行触发（不走快捷键）
~/voice-input/voice-hotkey.sh cancel
~/voice-input/venv/bin/python ~/voice-input/voice_input.py --selftest ~/voice-input/selftest.wav
```

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `VOICE_INPUT_AUDIO_DEVICE` | `default` | `arecord -D` 设备名（如 `plughw:1,0`） |
| `VOICE_INPUT_ASR_MODEL` | `models/sherpa-onnx-paraformer-zh-small-2024-03-09` | ASR 模型目录 |
| `VOICE_INPUT_PUNCT_MODEL` | `models/sherpa-onnx-punct-.../model.int8.onnx` | 标点模型文件 |
| `VOICE_INPUT_SET_GAIN` | `1` | 开流前校验并校正削顶的麦克风增益；设 `0` 关闭 |
| `VOICE_INPUT_MIC_CARD` / `VOICE_INPUT_MIC_CAPTURE` / `VOICE_INPUT_MIC_BOOST` | `1` / `38` / `0` | 麦克风声卡编号与 Capture/Internal Mic Boost 目标值 |

## 常见坑（本移植踩过的）

1. **部分 Realtek ALC274 声卡默认增益削顶**：Capture 100%（+30dB）和 Internal Mic Boost（+30dB）同时拉满时，底噪实测可到 -2dB，会被识别成“嗯。”。打开录音流前会校验 `numid=6` 是 `Capture Volume`、`numid=8` 是 `Internal Mic Boost` 后设为 `38/0`（其他声卡控件名不同会自动跳过）。对应关闭：`VOICE_INPUT_SET_GAIN=0`。
2. **Wayland 剪贴板**：`Gtk.Clipboard.store()` 在 Wayland 下会丢剪贴板所有权且无焦点时 `set_text` 不生效；现改用 Mutter RemoteDesktop 会话剪贴板接口，不需要窗口焦点。
3. **刚打开麦克风 1 秒的爆音**：`arecord` 常驻并忽略前 2 秒（`STARTUP_WARMUP_SECONDS`），随后再采环境底噪。
4. **服务环境**：systemd 用户服务通过 `run_daemon.sh` 自动补齐 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`，不依赖交互 shell。
5. **快捷键不生效**：确认 GNOME 会话总线可用后重跑 `python3 ~/voice-input/setup_shortcuts.py`；设置里应能看到 `voice-input-toggle` / `voice-input-cancel` 两个自定义快捷键。

## 文件说明

```
voice_input.py          主程序（--daemon / --send / --selftest）
install_linux.sh        一键安装
voice-hotkey.sh         GNOME 快捷键调用的转发脚本（相对路径）
run_daemon.sh           systemd 用户服务入口（补齐 D-Bus 环境）
setup_shortcuts.py      注册 GNOME 自定义快捷键
voice-input.service.in  systemd 用户服务模板
audio_enhance.py / punct.py / numconv.py / hotwords.py
models/                 本地模型（约 157MB，不入库）
selftest.wav            50 秒自检音频（来自仓库根目录）
```

个人热词放在同目录 `hotwords_local.py`（格式见 `hotwords.py` 顶部），该文件不入库、不随仓库分发。
