# -*- coding: utf-8 -*-
"""配置文件读写：~/.config/lyrics-overlay-xesam-asText/config.json。"""

import json

from lyrics_overlay.constants import CONFIG_DIR, CONFIG_FILE


def load_config():
    """读本地配置文件；不存在或损坏时返回空 dict（全部用默认值）。"""
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError:
        pass  # 配置写不进去只影响下次启动的默认值，运行不受影响
