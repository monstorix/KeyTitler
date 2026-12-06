# SPDX-License-Identifier: GPL-3.0-or-later
"""界面语言与文案目录。

中文是源语言；英文目录放在 `data/i18n/en.json`。界面在控件
显示前统一套用目录，避免每个 setText 调用点自己判断语言。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit,
                               QMenu, QTabWidget, QWidget)

LANGUAGES = {"zh-Hans": "简体中文", "en": "English"}
DEFAULT = "zh-Hans"
_CATALOG_DIR = Path(__file__).with_name("data") / "i18n"
_current = DEFAULT
_catalog: dict[str, str] = {}
_loaded_for = ""
_busy: set = set()


def normalize(code: str | None) -> str:
    value = str(code or "").strip().replace("_", "-").lower()
    if value.startswith("en"):
        return "en"
    return DEFAULT


def resolve(code: str | None) -> str:
    """空值表示跟随系统；无法识别时回落到中文。"""
    if code:
        return normalize(code)
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name, "")
        if value:
            return normalize(value)
    return DEFAULT


def language() -> str:
    return _current


def language_name(code: str) -> str:
    return LANGUAGES.get(normalize(code), LANGUAGES[DEFAULT])


def available() -> list[tuple[str, str]]:
    return list(LANGUAGES.items())


def set_language(code: str | None) -> None:
    global _current, _catalog, _loaded_for
    _current = resolve(code)
    if _current == "zh-Hans":
        _catalog = {}
        _loaded_for = _current
        return
    if _loaded_for != _current:
        data: dict = {}
        try:
            with open(_CATALOG_DIR / f"{_current}.json", "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                data = {str(key): str(value) for key, value in loaded.items() if value}
        except (OSError, ValueError):
            data = {}
        _catalog = data
        _loaded_for = _current


def T(text: str) -> str:
    if not text or _current == "zh-Hans":
        return text
    return _catalog.get(text, text)


def brand() -> str:
    return "KeyTitler" if _current == "en" else "KeyTitler 键幕"


def _set_text(widget, value: str | None) -> None:
    if value:
        widget.setText(T(value))


def translate_widget_tree(root: QWidget | QObject) -> None:
    """把一棵已建好的控件树里的静态中文换成当前语言。"""
    if root is None or _current == "zh-Hans" or root in _busy:
        return
    _busy.add(root)
    try:
        _translate_widget_tree(root)
    finally:
        _busy.discard(root)


def _translate_widget_tree(root: QWidget | QObject) -> None:
    widgets = [root] if isinstance(root, QWidget) else []
    widgets.extend(root.findChildren(QWidget))
    for widget in widgets:
        if isinstance(widget, QAbstractButton):
            _set_text(widget, widget.text())
        if isinstance(widget, QLabel):
            _set_text(widget, widget.text())
        if isinstance(widget, QGroupBox):
            widget.setTitle(T(widget.title()))
        if isinstance(widget, QLineEdit) and widget.placeholderText():
            widget.setPlaceholderText(T(widget.placeholderText()))
        if isinstance(widget, QTabWidget):
            for index in range(widget.count()):
                widget.setTabText(index, T(widget.tabText(index)))
        if widget.windowTitle():
            widget.setWindowTitle(T(widget.windowTitle()))
        if widget.toolTip():
            widget.setToolTip(T(widget.toolTip()))
        if widget.statusTip():
            widget.setStatusTip(T(widget.statusTip()))
        if isinstance(widget, QComboBox):
            widget.blockSignals(True)
            for index in range(widget.count()):
                widget.setItemText(index, T(widget.itemText(index)))
            widget.blockSignals(False)
        if isinstance(widget, QMenu):
            widget.setTitle(T(widget.title()))
            for action in widget.actions():
                if action.text():
                    action.setText(T(action.text()))
                if action.toolTip():
                    action.setToolTip(T(action.toolTip()))
        for action in widget.actions():
            if action.text():
                action.setText(T(action.text()))
            if action.toolTip():
                action.setToolTip(T(action.toolTip()))


class _ShowTranslator(QObject):
    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Show and isinstance(watched, QWidget)
                and watched.isWindow()):
            translate_widget_tree(watched)
        return False


_FILTER = None


def install(app) -> None:
    """让每个即将显示的窗口（含对话框）自动套用目录。"""
    global _FILTER
    if _FILTER is None:
        _FILTER = _ShowTranslator(app)
    app.installEventFilter(_FILTER)
