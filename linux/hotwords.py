# -*- coding: utf-8 -*-
"""个人热词纠错：把语音识别常听错的词在上屏前替换掉。

仓库默认不带任何个人词条。个人词表放在同目录的 hotwords_local.py
（已被 .gitignore 忽略，不会随仓库公开），格式：

    HOTWORDS = [
        ('识别错词', '正确词', None),          # 总是替换
        ('识别错词', '正确词', r'后缀正则'),    # 后面接这些词时不替换
    ]
"""
import re

HOTWORDS = []
try:
    from hotwords_local import HOTWORDS as _LOCAL_HOTWORDS
    HOTWORDS = list(_LOCAL_HOTWORDS)
except Exception:
    pass

USE_HOTWORDS = True


def apply_hotwords(text):
    """按 HOTWORDS 替换。返回替换后的文本和替换次数。"""
    if not text or not USE_HOTWORDS:
        return text, 0
    n = 0
    for entry in HOTWORDS:
        try:
            wrong, right, guard = entry
        except (TypeError, ValueError):
            continue
        if not isinstance(wrong, str) or not isinstance(right, str) or not wrong:
            continue
        if wrong not in text:
            continue

        def repl(m, _right=right, _guard=guard):
            nonlocal n
            if _guard:
                try:
                    if re.match(_guard, text[m.end():]):
                        return m.group(0)
                except re.error:
                    return m.group(0)
            n += 1
            return _right

        text = re.sub(re.escape(wrong), repl, text)
    return text, n


if __name__ == '__main__':
    out, changes = apply_hotwords('这是一段测试文本')
    print(f'loaded local hotwords: {len(HOTWORDS)}, sample={out!r}, changes={changes}')
