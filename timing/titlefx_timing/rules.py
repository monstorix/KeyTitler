# SPDX-License-Identifier: GPL-3.0-or-later
"""规则数据：按**语言**一份配置，断句/标点/禁则/词表都在里面。

    data/languages/zh-Hans.json   中文（按字断）
    data/languages/en.json        英文（按词断）+ 词表

查找顺序（后者覆盖前者）：

    代码内置最小默认值 → timing/data/languages/<语言>.json → ~/.local/share/titlefx/languages/<语言>.json

所以自定义规则不必动代码：拷一份 JSON 到用户目录改就行；
换语言也只换 `doc.language`。
"""

from __future__ import annotations

import copy
import json
import os

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
USER_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "titlefx", "data")
LANG_DIR = os.path.join(DATA_DIR, "languages")
USER_LANG_DIR = os.path.join(USER_DIR, "languages")

_cache: dict = {}


def data_dirs() -> list:
    return [DATA_DIR, USER_DIR]


def _merge(base: dict, extra: dict) -> dict:
    """递归合并：字典逐键合并，列表/标量整体替换。"""
    merged = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load(name: str, defaults: dict | None = None, extra_dirs=()) -> dict:
    """读一份规则数据：内置默认值 + 仓库数据 + （可选）额外目录 + 用户目录。"""
    key = (name, tuple(extra_dirs))
    if key in _cache:
        return _cache[key]
    data = copy.deepcopy(defaults or {})
    for folder in [DATA_DIR] + list(extra_dirs) + [USER_DIR]:
        path = os.path.join(folder, "%s.json" % name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = _merge(data, json.load(handle))
        except (OSError, ValueError):
            continue
    _cache[key] = data
    return data


def merge(base: dict, extra: dict) -> dict:
    return _merge(base, extra)


def language_ids() -> list:
    """可用语言（内置 + 用户目录），排好序。"""
    found = []
    for folder in (LANG_DIR, USER_LANG_DIR):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(".json") and name[:-5] not in found:
                found.append(name[:-5])
    return sorted(found)


def load_language(language: str = "zh-Hans", extra_dirs=()) -> dict:
    """读一份语言配置：仓库数据 + （可选）额外目录 + 用户覆盖（递归合并）。"""
    language = language or "zh-Hans"
    key = ("language", language, tuple(extra_dirs))
    if key in _cache:
        return _cache[key]
    data: dict = {}
    for folder in [LANG_DIR] + list(extra_dirs) + [USER_LANG_DIR]:
        path = os.path.join(folder, "%s.json" % language)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = _merge(data, json.load(handle))
        except (OSError, ValueError):
            continue
    data.setdefault("id", language)
    data.setdefault("mode", "chars")
    data.setdefault("name", language)
    _cache[key] = data
    return data


def refresh() -> None:
    """丢掉缓存（改完数据文件后调用）。"""
    _cache.clear()
