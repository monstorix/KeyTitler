# SPDX-License-Identifier: GPL-3.0-or-later
"""KeyTitler 打轴台：键盘打轴、字幕设计，发布成 Kinoklip 的 Title 剪辑。"""

import json
import os

from .i18n import T

__version__ = "0.2.0"


def build_label() -> str:
    """返回“版本 + 打包信息”，用来确认当前跑的是哪份代码。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return "%s (%s)" % (__version__, T("源码"))
    return "%s (%s, %s)" % (__version__, data.get("commit") or "?",
                            data.get("built_at") or "?")
