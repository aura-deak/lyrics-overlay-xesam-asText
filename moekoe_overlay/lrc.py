# -*- coding: utf-8 -*-
"""LRC 解析与当前行定位。"""

import re

# LRC 时间戳：[mm:ss] / [mm:ss.xx] / [mm:ss.xxx]，允许一行开头多个时间标签
_LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:\.\d{1,3})?)\]")


def parse_lrc(text):
    """把带时间戳的 LRC 文本解析为 [(时间秒, 歌词行), ...]，按时间升序。

    兼容一行多个时间标签（合并唱段）；无时间戳的行（元数据/空行）丢弃。
    返回 None 表示不是 LRC（没有任何时间标签），调用方按纯文本整段展示。
    """
    if not text:
        return None
    lines = []
    saw_timestamp = False
    for raw in text.splitlines():
        stamps = _LRC_TIME.findall(raw)
        if not stamps:
            continue
        saw_timestamp = True
        content = _LRC_TIME.sub("", raw).strip()
        if not content:
            continue
        for mm, ss in stamps:
            lines.append((int(mm) * 60.0 + float(ss), content))
    if not saw_timestamp:
        return None
    lines.sort(key=lambda item: item[0])
    return lines


def current_index(lines, position_seconds):
    """二分查找 position_seconds 对应的行号；开头之前返回 -1（不显示）。"""
    lo, hi = 0, len(lines) - 1
    result = -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if lines[mid][0] <= position_seconds:
            result = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return result
