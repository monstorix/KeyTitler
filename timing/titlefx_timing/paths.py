# SPDX-License-Identifier: GPL-3.0-or-later
"""本机目录：配置、数据、缓存。

Linux/macOS 走 XDG：`~/.config/titlefx`、`~/.local/share/titlefx`、`~/.cache/titlefx`；
Windows 走 `%APPDATA%\\titlefx`（配置）与 `%LOCALAPPDATA%\\titlefx`（数据、缓存）。
三个环境变量可整体覆盖：`TITLEFX_CONFIG_DIR` / `TITLEFX_DATA_DIR` / `TITLEFX_CACHE_DIR`。

只负责算路径（外加按需建目录），读写仍由调用方决定。
"""

from __future__ import annotations

import os


def _override(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _windows() -> bool:
    return os.name == "nt"


def _home(*parts: str) -> str:
    return os.path.join(os.path.expanduser("~"), *parts)


def _ensure(folder: str) -> str:
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        pass
    return folder


def config_dir() -> str:
    folder = _override("TITLEFX_CONFIG_DIR")
    if folder:
        return folder
    if _windows():
        return os.path.join(os.environ.get("APPDATA") or _home("AppData", "Roaming"), "titlefx")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or _home(".config"), "titlefx")


def data_dir() -> str:
    folder = _override("TITLEFX_DATA_DIR")
    if folder:
        return folder
    if _windows():
        return os.path.join(os.environ.get("LOCALAPPDATA") or _home("AppData", "Local"), "titlefx")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or _home(".local", "share"), "titlefx")


def cache_dir() -> str:
    folder = _override("TITLEFX_CACHE_DIR")
    if folder:
        return folder
    if _windows():
        base = os.environ.get("LOCALAPPDATA") or _home("AppData", "Local")
        return os.path.join(base, "titlefx", "cache")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or _home(".cache"), "titlefx")


def ensure(folder: str) -> str:
    """建好目录再返回它（只用于确实要写文件的地方）。"""
    return _ensure(folder)
