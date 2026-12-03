# SPDX-License-Identifier: GPL-3.0-or-later
"""本机 UI 配置（不进文档、不进仓库）。

只存界面偏好，不存 token 等敏感信息：`~/.config/titlefx/ui.json`。
"""

from __future__ import annotations

import json
import os

CONFIG = os.path.join(os.path.expanduser("~"), ".config", "titlefx", "ui.json")


def load(path: str | None = None) -> dict:
    target = path or CONFIG
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(values: dict, path: str | None = None) -> str:
    target = path or CONFIG
    data = load(target)
    data.update(values or {})
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target
