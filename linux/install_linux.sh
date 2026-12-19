#!/usr/bin/env bash
# Ubuntu / GNOME Wayland 语音输入工具一键安装
# 用法: bash install_linux.sh [--install-dir DIR] [--skip-models] [--models-src DIR] [--no-service] [--no-start]
# 环境变量: PIP_INDEX_URL(默认清华源), VOICE_INPUT_MODEL_MIRROR(默认 https://gh-proxy.org/)
set -euo pipefail

SRC_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
INSTALL_DIR="${VOICE_INPUT_INSTALL_DIR:-$HOME/voice-input}"
MODEL_MIRROR="${VOICE_INPUT_MODEL_MIRROR:-https://gh-proxy.org/}"
PIP_INDEX="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
SKIP_MODELS=0
MODELS_SRC=""
NO_SERVICE=0
NO_START=0

usage() {
    sed -n '2,5p' "$0"
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --install-dir) INSTALL_DIR="$2"; shift 2 ;;
        --skip-models) SKIP_MODELS=1; shift ;;
        --models-src) MODELS_SRC="$2"; shift 2 ;;
        --no-service) NO_SERVICE=1; shift ;;
        --no-start) NO_START=1; shift ;;
        -h|--help) usage ;;
        *) echo "未知参数: $1"; exit 1 ;;
    esac
done

mkdir -p "$INSTALL_DIR"
INSTALL_DIR="$(CDPATH= cd -- "$INSTALL_DIR" && pwd)"
echo "==> 安装目录: $INSTALL_DIR"

# 1. 复制代码（从仓库 linux/ 目录安装时；同目录则跳过）
if [ "$(CDPATH= cd -- "$SRC_DIR" && pwd)" != "$INSTALL_DIR" ]; then
    for f in voice_input.py audio_enhance.py punct.py numconv.py hotwords.py \
             run_daemon.sh voice-hotkey.sh setup_shortcuts.py README.md; do
        if [ -f "$SRC_DIR/$f" ]; then
            cp "$SRC_DIR/$f" "$INSTALL_DIR/$f"
        fi
    done
    if [ -f "$SRC_DIR/../selftest.wav" ]; then
        cp "$SRC_DIR/../selftest.wav" "$INSTALL_DIR/selftest.wav"
    fi
    if [ -f "$SRC_DIR/voice-input.service.in" ]; then
        cp "$SRC_DIR/voice-input.service.in" "$INSTALL_DIR/voice-input.service.in"
    fi
fi
chmod +x "$INSTALL_DIR/voice_input.py" "$INSTALL_DIR/voice-hotkey.sh" \
         "$INSTALL_DIR/run_daemon.sh" "$INSTALL_DIR/setup_shortcuts.py"

# 2. 模型
MODEL_ASR="sherpa-onnx-paraformer-zh-small-2024-03-09"
MODEL_PUNCT="sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8"
ASR_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${MODEL_ASR}.tar.bz2"
PUNCT_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/${MODEL_PUNCT}.tar.bz2"

has_models() {
    [ -f "$INSTALL_DIR/models/$MODEL_ASR/model.int8.onnx" ] && \
    [ -f "$INSTALL_DIR/models/$MODEL_PUNCT/model.int8.onnx" ]
}

fetch_model() {
    local name="$1" url="$2"
    local dir="$INSTALL_DIR/models/$name"
    if [ -f "$dir/model.int8.onnx" ] && [ -f "$dir/tokens.txt" ]; then
        echo "    已存在，跳过: $name"
        return 0
    fi
    mkdir -p "$INSTALL_DIR/models"
    local tmp="$INSTALL_DIR/models/.${name}.tar.bz2"
    rm -f "$tmp"
    for u in "${MODEL_MIRROR}${url}" "$url"; do
        echo "    下载 $name <- $u"
        if curl -fL --retry 2 --connect-timeout 15 --max-time 600 -o "$tmp" "$u"; then
            if tar -xjf "$tmp" -C "$INSTALL_DIR/models" 2>/dev/null && [ -f "$dir/model.int8.onnx" ]; then
                rm -f "$tmp"
                echo "    解压完成: $name"
                return 0
            fi
        fi
        rm -f "$tmp"
    done
    echo "!! 模型下载失败: $name" >&2
    return 1
}

if [ "$SKIP_MODELS" = "0" ]; then
    echo "==> 准备模型"
    if [ -n "$MODELS_SRC" ] && [ -d "$MODELS_SRC" ]; then
        mkdir -p "$INSTALL_DIR/models"
        for name in "$MODEL_ASR" "$MODEL_PUNCT"; do
            if [ -d "$MODELS_SRC/$name" ] && [ ! -e "$INSTALL_DIR/models/$name" ]; then
                ln -s "$(CDPATH= cd -- "$MODELS_SRC/$name" && pwd)" "$INSTALL_DIR/models/$name" 2>/dev/null || \
                    cp -a "$MODELS_SRC/$name" "$INSTALL_DIR/models/$name"
            fi
        done
        if [ -f "$MODELS_SRC/../selftest.wav" ] && [ ! -f "$INSTALL_DIR/selftest.wav" ]; then
            cp "$MODELS_SRC/../selftest.wav" "$INSTALL_DIR/selftest.wav" || true
        fi
    fi
    fetch_model "$MODEL_ASR" "$ASR_URL"
    fetch_model "$MODEL_PUNCT" "$PUNCT_URL"
else
    echo "==> 跳过模型下载"
fi

# 3. Python venv + 依赖（--system-site-packages 以复用系统的 PyGObject/Gio）
echo "==> 准备 Python 环境"
if [ ! -x "$INSTALL_DIR/venv/bin/python" ]; then
    python3 -m venv --without-pip --system-site-packages "$INSTALL_DIR/venv"
fi
PY="$INSTALL_DIR/venv/bin/python"
if ! "$PY" -m pip --version >/dev/null 2>&1; then
    echo "    引导 pip ..."
    if ! "$PY" -m ensurepip --upgrade >/dev/null 2>&1; then
        curl -fsSL --max-time 60 https://bootstrap.pypa.io/get-pip.py -o "$INSTALL_DIR/.get-pip.py"
        "$PY" "$INSTALL_DIR/.get-pip.py" --no-warn-script-location >/dev/null
        rm -f "$INSTALL_DIR/.get-pip.py"
    fi
fi
"$PY" -m pip install --disable-pip-version-check -i "$PIP_INDEX" numpy sherpa-onnx
if ! "$PY" -c "import gi, numpy, sherpa_onnx" >/dev/null 2>&1; then
    echo "!! Python 依赖检查失败。Ubuntu 需先安装系统 PyGObject：sudo apt install python3-gi" >&2
    "$PY" -c "import gi, numpy, sherpa_onnx" || true
    exit 1
fi
echo "    依赖就绪: $("$PY" -c 'import numpy, sherpa_onnx; print("numpy", numpy.__version__, "sherpa-onnx", getattr(sherpa_onnx, "__version__", "ok"))')"

# 4. systemd 用户服务 + GNOME 快捷键
if [ "$NO_SERVICE" = "0" ]; then
    echo "==> 安装 systemd 用户服务与 GNOME 快捷键"
    mkdir -p "$HOME/.config/systemd/user"
    sed "s|__INSTALL_DIR__|$INSTALL_DIR|g" "$INSTALL_DIR/voice-input.service.in" \
        > "$HOME/.config/systemd/user/voice-input.service"
    systemctl --user daemon-reload
    systemctl --user enable voice-input.service

    if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
        export XDG_RUNTIME_DIR="/run/user/$(id -u)"
    fi
    if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
        export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    fi
    if python3 "$INSTALL_DIR/setup_shortcuts.py"; then
        echo "    快捷键已注册: Super+Alt+V 开始/停止, Super+Alt+X 取消"
    else
        echo "!! 快捷键注册失败（请确认当前用户有 GNOME 桌面会话总线）" >&2
    fi

    if [ "$NO_START" = "0" ]; then
        systemctl --user restart voice-input.service
        sleep 3
        systemctl --user --no-pager --lines=5 status voice-input.service || true
    fi
fi

echo
echo "==> 完成"
echo "    安装目录: $INSTALL_DIR"
echo "    快捷键:   Super+Alt+V 开始/停止, Super+Alt+X 取消"
echo "    日志:     $INSTALL_DIR/voice_input.log"
echo "    自检:     $INSTALL_DIR/venv/bin/python $INSTALL_DIR/voice_input.py --selftest ${INSTALL_DIR}/selftest.wav"
