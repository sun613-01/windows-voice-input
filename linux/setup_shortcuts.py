#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""注册/更新 GNOME 自定义快捷键：Super+Alt+V 开始/停止，Super+Alt+X 取消。"""
import ast
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
SCHEMA_PREFIX = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:"
MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
HOTKEY = os.path.join(SCRIPT_DIR, "voice-hotkey.sh")

BINDINGS = [
    ("voice-input-toggle", "语音输入 开始/停止", HOTKEY + " toggle", "<Super><Alt>v"),
    ("voice-input-cancel", "语音输入 取消", HOTKEY + " cancel", "<Super><Alt>x"),
]


def gs(*args):
    r = subprocess.run(["gsettings", *args], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr.strip(), file=sys.stderr)
    return r.returncode, r.stdout.strip()


def main():
    _, out = gs("get", MEDIA_SCHEMA, "custom-keybindings")
    s = out[4:] if out.startswith("@as ") else out
    try:
        current = ast.literal_eval(s) if s else []
    except Exception:
        current = []
    paths = []
    for key, name, command, binding in BINDINGS:
        path = BASE + key + "/"
        schema = SCHEMA_PREFIX + path
        for k, v in (("name", name), ("command", command), ("binding", binding)):
            gs("set", schema, k, v)
        print(key, "binding:", binding, "command:", command)
        paths.append(path)
    others = [p for p in current if p not in paths]
    merged = others + paths
    gs("set", MEDIA_SCHEMA, "custom-keybindings", str(merged))
    print("registered:", merged)
    return 0


if __name__ == "__main__":
    sys.exit(main())
