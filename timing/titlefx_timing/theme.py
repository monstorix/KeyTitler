# SPDX-License-Identifier: GPL-3.0-or-later
"""统一的明暗主题。

一次把调色板、QSS 与自绘颜色都定下来：
- 默认跟随系统明暗（Qt 6.5 的 colorScheme），也可在文档设置里手选深色/浅色；
- 所有 Qt 对话框、消息框、面板共用同一套颜色，不再一半深一半浅；
- 图标优先取桌面主题图标，单色图标按主题前景提亮/压暗，缺图标时回退标准图标；
- GTK 平台风格会忽略部分调色板，遇到 gtk 风格时切到 Fusion 兜底。
"""

from __future__ import annotations

import os
import tempfile

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import (QColor, QIcon, QImage, QPainter, QPalette, QPixmap,
                          QPolygonF)
from PySide6.QtWidgets import QApplication, QStyle

SCHEMES = ("dark", "light")
PREFERENCES = ("auto", "dark", "light")
SETTING_KEY = "ui_theme"

COLORS = {
    "dark": {
        "window": "#14171d",
        "page": "#14171d",
        "surface": "#1a1f2b",
        "surface_hover": "#232a38",
        "input": "#10141b",
        "table": "#0d1117",
        "table_alt": "#121821",
        "header": "#171e29",
        "border": "#2b3140",
        "border_soft": "#232a36",
        "text": "#e6e9ef",
        "text_soft": "#d7dde8",
        "muted": "#8a94a6",
        "accent": "#1f6f4a",
        "accent_text": "#eafff4",
        "brand": "#5cf5a8",
        "checked_bg": "#2f3b2f",
        "checked_border": "#4f8a5f",
        "danger": "#ff7b72",
        "warning": "#ffb86b",
        "ok": "#9ad39a",
        "scroll_handle": "#2b3140",
        "tooltip_bg": "#1a1f2b",
        "tooltip_text": "#e6e9ef",
        "icon": "#d7dde8",
        # 时间线（自绘）
        "timeline_bg": "#151922",
        "lane_bg": "#1a1f2b",
        "lane_alt": "#171b25",
        "lane_grid": "#2b3140",
        "lane_block": "#2a3140",
        "lane_block_pub": "#26362d",
        "lane_block_place": "#1f242e",
        "lane_block_supp": "#2e2a22",
        "lane_border": "#3a4150",
        "lane_border_pub": "#4f8a5f",
        "lane_seg_bg": "#232a38",
        "lane_seg_current": "#2f3b2f",
        "lane_text": "#e6e9ef",
        "lane_muted": "#8a94a6",
        # 波形（自绘）
        "wave_bg": "#181a1e",
        "wave_curve": "#5aaa78",
        "wave_axis": "#46505a",
        "wave_text": "#8c8c96",
        "wave_cue": "#d2aa46",
        "wave_cue_edge": "#f5d782",
        "wave_cue_label": "#dcdcdc",
        "wave_card": "#ce803e",
        "wave_card_edge": "#ebb478",
        "wave_card_label": "#f5e1c8",
        "wave_start": "#78c8a0",
        "wave_playhead": "#eb5a5a",
        "wave_cursor": "#78b4eb",
        "wave_overview_bg": "#282c32",
        "wave_overview": "#78b4eb",
    },
    "light": {
        "window": "#eef1f5",
        "page": "#ffffff",
        "surface": "#f4f6f9",
        "surface_hover": "#e6ebf1",
        "input": "#ffffff",
        "table": "#ffffff",
        "table_alt": "#f6f8fa",
        "header": "#eef2f6",
        "border": "#c9d2dc",
        "border_soft": "#dde4ec",
        "text": "#1b2430",
        "text_soft": "#2a3442",
        "muted": "#5d6878",
        "accent": "#2f7d5b",
        "accent_text": "#ffffff",
        "brand": "#1f7a4d",
        "checked_bg": "#dff0e7",
        "checked_border": "#4f8a5f",
        "danger": "#b3261e",
        "warning": "#8a5a00",
        "ok": "#2f7d5b",
        "scroll_handle": "#bcc6d2",
        "tooltip_bg": "#1b2430",
        "tooltip_text": "#f4f6f9",
        "icon": "#2a3442",
        # 时间线（自绘）
        "timeline_bg": "#f7f9fb",
        "lane_bg": "#ffffff",
        "lane_alt": "#f5f7fa",
        "lane_grid": "#dde3ea",
        "lane_block": "#e8edf3",
        "lane_block_pub": "#e3f1e8",
        "lane_block_place": "#f1f3f6",
        "lane_block_supp": "#f7efe2",
        "lane_border": "#c6d0da",
        "lane_border_pub": "#4f8a5f",
        "lane_seg_bg": "#e9eef4",
        "lane_seg_current": "#dff0e7",
        "lane_text": "#1b2430",
        "lane_muted": "#5d6878",
        # 波形（自绘）
        "wave_bg": "#f2f4f7",
        "wave_curve": "#2f7d5b",
        "wave_axis": "#c3ccd6",
        "wave_text": "#5d6878",
        "wave_cue": "#b58a1f",
        "wave_cue_edge": "#8a6610",
        "wave_cue_label": "#6b5a20",
        "wave_card": "#c96f2e",
        "wave_card_edge": "#a85a1f",
        "wave_card_label": "#7a4a1c",
        "wave_start": "#2f7d5b",
        "wave_playhead": "#c62828",
        "wave_cursor": "#1f6fb2",
        "wave_overview_bg": "#d9e0e8",
        "wave_overview": "#1f6fb2",
    },
}

_current = "dark"
_applied_for = None
_system_palette = None       # 首次解析前的系统调色板（之后会被主题改掉）


# ---------------------------------------------------------------------------
# 解析与切换
# ---------------------------------------------------------------------------


def normalize(preference: str | None) -> str:
    value = str(preference or "auto").lower()
    return value if value in PREFERENCES else "auto"


def system_scheme(app=None) -> str:
    """读系统明暗；老 Qt 或读不到时按系统窗口底色亮度判断。"""
    global _system_palette
    app = app or QApplication.instance()
    if app is None:
        return "dark"
    try:
        scheme = app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
        if scheme == Qt.ColorScheme.Light:
            return "light"
    except (AttributeError, RuntimeError, TypeError):
        pass
    try:
        if _system_palette is None:
            # 必须在 apply 改调色板之前抓一份，否则“自动”会跟着上次主题跑。
            _system_palette = QPalette(app.palette())
        lightness = _system_palette.color(QPalette.Window).lightness()
    except (AttributeError, RuntimeError):
        return "dark"
    return "dark" if lightness < 128 else "light"


def resolve(preference: str | None, app=None) -> str:
    value = normalize(preference)
    return value if value in SCHEMES else system_scheme(app)


def current() -> str:
    return _current


def colors() -> dict:
    return COLORS[_current]


def color(role: str) -> QColor:
    return QColor(COLORS[_current].get(role, COLORS[_current]["text"]))


def text_css(role: str = "text", extra: str = "") -> str:
    return "color:%s;%s" % (COLORS[_current].get(role, COLORS[_current]["text"]), extra)


def muted(widget) -> None:
    """让标签跟随主题的次要文字色；调色板一变就自动更新。"""
    widget.setForegroundRole(QPalette.PlaceholderText)


# ---------------------------------------------------------------------------
# 应用
# ---------------------------------------------------------------------------


def _style_is_gtk(name: str | None) -> bool:
    """GTK 平台风格会忽略部分调色板/QSS，需要 Fusion 兜底。"""
    return "gtk" in str(name or "").lower()


def _ensure_style(app: QApplication) -> None:
    try:
        name = str(app.style().name() or "")
    except (AttributeError, RuntimeError):
        name = ""
    if _style_is_gtk(name):
        app.setStyle("Fusion")


def _ensure_icon_theme() -> None:
    """补上系统图标目录并挑一个装了的常见主题，GTK/XApps 环境也能取到图标。"""
    try:
        current = str(QIcon.themeName() or "")
    except (AttributeError, RuntimeError):
        current = ""
    try:
        roots = list(QIcon.themeSearchPaths() or [])
    except (AttributeError, RuntimeError):
        roots = []
    for extra in (os.path.expanduser("~/.local/share/icons"),
                  os.path.expanduser("~/.icons"),
                  "/usr/local/share/icons", "/usr/share/icons"):
        if extra not in roots:
            roots.append(extra)
    try:
        QIcon.setThemeSearchPaths(roots)
    except (AttributeError, RuntimeError):
        pass
    if current and current.lower() != "hicolor":
        return
    for candidate in ("Adwaita", "breeze", "Papirus", "Mint-Y", "Mint-X"):
        if any(os.path.isdir(os.path.join(root, candidate)) for root in roots):
            QIcon.setThemeName(candidate)
            return


def _palette(scheme: str) -> QPalette:
    values = COLORS[scheme]
    palette = QPalette()
    for role, key in ((QPalette.Window, "window"),
                      (QPalette.WindowText, "text"),
                      (QPalette.Base, "input"),
                      (QPalette.AlternateBase, "table_alt"),
                      (QPalette.Text, "text"),
                      (QPalette.Button, "surface"),
                      (QPalette.ButtonText, "text"),
                      (QPalette.BrightText, "danger"),
                      (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "accent_text"),
                      (QPalette.ToolTipBase, "tooltip_bg"),
                      (QPalette.ToolTipText, "tooltip_text"),
                      (QPalette.PlaceholderText, "muted"),
                      (QPalette.Link, "brand"),
                      (QPalette.LinkVisited, "brand")):
        palette.setColor(role, QColor(values[key]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(values["muted"]))
    palette.setColor(QPalette.Disabled, QPalette.Highlight,
                     QColor(values["border"]))
    palette.setColor(QPalette.Disabled, QPalette.HighlightedText,
                     QColor(values["muted"]))
    return palette


def apply(app=None, preference: str | None = None) -> str:
    """应用主题；传 preference 时顺便解析自动/深色/浅色。返回最终 scheme。"""
    global _current, _applied_for
    app = app or QApplication.instance()
    scheme = resolve(preference, app)
    _current = scheme
    if app is None:
        return scheme
    _ensure_style(app)
    _ensure_icon_theme()
    app.setPalette(_palette(scheme))
    app.setStyleSheet(qss())
    _applied_for = app
    return scheme


def ensure(app=None) -> None:
    """主窗口自己构造（测试/被插件拉起）时保证主题已生效一次。"""
    app = app or QApplication.instance()
    if app is None or _applied_for is app:
        return
    from . import settings
    apply(app, settings.load().get(SETTING_KEY))


def set_preference(preference: str, app=None) -> str:
    from . import settings
    value = normalize(preference)
    try:
        settings.save({SETTING_KEY: value})
    except OSError:
        pass                      # 只读 home 也要能临时切主题
    return apply(app, value)


# ---------------------------------------------------------------------------
# 图标
# ---------------------------------------------------------------------------


def _monochrome(image: QImage) -> bool:
    """单色图标（符号图标）才提亮；彩色图标保持原样。"""
    samples = []
    step = max(1, image.width() // 24)
    for y in range(0, image.height(), step):
        for x in range(0, image.width(), step):
            value = image.pixelColor(x, y)
            if value.alpha() >= 32:
                samples.append((value.red(), value.green(), value.blue()))
                if len(samples) >= 96:
                    break
        if len(samples) >= 96:
            break
    if not samples:
        return False
    return max(max(item) - min(item) for item in samples) <= 28


def adapt_icon(icon: QIcon) -> QIcon:
    """把单色主题图标染成当前主题的前景色，深色下不再黑成一片。"""
    if icon is None or icon.isNull():
        return icon
    size = QSize(32, 32)
    pixmap = icon.pixmap(size)
    if pixmap.isNull():
        return icon
    image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32)
    if not _monochrome(image):
        return icon
    tinted = QPixmap.fromImage(image)
    painter = QPainter(tinted)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(tinted.rect(), color("icon"))
    painter.end()
    return QIcon(tinted)


def icon(*names, fallback=None) -> QIcon:
    """桌面主题图标 → 单色提亮 → 标准图标兜底；都没有就返回空（按钮留文字）。"""
    for name in names:
        if not name:
            continue
        for candidate in (name, name + "-symbolic"):
            if QIcon.hasThemeIcon(candidate):
                return adapt_icon(QIcon.fromTheme(candidate))
    app = QApplication.instance()
    if fallback is not None and app is not None:
        try:
            return adapt_icon(app.style().standardIcon(fallback))
        except (AttributeError, TypeError):
            return QIcon()
    return QIcon()


# ---------------------------------------------------------------------------
# QSS
# ---------------------------------------------------------------------------

QSS_TEMPLATE = """
QMainWindow, QDialog { background: %(window)s; }
QMenuBar { background: %(window)s; color: %(text)s; border-bottom: 1px solid %(border_soft)s; }
QMenuBar::item { background: transparent; padding: 3px 8px; }
QMenuBar::item:selected { background: %(surface_hover)s; color: %(text)s; }
QMenu { background: %(surface)s; color: %(text)s; border: 1px solid %(border)s; }
QMenu::item { padding: 4px 18px; }
QMenu::item:selected { background: %(accent)s; color: %(accent_text)s; }
QMenu::item:disabled { color: %(muted)s; }
QMenu::separator { height: 1px; background: %(border)s; margin: 4px 8px; }
QToolBar { background: %(window)s; border: 0; border-bottom: 1px solid %(border_soft)s; spacing: 3px; }
QToolBar::separator { background: %(border)s; width: 1px; margin: 4px; }
QStatusBar { background: %(window)s; color: %(muted)s; border-top: 1px solid %(border_soft)s; }
QStatusBar QLabel { color: %(muted)s; }
QStatusBar QToolButton { color: %(text)s; background: transparent; border: 0; }
QToolButton { color: %(text)s; background: transparent; border: 1px solid transparent;
              border-radius: 3px; padding: 2px 6px; }
QToolButton:hover { background: %(surface_hover)s; }
QToolButton:pressed { background: %(surface)s; }
QToolButton:checked { background: %(checked_bg)s; color: %(text)s;
                      border-color: %(checked_border)s; }
QToolButton:disabled { color: %(muted)s; }
QToolButton::menu-button { background: transparent; border: 0; width: 14px; }
QToolButton::menu-button:hover { background: %(border_soft)s; }
QToolButton[menuArrow="true"] { padding-right: 16px; }
QToolButton[menuArrow="true"]::menu-indicator { image: url("%(menu_arrow)s");
    subcontrol-origin: padding; subcontrol-position: center right; right: 3px; }
QLineEdit, QPlainTextEdit, QTextEdit { background: %(input)s; color: %(text)s;
    border: 1px solid %(border)s; border-radius: 3px; padding: 2px 4px;
    selection-background-color: %(accent)s; selection-color: %(accent_text)s; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: %(brand)s; }
QComboBox QAbstractItemView { background: %(input)s; color: %(text)s;
    border: 1px solid %(border)s; selection-background-color: %(accent)s;
    selection-color: %(accent_text)s; }
QPushButton { background: %(surface)s; color: %(text)s; border: 1px solid %(border)s;
              border-radius: 3px; padding: 3px 8px; }
QPushButton:hover { background: %(surface_hover)s; }
QPushButton:pressed { background: %(border_soft)s; }
QPushButton:disabled { color: %(muted)s; }
QPushButton:default { border-color: %(brand)s; }
QCheckBox, QRadioButton { color: %(text)s; }
QGroupBox { color: %(text)s; background: transparent; border: 1px solid %(border_soft)s;
            border-radius: 4px; margin-top: 8px; padding-top: 4px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 3px; }
QTableView, QTreeWidget, QTableWidget, QListWidget { background: %(table)s; color: %(text)s;
    border: 1px solid %(border_soft)s; gridline-color: %(border_soft)s;
    alternate-background-color: %(table_alt)s; selection-background-color: %(accent)s;
    selection-color: %(accent_text)s; }
QTableView::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
    background: %(accent)s; color: %(accent_text)s; }
QHeaderView::section { background: %(header)s; color: %(muted)s; border: 0;
    border-right: 1px solid %(border_soft)s; padding: 3px; }
QTabWidget::pane { border: 0; background: %(page)s; }
QTabBar::tab { background: %(surface)s; color: %(muted)s; padding: 3px 10px;
    border: 1px solid %(border_soft)s; border-bottom: 0; }
QTabBar::tab:hover { background: %(surface_hover)s; }
QTabBar::tab:selected { background: %(page)s; color: %(text)s; }
QScrollBar:vertical { background: %(page)s; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: %(scroll_handle)s; border-radius: 4px;
    min-height: 20px; }
QScrollBar:horizontal { background: %(page)s; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: %(scroll_handle)s; border-radius: 4px;
    min-width: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QToolTip { background: %(tooltip_bg)s; color: %(tooltip_text)s; border: 1px solid %(border)s;
    padding: 3px; }
QSplitter::handle { background: %(border_soft)s; }
QDialogButtonBox { background: transparent; }
QMessageBox { background: %(window)s; }
QMessageBox QLabel { color: %(text)s; }
QProgressBar { background: %(input)s; color: %(text)s; border: 1px solid %(border)s;
    border-radius: 3px; text-align: center; }
QProgressBar::chunk { background: %(accent)s; }
QSlider::groove:horizontal { background: %(border_soft)s; height: 4px; border-radius: 2px; }
QSlider::handle:horizontal { background: %(brand)s; width: 12px; margin: -5px 0;
    border-radius: 6px; }
QWidget#inspector_panel { background: %(page)s; border-left: 1px solid %(border_soft)s; }
QWidget#inspector_panel QGroupBox { color: %(text)s; background: transparent;
    border: 1px solid %(border_soft)s; border-radius: 4px; margin-top: 8px;
    padding-top: 4px; }
QWidget#timeline_page { background: %(page)s; }
QWidget#rail { background: %(page)s; border-right: 1px solid %(border_soft)s; }
QWidget#rail QToolButton { color: %(text)s; font-size: 11px; background: transparent;
    border: 1px solid transparent; border-radius: 4px; padding: 2px; }
QWidget#rail QToolButton:hover { background: %(surface_hover)s; }
QWidget#rail QToolButton:checked { background: %(checked_bg)s; color: %(text)s;
    border-color: %(checked_border)s; }
QWidget#rail QFrame { color: %(border)s; }
QFrame#divider { background: %(border)s; border: 0; }
QLabel#context_label { color: %(muted)s; font-size: 11px;
    border-bottom: 1px solid %(border_soft)s; padding-bottom: 2px; }
QListWidget#insert_palette { background: %(surface)s; color: %(text)s;
    border: 1px solid %(border)s; border-radius: 4px; }
QListWidget#insert_palette::item { padding: 4px 6px; }
#bottom_drawer { background: %(window)s; border: 1px solid %(border)s; border-radius: 6px; }
#preview_pip { background: %(window)s; border: 1px solid %(border)s; border-radius: 6px; }
QLabel[role="muted"] { color: %(muted)s; }
QLabel[role="hint"] { color: %(muted)s; font-size: 12px; padding: 12px; }
QLabel[role="title"] { color: %(text)s; font-weight: bold; }
QToolButton[segmentTab="true"] { color: %(muted)s; padding: 2px 8px; border: 0; }
QToolButton[segmentTab="true"]:checked { color: %(brand)s;
    border-bottom: 2px solid %(brand)s; }
QLineEdit#inline_cue_edit { background: %(input)s; color: %(text)s;
    border: 1px solid %(brand)s; border-radius: 3px; padding: 0 4px; }
"""


def _ensure_arrow(scheme: str) -> str:
    """生成当前主题的下拉箭头 PNG：QSS 的 menu-indicator 只认图片。"""
    folder = os.path.join(tempfile.gettempdir(), "titlefx-theme")
    path = os.path.join(folder, "chevron-%s.png" % scheme)
    if os.path.exists(path):
        return path.replace("\\", "/")
    try:
        os.makedirs(folder, exist_ok=True)
        image = QImage(12, 12, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS[scheme]["muted"]))
        painter.drawPolygon(QPolygonF([QPointF(2.5, 4.0), QPointF(9.5, 4.0),
                                       QPointF(6.0, 8.5)]))
        painter.end()
        image.save(path)
    except (OSError, RuntimeError):
        return ""
    return path.replace("\\", "/")


def qss() -> str:
    values = dict(COLORS[_current])
    values["menu_arrow"] = _ensure_arrow(_current)
    return QSS_TEMPLATE % values
