# SPDX-License-Identifier: GPL-3.0-or-later
"""打轴台主窗口（PySide6）。

左边是 cue 表（唯一编辑面），右边是波形 + 走带。时间线只当预览：
发布后由人在 Kinoklip 里把块拖到对白起点。
"""

from __future__ import annotations

from .i18n import T

import copy
import hashlib
import math
import os
import shutil
import sys
import tempfile
import threading
import time

from PySide6.QtCore import QEvent, QEventLoop, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QFont, QImage,
                          QCursor, QKeySequence, QPainter, QPalette, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox,
                               QApplication,
                               QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QFrame, QLabel,
                               QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QDoubleSpinBox,
                               QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTableView,
                               QTabWidget, QToolBar, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import build_label, checkup, doc as docmod
from . import hostctx, i18n, paths, projectbind, settings, theme
from . import manuscript, media, publish, rundown, segmentation, snippet as snippetmod, timeline
from . import template as tplmod
from .audio import Player
from .kino import Kino, KinoError
from .preview import PreviewLabel, Previewer
from .cardui import CardDialog, CardPanel, TRANSITIONS
from .styledlg import StyleDialog
from .objecttable import (COLUMNS, COL_KIND, COL_IN, COL_OUT, COL_DUR,
                          COL_CHARS, COL_CPS, COL_TEXT, COL_SEGMENT, NEWLINE,
                          ObjectTableModel)
from .takeoverdlg import TakeoverDialog
from .timeline_sync import TimelineSyncDialog
from .rundowndlg import (RundownDialog, RundownPanel, move_entry_with_ripple,
                         trim_cue_time)
from .lanetimeline import InsertPalette, LaneTimeline

KIND_LABELS = {"vo": T("正文"), "sync": T("同期声"), "live": T("现场声")}
SPEECH_KINDS = ("sync", "live")

# 镜头是时间线之上的呈现滤镜：只改强调车道、插入面板、底部默认页与发布默认值，
# 不卸载时间线、不重建文档模型。条与图文都是 Card，按车道/模板分组。
LENS_ORDER = ("timing", "graphics", "bars", "publish")
LENS_LABELS = {"timing": T("打轴"), "graphics": T("图文"),
               "bars": T("条"), "publish": T("发布")}
# 主界面任务轨只有三个任务；“卡片”保留全屏/叠加两个子镜头。
TASK_ORDER = ("timing", "cards", "publish")
TASK_LABELS = {"timing": T("打轴"), "cards": T("卡片"), "publish": T("发布")}
LENS_ALIASES = {"cards": "graphics"}
LENS_FILTER = {"timing": "cue", "graphics": "card",
               "bars": "card", "publish": "all"}
LENS_EMPHASIS = {"timing": ("subtitle",), "graphics": ("fullscreen",),
                 "bars": ("overlay", "aux"), "publish": ()}
LENS_PALETTE = {"timing": ("cue",), "graphics": ("graphic",),
                "bars": ("bar",), "publish": ()}
LENS_BOTTOM = {"timing": "list", "graphics": "list",
               "bars": "list", "publish": "conflict"}
LENS_PUBLISH = {"timing": "subtitle", "graphics": "card",
                "bars": "card", "publish": "all"}


def _tint(role: str, alpha: int | None = None) -> QColor:
    value = theme.color(role)
    if alpha is not None:
        value.setAlpha(alpha)
    return value


def themed_icon(*names):
    """桌面主题图标：单色图标按明暗提亮/压暗，缺图标返回空（按钮留文字）。"""
    return theme.icon(*names)


class Waveform(QWidget):
    """整段媒体的波形 + 字幕条 + 卡片带 + 播放头；点一下定位。"""

    seeked = Signal(float)
    cardClicked = Signal(int)
    cueEdgePressed = Signal(int, str)
    cueEdgeDragged = Signal(int, str, int)
    cueEdgeReleased = Signal()
    viewChanged = Signal(float, float)   # 视窗起点/跨度（秒）

    EDGE_PX = 6
    MIN_SPAN = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.samples = None
        self.rate = media.RATE
        self.duration_s = 0.0
        self.playhead_s = 0.0
        self.cursor_s = 0.0
        self.document = None
        self.message = T("波形未载入：请先执行「获取时间轴声音…」或「打开文件…」")
        self.starts: list = []      # 语音段起点（秒），在波形上画成细虚线
        self.view_start = 0.0       # 时间窗起点（秒）；view_span=0 表示全览
        self.view_span = 0.0
        self.setMinimumHeight(96)
        self.setMinimumWidth(200)
        self.setMouseTracking(True)
        self._bg = None
        self._bg_for = None
        self._drag = None          # (cue index, "start"|"end")
        self._hover_edge = None

    @staticmethod
    def _safe_seconds(seconds) -> float:
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(value) or value < 0.0:
            return 0.0
        return value

    def set_media(self, samples, rate: int, duration_s: float, message: str = "") -> None:
        try:
            duration = float(duration_s)
        except (TypeError, ValueError):
            duration = 0.0
        if not math.isfinite(duration) or duration < 0.0:
            duration = 0.0
        self.samples, self.rate, self.duration_s = samples, rate, duration
        self.message = message
        self.view_start = 0.0
        self.view_span = 0.0
        # 换文档/换音频时旧走带位置不能带到新时长上（0 时长会放大成天文坐标）。
        self.playhead_s = 0.0
        self.cursor_s = 0.0
        self._bg = None
        self.update()

    def set_document(self, document) -> None:
        self.document = document
        self._bg = None
        self.update()

    def set_playhead(self, seconds: float) -> None:
        seconds = self._safe_seconds(seconds)
        if self.view_span > 0 and self.duration_s > 0:
            left = self._left()
            span = self._span()
            if seconds < left + span * 0.05 or seconds > left + span * 0.9:
                self.set_view(seconds - span * 0.2, span)
        if abs(seconds - self.playhead_s) < 1e-4:
            return
        self.playhead_s = seconds
        self.update()

    def set_cursor(self, seconds: float) -> None:
        seconds = self._safe_seconds(seconds)
        if abs(seconds - self.cursor_s) < 1e-4:
            return
        self.cursor_s = seconds
        self.update()

    def set_starts(self, times) -> None:
        """语音段起点（秒）：吸附的依据，画出来才能“看得见”。"""
        self.starts = list(times or [])
        self._bg = None
        self.update()

    # ---- 坐标 ----
    def _span(self) -> float:
        if self.duration_s <= 0:
            return 1e-6
        if self.view_span <= 0:
            return self.duration_s
        return max(min(self.MIN_SPAN, self.duration_s), min(self.view_span, self.duration_s))

    def _left(self) -> float:
        return max(0.0, min(self.view_start, max(0.0, self.duration_s - self._span())))

    def _x_to_s(self, x: float) -> float:
        width = max(1, self.width())
        return self._left() + max(0.0, min(1.0, x / width)) * self._span()

    def _s_to_x(self, seconds: float) -> float:
        if self.duration_s <= 0:
            return 0.0
        span = self._span()
        if span <= 0:
            return 0.0
        try:
            value = (float(seconds) - self._left()) / span * max(0, self.width())
        except (TypeError, ValueError, ZeroDivisionError):
            return 0.0
        return value if math.isfinite(value) else 0.0

    def _visible(self, seconds: float) -> bool:
        return self._left() <= seconds <= self._left() + self._span()

    def set_view(self, start: float, span: float) -> None:
        if self.duration_s <= 0:
            self.view_start, self.view_span = 0.0, 0.0
        else:
            span = max(self.MIN_SPAN, min(float(span), self.duration_s))
            start = max(0.0, min(float(start), self.duration_s - span))
            self.view_start, self.view_span = start, span
        self._bg = None
        self.update()
        self.viewChanged.emit(self._left(), self._span())

    def reset_view(self) -> None:
        self.view_start, self.view_span = 0.0, 0.0
        self._bg = None
        self.update()
        self.viewChanged.emit(self._left(), self._span())

    def _snap_seconds(self, seconds: float, index: int, edge: str) -> float:
        """吸附到语音段起点或相邻 cue 的边界；阈值按屏幕像素换算。"""
        document = self.document
        if document is None or self.duration_s <= 0:
            return seconds
        fps = max(float(document.fps), 1e-6)
        candidates = list(self.starts)
        for cue in document.cues:
            candidates.append(cue.start / fps)
            candidates.append(cue.end / fps)
        threshold = self.EDGE_PX / max(1, self.width()) * self._span()
        best, distance = seconds, threshold
        for value in candidates:
            if not self._visible(value):
                continue
            gap = abs(value - seconds)
            if gap <= distance:
                best, distance = value, gap
        return best

    def _cue_edge_at(self, x: float, y: float):
        document = self.document
        if document is None or self.duration_s <= 0:
            return None
        top, bottom = self.height() * 0.08, self.height() * 0.22
        if not (top <= y <= bottom):
            return None
        fps = max(float(document.fps), 1e-6)
        for index, cue in enumerate(document.cues):
            if cue.end <= cue.start:
                continue
            for edge, seconds in (("start", cue.start / fps), ("end", cue.end / fps)):
                if abs(self._s_to_x(seconds) - x) <= self.EDGE_PX:
                    return index, edge
        return None

    def wheelEvent(self, event) -> None:
        if self.duration_s <= 0:
            return
        delta = event.angleDelta().y()
        if not delta:
            return
        if event.modifiers() & Qt.ShiftModifier:
            step = self._span() * (0.15 if delta > 0 else -0.15)
            self.set_view(self._left() + step, self._span())
            return
        anchor = self._x_to_s(event.position().x())
        old = self._span()
        factor = 0.8 if delta > 0 else 1.25
        span = max(self.MIN_SPAN, min(old * factor, self.duration_s))
        start = anchor - (anchor - self._left()) * (span / old)
        self.set_view(start, span)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.reset_view()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _update_cursor_shape(self, x: float, y: float) -> None:
        self._hover_edge = self._cue_edge_at(x, y)
        self.setCursor(Qt.SizeHorCursor if self._hover_edge else Qt.ArrowCursor)

    def mouseMoveEvent(self, event) -> None:
        x, y = event.position().x(), event.position().y()
        if self._drag is not None:
            index, edge = self._drag
            seconds = self._snap_seconds(self._x_to_s(x), index, edge)
            fps = max(float(self.document.fps), 1e-6) if self.document else 25.0
            self.cueEdgeDragged.emit(index, edge, int(round(seconds * fps)))
            return
        self._update_cursor_shape(x, y)
        super().mouseMoveEvent(event)

    # ---- 事件 ----
    def _card_at(self, x: float, y: float):
        """卡片带上的点击：返回卡片下标；不在带上返回 None。"""
        document = self.document
        if document is None or self.duration_s <= 0:
            return None
        top, bottom = self.height() * 0.74, self.height() * 0.96
        if not (top <= y <= bottom):
            return None
        fps = max(float(document.fps), 1e-6)
        for index, card in enumerate(document.cards):
            if card.end <= card.start:
                continue
            left = self._s_to_x(card.start / fps)
            right = self._s_to_x(card.end / fps)
            if left <= x <= max(left + 2, right):
                return index
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.duration_s > 0:
            edge = self._cue_edge_at(event.position().x(), event.position().y())
            if edge is not None:
                self._drag = edge
                self.setCursor(Qt.SizeHorCursor)
                self.cueEdgePressed.emit(*edge)
                return
            index = self._card_at(event.position().x(), event.position().y())
            if index is not None:
                self.cardClicked.emit(index)
                return
            seconds = self._x_to_s(event.position().x())
            self.cursor_s = seconds
            self.seeked.emit(seconds)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._drag is not None:
            self._drag = None
            self.setCursor(Qt.ArrowCursor)
            self.cueEdgeReleased.emit()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        ratio = max(1.0, self.devicePixelRatioF())
        if self._bg is None or self._bg_for != (self.width(), self.height(), ratio):
            self._bg = self._build_background()
            self._bg_for = (self.width(), self.height(), ratio)
        painter = QPainter(self)
        try:
            painter.drawPixmap(0, 0, self._bg)
            height = self.height()
            width = self.width()
            if self.duration_s <= 0:
                return
            for seconds, pen in (
                    (self.playhead_s, QPen(_tint("wave_playhead"), 1)),
                    (self.cursor_s, QPen(_tint("wave_cursor"), 1, Qt.DashLine))):
                x = self._s_to_x(seconds)
                if not math.isfinite(x) or x < -1 or x > width + 1:
                    continue
                painter.setPen(pen)
                x = max(0, min(width, int(x)))
                painter.drawLine(x, 0, x, height)
        finally:
            painter.end()

    def _build_background(self):
        """波形、字幕条与卡片带只在文档/尺寸变化时重画；走带时只叠播放头。"""
        ratio = max(1.0, self.devicePixelRatioF())
        pixmap = QPixmap(int(self.width() * ratio), int(self.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(_tint("wave_bg"))
        # QPainter on a pixmap with devicePixelRatio already works in logical
        # pixels; scaling here would apply the ratio twice and clip the drawing.
        painter = QPainter(pixmap)
        width = self.width()
        height = self.height()
        mid = height / 2.0

        left_s, span_s = self._left(), self._span()
        lows, highs = media.peaks(self.samples, self.rate, left_s, left_s + span_s, width)
        if lows is None:
            painter.setPen(_tint("wave_text"))
            painter.drawText(self.rect().adjusted(12, 6, -12, -6),
                             Qt.AlignCenter | Qt.TextWordWrap, self.message)
        else:
            pen = QPen(_tint("wave_curve"))
            painter.setPen(pen)
            for x in range(width):
                painter.drawLine(x, int(mid - highs[x] * mid * 0.95),
                                 x, int(mid - lows[x] * mid * 0.95))
            painter.setPen(QPen(_tint("wave_axis")))
            painter.drawLine(0, int(mid), width, int(mid))

        # 字幕条（文档帧 → 媒体秒）
        document = self.document
        if document is not None and self.duration_s > 0:
            fps = max(float(document.fps), 1e-6)
            for index, cue in enumerate(document.cues):
                if cue.end <= cue.start:
                    continue
                left = self._s_to_x(cue.start / fps)
                right = self._s_to_x(cue.end / fps)
                if right <= 0 or left >= width:
                    continue
                band = _tint("wave_cue", 90)
                painter.fillRect(int(max(0, left)), int(height * 0.08),
                                 max(2, int(min(width, right) - max(0, left))), int(height * 0.14), band)
                if self.view_span > 0:
                    painter.setPen(_tint("wave_cue_edge", 230))
                    for edge in (left, right):
                        if 0 <= edge <= width:
                            painter.drawLine(int(edge), int(height * 0.06),
                                             int(edge), int(height * 0.24))
                if index % 5 == 0:
                    painter.setPen(_tint("wave_cue_label", 160))
                    painter.drawText(int(left) + 2, int(height * 0.06), str(index + 1))

            # 卡片带：与字幕条分开一条，点一下选中卡片，不改播放头。
            top = int(height * 0.76)
            band_h = max(6, int(height * 0.16))
            for index, card in enumerate(document.cards):
                if card.end <= card.start:
                    continue
                left = self._s_to_x(card.start / fps)
                right = self._s_to_x(card.end / fps)
                if right <= 0 or left >= width:
                    continue
                painter.fillRect(int(max(0, left)), top,
                                 max(2, int(min(width, right) - max(0, left))), band_h,
                                 _tint("wave_card", 105))
                painter.setPen(_tint("wave_card_edge", 180))
                painter.drawRect(int(max(0, left)), top,
                                 max(2, int(min(width, right) - max(0, left))), band_h)
                if right - left > 24:
                    painter.setPen(_tint("wave_card_label", 200))
                    painter.drawText(int(left) + 3, top + band_h - 3, T("卡%d") % (index + 1))

        # 语音段起点（细虚线）：吸附时能看见哪里能吸
        if self.starts and self.duration_s > 0:
            painter.setPen(QPen(_tint("wave_start", 70), 1, Qt.DotLine))
            for time in self.starts:
                if not self._visible(time):
                    continue
                x = int(self._s_to_x(time))
                painter.drawLine(x, 0, x, height)

        # 全览条：缩放后仍知道自己在整段时间线的哪里
        if self.duration_s > 0:
            painter.fillRect(0, height - 5, width, 5, _tint("wave_overview_bg"))
            if self.view_span > 0:
                left = int(self._left() / self.duration_s * width)
                size = max(3, int(self._span() / self.duration_s * width))
                painter.fillRect(left, height - 5, min(size, width - left), 5,
                                 _tint("wave_overview", 150))
        painter.end()
        return pixmap

    def resizeEvent(self, event) -> None:
        self._bg = None
        super().resizeEvent(event)


class FloatingPreview(QWidget):
    """悬浮预览窗：叠在时间线右下角，可拖动、缩放、关闭。"""

    moved = Signal()
    resized = Signal()
    closed = Signal()

    MIN_W, MIN_H = 220, 140
    GRIP = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("preview_pip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        box = QVBoxLayout(self)
        box.setContentsMargins(6, 4, 6, 6)
        box.setSpacing(4)
        bar = QHBoxLayout()
        title = QLabel(T("预览"), self)
        title.setProperty("role", "title")
        bar.addWidget(title)
        bar.addStretch(1)
        close = QToolButton(self)
        close.setText("×")
        close.setAutoRaise(True)
        close.setToolTip(T("隐藏预览"))
        close.clicked.connect(self.closed.emit)
        bar.addWidget(close)
        box.addLayout(bar)
        self.preview = PreviewLabel(self)
        self.preview.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.preview.setMinimumHeight(0)
        box.addWidget(self.preview, 1)
        self.setMinimumSize(self.MIN_W, self.MIN_H)
        self.resize(320, 200)
        self.setCursor(Qt.SizeAllCursor)
        self._drag = None
        self._mode = None
        self._resize_from = None

    def _near_grip(self, pos) -> bool:
        return pos.x() >= self.width() - self.GRIP and pos.y() >= self.height() - self.GRIP

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if self._near_grip(pos):
                self._mode = "resize"
                self._resize_from = (event.globalPosition().toPoint(),
                                     self.width(), self.height())
            else:
                self._mode = "drag"
                self._drag = pos
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._mode == "resize" and self._resize_from is not None:
            origin, start_w, start_h = self._resize_from
            delta = event.globalPosition().toPoint() - origin
            parent = self.parentWidget()
            max_w = max(self.MIN_W, parent.width() - self.x() - 8) if parent else 800
            max_h = max(self.MIN_H, parent.height() - self.y() - 8) if parent else 600
            self.resize(min(max(self.MIN_W, start_w + delta.x()), max_w),
                        min(max(self.MIN_H, start_h + delta.y()), max_h))
            self.resized.emit()
            event.accept()
            return
        if self._mode == "drag" and self._drag is not None:
            parent = self.parentWidget()
            if parent is not None:
                target = event.globalPosition().toPoint() - self._drag
                local = parent.mapFromGlobal(target)
                margin = 8
                max_x = max(margin, parent.width() - self.width() - margin)
                max_y = max(margin, parent.height() - self.height() - margin)
                x = min(max(margin, local.x()), max_x)
                y = min(max(margin, local.y()), max_y)
                snap = 18
                if abs(x - margin) <= snap:
                    x = margin
                elif abs(x - max_x) <= snap:
                    x = max_x
                if abs(y - margin) <= snap:
                    y = margin
                elif abs(y - max_y) <= snap:
                    y = max_y
                self.move(x, y)
                self.moved.emit()
            event.accept()
            return
        self.setCursor(Qt.SizeFDiagCursor
                       if self._near_grip(event.position().toPoint())
                       else Qt.SizeAllCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None
        self._mode = None
        self._resize_from = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(QPen(theme.color("muted"), 1))
        for offset in (5, 9, 13):
            painter.drawLine(self.width() - offset, self.height() - 4,
                             self.width() - 4, self.height() - offset)
        painter.end()


class InlineCueEdit(QLineEdit):
    """时间线字幕块上的单行编辑框：回车提交，Esc 取消，失焦提交。"""

    committed = Signal(str)
    cancelled = Signal()

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._finished = False

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._finish(True)
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish(False)
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if not self._finished:
            self._finish(False)

    def abandon(self) -> None:
        """切换对象时丢弃编辑框，不再触发提交。"""
        self._finished = True
        self.deleteLater()

    def _finish(self, cancel: bool) -> None:
        if self._finished:
            return
        self._finished = True
        if cancel:
            self.cancelled.emit()
        else:
            self.committed.emit(self.text())
        self.deleteLater()


class DrawerHandle(QWidget):
    """底部抽屉顶部的拖拽条：拖动改高度，双击在紧凑/大屏间切换。"""

    dragged = Signal(int)        # 抽屉顶边在父控件坐标系里的目标 y
    dragFinished = Signal()
    toggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip(T("拖动调整高度；双击切换紧凑/大屏"))
        self._press_y = None
        self._start_top = 0

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), theme.color("lane_alt"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color("border"))
        painter.drawRoundedRect(
            QRectF(self.width() / 2 - 22, 2, 44, 3), 1.5, 1.5)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._press_y = event.globalPosition().y()
            self._start_top = self.parentWidget().y()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_y is not None:
            delta = event.globalPosition().y() - self._press_y
            self.dragged.emit(int(self._start_top + delta))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._press_y is not None:
            self._press_y = None
            self.dragFinished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.toggled.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class BottomDrawer(QWidget):
    """可伸缩底部抽屉：顶部拖拽条 + 列表/节目单/发布/参数页签。"""

    def __init__(self, parent, tabs: QTabWidget):
        super().__init__(parent)
        self.setObjectName("bottom_drawer")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.handle = DrawerHandle(self)
        self.tabs = tabs
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.handle)
        box.addWidget(tabs, 1)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(i18n.brand() + " " + build_label())
        self.resize(1280, 760)
        theme.ensure(QApplication.instance())
        self.document = docmod.Document()
        docmod.apply_language(self.document.language)
        self.kino = Kino()
        self.player = Player()
        self._icon_specs: list = []
        self.current = -1
        self.current_card = -1
        self.current_external = -1
        self._gap_hold = False
        self._edge_drag = None
        self._external: list = []
        self._rows: list = []
        self._row_of_cue: dict = {}
        self._row_of_card: dict = {}
        self._row_of_external: dict = {}
        self.view_filter = "all"
        self.lens = "timing"
        self.workspace_mode = "timing"
        self._syncing_view = False
        self._lens_bottom = {}
        self._lens_switching = False
        self._card_lens = "graphics"
        self._pending_bottom = None
        self._context_tick = 0
        self._pip_moved = False
        self._pip_hidden_for_drawer = False
        self._bottom_height = None      # 用户拖过/切过之后的高度；None 表示默认半屏
        self._selection_restoring = False
        self._inspector_auto = True     # 用户手动关掉检查器后，不再被选中/回车弹开
        self._cue_running = False       # 连续打轴进行中：进度可见优先于腾地方
        self._inline_edit = None
        self._inline_index = -1
        self._loading = False
        self.dirty = False
        self.default_len = max(1, int(round(self.document.cue_default_seconds
                                            * self.document.fps)))  # 新开一行的默认时长（帧）
        self.frame_count = 0         # 时间线长度（预览夹取用）
        self._undo: list = []        # 快照（cues 的深拷贝）
        self._redo: list = []
        self._external_scan_at = 0.0
        self.previewer = Previewer(self)
        self.previewer.ready.connect(self._preview_ready)
        self.previewer.failed.connect(self._preview_failed)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._do_preview)
        self._meta_loading = False
        self._card_meta_loading = False
        self.host_ctx = {}
        self.host_fps = 0.0
        self._host_failures = 0
        self._host_project_path = ""
        self._host_timelines = 0
        self._host_identity = None
        self._host_seen_key = None
        self._host_seen_count = 0
        self._host_pending = None
        self._host_pending_matches: list = []
        self._host_pending_migration: dict = {}
        self._host_dismissed = ""
        self._host_poll_ticks = 0
        self._switching_document = False
        self._suppress_follow_seek = False
        self._rundown_dialog = None
        self._current_segment_id = None

        self._build_ui()
        self._cleanup_stale_cuts()
        # 打轴镜头默认只看字幕；镜头只改筛选，不切页面。
        self.set_lens("timing")
        self._install_keys()
        threading.Thread(target=segmentation.prewarm, daemon=True).start()
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._host_timer = QTimer(self)
        self._host_timer.setInterval(1000)
        self._host_timer.timeout.connect(self._poll_host)
        self._refresh_all()
        self._connect(quiet=True)

    # ------------------------------------------------------------------ 界面
    def set_ui_language(self, code: str) -> None:
        settings.save({"ui_language": i18n.normalize(code)})
        QMessageBox.information(self, "界面语言 / Language",
                                "已保存，重启后生效。\nSaved. Restart KeyTitler to apply.")

    def _build_ui(self) -> None:
        bar = QToolBar("main")
        bar.setMovable(False)
        bar.setIconSize(QSize(16, 16))
        bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        bar.setAttribute(Qt.WA_StyledBackground, True)
        bar.setAutoFillBackground(True)
        self.addToolBar(bar)
        self.act_timeline = QAction(T("获取时间轴声音…"), self)
        self.act_timeline.setToolTip(T("取时间线音频"))
        self.act_timeline.triggered.connect(self.take_timeline)
        self.act_takeover = QAction(T("从时间线接管…"), self)
        self.act_takeover.setToolTip(T("接管时间线上未记录的标题"))
        self.act_takeover.triggered.connect(self.takeover_from_timeline)
        self.act_sync = QAction(T("从时间线同步…"), self)
        self.act_sync.setToolTip(T("同步时间线声音与标题"))
        self.act_sync.triggered.connect(lambda _checked=False: self.sync_timeline())
        self.act_media = QAction(T("打开文件…"), self)
        self.act_media.setToolTip(T("打开媒体文件"))
        self.act_media.triggered.connect(self.open_media)
        self.act_open = QAction(T("打开文档…"), self)
        self.act_open.triggered.connect(self.open_document)
        self.act_new_document = QAction(T("新建字幕文档…"), self)
        self.act_new_document.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.act_new_document.setToolTip(T("新建字幕文档并绑定当前宿主时间线"))
        self.act_new_document.triggered.connect(self.new_subtitle_document)
        self.addAction(self.act_new_document)
        self.act_duplicate_document = QAction(T("复制当前字幕为新项目…"), self)
        self.act_duplicate_document.setToolTip(T("复制当前字幕内容为新项目，不携带发布记录"))
        self.act_duplicate_document.triggered.connect(self.duplicate_document_as_new)
        self.addAction(self.act_duplicate_document)
        self.act_save = QAction(T("保存"), self)
        self.act_save.setShortcut(QKeySequence.Save)
        self.act_save.triggered.connect(lambda: self.save_document())
        self.act_undo = QAction(T("撤销"), self)
        # 各平台 QKeySequence.Redo 不一致（Linux 上是 Ctrl+Y），两个都绑上
        self.act_undo.setShortcuts([QKeySequence("Ctrl+Z")])
        self.act_undo.triggered.connect(self.undo)
        self.act_redo = QAction(T("重做"), self)
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.act_redo.triggered.connect(self.redo)
        self.act_insert_snippet = QAction(T("插入片段…"), self)
        self.act_insert_snippet.setShortcut(QKeySequence("Ctrl+Shift+P"))
        self.act_insert_snippet.setToolTip(T("从片段库插入常用句组"))
        self.act_insert_snippet.triggered.connect(self.insert_snippet_dialog)
        self.addAction(self.act_insert_snippet)
        self.act_save_snippet = QAction(T("保存为片段…"), self)
        self.act_save_snippet.setToolTip(T("将当前文档片段存入片段库，供其他工程复用"))
        self.act_save_snippet.triggered.connect(self.save_snippet_dialog)
        self.addAction(self.act_save_snippet)
        self.act_publish = QAction(T("发布到 Kinoklip"), self)
        self.act_publish.setShortcut(QKeySequence("Ctrl+P"))
        self.act_publish.triggered.connect(self.do_publish)
        self.act_check_host = QAction(T("检查宿主改动…"), self)
        self.act_check_host.triggered.connect(self.check_host)
        self.act_export = QAction(T("导出 SRT"), self)
        self.act_export.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export.triggered.connect(self.export_srt)
        self.act_check = QAction(T("对帧体检"), self)
        self.act_check.setShortcut(QKeySequence("Ctrl+K"))
        self.act_check.setToolTip(T("检查对轴偏差"))
        self.act_check.triggered.connect(self.run_checkup)
        self.act_snap_one = QAction(T("吸附本句"), self)
        self.act_snap_one.setShortcut(QKeySequence("Ctrl+Shift+K"))
        self.act_snap_one.setToolTip(T("吸附到语音起点"))
        self.act_snap_one.triggered.connect(lambda: self.snap(False))
        self.act_snap_all = QAction(T("吸附全部"), self)
        self.act_snap_all.setShortcut(QKeySequence("Ctrl+Alt+K"))
        self.act_snap_all.setToolTip(T("全部吸附到语音起点"))
        self.act_snap_all.triggered.connect(lambda: self.snap(True))
        self.act_resegment = QAction(T("重新断句本句"), self)
        self.act_resegment.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.act_resegment.setToolTip(T("按字数重断当前句"))
        self.act_resegment.triggered.connect(lambda: self.resegment(False))
        self.act_resegment_all = QAction(T("重新断句全部"), self)
        self.act_resegment_all.setShortcut(QKeySequence("Ctrl+Alt+D"))
        self.act_resegment_all.setToolTip(T("按字数重断全部"))
        self.act_resegment_all.triggered.connect(lambda: self.resegment(True))
        self.addAction(self.act_resegment)
        self.addAction(self.act_resegment_all)
        self.act_tidy = QAction(T("整理短句"), self)
        self.act_tidy.setShortcut(QKeySequence("Ctrl+Shift+T"))
        self.act_tidy.setToolTip(T("合并过短的句子"))
        self.act_tidy.triggered.connect(self.tidy_cues)
        self.addAction(self.act_tidy)
        self.act_rebuild = QAction(T("按宿主样式重建"), self)
        self.act_rebuild.setShortcut(QKeySequence("Ctrl+Alt+P"))
        self.act_rebuild.setToolTip(T("按宿主基础层重建文本副本"))
        self.act_rebuild.triggered.connect(lambda: self.do_publish(True, "subtitle"))
        self.act_reconnect = QAction(T("重新连接"), self)
        self.act_reconnect.triggered.connect(lambda: self._connect(quiet=False))
        self.act_fetch_doc = QAction(T("拉取稿件…"), self)
        self.act_fetch_doc.setToolTip(T("从稿件系统取稿"))
        self.act_fetch_doc.triggered.connect(self.fetch_manuscript)
        self.addAction(self.act_undo)
        self.addAction(self.act_redo)
        icons = {
            self.act_timeline: ("audio-input-microphone",),
            self.act_takeover: ("document-open-recent", "edit-copy"),
            self.act_sync: ("view-refresh", "document-open-recent"),
            self.act_media: ("document-open",),
            self.act_open: ("document-open-recent", "document-open"),
            self.act_new_document: ("document-new", "document-save-as"),
            self.act_duplicate_document: ("edit-copy", "document-save-as"),
            self.act_save: ("document-save",),
            self.act_undo: ("edit-undo",),
            self.act_redo: ("edit-redo",),
            self.act_insert_snippet: ("edit-paste", "insert-link"),
            self.act_save_snippet: ("document-save-as", "list-add"),
            self.act_publish: ("document-send",),
            self.act_export: ("document-save-as",),
            self.act_check: ("utilities-system-monitor", "dialog-information"),
            self.act_snap_one: ("align-horizontal-center", "go-jump"),
            self.act_snap_all: ("align-horizontal-center", "go-jump"),
            self.act_resegment: ("format-justify-fill", "format-text-direction-ltr"),
            self.act_resegment_all: ("format-justify-fill", "format-text-direction-ltr"),
            self.act_tidy: ("edit-clear", "view-sort-ascending"),
            self.act_rebuild: ("view-refresh", "edit-redo"),
            self.act_reconnect: ("network-transmit-receive", "network-connect"),
            self.act_fetch_doc: ("document-open", "cloud-download"),
        }
        for action, names in icons.items():
            self._assign_icon(action, *names)
        self.sync_button = QToolButton(self)
        self.sync_button.setText(T("从时间线同步"))
        self.sync_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._assign_icon(self.sync_button, "view-refresh", "document-open-recent")
        self.sync_button.setToolTip(T("同步声音与标题"))
        self.sync_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.sync_menu = QMenu(self.sync_button)
        self.sync_menu.addAction(self.act_sync)
        self.sync_menu.addAction(self.act_timeline)
        self.sync_menu.addAction(self.act_takeover)
        self.sync_button.setMenu(self.sync_menu)
        self.sync_button.clicked.connect(lambda _checked=False: self.sync_timeline())
        bar.addWidget(self.sync_button)
        bar.addAction(self.act_fetch_doc)
        bar.addSeparator()
        self.mode_box = QComboBox()
        self.mode_box.addItem(T("块（一段一剪辑）"), "block")
        self.mode_box.addItem(T("逐条（一句一剪辑）"), "clips")
        self.mode_box.currentIndexChanged.connect(self._mode_changed)
        self.style_box = QComboBox()
        self.style_box.setMinimumWidth(140)
        self.style_box.setToolTip(T("当前字幕模板"))
        for style_id in docmod.style_ids() or ["broadcast"]:
            self.style_box.addItem(self._style_label(style_id), style_id)
        self.style_box.currentIndexChanged.connect(
            lambda index: self._style_changed(self.style_box.itemData(index) or ""))
        self.style_edit = QPushButton()
        self.style_edit.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_FileDialogContentsView))
        self.style_edit.setToolTip(T("编辑当前模板"))
        self.style_edit.clicked.connect(self.edit_style)
        self.style_library = QPushButton()
        self.style_library.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_DirOpenIcon))
        self.style_library.setToolTip(T("模板库"))
        self.style_library.clicked.connect(self.open_library)
        self.preview_check = QAction(T("预览画面"), self)
        self.preview_check.setCheckable(True)
        self.preview_check.setChecked(True)
        self.preview_check.setToolTip(T("显示预览帧"))
        self.preview_check.toggled.connect(lambda _checked: self._schedule_preview(0))
        self.marker_check = QAction(T("块首标记"), self)
        self.marker_check.setCheckable(True)
        self.marker_check.setChecked(True)
        self.marker_check.setToolTip(T("发布时加块标记"))
        self.marker_check.toggled.connect(self._markers_changed)
        self.save_check = QAction(T("发布后存盘"), self)
        self.save_check.setCheckable(True)
        self.save_check.setToolTip(T("发布后保存工程"))
        self.save_check.toggled.connect(self._save_after_changed)
        self.punct_check = QAction(T("上屏去标点"), self)
        self.punct_check.setCheckable(True)
        self.punct_check.setToolTip(T("上屏去标点"))
        self.punct_check.toggled.connect(self._punct_changed)
        self.act_nameplate = QAction(T("同期声人名条"), self)
        self.act_nameplate.setCheckable(True)
        self.act_nameplate.setToolTip(T("生成人名条"))
        self.act_nameplate.toggled.connect(self._nameplate_changed)

        self.lens_actions = {}
        self.lens_group = QActionGroup(self)
        self.lens_group.setExclusive(True)
        lens_tips = {
            "timing": T("字幕车道与波形优先"),
            "graphics": T("全屏图文优先"),
            "bars": T("叠加条优先：人名条、下三分之一、角标"),
            "publish": T("全部车道、冲突与发布检查"),
        }
        for index, lens in enumerate(LENS_ORDER, start=1):
            action = QAction(LENS_LABELS[lens], self)
            action.setCheckable(True)
            action.setToolTip(lens_tips[lens])
            action.setShortcut(QKeySequence("Alt+%d" % index))
            action.setData(lens)
            action.triggered.connect(
                lambda _checked=False, value=lens: self.set_lens(value))
            self.lens_group.addAction(action)
            self.lens_actions[lens] = action
        self.lens_actions["timing"].setChecked(True)
        self.lens_actions["graphics"].setText(T("全屏图文"))
        self.lens_actions["bars"].setText(T("叠加条"))
        # 兼容旧入口：打轴仍是打轴，编排映射到发布镜头。
        self.act_workspace_timing = self.lens_actions["timing"]
        self.act_workspace_arrange = self.lens_actions["publish"]
        self.act_publish_all = QAction(T("全部发布（字幕 + 图文卡）"), self)
        self.act_publish_all.triggered.connect(
            lambda _checked=False: self.do_publish(False, "all"))

        self.insert_type_button = QToolButton(self)
        self.insert_type_button.setText(T("新建"))
        self.insert_type_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._assign_icon(self.insert_type_button, "list-add", "document-new")
        self.insert_type_button.setToolTip(T("在当前位置新建字幕或图文"))
        self.insert_type_button.setPopupMode(QToolButton.InstantPopup)
        self.insert_type_button.setProperty("menuArrow", True)
        self.insert_type_menu = QMenu(self.insert_type_button)
        self._rebuild_insert_type_menu()
        self.insert_type_button.setMenu(self.insert_type_menu)
        bar.addWidget(self.insert_type_button)

        self.template_button = QToolButton(self)
        self.template_button.setText(T("字幕模板"))
        self.template_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._assign_icon(self.template_button, "document-properties", "text-x-generic")
        self.template_button.setPopupMode(QToolButton.InstantPopup)
        self.template_button.setProperty("menuArrow", True)
        self.template_button.setToolTip(T("字幕模板"))
        self.template_menu = QMenu(self.template_button)
        self.template_button.setMenu(self.template_menu)
        self.template_menu.aboutToShow.connect(self._rebuild_template_menu)
        self.template_action = bar.addWidget(self.template_button)
        self.library_button = QToolButton(self)
        self.library_button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self._assign_icon(self.library_button, "folder-open", "document-open")
        self.library_button.setToolTip(T("模板库 / 标题设计器…"))
        self.library_button.setAccessibleName(T("模板库"))
        self.library_button.clicked.connect(self.open_library)
        self.library_action = bar.addWidget(self.library_button)

        # 旧下拉仍保留为隐藏的同步控件，供现有逻辑/测试读取；不再占工具栏。
        self.timing_context = QWidget(self)
        self.timing_context.hide()
        context_row = QHBoxLayout(self.timing_context)
        context_row.setContentsMargins(0, 0, 0, 0)
        context_row.setSpacing(4)
        for widget in (self.style_box, self.style_edit, self.style_library, self.mode_box):
            context_row.addWidget(widget)
            widget.hide()

        self.card_new_button = QToolButton(self)
        self.card_new_button.setText(T("新建卡片"))
        self.card_new_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._assign_icon(self.card_new_button, "list-add", "document-new")
        self.card_new_button.setToolTip(T("新建图文卡"))
        self.card_new_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.card_new_menu = QMenu(self.card_new_button)
        self.card_new_button.setMenu(self.card_new_menu)
        self.card_new_button.clicked.connect(self._new_card_default)
        self.card_new_menu.aboutToShow.connect(self._rebuild_card_new_menu)
        self.card_preset_box = QComboBox(self.timing_context)
        self.card_preset_box.hide()
        context_row.addWidget(self.card_preset_box)
        self.card_preset_box.setToolTip(T("默认模板"))
        self._reload_card_presets()
        self.card_new_action = bar.addWidget(self.card_new_button)
        self.card_new_button.hide()

        more = QToolButton(self)
        more.setText(T("更多"))
        more.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._assign_icon(more, "view-more-symbolic", "view-more")
        more.setPopupMode(QToolButton.InstantPopup)
        more.setProperty("menuArrow", True)
        more.setToolTip(T("更多"))
        more_menu = QMenu(more)
        more_menu.addAction(self.act_snap_one)
        more_menu.addAction(self.act_snap_all)
        more_menu.addSeparator()
        more_menu.addAction(self.act_resegment)
        more_menu.addAction(self.act_resegment_all)
        more_menu.addAction(self.act_tidy)
        more_menu.addSeparator()
        more_menu.addAction(self.act_rebuild)
        more.setMenu(more_menu)
        self.more_menu = more_menu
        self.more_button = more
        self.more_action = bar.addWidget(more)

        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bar.addWidget(spacer)
        bar.addSeparator()
        self.check_button = QToolButton(self)
        self.check_button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.check_button.setDefaultAction(self.act_check)
        self.check_button.setToolTip(T("对帧体检（Ctrl+K）"))
        self.check_button.setAccessibleName(T("对帧体检"))
        self.check_action = bar.addWidget(self.check_button)
        self.publish_button = QToolButton(self)
        self.publish_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.publish_button.setDefaultAction(self.act_publish)
        self.publish_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.publish_menu = QMenu(self.publish_button)
        self.publish_menu.addAction(self.act_publish_all)
        self.publish_menu.addAction(self.act_export)
        self.publish_menu.addSeparator()
        self.publish_menu.addAction(self.act_check_host)
        self.publish_button.setMenu(self.publish_menu)
        self.publish_action = bar.addWidget(self.publish_button)
        self.act_bottom_panel = QAction(T("底部面板"), self)
        self.act_bottom_panel.setCheckable(True)
        self.act_bottom_panel.setChecked(False)
        self.act_bottom_panel.setShortcut(QKeySequence("Ctrl+Shift+B"))
        self.act_bottom_panel.setToolTip(T("显示/收起节目单与发布面板"))
        self._assign_icon(self.act_bottom_panel, "view-bottom-pane", "view-split-top-bottom")
        self.act_bottom_panel.toggled.connect(self._set_bottom_visible)
        bar.addAction(self.act_bottom_panel)
        self.act_focus_mode = QAction(T("专注"), self)
        self.act_focus_mode.setCheckable(True)
        self.act_focus_mode.setShortcut(QKeySequence("Ctrl+Shift+F"))
        self.act_focus_mode.setToolTip(T("专注时间线：隐藏左右栏"))
        self._assign_icon(self.act_focus_mode, "view-fullscreen", "view-restore")
        self.act_focus_mode.toggled.connect(self._set_focus_mode)
        bar.addAction(self.act_focus_mode)
        self.act_palette_visible = QAction(T("类型"), self)
        self.act_palette_visible.setCheckable(True)
        self.act_palette_visible.setChecked(False)
        self.act_palette_visible.setToolTip(T("显示/隐藏类型面板"))
        self.act_palette_visible.setShortcut(QKeySequence("Ctrl+Shift+L"))
        self.act_palette_visible.toggled.connect(self._set_palette_visible)
        self.act_inspector_visible = QAction(T("检查器"), self)
        self.act_inspector_visible.setCheckable(True)
        self.act_inspector_visible.setChecked(False)
        self.act_inspector_visible.setShortcut(QKeySequence("Ctrl+Shift+I"))
        self.act_inspector_visible.setToolTip(T("显示/隐藏选中对象检查器"))
        self.act_inspector_visible.toggled.connect(self._inspector_toggled)
        self.act_inspector_pin = QAction(T("固定检查器"), self)
        self.act_inspector_pin.setCheckable(True)
        self.act_inspector_pin.setToolTip(T("固定检查器：清空选中后仍保持打开"))
        self.act_preview_pip = QAction(T("预览"), self)
        self.act_preview_pip.setCheckable(True)
        self.act_preview_pip.setChecked(True)
        self.act_preview_pip.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.act_preview_pip.setToolTip(T("显示/隐藏悬浮预览"))
        self.act_preview_pip.toggled.connect(self._set_preview_pip_visible)
        self.act_preview_reset = QAction(T("重置预览位置"), self)
        self.act_preview_reset.setToolTip(T("将悬浮预览复位到时间线右下角"))
        self.act_preview_reset.triggered.connect(self._reset_preview_pip)

        self.kino_label = QToolButton(self)
        self.kino_label.setText(T("○ 未连接"))
        self.kino_label.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.kino_label.setAutoRaise(True)
        self.kino_label.setToolTip(T("重新连接 Kinoklip（Local Control）"))
        self._assign_icon(self.kino_label, "network-transmit-receive")
        self.kino_label.clicked.connect(lambda: self._connect(quiet=False))
        self.statusBar().addPermanentWidget(self.kino_label)
        self.host_label = QLabel(T("宿主 —"), self)
        self.host_label.setToolTip(T("Kinoklip 当前播放头、选中对象与撤销位置"))
        self.statusBar().addPermanentWidget(self.host_label)
        self.statusBar().setAttribute(Qt.WA_StyledBackground, True)

        # ---- 菜单栏：分组归位，工具栏只留高频（左侧读、右侧发） ----
        menus = self.menuBar()
        menus.setAttribute(Qt.WA_StyledBackground, True)
        file_menu = menus.addMenu(T("文件"))
        file_menu.addAction(self.act_new_document)
        file_menu.addAction(self.act_duplicate_document)
        file_menu.addSeparator()
        file_menu.addAction(self.act_sync)
        file_menu.addAction(self.act_media)
        file_menu.addAction(self.act_open)
        self.recent_menu = file_menu.addMenu(T("最近字幕文档"))
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.file_docs_menu = file_menu.addMenu(T("同工程字幕文档"))
        self.file_docs_menu.aboutToShow.connect(self._fill_host_docs_menu)
        file_menu.addAction(self.act_fetch_doc)
        file_menu.addAction(T("对账当前稿件"), lambda: self.check_manuscript(False))
        file_menu.addSeparator()
        file_menu.addAction(self.act_save)
        file_menu.addSeparator()
        file_menu.addAction(T("退出"), self.close)

        edit_menu = menus.addMenu(T("编辑"))
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(T("粘贴文本…（Ctrl+Shift+V）"), self.paste_lines)
        edit_menu.addAction(self.act_insert_snippet)
        edit_menu.addAction(self.act_save_snippet)
        edit_menu.addSeparator()
        edit_menu.addAction(T("合并下一句（Ctrl+J）"), self.merge_next)
        edit_menu.addAction(self.act_resegment)
        edit_menu.addAction(self.act_resegment_all)
        edit_menu.addAction(self.act_tidy)

        self.view_menu = view_menu = menus.addMenu(T("视图"))
        view_menu.addAction(self.preview_check)
        view_menu.addAction(self.marker_check)
        view_menu.addAction(self.act_bottom_panel)
        view_menu.addAction(self.act_focus_mode)
        view_menu.addAction(self.act_palette_visible)
        view_menu.addAction(self.act_inspector_visible)
        view_menu.addAction(self.act_inspector_pin)
        view_menu.addAction(self.act_preview_pip)
        view_menu.addAction(self.act_preview_reset)
        view_menu.addSeparator()
        self.tab_actions = {}
        for key, label, shortcut in (("list", T("节目单 · 对象"), "Ctrl+1"),
                                     ("rundown", T("节目单 · 段落"), "Ctrl+2"),
                                     ("conflict", T("发布页签"), "Ctrl+3")):
            action = QAction(label, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(
                lambda _checked=False, value=key: self._show_bottom_tab(value))
            self.tab_actions[key] = action
            view_menu.addAction(action)
        self.act_document_settings = QAction(T("文档设置…"), self)
        self.act_document_settings.setShortcut(QKeySequence("Ctrl+4"))
        self.act_document_settings.triggered.connect(self.open_document_settings)
        view_menu.addAction(self.act_document_settings)
        self.act_rundown_window = view_menu.addAction(T("节目单…"), self.open_rundown)
        view_menu.addAction(T("显示全部列"), self._show_all_columns)
        view_menu.addSeparator()
        view_menu.addAction(self.act_reconnect)
        language_menu = view_menu.addMenu(T("界面语言"))
        self.ui_language_group = QActionGroup(self)
        self.ui_language_group.setExclusive(True)
        saved_language = settings.load().get("ui_language") or i18n.DEFAULT
        for code, name in i18n.available():
            action = QAction(name, self)
            action.setCheckable(True)
            action.setChecked(code == i18n.normalize(saved_language))
            action.setData(code)
            action.triggered.connect(lambda _checked=False, value=code: self.set_ui_language(value))
            self.ui_language_group.addAction(action)
            language_menu.addAction(action)

        subtitle_menu = menus.addMenu(T("字幕"))
        self.act_current_template = QAction(T("当前模板：—"), self)
        self.act_current_template.setEnabled(False)
        self.act_current_template.setToolTip(T("当前模板"))
        subtitle_menu.addAction(self.act_current_template)
        subtitle_menu.addAction(T("在当前帧新建字幕句"), self.new_cue_at_current)
        subtitle_menu.addSeparator()
        self.act_locate_host = QAction(T("定位宿主选中的标题"), self)
        self.act_locate_host.setToolTip(T("仅选中列表行，不移动宿主播放头"))
        self.act_locate_host.triggered.connect(self.locate_host_selection)
        subtitle_menu.addAction(self.act_locate_host)
        self.act_new_host = QAction(T("在宿主当前帧新建字幕句"), self)
        self.act_new_host.setToolTip(T("以宿主播放头为起点新建字幕句"))
        self.act_new_host.triggered.connect(self.new_cue_at_host)
        subtitle_menu.addAction(self.act_new_host)
        subtitle_menu.addSeparator()
        subtitle_menu.addAction(T("编辑当前模板…"), self.edit_style)
        subtitle_menu.addAction(T("模板库 / 标题设计器…"), self.open_library)
        subtitle_menu.addAction(self.act_rebuild)
        language_menu = subtitle_menu.addMenu(T("语言（断句/判定规则）"))
        self.language_group = QActionGroup(self)
        self.language_group.setExclusive(True)
        self._language_actions = {}
        for language_id in docmod.language_ids() or ["zh-Hans"]:
            profile = docmod.load_language(language_id)
            action = QAction(str(profile.get("name") or language_id), self)
            action.setCheckable(True)
            action.setData(language_id)
            action.triggered.connect(lambda _checked=False, value=language_id:
                                     self.set_language(value))
            self.language_group.addAction(action)
            language_menu.addAction(action)
            self._language_actions[language_id] = action
        subtitle_menu.addSeparator()
        subtitle_menu.addAction(self.act_check)
        subtitle_menu.addAction(self.act_snap_one)
        subtitle_menu.addAction(self.act_snap_all)

        publish_menu = menus.addMenu(T("发布"))
        publish_menu.addAction(self.act_publish)
        publish_menu.addAction(self.act_publish_all)
        publish_menu.addAction(self.act_export)
        publish_menu.addSeparator()
        publish_menu.addAction(self.punct_check)
        publish_menu.addAction(self.save_check)
        publish_menu.addAction(self.act_nameplate)
        publish_menu.addSeparator()
        publish_menu.addAction(self.act_check_host)

        help_menu = menus.addMenu(T("帮助"))
        self.act_shortcuts = QAction(T("快捷键…"), self)
        self.act_shortcuts.setShortcut(QKeySequence("Ctrl+/"))
        self.act_shortcuts.setToolTip(T("查看键盘快捷键"))
        self.act_shortcuts.triggered.connect(self.show_shortcuts)
        help_menu.addAction(self.act_shortcuts)
        help_menu.addAction(T("关于 KeyTitler"), self.show_about)

        left = QWidget(self)
        self.inspector_panel = left
        left.setObjectName("inspector_panel")
        left.setAttribute(Qt.WA_StyledBackground, True)
        left.setMinimumWidth(260)
        left.setMaximumWidth(380)
        panel = QVBoxLayout(left)
        panel.setContentsMargins(8, 8, 8, 8)
        self.meta_title = QLabel(T("未选中"))
        title_font = self.meta_title.font()
        title_font.setBold(True)
        self.meta_title.setFont(title_font)
        header = QHBoxLayout()
        header.addWidget(self.meta_title)
        header.addStretch(1)
        self.inspector_pin_button = QToolButton(left)
        self.inspector_pin_button.setText(T("固定"))
        self.inspector_pin_button.setCheckable(True)
        self.inspector_pin_button.setAutoRaise(True)
        self.inspector_pin_button.setToolTip(T("固定检查器：清空选中后仍保持打开"))
        self.inspector_pin_button.toggled.connect(self.act_inspector_pin.setChecked)
        self.act_inspector_pin.toggled.connect(self.inspector_pin_button.setChecked)
        header.addWidget(self.inspector_pin_button)
        close_inspector = QToolButton(left)
        close_inspector.setText("×")
        close_inspector.setAutoRaise(True)
        close_inspector.setToolTip(T("关闭检查器"))
        close_inspector.clicked.connect(self._hide_inspector_by_user)
        header.addWidget(close_inspector)
        panel.addLayout(header)
        panel.addWidget(self._divider())
        self.cue_inspector = QWidget(left)
        form = QFormLayout(self.cue_inspector)
        form.setContentsMargins(0, 0, 0, 0)
        self.kind_box = QComboBox()
        self._fill_kind_box()
        self.kind_box.currentIndexChanged.connect(self._meta_changed)
        form.addRow(T("类型"), self.kind_box)
        self.speaker_edit = QLineEdit()
        self.speaker_edit.setPlaceholderText(T("姓名 职务"))
        self.speaker_edit.editingFinished.connect(self._meta_changed)
        form.addRow(T("说话人"), self.speaker_edit)
        self.cue_style_box = QComboBox()
        self.cue_style_box.addItem(T("跟随默认"), "")
        for style_id in docmod.style_ids() or []:
            self.cue_style_box.addItem(style_id, style_id)
        self.cue_style_box.currentIndexChanged.connect(self._meta_changed)
        form.addRow(T("样式"), self.cue_style_box)
        self.motion_box = QComboBox()
        for label, value in ((T("硬切"), ""), (T("淡入"), "fade"), (T("弹出"), "pop"),
                             (T("上滑"), "slideUp"), (T("下滑"), "slideDown"),
                             (T("打字机"), "typewriter")):
            self.motion_box.addItem(label, value)
        self.motion_box.currentIndexChanged.connect(self._meta_changed)
        form.addRow(T("动效"), self.motion_box)
        self.cue_start_spin = QSpinBox()
        self.cue_start_spin.setRange(0, 10_000_000)
        self.cue_start_spin.setSuffix(T(" 帧"))
        self.cue_start_spin.valueChanged.connect(self._meta_changed)
        form.addRow(T("开始"), self.cue_start_spin)
        self.cue_end_spin = QSpinBox()
        self.cue_end_spin.setRange(0, 10_000_000)
        self.cue_end_spin.setSuffix(T(" 帧"))
        self.cue_end_spin.valueChanged.connect(self._meta_changed)
        form.addRow(T("结束"), self.cue_end_spin)
        panel.addWidget(self.cue_inspector)

        self.card_inspector = QGroupBox(T("图文卡"), left)
        card_form = QFormLayout(self.card_inspector)
        self.card_template_box = QComboBox()
        self.card_template_box.currentIndexChanged.connect(self._card_meta_changed)
        card_form.addRow(T("模板"), self.card_template_box)
        self.card_start_spin = QSpinBox()
        self.card_start_spin.setRange(0, 10_000_000)
        self.card_start_spin.setSuffix(T(" 帧"))
        self.card_start_spin.valueChanged.connect(self._card_meta_changed)
        card_form.addRow(T("开始"), self.card_start_spin)
        self.card_end_spin = QSpinBox()
        self.card_end_spin.setRange(0, 10_000_000)
        self.card_end_spin.setSuffix(T(" 帧"))
        self.card_end_spin.valueChanged.connect(self._card_meta_changed)
        card_form.addRow(T("结束"), self.card_end_spin)
        self.card_track_edit = QLineEdit()
        self.card_track_edit.setPlaceholderText("auto / V4")
        self.card_track_edit.editingFinished.connect(self._card_meta_changed)
        card_form.addRow(T("轨道"), self.card_track_edit)
        self.card_cue_box = QComboBox()
        self.card_cue_box.currentIndexChanged.connect(self._card_meta_changed)
        card_form.addRow(T("绑定字幕句"), self.card_cue_box)
        self.card_transition_box = QComboBox()
        for item in TRANSITIONS:
            self.card_transition_box.addItem(item, item)
        self.card_transition_box.currentIndexChanged.connect(self._card_meta_changed)
        card_form.addRow(T("转场"), self.card_transition_box)
        self.card_frames_spin = QSpinBox()
        self.card_frames_spin.setRange(1, 60)
        self.card_frames_spin.valueChanged.connect(self._card_meta_changed)
        card_form.addRow(T("转场时长"), self.card_frames_spin)
        self.card_fields_box = QGroupBox(T("字段"), self.card_inspector)
        self.card_fields_layout = QFormLayout(self.card_fields_box)
        self.card_fields_layout.setContentsMargins(0, 0, 0, 0)
        card_form.addRow(self.card_fields_box)
        self.card_fields_button = QPushButton(T("高级编辑（翻页 / 字段）…"), self.card_inspector)
        self.card_fields_button.setToolTip(T("打开卡片高级编辑器（翻页、滚动、字段与位置）"))
        self.card_fields_button.clicked.connect(self._edit_card_fields)
        card_form.addRow(self.card_fields_button)
        hint = QLabel(T("常用属性在检查器中编辑；翻页、滚动、字段与位置请使用高级编辑。"),
                      self.card_inspector)
        hint.setWordWrap(True)
        theme.muted(hint)
        card_form.addRow(hint)
        self.card_inspector.hide()
        panel.addWidget(self.card_inspector)
        panel.addWidget(self._divider())

        self.meta_time = QLabel("")
        self.meta_time.setWordWrap(True)
        panel.addWidget(self.meta_time)
        nudge = QHBoxLayout()
        nudge.setSpacing(4)
        for label, frames, tip in ((T("◀1秒"), "second", T("整体前移 1 秒")),
                                   (T("◀1帧"), -1, T("整体前移 1 帧")),
                                   (T("1帧▶"), 1, T("整体后移 1 帧")),
                                   (T("1秒▶"), "+second", T("整体后移 1 秒"))):
            button = QPushButton(label)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, value=frames: self._nudge_button(value))
            nudge.addWidget(button)
        panel.addLayout(nudge)

        self.meta_stats = QLabel("")
        panel.addWidget(self.meta_stats)
        panel.addWidget(self._divider())
        self.doc_stats = QLabel("")
        self.doc_stats.setWordWrap(True)
        panel.addWidget(self.doc_stats)
        panel.addStretch(1)
        self.model = ObjectTableModel(self.document, self._external, self.view_filter,
                                      content_label_fn=self._content_label,
                                      before_edit=self._snapshot, parent=self)
        self.model.edited.connect(self._model_edited)
        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditKeyPressed)
        self.table.setToolTip(T("双击字幕进入连续打轴；F2 编辑文本"))
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setSectionResizeMode(COL_TEXT, QHeaderView.Stretch)
        for column in range(COL_TEXT):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            COL_SEGMENT, QHeaderView.ResizeToContents)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(self._table_double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.model.modelReset.connect(self._update_segment_spans)
        self.model.dataChanged.connect(self._update_segment_spans)
        header = self.table.horizontalHeader()
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self.card_panel = CardPanel(self, self._cards_changed)
        self.card_panel.kino = self.kino
        self.card_panel.current_frame = self._now_frames
        self.card_panel.compositions = self._compositions
        self.card_panel.hide()
        area = QWidget(self)
        area_box = QVBoxLayout(area)
        area_box.setContentsMargins(0, 0, 0, 0)
        area_box.setSpacing(4)
        bar = QHBoxLayout()
        self.view_box = QComboBox(area)
        self.view_box.addItem(T("全部"), "all")
        self.view_box.addItem(T("字幕"), "cue")
        self.view_box.addItem(T("图文卡"), "card")
        self.view_box.setToolTip(T("列表筛选"))
        self.view_box.currentIndexChanged.connect(self._view_filter_changed)
        self.view_count = QLabel("", area)
        self.view_count.setProperty("role", "muted")
        bar.addWidget(QLabel(T("视图"), area))
        bar.addWidget(self.view_box)
        bar.addWidget(self.view_count)
        self.card_add = QPushButton(T("+ 图文卡"), area)
        self.card_add.setToolTip(T("新建图文卡"))
        self.card_add.clicked.connect(self.card_panel.add_card)
        self.card_add_now = QPushButton(T("当前帧图文卡"), area)
        self.card_add_now.setToolTip(T("在当前帧新建图文卡"))
        self.card_add_now.clicked.connect(self.new_card_at_current)
        self.card_edit = QPushButton(T("编辑图文卡"), area)
        self.card_edit.clicked.connect(self.card_panel.edit_card)
        self.card_delete = QPushButton(T("删除图文卡"), area)
        self.card_delete.clicked.connect(self.card_panel.remove_card)
        bar.addWidget(self.card_add)
        bar.addWidget(self.card_add_now)
        bar.addWidget(self.card_edit)
        bar.addWidget(self.card_delete)
        bar.addStretch(1)
        area_box.addLayout(bar)

        segment_bar = QHBoxLayout()
        self.segment_label = QLabel(T("当前段落：—"), area)
        self.segment_label.setForegroundRole(QPalette.WindowText)
        segment_bar.addWidget(self.segment_label)
        self.segment_box = QComboBox(area)
        self.segment_box.setToolTip(T("跳到段落起点"))
        self.segment_box.currentIndexChanged.connect(self._segment_box_changed)
        segment_bar.addWidget(self.segment_box)
        self.segment_publish = QPushButton(T("发布本段"), area)
        self.segment_publish.setToolTip(T("只发布当前段落的字幕与图文卡"))
        self.segment_publish.setEnabled(False)
        self.segment_publish.clicked.connect(self.publish_current_segment)
        segment_bar.addWidget(self.segment_publish)
        segment_bar.addStretch(1)
        area_box.addLayout(segment_bar)
        area_box.addWidget(self.table, 1)
        self.empty_hint = QLabel(
            T("当前无内容：按 Ctrl+N 新建字幕，或通过“新建”添加图文卡。"),
            self.table.viewport())
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setProperty("role", "hint")
        self.empty_hint.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.empty_hint.hide()
        self.table.viewport().installEventFilter(self)
        self.list_page = area
        self.timeline_page = self._build_timeline_page()
        self.rail = self._build_rail()

        self.canvas_split = QSplitter(Qt.Horizontal, self)
        self.canvas_split.addWidget(self.timeline_page)
        self.canvas_split.addWidget(left)
        self.canvas_split.setStretchFactor(0, 1)
        self.canvas_split.setStretchFactor(1, 0)
        self.canvas_split.setCollapsible(0, False)
        self.canvas_split.setCollapsible(1, True)
        self.canvas_split.setSizes([900, 0])
        left.hide()
        self.canvas_row = QWidget(self)
        row_box = QHBoxLayout(self.canvas_row)
        row_box.setContentsMargins(0, 0, 0, 0)
        row_box.setSpacing(0)
        row_box.addWidget(self.rail)
        row_box.addWidget(self.canvas_split, 1)
        self.bottom_tabs = self._build_bottom_tabs()
        self.bottom_drawer = BottomDrawer(self.timeline_page, self.bottom_tabs)
        self.bottom_drawer.handle.dragged.connect(self._bottom_drag_to)
        self.bottom_drawer.handle.dragFinished.connect(self._bottom_drag_finished)
        self.bottom_drawer.handle.toggled.connect(self._toggle_bottom_height)
        self.setCentralWidget(self.canvas_row)
        self._set_bottom_visible(False)
        self.statusBar().showMessage(T("就绪"), 5000)
        QTimer.singleShot(0, self._place_preview_pip)
        QTimer.singleShot(0, self._place_bottom_panel)

    def _build_bottom_tabs(self) -> QTabWidget:
        """底部浮层：节目单（对象/段落）与发布，叠在时间线上而非挤压其高度。"""
        tabs = QTabWidget(self.timeline_page)
        tabs.setDocumentMode(True)
        self.program_page = QWidget(tabs)
        program_box = QVBoxLayout(self.program_page)
        program_box.setContentsMargins(0, 0, 0, 0)
        program_box.setSpacing(0)
        mode_bar = QHBoxLayout()
        mode_bar.setContentsMargins(6, 3, 6, 3)
        mode_bar.setSpacing(4)
        self.program_object_button = QToolButton(self.program_page)
        self.program_object_button.setText(T("对象"))
        self.program_object_button.setCheckable(True)
        self.program_object_button.setAutoRaise(True)
        self.program_object_button.setToolTip(T("按时间排序的字幕句与卡片"))
        self.program_object_button.setProperty("segmentTab", True)
        self.program_object_button.clicked.connect(
            lambda _checked=False: self._program_view_changed("list"))
        self.program_segment_button = QToolButton(self.program_page)
        self.program_segment_button.setText(T("段落"))
        self.program_segment_button.setCheckable(True)
        self.program_segment_button.setAutoRaise(True)
        self.program_segment_button.setToolTip(T("按段落分组的节目单与冲突"))
        self.program_segment_button.setProperty("segmentTab", True)
        self.program_segment_button.clicked.connect(
            lambda _checked=False: self._program_view_changed("rundown"))
        mode_bar.addWidget(self.program_object_button)
        mode_bar.addWidget(self.program_segment_button)
        mode_bar.addStretch(1)
        program_box.addLayout(mode_bar)
        self.program_stack = QStackedWidget(self.program_page)
        self.program_stack.addWidget(self.list_page)
        self.rundown_panel = RundownPanel(self, tabs)
        self.program_stack.addWidget(self.rundown_panel)
        program_box.addWidget(self.program_stack, 1)
        tabs.addTab(self.program_page, T("节目单"))
        # 时间线与节目单共用同一个“移动后顺延”开关，避免两处状态不一致。
        self.rundown_panel.ripple_check.setChecked(self.arrange_ripple.isChecked())
        self.rundown_panel.ripple_check.toggled.connect(self.arrange_ripple.setChecked)
        self.arrange_ripple.toggled.connect(self.rundown_panel.ripple_check.setChecked)
        self.conflict_page = self._build_conflict_page()
        tabs.addTab(self.conflict_page, T("发布"))
        for page, name in ((self.program_page, "program_page"),
                           (self.conflict_page, "conflict_page")):
            page.setObjectName(name)
            page.setAttribute(Qt.WA_StyledBackground, True)
        # 参数页不再进底部抽屉，作为独立“文档设置”对话框的内容保留。
        self.params_page = self._build_params_page()
        # 对话框打开前它没有布局归属；不隐藏会浮在菜单栏/工具栏上。
        self.params_page.hide()
        self._update_program_buttons()
        corner = QWidget(tabs)
        corner_box = QHBoxLayout(corner)
        corner_box.setContentsMargins(0, 0, 4, 0)
        corner_box.setSpacing(2)
        expand = QToolButton(corner)
        expand.setText(T("展开"))
        expand.setAutoRaise(True)
        expand.setToolTip(T("展开或还原底部面板"))
        expand.clicked.connect(self._toggle_bottom_height)
        self.bottom_expand = expand
        corner_box.addWidget(expand)
        close = QToolButton(corner)
        close.setText("×")
        close.setAutoRaise(True)
        close.setToolTip(T("收起底部面板"))
        close.clicked.connect(lambda: self._set_bottom_visible(False))
        corner_box.addWidget(close)
        tabs.setCornerWidget(corner, Qt.TopRightCorner)
        tabs.currentChanged.connect(self._bottom_tab_changed)
        return tabs

    def _update_program_buttons(self) -> None:
        if not hasattr(self, "program_stack"):
            return
        segment = self.program_stack.currentWidget() is self.rundown_panel
        self.program_object_button.setChecked(not segment)
        self.program_segment_button.setChecked(segment)

    def _set_program_mode(self, key: str, remember: bool = True) -> None:
        if not hasattr(self, "program_stack"):
            return
        segment = key == "rundown"
        self.program_stack.setCurrentIndex(1 if segment else 0)
        self._update_program_buttons()
        if remember and not self._lens_switching:
            self._lens_bottom[self.lens] = "rundown" if segment else "list"

    def _program_view_changed(self, key: str) -> None:
        self._pending_bottom = None
        self._set_program_mode(key, remember=True)
        if key == "rundown":
            self.rundown_panel.reload()

    def _build_rail(self) -> QWidget:
        """左侧工具轨：镜头 + 类型/检查器/预览；不再占 250px 表单栏。"""
        rail = QWidget(self)
        rail.setObjectName("rail")
        rail.setAttribute(Qt.WA_StyledBackground, True)
        rail.setFixedWidth(56)
        box = QVBoxLayout(rail)
        box.setContentsMargins(4, 6, 4, 6)
        box.setSpacing(4)
        self.task_buttons = {}
        for task in TASK_ORDER:
            if task == "cards":
                button = QToolButton(rail)
                button.setText(TASK_LABELS[task])
                button.setCheckable(True)
                button.setToolButtonStyle(Qt.ToolButtonTextOnly)
                button.setFixedSize(48, 40)
                button.setPopupMode(QToolButton.MenuButtonPopup)
                menu = QMenu(button)
                menu.addAction(self.lens_actions["graphics"])
                menu.addAction(self.lens_actions["bars"])
                button.setMenu(menu)
                button.clicked.connect(lambda _checked=False: self.set_lens(self._card_lens))
                self.card_task_button = button
            else:
                lens = "timing" if task == "timing" else "publish"
                button = QToolButton(rail)
                button.setDefaultAction(self.lens_actions[lens])
                button.setToolButtonStyle(Qt.ToolButtonTextOnly)
                button.setFixedSize(48, 40)
            self.task_buttons[task] = button
            box.addWidget(button)
        divider = QFrame(rail)
        divider.setFixedHeight(1)
        divider.setObjectName("divider")
        box.addWidget(divider)
        for action in (self.act_palette_visible, self.act_inspector_visible,
                       self.act_preview_pip):
            button = QToolButton(rail)
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonTextOnly)
            button.setFixedSize(48, 36)
            box.addWidget(button)
        box.addStretch(1)
        return rail

    def open_document_settings(self) -> None:
        """文档级参数（偏移/块句/字数/车道/延迟）不再占底部抽屉。"""
        dialog = getattr(self, "_document_settings_dialog", None)
        if dialog is None:
            dialog = QDialog(self)
            dialog.setWindowTitle(T("文档设置"))
            dialog.setMinimumWidth(380)
            box = QVBoxLayout(dialog)
            box.setContentsMargins(8, 8, 8, 8)
            box.setSpacing(6)
            box.addWidget(self.params_page)
            self.params_page.show()
            buttons = QDialogButtonBox(QDialogButtonBox.Close, dialog)
            buttons.button(QDialogButtonBox.Close).setText(T("关闭"))
            buttons.rejected.connect(dialog.reject)
            box.addWidget(buttons)
            self._document_settings_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _build_params_page(self) -> QWidget:
        page = QWidget(self)
        box = QVBoxLayout(page)
        box.setContentsMargins(6, 6, 6, 6)
        box.setSpacing(4)
        params = QGroupBox(T("参数"), page)
        grid = QGridLayout(params)
        grid.setContentsMargins(6, 4, 6, 4)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        def spin(low: int, high: int, tip: str, handler) -> QSpinBox:
            widget = QSpinBox()
            widget.setRange(low, high)
            widget.setMinimumWidth(70)
            widget.setToolTip(tip)
            widget.valueChanged.connect(handler)
            return widget

        self.anchor_spin = spin(-1000000, 1000000,
                                T("整段字幕相对时间线的帧偏移。对粗剪打轴时保持 0；用于整体平移已发布字幕"), self._anchor_changed)
        offset = QHBoxLayout()
        offset.setSpacing(4)
        offset.addWidget(self.anchor_spin, 1)
        self.follow_button = QPushButton(T("跟随"))
        self.follow_button.setFixedWidth(52)
        self._assign_icon(self.follow_button, "go-jump")
        self.follow_button.setToolTip(T("按已发布位置对齐偏移"))
        self.follow_button.clicked.connect(self.follow_block)
        offset.addWidget(self.follow_button)
        grid.addWidget(QLabel(T("偏移")), 0, 0)
        grid.addLayout(offset, 0, 1)

        self.block_spin = spin(1, 20, T("每块最大句数（Title 纹理缓存为 24 个状态，超出将导致掉帧）"),
                               self._block_changed)
        grid.addWidget(QLabel(T("块句")), 0, 2)
        grid.addWidget(self.block_spin, 0, 3)

        self.gap_spin = spin(0, 25, T("回车步进时上一句提前结束的帧数；0 表示首尾相接"),
                             self._gap_changed)
        grid.addWidget(QLabel(T("留帧")), 1, 0)
        grid.addWidget(self.gap_spin, 1, 1)

        self.chars_spin = spin(8, 30, T("单句最大字数（用于稿件导入与重新断句）"),
                               self._chars_changed)
        grid.addWidget(QLabel(T("字数")), 1, 2)
        grid.addWidget(self.chars_spin, 1, 3)

        self.lanes_spin = spin(1, 6, T("逐条模式使用的视频轨数量"), self._lanes_changed)
        grid.addWidget(QLabel(T("车道")), 2, 0)
        grid.addWidget(self.lanes_spin, 2, 1)

        self.latency_spin = spin(-500, 500, T("起播延迟校准：按听感微调（帧）"),
                                 self._latency_changed)
        self.latency_spin.setSuffix(" ms")
        grid.addWidget(QLabel(T("延迟")), 2, 2)
        grid.addWidget(self.latency_spin, 2, 3)

        self.cue_len_spin = QDoubleSpinBox()
        self.cue_len_spin.setRange(0.5, 10.0)
        self.cue_len_spin.setSingleStep(0.5)
        self.cue_len_spin.setDecimals(1)
        self.cue_len_spin.setSuffix(T(" 秒"))
        self.cue_len_spin.setMinimumWidth(70)
        self.cue_len_spin.setToolTip(
            T("新建或回车步进时空句的默认时长；长视频建议 3 秒"))
        self.cue_len_spin.valueChanged.connect(self._cue_len_changed)
        grid.addWidget(QLabel(T("新句时长")), 3, 0)
        grid.addWidget(self.cue_len_spin, 3, 1)
        hint = QLabel(T("回车步进与新建句沿用此时长；可在时间线上拖动两端修改"), page)
        hint.setWordWrap(True)
        theme.muted(hint)
        grid.addWidget(hint, 3, 2, 1, 2)

        self.theme_box = QComboBox(page)
        for label, key in ((T("跟随系统"), "auto"), (T("深色"), "dark"),
                           (T("浅色"), "light")):
            self.theme_box.addItem(label, key)
        self.theme_box.setToolTip(T("界面主题：跟随系统，或固定深色/浅色"))
        self.theme_box.currentIndexChanged.connect(self._theme_changed)
        grid.addWidget(QLabel(T("界面")), 4, 0)
        grid.addWidget(self.theme_box, 4, 1)
        theme_hint = QLabel(T("窗口与对话框主题统一；文件选择器保留系统原生样式"), page)
        theme_hint.setWordWrap(True)
        theme.muted(theme_hint)
        grid.addWidget(theme_hint, 4, 2, 1, 2)
        box.addWidget(params)

        lanes = QGroupBox(T("图文车道槽位"), page)
        lane_grid = QGridLayout(lanes)
        lane_grid.setContentsMargins(6, 4, 6, 4)
        lane_grid.setHorizontalSpacing(6)
        lane_grid.setVerticalSpacing(4)
        lane_grid.setColumnStretch(1, 1)
        lane_grid.setColumnStretch(3, 1)
        self.slot_aux_spin = spin(
            0, 12, T("非字幕图文（固定文本等）占用的轨道槽位"), self._slot_changed)
        self.slot_overlay_spin = spin(
            0, 12, T("人名条、下三分之一等叠加条占用的轨道槽位"), self._slot_changed)
        self.slot_fullscreen_spin = spin(
            0, 12, T("全屏公告、滚动、翻页占用的轨道槽位"), self._slot_changed)
        lane_grid.addWidget(QLabel(T("辅助")), 0, 0)
        lane_grid.addWidget(self.slot_aux_spin, 0, 1)
        lane_grid.addWidget(QLabel(T("叠加")), 0, 2)
        lane_grid.addWidget(self.slot_overlay_spin, 0, 3)
        lane_grid.addWidget(QLabel(T("全屏")), 1, 0)
        lane_grid.addWidget(self.slot_fullscreen_spin, 1, 1)
        self.slot_reset_button = QPushButton(T("恢复默认"), lanes)
        self.slot_reset_button.setToolTip(
            T("恢复按车道数推导的默认槽位（辅助 0、叠加 1、其余为全屏）"))
        self.slot_reset_button.clicked.connect(self._reset_slot_defaults)
        lane_grid.addWidget(self.slot_reset_button, 1, 3)
        self.slot_summary = QLabel("", lanes)
        self.slot_summary.setWordWrap(True)
        self.slot_summary.setProperty("role", "muted")
        self.slot_summary.setToolTip(
            T("发布时按顺序将宿主图文轨划分为辅助、叠加、全屏三个池；并发峰值超出槽位时溢出。"))
        lane_grid.addWidget(self.slot_summary, 2, 0, 1, 4)
        box.addWidget(lanes)
        box.addStretch(1)
        return page

    def _build_conflict_page(self) -> QWidget:
        page = QWidget(self)
        box = QVBoxLayout(page)
        box.setContentsMargins(6, 4, 6, 4)
        bar = QHBoxLayout()
        self.conflict_summary = QLabel("", page)
        self.conflict_summary.setProperty("role", "muted")
        bar.addWidget(self.conflict_summary, 1)
        bar.addWidget(QLabel(T("范围"), page))
        self.publish_scope_box = QComboBox(page)
        for label, key in ((T("字幕"), "subtitle"), (T("卡片"), "card"),
                           (T("全部"), "all")):
            self.publish_scope_box.addItem(label, key)
        self.publish_scope_box.setCurrentIndex(self.publish_scope_box.findData("all"))
        self.publish_scope_box.setToolTip(T("发布范围：字幕、卡片或全部"))
        self.publish_scope_box.currentIndexChanged.connect(self._publish_scope_changed)
        bar.addWidget(self.publish_scope_box)
        refresh = QPushButton(T("重新检查"), page)
        refresh.clicked.connect(self._refresh_conflict_tab)
        bar.addWidget(refresh)
        self.publish_all_button = QPushButton(T("发布全部"), page)
        self.publish_all_button.setToolTip(T("发布全部字幕与图文卡"))
        self.publish_all_button.clicked.connect(self._publish_scope_all)
        bar.addWidget(self.publish_all_button)
        box.addLayout(bar)
        self.review_tree = QTreeWidget(page)
        self.review_tree.setColumnCount(3)
        self.review_tree.setHeaderLabels([T("项目"), T("详情"), T("状态")])
        self.review_tree.setRootIsDecorated(True)
        self.review_tree.setUniformRowHeights(True)
        self.review_tree.setAlternatingRowColors(True)
        self.review_tree.setIndentation(14)
        self.review_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.review_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.review_tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.review_tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.review_tree.itemClicked.connect(self._review_item_clicked)
        self.review_tree.itemDoubleClicked.connect(self._review_item_activated)
        box.addWidget(self.review_tree, 1)
        return page

    def _bottom_tab_changed(self, index: int) -> None:
        widget = self.bottom_tabs.widget(index)
        if widget is self.program_page:
            if self.program_stack.currentWidget() is self.rundown_panel:
                self.rundown_panel.reload()
            if not self._lens_switching:
                self._lens_bottom[self.lens] = self._bottom_key(widget)
        elif widget is self.conflict_page:
            if not self._lens_switching:
                self._pending_bottom = None
            self._refresh_conflict_tab()

    def _bottom_key(self, widget) -> str:
        if widget is self.program_page:
            return "rundown" if self.program_stack.currentWidget() is self.rundown_panel \
                else "list"
        if widget is self.conflict_page:
            return "conflict"
        return "list"

    def _select_bottom_target(self, key: str, remember: bool = False) -> None:
        if key == "params":
            self.open_document_settings()
            return
        if key in ("list", "rundown"):
            self._set_program_mode(key, remember=remember)
            if key == "rundown":
                self.rundown_panel.reload()
            target = self.program_page
        else:
            target = self.conflict_page
        index = self.bottom_tabs.indexOf(target)
        if index >= 0 and self.bottom_tabs.currentIndex() != index:
            self.bottom_tabs.setCurrentIndex(index)

    def _select_bottom_tab(self, key: str) -> None:
        """只切换页签，不展开底部面板；镜头切换不再挤压时间线。"""
        if not hasattr(self, "bottom_tabs"):
            return
        self._lens_switching = True
        try:
            self._select_bottom_target(key, remember=False)
        finally:
            self._lens_switching = False

    def _show_bottom_tab(self, key: str) -> None:
        if not hasattr(self, "bottom_tabs"):
            return
        self._pending_bottom = None
        self._select_bottom_target(key, remember=True)
        was_hidden = self.bottom_drawer.isHidden()
        self._set_bottom_visible(True)
        parent = self.bottom_drawer.parentWidget()
        if was_hidden and parent is not None:
            low, high = self._bottom_limits()
            half = parent.height() // 2
            if self.bottom_drawer.height() < half:
                self._bottom_height = max(low, min(high, half))
                self._place_bottom_panel()
                self._place_preview_pip()

    def _set_bottom_visible(self, visible: bool) -> None:
        if not hasattr(self, "bottom_drawer"):
            return
        visible = bool(visible)
        self.bottom_drawer.setVisible(visible)
        self.bottom_tabs.setVisible(visible)
        if hasattr(self, "act_bottom_panel") and self.act_bottom_panel.isChecked() != visible:
            self.act_bottom_panel.blockSignals(True)
            self.act_bottom_panel.setChecked(visible)
            self.act_bottom_panel.blockSignals(False)
        if visible:
            if self._pending_bottom:
                self._select_bottom_target(self._pending_bottom, remember=True)
                self._pending_bottom = None
            self._place_bottom_panel()
            self.bottom_drawer.raise_()
        self._place_preview_pip()

    def _bottom_limits(self) -> tuple[int, int]:
        """抽屉高度的下限/上限：上限给时间线留出传输条与波形。"""
        parent = self.bottom_drawer.parentWidget() if hasattr(self, "bottom_drawer") else None
        if parent is None:
            return 200, 300
        max_height = max(200, parent.height() - 140)
        return min(200, max_height), max_height

    def _place_bottom_panel(self) -> None:
        if not hasattr(self, "bottom_drawer"):
            return
        parent = self.bottom_drawer.parentWidget()
        if parent is None:
            return
        low, high = self._bottom_limits()
        desired = self._bottom_height
        if desired is None:
            desired = parent.height() // 2
        height = max(low, min(high, int(desired)))
        width = max(320, parent.width() - 16)
        self.bottom_drawer.setGeometry(
            8, max(8, parent.height() - height - 8), width, height)
        self._sync_bottom_expand()

    def _sync_bottom_expand(self) -> None:
        """角上的展开按钮在大屏档显示“还原”。"""
        if not hasattr(self, "bottom_expand"):
            return
        parent = self.bottom_drawer.parentWidget()
        tall = parent is not None \
            and self.bottom_drawer.height() >= int(parent.height() * 0.65)
        self.bottom_expand.setText(T("还原") if tall else T("展开"))

    def _bottom_drag_to(self, top: int) -> None:
        """跟随拖拽条调整高度；拖动中不吸附，松手再吸附到档位。"""
        if self.bottom_drawer.isHidden():
            return
        parent = self.bottom_drawer.parentWidget()
        if parent is None:
            return
        low, high = self._bottom_limits()
        height = max(low, min(high, parent.height() - 8 - int(top)))
        self._bottom_height = height
        self._place_bottom_panel()
        self._place_preview_pip()

    def _bottom_drag_finished(self) -> None:
        """松手吸附到 1/3、1/2、4/5 三档中最近的一档。"""
        if self.bottom_drawer.isHidden():
            return
        parent = self.bottom_drawer.parentWidget()
        if parent is None:
            return
        low, high = self._bottom_limits()
        current = self.bottom_drawer.height()
        candidates = [int(parent.height() * ratio) for ratio in (1 / 3, 0.5, 0.8)]
        nearest = min(candidates, key=lambda value: abs(value - current))
        if abs(nearest - current) <= 28:
            self._bottom_height = max(low, min(high, nearest))
        self._place_bottom_panel()
        self._place_preview_pip()

    def _toggle_bottom_height(self) -> None:
        """在紧凑（1/3）与大屏（4/5）之间切换。"""
        if not hasattr(self, "bottom_drawer") or self.bottom_drawer.isHidden():
            return
        parent = self.bottom_drawer.parentWidget()
        if parent is None:
            return
        low, high = self._bottom_limits()
        tall = int(parent.height() * 0.8)
        compact = int(parent.height() / 3)
        target = compact if self.bottom_drawer.height() >= int(parent.height() * 0.65) else tall
        self._bottom_height = max(low, min(high, target))
        self._place_bottom_panel()
        self._place_preview_pip()

    def _set_palette_visible(self, visible: bool) -> None:
        if hasattr(self, "insert_palette"):
            self.insert_palette.setVisible(bool(visible))
            if visible:
                self._place_palette()
            self._place_preview_pip()
            self._update_transport_hint()

    def _update_transport_hint(self) -> None:
        """检查器或类型面板展开时收起长提示，避免传输条被挤到换行。"""
        if not hasattr(self, "point_label"):
            return
        crowded = (hasattr(self, "inspector_panel")
                   and not self.inspector_panel.isHidden()) \
            or (hasattr(self, "insert_palette") and not self.insert_palette.isHidden())
        self.point_label.setVisible(not crowded)

    def _inspector_toggled(self, visible: bool) -> None:
        """工具栏/菜单显式开关：记住用户的意愿，决定以后要不要自动展开。"""
        self._inspector_auto = bool(visible)
        self._set_inspector_visible(visible)

    def _hide_inspector_by_user(self) -> None:
        """用户点 × 或按 Esc 关掉检查器：别再因为选中/回车把它弹回来。"""
        self._inspector_auto = False
        self._set_inspector_visible(False)
        self.statusBar().showMessage(T("检查器已收起（Ctrl+Shift+I 展开）"), 3000)

    def _set_inspector_visible(self, visible: bool) -> None:
        if not hasattr(self, "inspector_panel"):
            return
        visible = bool(visible)
        self.inspector_panel.setVisible(visible)
        if hasattr(self, "act_inspector_visible") \
                and self.act_inspector_visible.isChecked() != visible:
            self.act_inspector_visible.blockSignals(True)
            self.act_inspector_visible.setChecked(visible)
            self.act_inspector_visible.blockSignals(False)
        if visible and hasattr(self, "canvas_split"):
            total = self.canvas_split.width()
            if total > 0:
                width = min(340, max(280, total // 3))
                self.canvas_split.setSizes([max(320, total - width), width])
        self._place_preview_pip()
        self._update_transport_hint()

    def _set_preview_pip_visible(self, visible: bool) -> None:
        if not hasattr(self, "preview_pip"):
            return
        visible = bool(visible)
        if not visible:
            self._pip_hidden_for_drawer = False
        self.preview_pip.setVisible(visible)
        if visible:
            self._place_preview_pip()
            self.preview_pip.raise_()
        if hasattr(self, "act_preview_pip") \
                and self.act_preview_pip.isChecked() != visible:
            self.act_preview_pip.blockSignals(True)
            self.act_preview_pip.setChecked(visible)
            self.act_preview_pip.blockSignals(False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_preview_pip()
        QTimer.singleShot(0, self._place_preview_pip)

    def _reset_preview_pip(self) -> None:
        if not hasattr(self, "preview_pip"):
            return
        self._pip_moved = False
        self.preview_pip.resize(320, 200)
        self.act_preview_pip.setChecked(True)
        self._place_preview_pip()

    def _place_preview_pip(self) -> None:
        """悬浮预览默认贴时间线右下角；抽屉展开时让到抽屉上方。"""
        if not hasattr(self, "preview_pip") or not hasattr(self, "timeline_page"):
            return
        parent = self.preview_pip.parentWidget()
        if parent is None:
            return
        bottom = parent.height()
        if hasattr(self, "bottom_drawer") and self.bottom_drawer.isVisible():
            bottom = self.bottom_drawer.y()
        if bottom - self.preview_pip.height() - 12 < 8:
            if not self.preview_pip.isHidden():
                self._pip_hidden_for_drawer = True
                self.preview_pip.hide()
        elif getattr(self, "_pip_hidden_for_drawer", False):
            self._pip_hidden_for_drawer = False
            if not hasattr(self, "act_preview_pip") or self.act_preview_pip.isChecked():
                self.preview_pip.show()
                self.preview_pip.raise_()
        max_x = max(8, parent.width() - self.preview_pip.width() - 12)
        max_y = max(8, bottom - self.preview_pip.height() - 12)
        if not getattr(self, "_pip_moved", False):
            self.preview_pip.move(max_x, max_y)
        else:
            self.preview_pip.move(
                min(max(8, self.preview_pip.x()), max_x),
                min(max(8, self.preview_pip.y()), max_y))
        self._place_palette()
        self._place_bottom_panel()

    def _place_palette(self) -> None:
        if not hasattr(self, "insert_palette") or self.insert_palette.isHidden():
            return
        parent = self.insert_palette.parentWidget()
        if parent is None:
            return
        height = max(180, min(360, parent.height() - 60))
        self.insert_palette.resize(150, height)
        self.insert_palette.move(4, 42)
        self.insert_palette.raise_()

    def _set_focus_mode(self, focused: bool) -> None:
        """专注时间线：收起检查器与底部抽屉；连续打轴时保留对象列表。"""
        if not hasattr(self, "inspector_panel"):
            return
        if focused:
            self._focus_inspector = self.inspector_panel.isVisible()
            self._focus_bottom = self.bottom_tabs.isVisible()
            # 打轴时进度就是专注对象：把列表一起收掉，下一句就看不见了。
            keep_bottom = bool(
                self._cue_running
                and hasattr(self, "bottom_tabs")
                and self._bottom_key(self.bottom_tabs.currentWidget()) == "list")
            self._set_inspector_visible(False)
            if keep_bottom:
                self._set_bottom_visible(True)
                self.statusBar().showMessage(
                    T("专注模式：保留打轴列表（Ctrl+Shift+F 退出）"), 5000)
            else:
                self._set_bottom_visible(False)
        else:
            if getattr(self, "_focus_inspector", False) and self._inspector_auto:
                self._set_inspector_visible(True)
            if getattr(self, "_focus_bottom", True):
                self._set_bottom_visible(True)

    def _refresh_conflict_tab(self) -> None:
        if not hasattr(self, "review_tree"):
            return
        entries = rundown.items(self.document)
        scope = str(self.publish_scope_box.currentData() or "all") \
            if hasattr(self, "publish_scope_box") else "all"
        issues = rundown.preflight(self.document, entries, scope=scope)
        segment_problems = rundown.segment_issues(self.document)
        cues = list(self.document.cues)
        cards = list(self.document.cards)
        timed_cues = [cue for cue in cues if cue.duration() > 0 and cue.text.strip()]
        timed_cards = list(self.document.timed_cards())
        published_cues = sum(1 for cue in cues if cue.clip > 0 or cue.layer > 0)
        published_cards = sum(1 for card in cards if card.clip_ids or card.sig)
        self._review_issues = issues
        self._review_segment_problems = segment_problems
        tree = self.review_tree
        tree.clear()
        if not cues and not cards:
            tree.addTopLevelItem(QTreeWidgetItem(
                [T("当前无内容。请先在时间线上创建字幕或图文。"), "", ""]))
            self.conflict_summary.setText(T("当前无内容"))
            if hasattr(self, "publish_all_button"):
                self.publish_all_button.setEnabled(False)
            self._set_review_tab_count(0)
            return
        overview = self._review_section(T("概览"))
        self._review_child(
            overview, T("字幕"),
            T("已打 %d · 待打 %d · 已发布 %d")
            % (len(timed_cues), len(cues) - len(timed_cues), published_cues),
            T("%d 句") % len(cues))
        self._review_child(
            overview, T("图文"),
            T("有时长 %d · 待定 %d · 已发布 %d")
            % (len(timed_cards), len(cards) - len(timed_cards), published_cards),
            T("%d 张") % len(cards))
        self._review_child(
            overview, T("检查"),
            T("冲突 %d 条 · 提示 %d 条 · 段落问题 %d 个")
            % (sum(1 for issue in issues if issue.level == "error"),
               sum(1 for issue in issues if issue.level != "error"),
               len(segment_problems)),
            T("需处理") if issues or segment_problems else T("OK"),
            level="error" if any(issue.level == "error" for issue in issues) else (
                "warning" if issues or segment_problems else ""))

        segments = rundown.segment_summary(self.document, entries, issues)
        segment_section = self._review_section(T("段落"))
        for row in segments:
            state = []
            if row["errors"]:
                state.append(T("%d 冲突") % row["errors"])
            if row["warnings"]:
                state.append(T("%d 提示") % row["warnings"])
            if row["placeholder"]:
                state.append(T("%d 待打轴") % row["placeholder"])
            if row["unpublished"]:
                state.append(T("%d 未发布") % row["unpublished"])
            if not state:
                state.append(T("OK"))
            segment_id = int(row["id"])
            item = self._review_child(
                segment_section, row["name"] or T("未归属"),
                T("字幕 %d · 图文 %d") % (row["cues"], row["cards"]),
                " / ".join(state), data=("segment", segment_id),
                level="error" if row["errors"] else ("warning" if row["warnings"] else ""))
            item.setToolTip(1, T("单击定位到段落起点，双击打开节目单段落"))

        capacity = rundown.lane_capacity(self.document)
        if capacity:
            lane_section = self._review_section(T("轨道容量（并发峰值 / 槽位）"))
            lane_labels = {"overlay": T("叠加"), "fullscreen": T("全屏"),
                           "aux": T("辅助")}
            for row in capacity:
                state = T("溢出 %d") % row["overflow"] if row["overflow"] else T("OK")
                self._review_child(
                    lane_section, lane_labels.get(row["lane"], row["lane"]),
                    T("峰值 %d / 槽位 %d") % (row["peak"], row["slots"]),
                    state, level="error" if row["overflow"] else "")

        if segment_problems:
            problem_section = self._review_section(T("段落问题"))
            for index, problem in enumerate(segment_problems):
                if problem.reason == "overlap":
                    detail = T("%s 与 %s 重叠") % (
                        problem.first.name or T("未命名"),
                        problem.second.name or T("未命名"))
                    level = "error"
                elif problem.reason == "empty":
                    detail = T("段落 %s 时长为空") % (
                        problem.first.name or T("未命名"))
                    level = "warning"
                else:
                    detail = T("段落 %s 范围异常") % (
                        problem.first.name or T("未命名"))
                    level = "warning"
                self._review_child(problem_section, T("段落问题"), detail,
                                   T("冲突") if level == "error" else T("提示"),
                                   data=("segment_issue", index), level=level)

        issue_section = self._review_section(T("冲突明细"))
        if not issues:
            self._review_child(issue_section, T("未发现冲突。"), "", "", level="")
        reason_labels = {"same_lane": T("同车道重叠"), "covers": T("覆盖"),
                         "aux": T("辅助车道"), "explicit_error": T("显式错误")}
        for index, issue in enumerate(issues):
            self._review_child(
                issue_section,
                T("%s ↔ %s") % (issue.first.title or T("未命名"),
                                issue.second.title or T("未命名")),
                T("%s–%s · %s") % (docmod.format_tc(issue.start, self.document.fps),
                                   docmod.format_tc(issue.end, self.document.fps),
                                   reason_labels.get(issue.reason, issue.reason)),
                T("冲突") if issue.level == "error" else T("提示"),
                data=("issue", index),
                level="error" if issue.level == "error" else "warning")
        conflict_count = len(issues) + len(segment_problems)
        self._set_review_tab_count(conflict_count)
        self.conflict_summary.setText(
            T("字幕已发布 %d/%d · 图文已发布 %d/%d · 冲突 %d")
            % (published_cues, len(cues), published_cards, len(cards),
               len(issues)))
        if hasattr(self, "publish_all_button"):
            self.publish_all_button.setEnabled(bool(cues or cards))

    def _set_review_tab_count(self, count: int) -> None:
        index = self.bottom_tabs.indexOf(self.conflict_page)
        if index >= 0:
            self.bottom_tabs.setTabText(
                index, T("发布 (%d)") % count if count else T("发布"))

    def _review_section(self, title: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([title, "", ""])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        item.setFirstColumnSpanned(True)
        self.review_tree.addTopLevelItem(item)
        item.setExpanded(True)
        return item

    def _review_child(self, parent, label: str, detail: str = "", status: str = "",
                      data=None, level: str = "") -> QTreeWidgetItem:
        item = QTreeWidgetItem([label, detail, status])
        if data is not None:
            item.setData(0, Qt.UserRole, data)
            item.setToolTip(0, T("单击定位，双击打开"))
        if level == "error":
            item.setForeground(2, QBrush(theme.color("danger")))
        elif level == "warning":
            item.setForeground(2, QBrush(theme.color("warning")))
        parent.addChild(item)
        return item

    def _review_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        data = item.data(0, Qt.UserRole)
        if data:
            self._review_focus(data, activate=False)

    def _review_item_activated(self, item: QTreeWidgetItem, column: int) -> None:
        data = item.data(0, Qt.UserRole)
        if data:
            self._review_focus(data, activate=True)

    def _review_focus(self, data, activate: bool) -> None:
        kind, value = data
        if kind == "segment":
            segment = next((item for item in (self.document.segments or [])
                            if int(item.id) == int(value)), None)
            if segment is None:
                return
            self._seek_frame(segment.start)
            index = self.segment_box.findData(int(segment.id))
            if index >= 0:
                self.segment_box.setCurrentIndex(index)
            if activate:
                self._show_bottom_tab("rundown")
            return
        if kind == "segment_issue":
            if not 0 <= int(value) < len(self._review_segment_problems):
                return
            problem = self._review_segment_problems[int(value)]
            segment = getattr(problem, "first", None)
            if segment is not None:
                self._seek_frame(segment.start)
                index = self.segment_box.findData(int(segment.id))
                if index >= 0:
                    self.segment_box.setCurrentIndex(index)
            if activate:
                self._show_bottom_tab("rundown")
            return
        if kind != "issue" or not 0 <= int(value) < len(self._review_issues):
            return
        issue = self._review_issues[int(value)]
        self._seek_frame(issue.start)
        target = issue.first
        if not target.refs:
            return
        if target.kind == "card":
            card_id = int(target.refs[0])
            index = next((i for i, card in enumerate(self.document.cards)
                          if int(card.id) == card_id), -1)
            if index >= 0:
                self._select_card(index)
                if activate:
                    self.edit_card_from_rundown(index)
        else:
            uid = int(target.refs[0])
            index = next((i for i, cue in enumerate(self.document.cues)
                          if int(cue.uid) == uid), -1)
            if index >= 0:
                self.select_cue(index)
                if activate:
                    self._show_bottom_tab("list")
                    row = self._row_of_cue.get(index)
                    if row is not None:
                        self.table.scrollTo(self.model.index(row, 0))
                        self.table.setFocus()

    def _build_timeline_page(self) -> QWidget:
        """时间线常驻中央：插入面板 + 四车道；列表与详情在左侧/底部。"""
        page = QWidget(self)
        page.setObjectName("timeline_page")
        page.setAttribute(Qt.WA_StyledBackground, True)
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        self.host_banner = QFrame(page)
        self.host_banner.setObjectName("host_banner")
        self.host_banner.setAttribute(Qt.WA_StyledBackground, True)
        banner_row = QHBoxLayout(self.host_banner)
        banner_row.setContentsMargins(8, 4, 8, 4)
        banner_row.setSpacing(6)
        self.host_banner_label = QLabel("", self.host_banner)
        self.host_banner_label.setWordWrap(True)
        banner_row.addWidget(self.host_banner_label, 1)
        self.host_banner_migrate = QPushButton(T("迁移当前文档"), self.host_banner)
        self.host_banner_migrate.setToolTip(
            T("把当前字幕文档的宿主绑定迁移到重命名后的工程/时间线"))
        self.host_banner_migrate.clicked.connect(self._host_banner_migrate_clicked)
        self.host_banner_migrate.hide()
        banner_row.addWidget(self.host_banner_migrate)
        self.host_banner_open = QPushButton(T("打开已有文档"), self.host_banner)
        self.host_banner_open.setToolTip(T("打开当前宿主时间线已有的字幕文档"))
        self.host_banner_open.clicked.connect(self._host_banner_open_clicked)
        banner_row.addWidget(self.host_banner_open)
        self.host_banner_new = QPushButton(T("新建字幕文档"), self.host_banner)
        self.host_banner_new.setToolTip(T("为当前宿主时间线新建一个字幕文档"))
        self.host_banner_new.clicked.connect(lambda _checked=False: self._host_banner_new_clicked())
        banner_row.addWidget(self.host_banner_new)
        self.host_banner_later = QPushButton(T("暂不切换"), self.host_banner)
        self.host_banner_later.setToolTip(T("保持当前字幕文档；同步或发布前会再次检查"))
        self.host_banner_later.clicked.connect(self._host_banner_later_clicked)
        banner_row.addWidget(self.host_banner_later)
        self.host_banner.hide()
        self._style_host_banner()
        box.addWidget(self.host_banner)
        bar = QHBoxLayout()
        self.play_button = QPushButton(T("播放 (空格)"), page)
        self._icon_play = themed_icon("media-playback-start")
        self._icon_pause = themed_icon("media-playback-pause")
        self.play_button.setIcon(self._icon_play)
        self.play_button.clicked.connect(self.toggle_play)
        bar.addWidget(self.play_button)
        self.time_label = QLabel("00:00:00:00", page)
        font = QFont("monospace")
        font.setPointSize(13)
        self.time_label.setFont(font)
        bar.addWidget(self.time_label)
        self.cue_label = QLabel("", page)
        bar.addWidget(self.cue_label, 1)
        self.arrange_ripple = QCheckBox(T("移动后顺延"), page)
        self.arrange_ripple.setToolTip(T("拖动或修改时间时，将本段后续内容一并平移。"))
        bar.addWidget(self.arrange_ripple)
        self.point_label = QLabel(T("空格 播放 · I/O 入出点 · 回车 步进 · Z 定位"), page)
        self.point_label.setWordWrap(False)
        self.point_label.setMinimumWidth(240)
        theme.muted(self.point_label)
        bar.addWidget(self.point_label)
        self.play_button.setToolTip(T("空格 播放 · I/O 入出点 · 回车 步进 · Z 定位"))
        box.addLayout(bar)
        self.context_label = QLabel("", page)
        self.context_label.setObjectName("context_label")
        self.context_label.setProperty("role", "muted")
        self.context_label.setWordWrap(False)
        self.context_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.context_label.setToolTip(T("文档、宿主、时间线、段落、选中与发布范围"))
        box.addWidget(self.context_label)

        row = QHBoxLayout()
        self.insert_palette = InsertPalette(docmod.insert_types(), page)
        self.insert_palette.setObjectName("insert_palette")
        self.insert_palette.setFixedWidth(150)
        self.insert_palette.itemDoubleClicked.connect(self._palette_insert)
        self.insert_palette.hide()
        lane_box = QWidget(page)
        tl = QVBoxLayout(lane_box)
        tl.setContentsMargins(4, 0, 0, 0)
        tl.setSpacing(2)
        # 波形与车道共用同一条水平时间轴：左边留出车道头宽，右边留 6px 绘制边距。
        self.wave = Waveform(lane_box)
        self.wave.setFixedHeight(112)
        self.wave.seeked.connect(self._seeked)
        self.wave.cardClicked.connect(self._select_card)
        self.wave.cueEdgePressed.connect(self._cue_edge_pressed)
        self.wave.cueEdgeDragged.connect(self._cue_edge_dragged)
        self.wave.cueEdgeReleased.connect(self._cue_edge_released)
        self.wave.viewChanged.connect(self._wave_view_changed)
        wave_row = QHBoxLayout()
        wave_row.setContentsMargins(0, 0, 0, 0)
        wave_row.setSpacing(0)
        wave_row.addSpacing(LaneTimeline.HEADER_W)
        wave_row.addWidget(self.wave, 1)
        wave_row.addSpacing(6)
        tl.addLayout(wave_row)
        self.lane_timeline = LaneTimeline(lane_box)
        self.lane_timeline.selected.connect(self._timeline_selected)
        self.lane_timeline.activated.connect(self._timeline_activated)
        self.lane_timeline.seeked.connect(self._seek_frame)
        self.lane_timeline.edited.connect(self._timeline_edited)
        self.lane_timeline.insertRequested.connect(self._timeline_insert)
        self.lane_timeline.viewChanged.connect(self._timeline_view_changed)
        self.arrange_ripple.toggled.connect(self.lane_timeline.set_ripple)
        tl.addWidget(self.lane_timeline, 1)
        row.addWidget(lane_box, 1)
        box.addLayout(row, 1)
        self.preview_pip = FloatingPreview(page)
        self.preview = self.preview_pip.preview
        self.preview_pip.closed.connect(lambda: self.act_preview_pip.setChecked(False))
        self.preview_pip.moved.connect(lambda: setattr(self, "_pip_moved", True))
        self.preview_pip.resized.connect(lambda: setattr(self, "_pip_moved", True))
        self.preview_pip.move(8, 8)
        self.preview_pip.raise_()
        return page

    def _install_keys(self) -> None:
        QApplication.instance().installEventFilter(self)

    # ------------------------------------------------------------------ 文档
    _PREFERENCE_FIELDS = (
        "language", "style", "mode", "block_max", "lanes", "lane_slots",
        "card_lanes", "cue_max_chars", "cue_default_seconds", "gap_frames",
        "snap_lead", "snap_window_ms", "qc_cps", "qc_line_chars", "qc_max_lines",
        "clean_punctuation", "latency_ms", "markers", "save_after",
    )

    def _fresh_document(self, binding: dict | None = None, fps: float | None = None):
        """新建空白文档：内容与发布状态清零，沿用当前文档的工作偏好白名单。"""
        previous = self.document
        document = docmod.Document()
        for name in self._PREFERENCE_FIELDS:
            if hasattr(previous, name):
                setattr(document, name, copy.deepcopy(getattr(previous, name)))
        if fps is not None:
            document.fps = float(fps)
        document.host = projectbind.normalize_binding(binding or {})
        return document

    def _adopt_document(self, document) -> None:
        """切换文档的统一入口：不跨文档保留选中、撤销、内联编辑与视图状态。"""
        if hasattr(self, "player"):
            self.player.stop()
            self.player.set_source("")
        self._close_inline_edit(commit=False)
        self.document = document
        docmod.apply_language(document.language)
        self._fill_kind_box()
        self.current = -1
        self.current_card = -1
        self.current_external = -1
        self._gap_hold = False
        self._edge_drag = None
        self._cue_running = False
        self._pending_bottom = None
        self._external = []
        self._rows = []
        self._row_of_cue = {}
        self._row_of_card = {}
        self._row_of_external = {}
        self._external_scan_at = 0.0
        self._current_segment_id = None
        self._undo.clear()
        self._redo.clear()
        self.dirty = False
        self.frame_count = 0
        self._host_pending = None
        self._host_pending_matches = []
        self._host_pending_migration = {}
        self._host_dismissed = ""
        if hasattr(self, "wave"):
            self.wave.set_media(None, media.RATE, 0.0, "")
            self.wave.set_document(document)
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_media_duration(0.0)
        if hasattr(self, "table"):
            self.table.clearSelection()
        self.set_lens("timing")
        self._refresh_all()
        self._refresh_host_banner()

    def _remember_recent_document(self, path: str) -> None:
        target = projectbind.norm_path(path)
        if not target:
            return
        try:
            data = settings.load()
            raw = data.get("recent_docs") if isinstance(data, dict) else []
            existing = [str(item) for item in (raw or [])
                        if isinstance(item, str) and item]
            paths = [item for item in existing
                     if projectbind.path_key(item) != projectbind.path_key(target)
                     and os.path.isfile(item)]
            paths.insert(0, target)
            settings.save({"recent_docs": paths[:10]})
        except (OSError, ValueError):
            pass

    def _forget_recent_document(self, path: str) -> None:
        try:
            data = settings.load()
            raw = data.get("recent_docs") if isinstance(data, dict) else []
            paths = [str(item) for item in (raw or [])
                     if isinstance(item, str) and item
                     and projectbind.path_key(item) != projectbind.path_key(path)]
            settings.save({"recent_docs": paths[:10]})
        except (OSError, ValueError):
            pass

    def _fill_recent_menu(self) -> None:
        menu = getattr(self, "recent_menu", None)
        if menu is None:
            return
        menu.clear()
        data = settings.load()
        raw = data.get("recent_docs") if isinstance(data, dict) else []
        paths = [str(item) for item in (raw or []) if isinstance(item, str) and item]
        if not paths:
            action = menu.addAction(T("暂无最近字幕文档"))
            action.setEnabled(False)
            return
        current_key = projectbind.path_key(self.document.path) if self.document.path else ""
        for path in paths[:8]:
            exists = os.path.isfile(path)
            name = os.path.basename(path) or path
            prefix = "● " if current_key and projectbind.path_key(path) == current_key else ""
            suffix = "" if exists else T("（缺失）")
            action = menu.addAction(prefix + name + suffix)
            action.setToolTip(path)
            if exists:
                action.triggered.connect(
                    lambda _checked=False, value=path: self._open_recent_document(value))
            else:
                action.setEnabled(False)

    def _open_recent_document(self, path: str) -> None:
        if not os.path.isfile(path):
            self._forget_recent_document(path)
            QMessageBox.warning(self, T("最近字幕文档"),
                                T("文件不存在：%s") % path)
            return
        if self.document.path and projectbind.path_key(path) \
                == projectbind.path_key(self.document.path):
            self.statusBar().showMessage(T("当前已打开该字幕文档"))
            return
        self._open_document_path(path, confirm=True, prepare=True)

    def _fill_host_docs_menu(self) -> None:
        menu = getattr(self, "file_docs_menu", None)
        if menu is None:
            return
        menu.clear()
        identity = self._host_identity or self._host_identity_snapshot()
        if not identity:
            action = menu.addAction(T("连接宿主并打开工程后可用"))
            action.setEnabled(False)
            return
        binding = identity.get("binding") or {}
        path = binding.get("path") or ""
        if not path:
            action = menu.addAction(T("宿主工程尚未保存"))
            action.setEnabled(False)
            return
        rows = []
        seen = set()
        legacy = projectbind.legacy_sidecar(path)
        for candidate in projectbind.sibling_candidates(path):
            key = projectbind.path_key(candidate)
            if key in seen:
                continue
            host = projectbind.read_host(candidate)
            if host:
                if not projectbind.same_project(host, binding):
                    continue
                timeline_name = host.get("timeline") or T("未指定")
            else:
                if key != projectbind.path_key(legacy):
                    continue
                timeline_name = T("未绑定旧文档")
            seen.add(key)
            rows.append((timeline_name, os.path.basename(candidate), candidate))
        rows.sort(key=lambda item: (item[0].casefold(), item[1].casefold()))
        if not rows:
            action = menu.addAction(T("同工程暂无字幕文档"))
            action.setEnabled(False)
            return
        current_key = projectbind.path_key(self.document.path) if self.document.path else ""
        for timeline_name, name, candidate in rows:
            prefix = "● " if current_key and projectbind.path_key(candidate) == current_key else ""
            action = menu.addAction(prefix + T("%s · %s") % (timeline_name, name))
            action.setToolTip(candidate)
            action.triggered.connect(
                lambda _checked=False, value=candidate:
                self._open_host_document_path(value))

    def _open_host_document_path(self, path: str) -> None:
        if self.document.path and projectbind.path_key(path) \
                == projectbind.path_key(self.document.path):
            self.statusBar().showMessage(T("当前已打开该字幕文档"))
            return
        self._open_document_path(path, confirm=True, prepare=True)

    def _sanitize_document_copy(self, clone) -> None:
        """复制当前内容为新项目：保留字幕/卡片/段落/样式，清空发布记录与宿主轨道。"""
        clone.anchor_published = -1
        clone.retired = []
        clone.static_clips = []
        clone.static_sig = ""
        clone.aux_clips = []
        clone.aux_sig = ""
        clone.nameplate_clips = []
        clone.nameplate_sig = ""
        clone.plate_clips = []
        clone.plate_track = ""
        clone.plate_owners = {}
        clone.nameplate_track = ""
        clone.card_clips = []
        clone.tracks = []
        clone.api = {}
        for cue in clone.cues:
            cue.clip = 0
            cue.layer = 0
            cue.block = 0
            cue.pub = None
        for card in clone.cards:
            card.clip_ids = []
            card.sig = ""
            card.track = ""

    def duplicate_document_as_new(self) -> bool:
        """文件 → 复制当前字幕为新项目。"""
        if not (self.document.cues or self.document.cards):
            self.statusBar().showMessage(T("当前文档无内容可复制"))
            return False
        if not self._confirm_discard():
            return False
        identity = self._fresh_host_identity()
        binding = projectbind.normalize_binding((identity or {}).get("binding") or {})
        target = ""
        if binding:
            path = binding.get("path") or ""
            timeline_name = (identity or {}).get("timeline") \
                or binding.get("timeline") or ""
            target = projectbind.sidecar_path(
                path, timeline_name, self._host_timelines or 1) if path else ""
            if target:
                target = projectbind.unique_sidecar(target)
        else:
            base = self.document.path or docmod.default_doc_path(self.document.media)
            if base.endswith(projectbind.DOC_SUFFIX):
                base = base[:-len(projectbind.DOC_SUFFIX)]
            default = projectbind.unique_sidecar(base + projectbind.DOC_SUFFIX)
            target, _ = QFileDialog.getSaveFileName(
                self, T("复制当前字幕为新项目"), default,
                "titlefx cues (*.titlefx.json)")
            if not target:
                return False
        clone = copy.deepcopy(self.document)
        self._sanitize_document_copy(clone)
        clone.host = binding
        clone.path = target
        if binding:
            clone.source = "timeline"
            clone.media = ""
        self._adopt_document(clone)
        if not binding:
            try:
                self.document.save(target)
            except (OSError, ValueError) as error:
                QMessageBox.critical(self, T("保存失败"), "%s" % error)
                return False
            self.dirty = False
            self._remember_recent_document(target)
            self._load_cached_media_or_message(self.document)
            self._update_title()
            self.statusBar().showMessage(
                T("已复制为新项目「%s」") % os.path.basename(target))
            return True
        ok = self.take_timeline(quiet=True)
        if ok:
            self.statusBar().showMessage(
                T("已复制为新项目「%s」") % os.path.basename(target))
            return True
        reason = self.statusBar().currentMessage()
        if target:
            try:
                self.document.save(target)
                self.dirty = False
                self._remember_recent_document(target)
            except (OSError, ValueError) as error:
                QMessageBox.critical(self, T("保存失败"), "%s" % error)
                return False
        if reason:
            self.statusBar().showMessage(
                T("已复制为新项目「%s」；%s") % (os.path.basename(target), reason))
        else:
            self.statusBar().showMessage(
                T("已复制为新项目「%s」") % os.path.basename(target))
        return True

    def _confirm_discard(self) -> bool:
        """换文档/关窗前确认：有改动就先问，不静默丢掉。"""
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, T("未保存"), T("文档有未保存的更改，是否保存？"),
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Save:
            return bool(self.save_document())
        return True

    def _host_binding_label(self, binding) -> str:
        data = projectbind.normalize_binding(binding or {})
        project = data.get("project") or os.path.basename(data.get("path") or "") or T("未命名")
        return T("%s · %s") % (project, data.get("timeline") or T("未指定"))

    def _choose_existing_document(self, matches) -> str:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(T("已有字幕文档"))
        box.setText(T("当前宿主时间线已有字幕文档「%s」。\n打开已有文档，还是新建一份副本？")
                    % os.path.basename(matches[0]["path"]))
        open_button = box.addButton(T("打开已有文档"), QMessageBox.AcceptRole)
        copy_button = box.addButton(T("新建副本"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(open_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is open_button:
            return "open"
        if clicked is copy_button:
            return "copy"
        return "cancel"

    def _choose_legacy_binding(self, identity) -> str:
        binding = (identity or {}).get("binding") or {}
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(T("绑定旧字幕文档"))
        box.setText(T("宿主当前有多条时间线，旧字幕文档没有绑定记录。\n当前活动时间线为「%s」。")
                    % (identity.get("timeline") or binding.get("timeline") or T("未指定")))
        bind_button = box.addButton(T("绑定到当前时间线"), QMessageBox.AcceptRole)
        save_button = box.addButton(T("另存为时间线文档"), QMessageBox.ActionRole)
        keep_button = box.addButton(T("保持未绑定"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(bind_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is bind_button:
            return "bind"
        if clicked is save_button:
            return "save_as"
        if clicked is keep_button:
            return "keep"
        return "keep"

    def _ask_host_mismatch(self, identity, conflict: str = "") -> str:
        current = (identity or {}).get("binding") or {}
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(T("宿主工程不一致"))
        box.setText(T("当前字幕文档属于「%s」，宿主当前为「%s」。\n\n新建字幕文档，或另存副本后继续？")
                    % (self._host_binding_label(self.document.host),
                       self._host_binding_label(current)))
        new_button = box.addButton(T("新建字幕文档"), QMessageBox.AcceptRole)
        copy_button = box.addButton(T("另存副本后继续"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(new_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is new_button:
            return "new"
        if clicked is copy_button:
            return "copy"
        return "cancel"

    def _create_blank_document(self) -> bool:
        document = self._fresh_document(binding={}, fps=docmod.Document().fps)
        document.source = "file"
        self._adopt_document(document)
        self._update_title()
        self.statusBar().showMessage(T("已新建未绑定字幕文档；打开媒体或连接宿主后从时间线同步"))
        return True

    def new_subtitle_document(self) -> bool:
        """文件 → 新建字幕文档：重置工作区并绑定当前宿主时间线。"""
        return self._new_subtitle_document(offer_existing=True)

    def _new_subtitle_document(self, offer_existing: bool = True) -> bool:
        if self._switching_document:
            return False
        self._switching_document = True
        try:
            if not self._confirm_discard():
                return False
            identity = self._fresh_host_identity()
            if identity:
                return self._create_host_document(identity, sync=True,
                                                  offer_existing=offer_existing)
            return self._create_blank_document()
        finally:
            self._switching_document = False

    def _host_banner_new_clicked(self) -> None:
        self._new_subtitle_document(offer_existing=False)

    def _create_host_document(self, identity, sync: bool = True,
                              offer_existing: bool = False) -> bool:
        binding = projectbind.normalize_binding((identity or {}).get("binding") or {})
        if not binding:
            return self._create_blank_document() if sync else False
        path = binding.get("path") or ""
        timeline_name = identity.get("timeline") or binding.get("timeline") or ""
        timelines = self._host_timelines or 1
        matches = []
        if offer_existing and path:
            matches = self._matching_host_docs(identity, exclude="")
            if not matches and timelines <= 1:
                legacy = projectbind.legacy_sidecar(path)
                if os.path.isfile(legacy) and not projectbind.read_host(legacy):
                    matches = [{"path": legacy, "host": {}}]
        if matches:
            choice = self._choose_existing_document(matches)
            if choice == "open":
                return self._open_document_path(matches[0]["path"], confirm=False,
                                                prepare=True)
            if choice == "cancel":
                return False
        target = projectbind.sidecar_path(path, timeline_name, timelines) if path else ""
        if target and os.path.exists(target):
            target = projectbind.unique_sidecar(target)
        fps = float(identity.get("fps") or self.host_fps or 25.0)
        document = self._fresh_document(binding=binding, fps=fps)
        document.path = target
        document.source = "timeline"
        self._adopt_document(document)
        if not sync:
            self._update_title()
            return True
        ok = self.take_timeline(quiet=True)
        if ok:
            return True
        reason = self.statusBar().currentMessage()
        if reason:
            self.statusBar().showMessage(T("已新建字幕文档；%s") % reason)
        else:
            self.statusBar().showMessage(T("已新建字幕文档（未同步时间线音频）"))
        return True

    def _save_copy_for_host(self, identity) -> bool:
        binding = projectbind.normalize_binding((identity or {}).get("binding") or {})
        if not binding:
            return False
        default = projectbind.sidecar_path(
            binding.get("path") or "",
            (identity or {}).get("timeline") or binding.get("timeline") or "",
            self._host_timelines or 1)
        if not default:
            default = self.document.path or docmod.default_doc_path(self.document.media)
        path, _ = QFileDialog.getSaveFileName(self, T("另存字幕文档副本"), default,
                                              "titlefx cues (*.titlefx.json)")
        if not path:
            return False
        previous_host = copy.deepcopy(self.document.host)
        self.document.host = binding
        try:
            saved = self.document.save(path)
        except (OSError, ValueError) as error:
            self.document.host = previous_host
            QMessageBox.critical(self, T("保存失败"), "%s" % error)
            return False
        self.dirty = False
        self._remember_recent_document(saved)
        self._host_pending = None
        self._host_pending_matches = []
        self._host_pending_migration = {}
        self._refresh_host_banner()
        self._update_title()
        self.statusBar().showMessage(T("已另存副本 %s") % saved)
        return True

    def _guard_host_conflict(self, action: str = "") -> bool:
        """已绑定文档与当前宿主不一致时，先让用户新建或另存副本。"""
        if not self.document.host:
            return True
        identity = self._fresh_host_identity()
        if not identity:
            return True
        if not projectbind.mismatch(self.document.host, identity.get("binding") or {}):
            return True
        choice = self._ask_host_mismatch(identity)
        if choice == "new":
            if not self._confirm_discard():
                return False
            return self._create_host_document(identity, sync=False, offer_existing=False)
        if choice == "copy":
            return self._save_copy_for_host(identity)
        self.statusBar().showMessage(T("操作已取消：当前字幕文档与宿主工程/时间线不一致"), 4000)
        return False

    def _load_cached_media_or_message(self, document) -> None:
        path = document.media
        if path and os.path.isfile(path) and hasattr(self, "wave"):
            self._load_media(path, set_source=False)
            return
        if hasattr(self, "preview"):
            self.preview.set_message(T("文档绑定的宿主时间线尚未同步音频；请执行「从时间线同步…」"))

    def open_document(self) -> None:
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, T("打开字幕文档"), "",
                                              "titlefx cues (*.titlefx.json);;JSON (*.json)")
        if not path:
            return
        self._open_document_path(path, confirm=False, prepare=True)

    def _open_document_path(self, path: str, confirm: bool = True,
                            prepare: bool = True) -> bool:
        if confirm and not self._confirm_discard():
            return False
        try:
            document = docmod.Document.load(path)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, T("打不开"), "%s" % error)
            return False
        self._adopt_document(document)
        note = self._prepare_opened_document(document) if prepare else ""
        self._refresh_all()
        message = T("已打开 %s") % path
        if note:
            message += "；" + note
        self.statusBar().showMessage(message)
        self._remember_recent_document(path)
        return True

    def _prepare_opened_document(self, document) -> str:
        if document.api.get("id"):
            self.check_manuscript(quiet=True)
        if document.source != "timeline":
            if document.media:
                self._load_media(document.media, set_source=False)
            return ""
        if not hostctx.is_live(self.host_ctx or {}):
            self._connect(quiet=True)
        identity = self._fresh_host_identity()
        if not identity:
            self._load_cached_media_or_message(document)
            return ""
        binding = identity.get("binding") or {}
        if projectbind.is_moved_binding(document.host, binding, document.path):
            document.host = projectbind.normalize_binding(binding)
            self.dirty = True
        conflict = projectbind.mismatch(document.host, binding)
        if conflict:
            self._host_pending = identity
            self._host_pending_matches = self._matching_host_docs(
                identity, exclude=document.path)
            self._host_pending_migration = {}
            self._host_dismissed = ""
            self._refresh_host_banner()
            self._load_cached_media_or_message(document)
            return T("宿主当前为「%s」，文档属于「%s」；未自动同步时间线音频") % (
                self._host_binding_label(binding),
                self._host_binding_label(document.host))
        if not document.host:
            timelines = self._host_timelines or 1
            if timelines > 1:
                choice = self._choose_legacy_binding(identity)
                if choice == "keep":
                    self._load_cached_media_or_message(document)
                    return ""
                if choice == "save_as":
                    target = projectbind.sidecar_path(
                        binding.get("path") or "",
                        identity.get("timeline") or binding.get("timeline") or "",
                        timelines)
                    path, _ = QFileDialog.getSaveFileName(
                        self, T("另存为时间线文档"), target,
                        "titlefx cues (*.titlefx.json)")
                    if not path:
                        self._load_cached_media_or_message(document)
                        return ""
                    document.host = projectbind.normalize_binding(binding)
                    document.path = path
                    try:
                        document.save(path)
                    except OSError as error:
                        QMessageBox.critical(self, T("保存失败"), "%s" % error)
                        document.host = {}
                        self._load_cached_media_or_message(document)
                        return ""
                    self.dirty = False
                    self._remember_recent_document(path)
                    self._refresh_all()
                else:
                    document.host = projectbind.normalize_binding(binding)
                    self.dirty = True
                    self._refresh_all()
        if not self.take_timeline(quiet=True):
            self._load_cached_media_or_message(document)
        return ""

    def save_document(self, ask: bool = False) -> str:
        path = self.document.path
        if ask or not path:
            path, _ = QFileDialog.getSaveFileName(
                self, T("保存字幕文档"),
                self.document.path or docmod.default_doc_path(self.document.media),
                "titlefx cues (*.titlefx.json)")
            if not path:
                return ""
        try:
            saved = self.document.save(path)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, T("保存失败"), "%s" % error)
            return ""
        self.dirty = False
        self._remember_recent_document(saved)
        self.statusBar().showMessage(T("已保存 %s") % saved)
        return saved

    def open_media(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T("选择媒体"), "",
                                              T("媒体 (*.mp4 *.mov *.mkv *.mxf *.wav *.mp3 *.flac);;全部 (*)"))
        if path:
            self.document.media = path
            self._load_media(path)

    def _load_media(self, path: str, set_source: bool = True) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            duration = media.duration(path)
            samples = media.decode(path)
        finally:
            QApplication.restoreOverrideCursor()
        self.player.set_source(path)
        if set_source:
            self.document.source = "file"
            self.document.media = path
        message = T("解码失败：请检查 FFmpeg") if len(samples) == 0 else ""
        self.wave.set_media(samples, media.RATE, duration or (len(samples) / media.RATE), message)
        self.wave.set_starts(checkup.speech_starts(samples, media.RATE) if len(samples) else [])
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_snap_points(self.wave.starts)
            self.lane_timeline.set_media_duration(self.wave.duration_s)
        self.wave.reset_view()
        self.wave.set_document(self.document)
        self.frame_count = 0
        self.preview.set_message(T("预览来自时间线：需先在 Kinoklip 打开粗剪并执行「获取时间轴声音」"))
        self.statusBar().showMessage(T("媒体：%s（%.1f 秒）") % (os.path.basename(path), duration))

    # ------------------------------------------------------------------ 粗剪
    def _audio_cache_path(self) -> str:
        """时间线音频落在用户缓存目录：按文档路径/宿主绑定唯一化，避免串用。"""
        folder = os.path.join(paths.data_dir(), "audio")
        os.makedirs(folder, exist_ok=True)
        if self.document.path:
            key = self.document.path
        else:
            binding = projectbind.normalize_binding(self.document.host or {})
            if binding:
                key = "|".join((binding.get("path") or binding.get("project") or "",
                                binding.get("timeline") or ""))
            else:
                key = "untitled:%d" % id(self.document)
        digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:12]
        return os.path.join(folder, "cut-%s.wav" % digest)

    def _cleanup_stale_cuts(self) -> None:
        """清掉旧版本留下的 <临时目录>/titlefx-cut-*（只动一天前的目录）。"""
        folder = tempfile.gettempdir()
        try:
            names = os.listdir(folder)
        except OSError:
            return
        now = time.time()
        for name in names:
            if not name.startswith("titlefx-cut-"):
                continue
            path = os.path.join(folder, name)
            try:
                if now - os.path.getmtime(path) > 86400:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass

    def _prune_audio_cache(self, keep: str) -> None:
        folder = os.path.dirname(keep)
        try:
            files = [os.path.join(folder, name) for name in os.listdir(folder)
                     if name.endswith(".wav")]
        except OSError:
            return
        files = [path for path in files if path != keep]
        files.sort(key=lambda path: os.path.getmtime(path) if os.path.exists(path) else 0)
        for path in files[:-8]:
            try:
                os.unlink(path)
            except OSError:
                pass

    def take_timeline(self, quiet: bool = False, cut=None) -> bool:
        """从打开着的工程抽时间线音频：对白/同期声已经在粗剪里。不改工程。"""
        if not self._connect(quiet=quiet):
            return False
        if cut is None:
            try:
                cut = timeline.read(self.kino)
            except KinoError as error:
                QMessageBox.critical(self, T("读不了工程"), error.message)
                return False
        timeline_name = str((self.host_ctx or {}).get("timeline")
                            or getattr(cut, "active_timeline", "") or "")
        if hostctx.is_live(self.host_ctx or {}):
            # 对话框期间宿主可能已切换：以当前 project.info 为准，不把旧 cut.path 当绑定。
            self._refresh_host_project_path()
            if not self._host_project_path and cut.path:
                self._host_project_path = cut.path
            if not self._host_timelines and getattr(cut, "timelines", 0):
                self._host_timelines = int(cut.timelines)
        else:
            if cut.path:
                self._host_project_path = cut.path
            if getattr(cut, "timelines", 0):
                self._host_timelines = int(cut.timelines)
        if hostctx.is_live(self.host_ctx or {}):
            stale_cut = bool(
                (cut.path and self._host_project_path
                 and projectbind.path_key(cut.path) != projectbind.path_key(self._host_project_path))
                or (timeline_name and getattr(cut, "active_timeline", "")
                    and timeline_name.strip().casefold()
                    != str(cut.active_timeline).strip().casefold()))
            if stale_cut:
                message = T("宿主工程或时间线已切换，本次同步已取消；请重新执行同步。")
                self.statusBar().showMessage(message, 4000)
                if not quiet:
                    QMessageBox.warning(self, T("宿主已切换"), message)
                return False
        current = {}
        if hostctx.is_live(self.host_ctx or {}):
            current = self._host_identity_snapshot(timeline=timeline_name)
            if current:
                self._observe_host_identity(current, confirm=True)
        problem = timeline.compat_problem(cut)
        if problem:
            self.statusBar().showMessage(problem)
            if not quiet:
                QMessageBox.warning(self, T("工程无法打轴"), problem)
            return False
        spans = cut.usable()
        if not spans:
            self.statusBar().showMessage(T("粗剪中无可用音频片段（可能已静音、关闭或无音轨）"))
            return False
        if self.document.host and hostctx.is_live(self.host_ctx or {}):
            if not current:
                current = self._fresh_host_identity()
            if current and projectbind.mismatch(self.document.host,
                                               current.get("binding") or {}):
                if not self._guard_host_conflict("同步时间线"):
                    return False
                current = self._fresh_host_identity() or current
        if hostctx.is_live(self.host_ctx or {}) and current:
            host_binding = projectbind.normalize_binding(
                current.get("binding") or {})
            if not self.document.host:
                self.document.host = host_binding
            elif host_binding:
                if not self.document.host.get("path") and host_binding.get("path"):
                    self.document.host = host_binding
                elif not self.document.host.get("timeline") and host_binding.get("timeline"):
                    self.document.host = host_binding
        elif not self.document.host and cut.path and timeline_name:
            self.document.host = projectbind.host_binding(
                cut.path, getattr(cut, "name", "") or "", timeline_name)
        if not self._adopt_fps(cut.fps):
            return False

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.statusBar().showMessage(T("正在合成时间线音频：%d 段…") % len(spans))
            QApplication.processEvents()

            def progress(done, total):
                self.statusBar().showMessage(T("正在合成时间线音频：%d / %d 段…") % (done, total))
                QApplication.processEvents()

            samples = timeline.mix(cut, timeline.MIX_RATE, progress=progress)
            if samples is None:
                self.statusBar().showMessage(T("音频合成失败：缺少 numpy 或 FFmpeg"))
                return False
            wav = timeline.write_wav(samples, timeline.MIX_RATE, self._audio_cache_path())
        finally:
            QApplication.restoreOverrideCursor()

        self.document.source = "timeline"
        self.document.media = wav
        self.document.fps = cut.fps
        self.frame_count = cut.frames
        self.player.set_source(wav)
        self._prune_audio_cache(wav)
        duration = cut.frames / max(cut.fps, 1e-6)
        self.wave.set_media(samples, timeline.MIX_RATE, duration, "")
        self.wave.set_starts(checkup.speech_starts(samples, timeline.MIX_RATE))
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_snap_points(self.wave.starts)
            self.lane_timeline.set_media_duration(duration)
        self.wave.reset_view()
        self.wave.set_document(self.document)
        self.dirty = True
        self._update_title()
        note = "" if cut.timelines <= 1 else T("（工程含 %d 条时间线，仅读取当前活动时间线）") % cut.timelines
        if not self.document.path and cut.path:
            target = projectbind.sidecar_path(cut.path, timeline_name, cut.timelines or 1)
            if target and not os.path.exists(target):
                self.document.path = target
            elif target:
                note += T("；目标字幕文档已存在，未自动保存")
        if self.document.path:
            try:
                self.document.save()
                self.dirty = False
                self._remember_recent_document(self.document.path)
                note += T("；文档：%s") % os.path.basename(self.document.path)
            except OSError:
                pass
        self._update_title()
        self._scan_external(cut.title_clips)
        self._update_timeline_actions()
        self._refresh_host_banner()
        extra = (T("；可接管 %d 条宿主标题") % len(self._external)) if self._external else ""
        self.statusBar().showMessage(T("粗剪：%d 段音频，%.1f 秒，%g fps%s%s")
                                     % (len(spans), duration, cut.fps, note, extra))
        self._schedule_preview(0)
        return True

    def sync_timeline(self) -> None:
        """一个入口：声音/波形 + 可选接管标题；接管仍是显式勾选。"""
        if not self._connect():
            return
        if not self._guard_host_conflict("同步时间线"):
            return
        dialog = TimelineSyncDialog(self.kino, self.document, self)
        if dialog.exec() != QDialog.Accepted:
            return
        if dialog.cut is None:
            self.statusBar().showMessage(T("未读取到时间线"))
            return
        clips = dialog.selected_clips()
        if dialog.wants_audio():
            if not self.take_timeline(cut=dialog.cut):
                if not clips:
                    return
                answer = QMessageBox.question(
                    self, T("从时间线同步"),
                    T("声音/波形同步失败。是否仍接管选中的 %d 个标题？") % len(clips),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
        elif clips and not self._adopt_fps(dialog.cut.fps):
            return
        notes = []
        result = {}
        if dialog.wants_audio():
            notes.append(T("声音/波形已更新"))
        if clips:
            self._snapshot()
            result = publish.adopt_titles(
                self.kino, self.document, clips,
                as_card=dialog.wants_card(), template_id=dialog.template_id())
            if result["errors"]:
                QMessageBox.warning(self, T("从时间线接管"),
                                    "\n".join(result["errors"][:12]))
            if result["cues"] or result["cards"]:
                notes.append(T("接管 %d 句 / %d 卡") % (result["cues"], result["cards"]))
                self.dirty = True
        self._refresh_all()
        if result.get("new_cues"):
            self.select_cue(self.document.cues.index(result["new_cues"][0]))
        elif result.get("new_cards"):
            self._select_card(len(self.document.cards) - 1)
        if notes:
            self.statusBar().showMessage(T("同步完成：") + "；".join(notes))
        else:
            self.statusBar().showMessage(T("未同步任何内容"))

    def _adopt_fps(self, new_fps: float) -> bool:
        """工程帧率与文档不一致时，问一句要不要换算已经打好的句子。"""
        old = self.document.fps
        if abs(new_fps - old) < 1e-6:
            return True
        if not self.document.cues:
            scale = new_fps / old
            for card in self.document.cards:
                card.start = docmod.round_half_up(card.start * scale)
                card.end = docmod.round_half_up(card.end * scale)
            if self.frame_count:
                self.frame_count = docmod.round_half_up(self.frame_count * scale)
            self.document.fps = new_fps
            if hasattr(self, "lane_timeline"):
                self.lane_timeline.set_media_duration(self.wave.duration_s)
            self.dirty = True
            self._refresh_all()
            return True
        answer = QMessageBox.question(
            self, T("帧率不一致"),
            T("工程帧率为 %g fps，文档为 %g fps。是否按比例换算已打轴的 %d 句？")
            % (new_fps, old, len(self.document.cues)))
        if answer != QMessageBox.Yes:
            return False
        scale = new_fps / old
        for cue in self.document.cues:
            cue.start = docmod.round_half_up(cue.start * scale)
            cue.end = docmod.round_half_up(cue.end * scale)
        for card in self.document.cards:
            card.start = docmod.round_half_up(card.start * scale)
            card.end = docmod.round_half_up(card.end * scale)
        if self.frame_count:
            self.frame_count = docmod.round_half_up(self.frame_count * scale)
        self.document.fps = new_fps
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_media_duration(self.wave.duration_s)
        self.dirty = True
        self._refresh_all()
        return True

    # ------------------------------------------------------------------ 预览
    def _schedule_preview(self, delay: int = 150) -> None:
        self._preview_timer.start(delay)

    def _do_preview(self) -> None:
        if not self.preview_check.isChecked():
            self.preview.set_message(T("预览已关"))
            return
        if hasattr(self, "preview_pip") and self.preview_pip.isHidden():
            return
        if not getattr(self.kino, "connected", True):
            self.preview.set_message(T("预览需要连接 Kinoklip（Local Control）"))
            return
        if self.document.source != "timeline" or self.frame_count <= 0:
            self.preview.set_message(T("预览来自时间线：请先执行「获取时间轴声音」"))
            return
        frame = max(0, min(self._now_frames(), self.frame_count - 1))
        self.previewer.request(self.kino, frame, 640)

    def _preview_ready(self, frame: int, png: bytes) -> None:
        image = QImage.fromData(png, "PNG")
        if image.isNull():
            self.preview.set_message(T("无法解码当前帧"))
            return
        self.preview.set_image(image)

    def _preview_failed(self, message: str) -> None:
        if message and "empty_timeline" not in message:
            self.preview.set_message(T("预览不可用：%s") % message.splitlines()[0][:60])

    # ------------------------------------------------------------------ 表格
    def _segment_name(self, segment, fallback: str = "") -> str:
        if segment is None:
            return fallback
        return segment.name or (T("全片") if not self.document.segments else T("未命名"))

    def _rebuild_segment_bar(self) -> None:
        current = self._current_segment_id
        self.segment_box.blockSignals(True)
        self.segment_box.clear()
        for segment in rundown.effective_segments(self.document):
            self.segment_box.addItem(
                T("段落 %02d  %s") % (segment.id, self._segment_name(segment)),
                int(segment.id))
        self.segment_box.blockSignals(False)
        if current is not None:
            index = self.segment_box.findData(int(current))
            if index >= 0:
                self.segment_box.blockSignals(True)
                self.segment_box.setCurrentIndex(index)
                self.segment_box.blockSignals(False)

    def _update_segment_bar(self) -> None:
        frame = self._now_frames()
        segment = rundown.segment_at(self.document, frame)
        self._current_segment_id = int(segment.id) if segment is not None else None
        if segment is None:
            self.segment_label.setText(T("当前段落：未归属"))
        else:
            self.segment_label.setText(
                T("当前段落：%s（%s–%s）")
                % (self._segment_name(segment),
                   docmod.format_tc(segment.start, self.document.fps),
                   docmod.format_tc(segment.end, self.document.fps)))
        self.segment_publish.setEnabled(segment is not None)
        if segment is not None:
            index = self.segment_box.findData(int(segment.id))
            if index >= 0 and self.segment_box.currentIndex() != index:
                self.segment_box.blockSignals(True)
                self.segment_box.setCurrentIndex(index)
                self.segment_box.blockSignals(False)

    def _segment_box_changed(self, index: int) -> None:
        segment_id = self.segment_box.itemData(index)
        if segment_id is None:
            return
        segment = next((item for item in rundown.effective_segments(self.document)
                        if int(item.id) == int(segment_id)), None)
        if segment is not None:
            self._seek_frame(int(segment.start))
            self._update_segment_bar()

    def publish_current_segment(self) -> None:
        if self._current_segment_id is None:
            return
        self.do_publish(scope="all", segment=self._current_segment_id)

    def _refresh_all(self) -> None:
        self._loading = True
        try:
            self.mode_box.setCurrentIndex(0 if self.document.mode == "block" else 1)
            self.anchor_spin.setValue(self.document.anchor)
            self.block_spin.setValue(self.document.block_max)
            self.gap_spin.setValue(self.document.gap_frames)
            self.chars_spin.setValue(self.document.cue_max_chars)
            self.lanes_spin.setValue(self.document.lanes)
            slots = rundown.lane_slots(self.document)
            self.slot_aux_spin.setValue(int(slots.get("aux") or 0))
            self.slot_overlay_spin.setValue(int(slots.get("overlay") or 0))
            self.slot_fullscreen_spin.setValue(int(slots.get("fullscreen") or 0))
            self._update_slot_summary()
            self.latency_spin.setValue(self.document.latency_ms)
            self.cue_len_spin.setValue(float(self.document.cue_default_seconds))
            # 换文档/改 fps 后帧数要按当前 fps 重算；不依赖信号，直接同步。
            self.default_len = max(1, int(round(self.document.cue_default_seconds
                                                * self.document.fps)))
            theme_index = self.theme_box.findData(
                settings.load().get(theme.SETTING_KEY, "auto"))
            if theme_index >= 0:
                self.theme_box.setCurrentIndex(theme_index)
            self.marker_check.setChecked(self.document.markers)
            self.save_check.setChecked(self.document.save_after)
            self.punct_check.setChecked(self.document.clean_punctuation)
            self.act_nameplate.setChecked(self.document.nameplate)
            index = self.style_box.findData(self.document.style)
            if index >= 0:
                self.style_box.setCurrentIndex(index)
            self._update_template_actions()
            self.act_save_snippet.setEnabled(bool(self.document.cues))
            self.act_duplicate_document.setEnabled(
                bool(self.document.cues or self.document.cards))
            self._sync_language_actions()
            self.card_panel.set_document(self.document)
            self._apply_columns()
            self._scan_external()
            self._rebuild_table()
        finally:
            self._loading = False
        self.wave.set_document(self.document)
        self._rebuild_segment_bar()
        self._update_segment_bar()
        self._update_cue_label()
        self._update_meta()
        timed = [cue for cue in self.document.cues if cue.duration() > 0]
        total_frames = sum(cue.duration() for cue in timed)
        fps = max(self.document.fps, 1e-6)
        chars = sum(cue.chars() for cue in timed)
        self.doc_stats.setText(T("共 %d 句 · 已打 %d · 未打 %d\n总时长 %.1f 秒 · 平均 %.0f 字")
                               % (len(self.document.cues), len(timed),
                                  len(self.document.cues) - len(timed),
                                  total_frames / fps, chars / len(timed) if timed else 0))
        self._update_timeline_actions()
        self._update_publish_action()
        self._update_title()
        if self._rundown_dialog is not None and self._rundown_dialog.isVisible():
            self._rundown_dialog.reload()
        if self.rundown_panel.isVisible():
            self.rundown_panel.reload()
        self._refresh_conflict_tab()
        self._update_context_strip()

    def _fill_kind_box(self) -> None:
        """类型下拉 = 当前语言的内容类型（导语/正文/同期声/现场声…）。"""
        current = self.kind_box.currentData()
        self.kind_box.blockSignals(True)
        self.kind_box.clear()
        for spec in manuscript.content_types():
            self.kind_box.addItem(str(spec.get("label") or spec.get("id")),
                                  str(spec.get("id")))
        if current:
            index = self.kind_box.findData(current)
            self.kind_box.setCurrentIndex(max(0, index))
        self.kind_box.blockSignals(False)

    def _content_spec(self, content: str, kind: str = "") -> dict:
        specs = manuscript.content_types()
        for spec in specs:
            if content and str(spec.get("id")) == content:
                return spec
        for spec in specs:
            if kind and str(spec.get("cue")) == kind and str(spec.get("id")) != "lead":
                return spec
        return specs[0] if specs else {"id": "vo", "label": T("正文"), "cue": "vo"}

    def _content_label(self, cue) -> str:
        spec = self._content_spec(cue.content, cue.kind)
        return str(spec.get("label") or KIND_LABELS.get(cue.kind, ""))

    def _view_filter_changed(self) -> None:
        self.view_filter = str(self.view_box.currentData() or "all")
        # 过滤后隐藏的对象不能再被键盘/工具栏操作：清掉“当前对象”。
        self.current = -1
        self.current_card = -1
        self.current_external = -1
        self.table.clearSelection()
        self._rebuild_table()
        self._update_cue_label()
        self._update_meta()
        self._update_publish_action()
        self._update_context_strip()

    def _set_view_filter(self, key: str) -> None:
        """镜头切换用：改筛选但保留当前对象，可恢复选中时自动恢复行。"""
        key = key if key in ("all", "cue", "card") else "all"
        self.view_filter = key
        if hasattr(self, "view_box"):
            index = self.view_box.findData(key)
            if index >= 0 and self.view_box.currentIndex() != index:
                self.view_box.blockSignals(True)
                self.view_box.setCurrentIndex(index)
                self.view_box.blockSignals(False)
        self._rebuild_table()
        self._update_cue_label()
        self._update_meta()
        self._update_publish_action()
        self._update_context_strip()

    def _ensure_view(self, kind: str) -> None:
        """要让某类对象可见时自动切视图；避免“新建完看不见”。"""
        if self.view_filter in ("all", kind):
            return
        index = self.view_box.findData(kind)
        if index >= 0:
            self.view_box.blockSignals(True)
            self.view_box.setCurrentIndex(index)
            self.view_box.blockSignals(False)
            self.view_filter = kind
            self._rebuild_table()

    def _rebuild_table(self) -> None:
        """字幕句、图文卡与外部标题共用一张按时间排序的表。"""
        loading = self._loading
        self._loading = True
        selection = self.table.selectionModel()
        self.table.blockSignals(True)
        if selection is not None:
            selection.blockSignals(True)
        try:
            self.model.set_context(self.document, self._external, self.view_filter)
            self.model.rebuild()
            self._rows = [(row.kind, row.index) for row in self.model.rows]
            self._row_of_cue = dict(self.model.row_of_cue)
            self._row_of_card = dict(self.model.row_of_card)
            self._row_of_external = dict(self.model.row_of_external)
        finally:
            if selection is not None:
                selection.blockSignals(False)
            self.table.blockSignals(False)
            self._loading = loading

        target = self._row_of_cue.get(self.current)
        if target is None:
            target = self._row_of_card.get(self.current_card)
        if target is None and self.view_filter == "all":
            target = self._row_of_external.get(self.current_external)
        if self.current >= len(self.document.cues):
            self.current = -1
        if self.current_card >= len(self.document.cards):
            self.current_card = -1
        if self.current_external >= len(self._external):
            self.current_external = -1
        self._selection_restoring = True
        try:
            if target is not None:
                self.table.selectRow(target)
            else:
                self.table.blockSignals(True)
                self.table.clearSelection()
                self.table.blockSignals(False)
        finally:
            self._selection_restoring = False
        if target is None and self.current < 0 and self.current_card < 0 \
                and self.current_external < 0 and hasattr(self, "inspector_panel") \
                and not self.act_inspector_pin.isChecked() \
                and not self.act_focus_mode.isChecked():
            self._set_inspector_visible(False)
        counts = [T("字幕 %d") % len(self.document.cues),
                  T("卡片 %d") % len(self.document.cards)]
        if self._external:
            counts.append(T("外部 %d") % len(self._external))
        self.view_count.setText(" · ".join(counts))
        self._sync_empty_hint()
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_document(self.document)

    def _sync_empty_hint(self) -> None:
        """文档完全没有内容时，在空表中央给一句下一步提示。"""
        if not hasattr(self, "empty_hint"):
            return
        empty = not self.document.cues and not self.document.cards \
            and not self._external
        if not empty:
            self.empty_hint.hide()
            return
        self._place_empty_hint()
        self.empty_hint.show()
        self.empty_hint.raise_()

    def _place_empty_hint(self) -> None:
        if not hasattr(self, "empty_hint"):
            return
        self.empty_hint.setGeometry(self.table.viewport().rect())

    def _update_segment_spans(self, *_args) -> None:
        """同一段落的连续行合并“段落”列，对象表按段落成组。"""
        self.table.clearSpans()
        if not self.document.segments:
            return
        rows = self.model.rows
        start = 0
        for index in range(1, len(rows) + 1):
            if index == len(rows) or rows[index].segment_id != rows[start].segment_id:
                if index - start > 1:
                    self.table.setSpan(start, COL_SEGMENT, index - start, 1)
                start = index

    def select_cue(self, index: int) -> None:
        self._ensure_view("cue")
        row = self._row_of_cue.get(index)
        if row is not None:
            self.table.selectRow(row)

    def _select_card(self, index: int) -> None:
        self._ensure_view("card")
        row = self._row_of_card.get(index)
        if row is not None:
            self.table.selectRow(row)

    def open_rundown(self) -> None:
        """节目单是非模态窗口：拖动主窗口时可继续看对象表。"""
        if self._rundown_dialog is None:
            self._rundown_dialog = RundownDialog(self)
        self._rundown_dialog.reload()
        self._rundown_dialog.show()
        self._rundown_dialog.raise_()
        self._rundown_dialog.activateWindow()

    def select_rundown_object(self, kind: str, index: int, follow: bool = False) -> None:
        """节目单选中对象：单击只同步选中，双击才 seek/打开编辑。"""
        self._suppress_follow_seek = True
        try:
            if kind == "card":
                self._select_card(index)
            else:
                self.select_cue(index)
        finally:
            self._suppress_follow_seek = False
        if not follow:
            return
        if kind == "card" and 0 <= index < len(self.document.cards):
            card = self.document.cards[index]
            self._seek_frame(card.start)
            self.edit_card_from_rundown(index)
        elif kind == "cue" and 0 <= index < len(self.document.cues):
            self._seek_frame(self.document.cues[index].start)
            self.table.setFocus()

    def edit_card_from_rundown(self, index: int) -> None:
        if not 0 <= index < len(self.document.cards):
            return
        self._select_card(index)
        self._edit_card_fields()

    def _seek_frame(self, frame: int) -> None:
        fps = max(self.document.fps, 1e-6)
        seconds = max(0, int(frame)) / fps
        self.player.pause()
        self.player.seek(seconds)
        self.wave.set_cursor(seconds)
        self.wave.set_playhead(seconds)
        self._schedule_preview()

    def zoom_to_selection(self) -> None:
        """F：时间线缩放到当前对象；长视频里的窄块放大后才拖得准。"""
        if 0 <= self.current < len(self.document.cues):
            cue = self.document.cues[self.current]
            frame, duration = int(cue.start), max(1, cue.duration())
        elif 0 <= self.current_card < len(self.document.cards):
            card = self.document.cards[self.current_card]
            frame, duration = int(card.start), max(1, card.duration())
        else:
            frame, duration = self._now_frames(), 0
        if hasattr(self, "lane_timeline") and self.lane_timeline.total > 0:
            self.lane_timeline.zoom_to(frame, duration)
            self.statusBar().showMessage(T("已缩放到当前对象"), 2000)

    def _wave_view_changed(self, start_s: float, span_s: float) -> None:
        """波形缩放/平移后把同一时间窗同步给车道时间线。"""
        if self._syncing_view or not hasattr(self, "lane_timeline"):
            return
        fps = max(self.document.fps, 1e-6)
        self._syncing_view = True
        try:
            self.lane_timeline.set_view(start_s * fps, span_s * fps)
        finally:
            self._syncing_view = False

    def _timeline_view_changed(self, start_frame: float, span_frame: float) -> None:
        """车道时间线缩放/平移后把同一时间窗同步给波形。"""
        if self._syncing_view or not hasattr(self, "wave"):
            return
        fps = max(self.document.fps, 1e-6)
        self._syncing_view = True
        try:
            self.wave.set_view(start_frame / fps, span_frame / fps)
        finally:
            self._syncing_view = False

    def _scan_external(self, candidates=None, force=False) -> None:
        """找时间线上带 titlefx: 名字、但当前文档没记录的标题剪辑。

        编辑过程中刷新很频繁；已连接时每次扫描都要走 socket，所以默认 1.5 秒
        内复用上一次结果，显式传入候选或 force 时才立即重扫。
        """
        if candidates is None and not force and time.monotonic() - self._external_scan_at < 1.5:
            return
        self._external = []
        if not getattr(self.kino, "connected", True):
            return
        if self.document.host and hostctx.is_live(self.host_ctx or {}):
            identity = self._host_identity_snapshot()
            if identity and projectbind.mismatch(self.document.host,
                                                identity.get("binding") or {}):
                return
        try:
            self._external = publish.scan_tool_titles(
                self.kino, self.document, candidates=candidates)
            self._external_scan_at = time.monotonic()
        except publish.KinoError:
            self._external = []

    def _model_edited(self, kind: str, index: int, column: int) -> None:
        self.dirty = True
        if kind == "cue":
            if column in (COL_IN, COL_OUT):
                self._rebuild_table()
            else:
                self.model.refresh_cue(index)
            self.wave.set_document(self.document)
            if hasattr(self, "lane_timeline"):
                self.lane_timeline.refresh()
            self._update_cue_label()
            self._update_meta()
            self._update_title()
            self._schedule_preview()

    def _selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self._apply_selection(rows[0].row() if rows else -1)

    def _timeline_selected(self, kind: str, index: int) -> None:
        self.select_rundown_object(kind, index, follow=False)

    def _timeline_activated(self, kind: str, index: int) -> None:
        if kind == "cue":
            self.begin_cue_run(index)
        elif kind == "card":
            self.edit_card_from_rundown(index)

    def begin_cue_run(self, index: int) -> None:
        """双击字幕：定位到该句，展开紧凑对象列表，进入连续打轴。"""
        if not (0 <= index < len(self.document.cues)):
            return
        self._close_inline_edit(commit=True)
        self.set_lens("timing")
        self._cue_running = True
        self.select_rundown_object("cue", index, follow=True)
        self._show_cue_list_compact()
        row = self._row_of_cue.get(index)
        if row is not None:
            self.table.scrollTo(self.model.index(row, 0))
            self.table.setFocus(Qt.OtherFocusReason)
        self.statusBar().showMessage(
            T("连续打轴：空格 播放/暂停 · I/O 入出点 · 回车 断句步进 · Shift+回车 留白 · F2 编辑文本"),
            8000)

    def _cue_list_height(self) -> int:
        """连续打轴默认展开高度：至少 320px 或 45%，同时给时间线留出空间。"""
        parent = self.bottom_drawer.parentWidget() if hasattr(self, "bottom_drawer") else None
        if parent is None:
            return 320
        low, high = self._bottom_limits()
        return max(low, min(high, max(320, int(parent.height() * 0.45))))

    def _show_cue_list_compact(self) -> None:
        """把“节目单 · 对象”按需展开到足够高度，保持时间线可见。"""
        if not hasattr(self, "bottom_drawer"):
            return
        self._pending_bottom = None
        self._select_bottom_target("list", remember=True)
        target = self._cue_list_height()
        if self.bottom_drawer.isHidden():
            self._bottom_height = target
            self._set_bottom_visible(True)
        else:
            # 已经展开但太矮（比如上次手动拖小）时，双击仍要给出够用的列表。
            if self.bottom_drawer.height() < target:
                self._bottom_height = target
                self._place_bottom_panel()
                self._place_preview_pip()
            self.bottom_drawer.raise_()

    def edit_current_text(self) -> None:
        """F2：列表可见时在表格里改字，否则回到时间线内联编辑。"""
        if self.current_card >= 0:
            self.card_panel.edit_card()
            return
        if not (0 <= self.current < len(self.document.cues)):
            return
        self._ensure_view("cue")
        row = self._row_of_cue.get(self.current)
        if row is not None and not self.bottom_tabs.isHidden():
            self._select_bottom_target("list", remember=True)
            target = self.model.index(row, COL_TEXT)
            self.table.scrollTo(target)
            self.table.setCurrentIndex(target)
            self.table.setFocus(Qt.OtherFocusReason)
            self.table.edit(target)
            return
        rect = self.lane_timeline.item_rect("cue", self.current) \
            if hasattr(self, "lane_timeline") else None
        if rect is not None:
            self._timeline_inline_edit("cue", self.current, rect)
            return
        self._show_cue_list_compact()
        row = self._row_of_cue.get(self.current)
        if row is not None:
            target = self.model.index(row, COL_TEXT)
            self.table.scrollTo(target)
            self.table.setCurrentIndex(target)
            self.table.setFocus(Qt.OtherFocusReason)
            self.table.edit(target)

    def _timeline_inline_edit(self, kind: str, index: int, rect) -> None:
        """F2 且对象列表隐藏时：在字幕块上浮出单行编辑框；多句 run 仍走底部列表。"""
        if kind != "cue" or not (0 <= index < len(self.document.cues)):
            return
        self._close_inline_edit(commit=True)
        cue = self.document.cues[index]
        self.select_rundown_object("cue", index, follow=False)
        editor = InlineCueEdit(cue.text.replace("\n", " "), self.lane_timeline)
        line = rect.toRect() if hasattr(rect, "toRect") else rect
        max_width = max(80, self.lane_timeline.width() - LaneTimeline.HEADER_W - 8)
        width = min(max(140, line.width() - 8), max_width)
        max_x = max(LaneTimeline.HEADER_W + 2,
                    self.lane_timeline.width() - width - 4)
        x = min(max(LaneTimeline.HEADER_W + 2, line.x() + 4), max_x)
        height = max(22, min(36, line.height() - 4))
        y = max(0, line.y() + (line.height() - height) // 2)
        editor.setGeometry(x, y, width, height)
        editor.setObjectName("inline_cue_edit")
        font = QFont("monospace")
        font.setPointSize(10)
        editor.setFont(font)
        editor.committed.connect(
            lambda text, value=index: self._commit_inline_cue(value, text))
        editor.cancelled.connect(self._cancel_inline_edit)
        self._inline_edit = editor
        self._inline_index = index
        editor.show()
        editor.raise_()
        editor.setFocus()
        editor.selectAll()

    def _commit_inline_cue(self, index: int, text: str) -> None:
        self._inline_edit = None
        self._inline_index = -1
        if not (0 <= index < len(self.document.cues)):
            return
        cue = self.document.cues[index]
        text = str(text or "").strip()
        if text == cue.text:
            return
        self._snapshot()
        cue.text = text
        self.dirty = True
        self._refresh_all()
        self.statusBar().showMessage(T("已修改"), 3000)

    def _cancel_inline_edit(self) -> None:
        self._inline_edit = None
        self._inline_index = -1

    def _close_inline_edit(self, commit: bool = False) -> None:
        editor = self._inline_edit
        index = self._inline_index
        self._inline_edit = None
        self._inline_index = -1
        if editor is None:
            return
        text = editor.text()
        editor.abandon()
        if commit and index >= 0:
            self._commit_inline_cue(index, text)

    def _timeline_insert(self, type_id: str, frame: int, lane: str) -> None:
        self.insert_type(type_id, frame=frame, lane=lane)

    def _palette_insert(self, item) -> None:
        type_id = str(item.data(Qt.UserRole) or "")
        if type_id:
            self.insert_type(type_id)

    def _timeline_edited(self, item, start: int, end: int, lane: str,
                         ripple: bool) -> None:
        lane = lane if item.kind == "card" else ""
        lane_changed = bool(lane and lane != item.lane_class)
        time_changed = (int(start), int(end)) != (int(item.start), int(item.end))
        if not lane_changed and not time_changed:
            return
        snapped = []

        def before():
            if not snapped:
                self._snapshot()
                snapped.append(1)

        changed = lane_changed
        if lane_changed:
            before()
            card = self.document.card_by_id(int(item.refs[0]))
            if card is not None:
                card.lane_class = lane
        if time_changed:
            trim = (item.kind == "cue_run" and len(item.refs) == 1
                    and (int(end) - int(start)) != (int(item.end) - int(item.start)))
            if trim:
                if trim_cue_time(self.document, item, start, end, before_change=before):
                    changed = True
            elif move_entry_with_ripple(self.document, item, start, end,
                                        ripple=ripple, before_change=before):
                changed = True
        if not changed:
            return
        self.dirty = True
        self._refresh_all()

    def _apply_selection(self, row: int) -> None:
        self._gap_hold = False
        if 0 <= row < len(self._rows):
            kind, index = self._rows[row]
        else:
            kind, index = "", -1
        if kind == "cue":
            self.current = index
            self.current_card = -1
            self.current_external = -1
            self.card_panel.set_selected("")
        elif kind == "card":
            self.current = -1
            self.current_card = index
            self.current_external = -1
            card = self.document.cards[index]
            self.card_panel.set_selected(card.id)
        elif kind == "external":
            self.current = -1
            self.current_card = -1
            self.current_external = index
            self.card_panel.set_selected("")
        else:
            self.current = -1
            self.current_card = -1
            self.current_external = -1
        if hasattr(self, "lane_timeline"):
            if kind in ("cue", "card"):
                self.lane_timeline.set_selected(kind, index)
            else:
                self.lane_timeline.clear_selected()
        if row >= 0:
            if self._cue_running:
                # 连续打轴：当前句钉在列表中部，下一句提前露出来，进度不丢。
                self.table.scrollTo(self.table.model().index(row, 0),
                                    QAbstractItemView.PositionAtCenter)
            else:
                self.table.scrollTo(self.table.model().index(row, 0))
        self._update_cue_label()
        self._update_meta()
        self._update_context_strip()
        if kind != "cue":
            self._cue_running = False
        if kind in ("cue", "card", "external") and hasattr(self, "inspector_panel") \
                and not self._selection_restoring \
                and self._inspector_auto \
                and not self.act_focus_mode.isChecked():
            self._set_inspector_visible(True)
        elif kind not in ("cue", "card", "external") and hasattr(self, "inspector_panel") \
                and not self._selection_restoring \
                and not self.act_inspector_pin.isChecked():
            self._set_inspector_visible(False)
        target = self._cue() if self.current >= 0 else None
        if target is None and self.current_card >= 0:
            target = self.document.cards[self.current_card]
        if target is None and self.current_external >= 0:
            target = self._external[self.current_external]
        # 只有字幕句跟随选中定位；卡片/外部标题只选中，不挪播放头。
        if isinstance(target, dict):
            start, length = int(target.get("start") or 0), int(target.get("duration") or 0)
        elif target is not None:
            start, length = int(target.start), int(target.duration())
        else:
            start, length = 0, 0
        if (kind == "cue" and target is not None and length > 0
                and not self.player.playing and not self._suppress_follow_seek):
            seconds = start / max(self.document.fps, 1e-6)
            self.player.seek(seconds)
            self.wave.set_cursor(seconds)
            self.wave.set_playhead(seconds)
        if self._rundown_dialog is not None and kind in ("cue", "card"):
            self._rundown_dialog.highlight(kind, index)
        self._schedule_preview()

    def _clear_card_fields(self) -> None:
        while self.card_fields_layout.count():
            item = self.card_fields_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_card_fields(self, template: dict, card) -> None:
        self._clear_card_fields()
        self.card_field_widgets = {}
        mode = str((template.get("card") or {}).get("mode") or card.kind or "")
        if mode == "pages":
            self.card_fields_layout.addRow(QLabel(T("翻页")))
            return
        for element in template.get("elements") or []:
            if str(element.get("kind")) != "text":
                continue
            key = str(element.get("id") or "")
            if not key:
                continue
            widget = QLineEdit(self.card_fields_box)
            widget.setText(str((card.fields or {}).get(key) or ""))
            widget.editingFinished.connect(
                lambda name=key, field=widget: self._card_field_changed(name, field.text()))
            self.card_field_widgets[key] = widget
            self.card_fields_layout.addRow(str(element.get("name") or key), widget)

    def _fill_card_inspector(self, card) -> None:
        self._card_meta_loading = True
        try:
            ids = docmod.card_template_ids()
            if [self.card_template_box.itemData(index)
                    for index in range(self.card_template_box.count())] != ids:
                self.card_template_box.blockSignals(True)
                self.card_template_box.clear()
                for template_id in ids:
                    template = docmod.load_card_template(template_id)
                    self.card_template_box.addItem(
                        str(template.get("name") or template_id), template_id)
                self.card_template_box.blockSignals(False)
            index = self.card_template_box.findData(card.template or "")
            if index < 0 and card.template:
                self.card_template_box.addItem(card.template, card.template)
                index = self.card_template_box.count() - 1
            self.card_template_box.setCurrentIndex(max(0, index))
            self.card_start_spin.setValue(int(card.start))
            self.card_end_spin.setValue(int(card.end))
            self.card_track_edit.setText(card.track or "")
            self.card_cue_box.blockSignals(True)
            self.card_cue_box.clear()
            self.card_cue_box.addItem(T("不绑定"), -1)
            for cue_index, cue in enumerate(self.document.cues):
                if cue.text.strip():
                    self.card_cue_box.addItem(
                        "%d  %s  %s" % (cue_index + 1,
                                        docmod.format_tc(cue.start, self.document.fps),
                                        cue.text[:14]), cue_index)
            cue_index = self.card_cue_box.findData(int(card.cue if card.cue is not None else -1))
            self.card_cue_box.setCurrentIndex(max(0, cue_index))
            self.card_cue_box.blockSignals(False)
            template = docmod.load_card_template(card.template)
            mode = str((template.get("card") or {}).get("mode") or card.kind or "")
            transition = card.transition or {}
            transition_type = str(transition.get("type")
                                  or (template.get("card") or {}).get("transition")
                                  or "wipe")
            transition_index = self.card_transition_box.findData(transition_type)
            self.card_transition_box.setCurrentIndex(max(0, transition_index))
            self.card_frames_spin.setValue(int(transition.get("frames") or 12))
            available = mode == "pages"
            self.card_transition_box.setEnabled(available)
            self.card_frames_spin.setEnabled(available)
            self._rebuild_card_fields(template, card)
        finally:
            self._card_meta_loading = False

    def _card_meta_changed(self, *_args) -> None:
        if (self._card_meta_loading or self.current_card < 0
                or not (0 <= self.current_card < len(self.document.cards))):
            return
        card = self.document.cards[self.current_card]
        template_id = str(self.card_template_box.currentData() or "")
        start = int(self.card_start_spin.value())
        end = max(start + 1, int(self.card_end_spin.value()))
        track = self.card_track_edit.text().strip()
        cue = int(self.card_cue_box.currentData()
                  if self.card_cue_box.currentData() is not None else -1)
        template = docmod.load_card_template(template_id)
        mode = str((template.get("card") or {}).get("mode") or card.kind or "")
        transition = {}
        if mode == "pages":
            transition = {"type": self.card_transition_box.currentData() or "wipe",
                          "frames": int(self.card_frames_spin.value())}
        if (card.template, card.start, card.end, card.track, card.cue,
                card.transition, card.kind) == (template_id, start, end, track, cue,
                                                transition, mode):
            return
        self._snapshot()
        card.template = template_id
        card.start, card.end = start, end
        card.track = track
        card.cue = cue
        card.transition = transition
        card.kind = mode or card.kind
        card.sig = ""
        self.dirty = True
        self._rebuild_table()
        self.wave.set_document(self.document)
        self._update_cue_label()
        self._update_meta()
        self._update_publish_action()
        self._update_title()

    def _card_field_changed(self, key: str, text: str) -> None:
        if (self._card_meta_loading or self.current_card < 0
                or not (0 <= self.current_card < len(self.document.cards))):
            return
        card = self.document.cards[self.current_card]
        if str((card.fields or {}).get(key) or "") == text:
            return
        self._snapshot()
        card.fields[key] = text
        card.sig = ""
        self.dirty = True
        self.model.refresh_card(self.current_card)
        self._update_title()

    def _edit_card_fields(self) -> None:
        if not (0 <= self.current_card < len(self.document.cards)):
            return
        card = self.document.cards[self.current_card]
        dialog = CardDialog(self.document, card=card, parent=self,
                            compositions=self._compositions())
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.result_values()
        self._snapshot()
        for key, value in values.items():
            setattr(card, key, value)
        card.sig = ""
        self.dirty = True
        self._refresh_all()
        self._select_card(self.current_card)
        self.statusBar().showMessage(T("卡片字段已更新"))

    def _update_meta(self) -> None:
        """把当前句的属性填到左侧面板（不动数据）。"""
        self._meta_loading = True
        try:
            if 0 <= self.current_card < len(self.document.cards):
                card = self.document.cards[self.current_card]
                self.cue_inspector.hide()
                self.card_inspector.show()
                self._fill_card_inspector(card)
                for widget in (self.kind_box, self.speaker_edit, self.cue_style_box,
                               self.motion_box, self.cue_start_spin, self.cue_end_spin):
                    widget.setEnabled(False)
                self.meta_title.setText(T("图文卡 · %d/%d")
                                        % (self.current_card + 1, len(self.document.cards)))
                fps = max(self.document.fps, 1e-6)
                self.meta_time.setText(T("%s → %s\n%d 帧 · %.2f 秒")
                                       % (docmod.format_tc(card.start, fps),
                                          docmod.format_tc(card.end, fps),
                                          card.duration(), card.duration() / fps))
                template = docmod.load_card_template(card.template)
                mode = str((template.get("card") or {}).get("mode") or card.kind or "")
                self.meta_stats.setText("%s · %s"
                                        % (card.template or "—", mode or "—"))
                self.speaker_edit.clear()
                return
            if 0 <= self.current_external < len(self._external):
                clip = self._external[self.current_external]
                self.card_inspector.hide()
                self.cue_inspector.show()
                for widget in (self.kind_box, self.speaker_edit, self.cue_style_box,
                               self.motion_box, self.cue_start_spin, self.cue_end_spin):
                    widget.setEnabled(False)
                self.meta_title.setText(T("外部标题 · %d/%d")
                                        % (self.current_external + 1, len(self._external)))
                fps = max(self.document.fps, 1e-6)
                self.meta_time.setText(T("%s → %s\n%d 帧 · %.2f 秒")
                                       % (docmod.format_tc(clip["start"], fps),
                                          docmod.format_tc(clip["start"] + clip["duration"], fps),
                                          clip["duration"], clip["duration"] / fps))
                self.meta_stats.setText("%s · %s"
                                        % (clip["name"], clip["track"]))
                self.speaker_edit.clear()
                return
            self.card_inspector.hide()
            self.cue_inspector.show()
            has_cue = 0 <= self.current < len(self.document.cues)
            for widget in (self.kind_box, self.speaker_edit, self.cue_style_box,
                           self.motion_box, self.cue_start_spin, self.cue_end_spin):
                widget.setEnabled(has_cue)
            if has_cue:
                cue = self.document.cues[self.current]
                self.meta_title.setText(T("当前句 · %d/%d")
                                        % (self.current + 1, len(self.document.cues)))
                spec = self._content_spec(cue.content, cue.kind)
                index = self.kind_box.findData(str(spec.get("id")))
                self.kind_box.setCurrentIndex(index if index >= 0 else 0)
                if self.speaker_edit.text() != cue.speaker:
                    self.speaker_edit.setText(cue.speaker)
                style_index = self.cue_style_box.findData(cue.style or "")
                self.cue_style_box.setCurrentIndex(style_index if style_index >= 0 else 0)
                motion_index = self.motion_box.findData(cue.motion or "")
                self.motion_box.setCurrentIndex(motion_index if motion_index >= 0 else 0)
                self.cue_start_spin.setValue(int(cue.start))
                self.cue_end_spin.setValue(int(cue.end))
                fps = max(self.document.fps, 1e-6)
                self.meta_time.setText(T("%s → %s\n%d 帧 · %.2f 秒")
                                       % (docmod.format_tc(cue.start, fps),
                                          docmod.format_tc(cue.end, fps),
                                          cue.duration(), cue.duration() / fps))
                self.meta_stats.setText(T("%d 字 · %.1f 字/秒 · %d 行")
                                        % (cue.chars(), cue.cps(fps),
                                           len(cue.text.split("\n"))))
            else:
                self.meta_title.setText(T("未选中"))
                self.speaker_edit.clear()
                self.meta_time.setText("")
                self.meta_stats.setText("")
        finally:
            self._meta_loading = False

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        return line

    def _nudge_button(self, value) -> None:
        """左栏的微调按钮：±1 帧 / ±1 秒。"""
        fps = max(int(round(self.document.fps)), 1)
        if value == "second":
            self.nudge(-fps)
        elif value == "+second":
            self.nudge(fps)
        else:
            self.nudge(int(value))

    def _meta_changed(self, *_args) -> None:
        """左侧面板改一个属性，直接落到当前句（可撤销）。"""
        if (self._meta_loading or self.current_card >= 0 or self.current_external >= 0
                or not (0 <= self.current < len(self.document.cues))):
            return
        cue = self.document.cues[self.current]
        content = self.kind_box.currentData() or ""
        spec = self._content_spec(content)
        kind = str(spec.get("cue") or "vo")
        speaker = self.speaker_edit.text().strip()
        style = self.cue_style_box.currentData() or ""
        motion = self.motion_box.currentData() or ""
        start = int(self.cue_start_spin.value())
        end = max(start + 1, int(self.cue_end_spin.value()))
        if (cue.content, cue.kind, cue.speaker, cue.style, cue.motion,
                cue.start, cue.end) == (content, kind, speaker, style, motion, start, end):
            return
        times_changed = (cue.start, cue.end) != (start, end)
        self._snapshot()
        cue.content = content
        cue.kind, cue.speaker, cue.style, cue.motion = kind, speaker, style, motion
        cue.start, cue.end = start, end
        self.dirty = True
        if times_changed:
            self._rebuild_table()
            self.wave.set_document(self.document)
            if hasattr(self, "lane_timeline"):
                self.lane_timeline.refresh()
            self._update_cue_label()
            self._update_title()
            self._update_context_strip()
            self._schedule_preview()
        else:
            self.model.refresh_cue(self.current)
        self._update_meta()

    def _update_cue_label(self) -> None:
        if 0 <= self.current_card < len(self.document.cards):
            card = self.document.cards[self.current_card]
            self.cue_label.setText(T("图文卡 %d · %d 帧 · %s%s")
                                   % (self.current_card + 1, card.duration(),
                                      card.template or "—",
                                      T("  · 已发布") if card.clip_ids else ""))
            return
        if 0 <= self.current_external < len(self._external):
            clip = self._external[self.current_external]
            self.cue_label.setText(T("外部标题 · %d 帧 · %s")
                                   % (clip["duration"], clip["name"]))
            return
        if 0 <= self.current < len(self.document.cues):
            cue = self.document.cues[self.current]
            self.cue_label.setText(T("第 %d 句 · %d 帧 · %.1f 字/秒%s")
                                   % (self.current + 1, cue.duration(),
                                      cue.cps(self.document.fps),
                                      T("  · 已发布") if cue.clip else ""))
        else:
            self.cue_label.setText("")

    def _cards_changed(self) -> None:
        self.dirty = True
        self._rebuild_table()
        card_id = self.card_panel.selected_id()
        index = next((position for position, card in enumerate(self.document.cards)
                      if card.id == card_id), -1)
        if index >= 0:
            self.current = -1
            self.current_card = index
            self._select_card(index)
        elif self.current_card >= 0:
            self.current_card = -1
            self.card_panel.set_selected("")
        self._update_title()
        self.statusBar().showMessage(T("已修改"), 3000)

    def _update_title(self) -> None:
        name = os.path.basename(self.document.path) if self.document.path else T("未命名")
        self.setWindowTitle(T("%s%s · KeyTitler 键幕 · %s") % ("*" if self.dirty else "", name, build_label()))
        self._update_context_strip()

    # ------------------------------------------------------------------ 主题与图标
    def _assign_icon(self, target, *names) -> None:
        """设置图标并记下名称，切换明暗时按同一套名称重取。"""
        target.setIcon(theme.icon(*names))
        self._icon_specs.append((target, names))

    def _refresh_icons(self) -> None:
        for target, names in self._icon_specs:
            target.setIcon(theme.icon(*names))
        self._icon_play = theme.icon("media-playback-start")
        self._icon_pause = theme.icon("media-playback-pause")
        if hasattr(self, "play_button"):
            self.play_button.setIcon(
                self._icon_pause if self.player.playing else self._icon_play)

    def _refresh_theme(self) -> None:
        """主题切换后：重取图标、重绘自绘控件、刷新状态色。"""
        self._refresh_icons()
        self._style_host_banner()
        if hasattr(self, "wave"):
            self.wave._bg = None
            self.wave.update()
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.update()
        self._update_slot_summary()
        self._refresh_conflict_tab()
        self._update_context_strip()
        if self._rundown_dialog is not None and self._rundown_dialog.isVisible():
            self._rundown_dialog.reload()
        for widget in self.findChildren(QWidget):
            widget.update()

    def _theme_changed(self, _index: int = 0) -> None:
        if self._loading or not hasattr(self, "theme_box"):
            return
        preference = self.theme_box.currentData() or "auto"
        scheme = theme.set_preference(preference, QApplication.instance())
        self._refresh_theme()
        self.statusBar().showMessage(
            T("界面主题：%s") % (T("深色") if scheme == "dark" else T("浅色")), 3000)

    # ------------------------------------------------------------------ 历史与粘贴
    @staticmethod
    def _copy_cues(cues):
        return [docmod.Cue.from_json(cue.to_json()) for cue in cues]

    @staticmethod
    def _copy_cards(cards):
        return [docmod.Card.from_json(card.to_json()) for card in cards]

    def _snapshot(self) -> None:
        self._undo.append({
            "cues": self._copy_cues(self.document.cues),
            "cards": self._copy_cards(self.document.cards),
            "segments": [docmod.Segment.from_json(segment.to_json())
                         for segment in self.document.segments],
        })
        if len(self._undo) > 50:
            self._undo.pop(0)
        self._redo.clear()

    def _restore_state(self, state: dict) -> None:
        self.document.cues = state["cues"]
        self.document.cards = state["cards"]
        self.document.segments = list(state.get("segments") or [])

    def undo(self) -> None:
        self._gap_hold = False
        if not self._undo:
            self.statusBar().showMessage(T("无可撤销的操作"))
            return
        self._redo.append({
            "cues": self._copy_cues(self.document.cues),
            "cards": self._copy_cards(self.document.cards),
            "segments": [docmod.Segment.from_json(segment.to_json())
                         for segment in self.document.segments],
        })
        self._restore_state(self._undo.pop())
        self.dirty = True
        self.current = min(self.current, len(self.document.cues) - 1)
        self.current_card = min(self.current_card, len(self.document.cards) - 1)
        self._refresh_all()
        if 0 <= self.current < len(self.document.cues):
            self.select_cue(self.current)
        self.statusBar().showMessage(T("已撤销（剩余 %d 步）") % len(self._undo))

    def redo(self) -> None:
        self._gap_hold = False
        if not self._redo:
            self.statusBar().showMessage(T("无可重做的操作"))
            return
        self._undo.append({
            "cues": self._copy_cues(self.document.cues),
            "cards": self._copy_cards(self.document.cards),
            "segments": [docmod.Segment.from_json(segment.to_json())
                         for segment in self.document.segments],
        })
        self._restore_state(self._redo.pop())
        self.dirty = True
        self.current = min(self.current, len(self.document.cues) - 1)
        self.current_card = min(self.current_card, len(self.document.cards) - 1)
        self._refresh_all()
        self.statusBar().showMessage(T("重做"))

    def paste_lines(self) -> None:
        """贴台词：带【】的当稿件解析，否则按行填进 cue。"""
        text = QApplication.clipboard().text() or ""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if "【" in text and "】" in text:
            self.import_manuscript(text)
            return
        lines = [line.strip() for line in text.split("\n")]
        lines = [line for line in lines if line]
        if not lines:
            self.statusBar().showMessage(T("剪贴板中无文本"))
            return
        # 长行也按上屏长度补切（一逗到底的稿子不该整行成一句）
        wide = []
        for line in lines:
            wide.extend(segmentation.split_cue(line, self.document.cue_max_chars))
        lines = wide
        self._snapshot()
        first = self.current if self.current >= 0 else 0
        for offset, line in enumerate(lines):
            position = first + offset
            if position < len(self.document.cues):
                self.document.cues[position].text = line
            else:
                self.document.cues.append(docmod.Cue(text=line, style="", motion="fade"))
        self.dirty = True
        self._refresh_all()
        self.select_cue(min(first + len(lines) - 1, len(self.document.cues) - 1))
        self.statusBar().showMessage(T("已粘贴 %d 行；超出部分未打轴，可在回车步进时逐句打轴") % len(lines))

    # ------------------------------------------------------------------ 片段库
    def save_snippet_dialog(self) -> None:
        if not self.document.cues:
            self.statusBar().showMessage(T("当前文档暂无字幕句"))
            return
        from .snippetdlg import SaveSnippetDialog
        dialog = SaveSnippetDialog(self.document, self.current, self)
        if dialog.exec() != QDialog.Accepted or dialog.snippet() is None:
            return
        self.save_snippet_entry(dialog.snippet())

    def save_snippet_entry(self, snippet: snippetmod.Snippet) -> str:
        """把已构建的片段存进用户片段库（同名用户文件询问覆盖；内置重名自动加后缀）。"""
        base_id = snippetmod.id_from_name(snippet.name)
        target = base_id
        if snippetmod.is_user(base_id):
            answer = QMessageBox.question(
                self, T("覆盖片段"), T("已存在同名片段「%s」，是否覆盖？") % snippet.name,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                target = snippetmod.unique_id(base_id)
        elif snippetmod.exists(base_id):
            target = snippetmod.unique_id(base_id)
        snippet.id = target
        try:
            snippetmod.save(snippet)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, T("保存失败"), T("片段保存失败：%s") % error)
            return ""
        self.statusBar().showMessage(
            T("已保存片段「%s」（%d 句）") % (snippet.name, len(snippet.cues)))
        return target

    def insert_snippet_dialog(self) -> None:
        from .snippetdlg import InsertSnippetDialog
        dialog = InsertSnippetDialog(self.document, self.current,
                                     self._now_frames(), self)
        if dialog.exec() != QDialog.Accepted or dialog.snippet is None:
            return
        action = dialog.action or "insert"
        chosen = dialog.replace_from if action == "replace" else self.current
        specs, _replace_from, _replace_to, overlaps = self._snippet_plan(
            dialog.snippet, dialog.anchor, action, chosen)
        if not specs:
            self.statusBar().showMessage(T("片段中无可插入的字幕句"))
            return
        if overlaps:
            answer = QMessageBox.question(
                self, T("插入片段"),
                T("新片段中有 %d 句与现有字幕时间重叠，是否仍写入？") % overlaps,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if answer != QMessageBox.Yes:
                return
        self.apply_snippet(dialog.snippet, dialog.anchor, action, chosen)

    def _snippet_plan(self, snippet: snippetmod.Snippet, anchor: int, action: str,
                      current_index: int | None) -> tuple:
        """算出待写入句、替换区间与重叠数；不修改文档。"""
        specs = snippetmod.cues_for(snippet, anchor, self.document.fps)
        replace_from = None
        index = int(current_index) if current_index is not None else -1
        if action == "replace" and 0 <= index < len(self.document.cues):
            replace_from = index
        replace_to = replace_from + len(specs) if replace_from is not None else None
        skip = (set(range(replace_from, min(replace_to, len(self.document.cues))))
                if replace_from is not None else set())
        overlaps = (snippetmod.overlap_count(specs, self.document.cues, skip=skip)
                    if specs else 0)
        return specs, replace_from, replace_to, overlaps

    def apply_snippet(self, snippet: snippetmod.Snippet, anchor: int,
                      action: str = "insert", current_index: int | None = None) -> int:
        """把片段写进当前文档（插入或替换当前句起 N 句）；一次撤销，返回写入句数。"""
        specs, replace_from, replace_to, overlaps = self._snippet_plan(
            snippet, anchor, action, current_index)
        if not specs:
            return 0
        self._snapshot()
        if replace_from is not None:
            removed = self.document.cues[replace_from:replace_to]
            removed_clips = [cue.clip for cue in removed if cue.clip > 0]
            del self.document.cues[replace_from:replace_to]
            still_used = {cue.clip for cue in self.document.cues if cue.clip > 0}
            retire = [clip_id for clip_id in removed_clips if clip_id not in still_used]
            if retire:
                self.document.retire_clip_ids(retire)
        new_cues = [docmod.Cue(start=item["start"], end=item["end"],
                               text=item["text"], kind=item["kind"],
                               content=item["content"], speaker=item["speaker"],
                               style="", motion="fade")
                    for item in specs]
        self.document.cues.extend(new_cues)
        self.document.sort_by_time()
        self.document.ensure_cue_uids()
        first = next(index for index, cue in enumerate(self.document.cues)
                     if cue is new_cues[0])
        self.dirty = True
        self._refresh_all()
        self.select_cue(first)
        if overlaps:
            self.statusBar().showMessage(
                T("已写入 %d 句片段（与 %d 句重叠）") % (len(new_cues), overlaps))
        elif replace_from is not None:
            self.statusBar().showMessage(T("已用片段替换 %d 句") % len(new_cues))
        else:
            self.statusBar().showMessage(T("已插入片段 %d 句") % len(new_cues))
        return len(new_cues)

    def import_manuscript(self, text: str) -> None:
        """【正文】/【同期声】稿件 → 待打轴的 cue（带 kind / speaker）。"""
        pieces = manuscript.parse(text, self.document.cue_max_chars)
        if not pieces:
            self.statusBar().showMessage(T("未从稿件中解析出字幕句"))
            return
        self._snapshot()
        fresh = not any(cue.duration() > 0 or cue.clip for cue in self.document.cues)
        if fresh:
            self.document.cues = []
        first = len(self.document.cues)
        for piece in pieces:
            self.document.cues.append(docmod.Cue(text=piece.text, style="",
                                                 motion="fade", kind=piece.kind,
                                                 speaker=piece.speaker))
        self.dirty = True
        self._refresh_all()
        self.select_cue(first)
        message = "%s：%s%s" % (T("稿件"), manuscript.summary(pieces),
                               T("（替掉了空表）") if fresh else T("（接在末尾）"))
        short = sum(1 for cue in self.document.cues
                    if 0 < len(cue.text) < segmentation.MIN_TAIL)
        if short:
            message += T("；%d 句少于 6 字，可按 Ctrl+Shift+T 整理") % short
        self.statusBar().showMessage(message)

    def fetch_manuscript(self) -> None:
        """从稿件系统拉取一篇已审稿，导入为待打轴的 cue（不碰时间码与回写）。"""
        from .manuscriptdlg import ManuscriptDialog

        published = any(cue.clip for cue in self.document.cues)
        dialog = ManuscriptDialog(self, None, None, self.document.cue_max_chars,
                                  bool(self.document.cues), published,
                                  dict(self.document.api))
        if dialog.exec() != QDialog.Accepted:
            return
        if dialog.mode == "update":
            if int(dialog.meta.get("id") or 0) != int(self.document.api.get("id") or 0):
                self.statusBar().showMessage(T("增量更新仅适用于当前文档的同一篇稿件"))
                return
            if dialog.selected_contents() != dialog.all_content_ids():
                self.statusBar().showMessage(T("增量更新需勾选全部内容类型（导语 / 正文 / 同期声 / 现场声）"))
                return
            if published:
                self.statusBar().showMessage(T("文档已发布：增量更新前需先取消发布"))
                return
            self._apply_incremental(dialog)
            return
        if dialog.same_as_current and dialog.mode == "append":
            self.statusBar().showMessage(
                T("稿件与当前文档一致（ver %s），已跳过重复导入；如需重新导入请选择“替换”")
                % (dialog.meta.get("ver") or "?"))
            return
        if dialog.mode == "replace":
            if published:
                self.statusBar().showMessage(T("文档已发布：替换前需先取消发布，以避免残留旧剪辑"))
                return
            self.document.cues = []
        self._snapshot()
        index_map: dict = {}
        for piece in dialog.cues:
            index_map.setdefault(str(piece.get("index") or ""), []).append(
                len(self.document.cues))
            self.document.cues.append(docmod.Cue(
                text=piece["text"], style="", motion="fade", kind=piece["kind"],
                content=piece.get("content") or "",
                paragraph=int(piece.get("index") or 0),
                speaker=piece.get("speaker") or ""))
        meta = dict(dialog.meta)
        meta["fetched_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        meta["index_map"] = index_map
        meta["paragraphs"] = dict(dialog.paragraph_texts)
        self.document.api = meta
        self.dirty = True
        self._refresh_all()
        counts: dict = {}
        for piece in dialog.cues:
            counts[piece.get("content") or piece["kind"]] = \
                counts.get(piece.get("content") or piece["kind"], 0) + 1
        labels = {str(spec.get("id")): str(spec.get("label") or spec.get("id"))
                  for spec in manuscript.content_types()}
        detail = " · ".join("%s %d" % (labels.get(key, key), value)
                            for key, value in counts.items())
        self.statusBar().showMessage(T("稿件 #%s（ver %s）：%s")
                                     % (meta.get("id") or "?", meta.get("ver") or "?",
                                        detail))

    def _apply_incremental(self, dialog) -> None:
        """同篇增量：按段落 index 重建 cue，未变/同长度段落保留已打时间。"""
        from . import api as api_mod

        meta = dict(self.document.api or {})
        old_paragraphs = meta.get("paragraphs") or {}
        new_paragraphs = dict(dialog.paragraph_texts or {})
        added, changed, removed = api_mod.diff_paragraphs(old_paragraphs, new_paragraphs)
        if not (added or changed or removed):
            self.statusBar().showMessage(T("稿件内容无变化（ver %s）")
                                         % (dialog.meta.get("ver") or "?"))
            return
        old_map = meta.get("index_map") or {}
        old_cues = list(self.document.cues)
        old_by_paragraph: dict = {}
        for cue in old_cues:
            if cue.paragraph:
                old_by_paragraph.setdefault(cue.paragraph, []).append(cue)
        new_by_index: dict = {}
        for cue in dialog.cues:
            new_by_index.setdefault(str(cue.get("index") or ""), []).append(cue)
        self._snapshot()
        rebuilt, new_map = [], {}
        for index in sorted(new_paragraphs,
                            key=lambda value: (int(value) if str(value).isdigit() else 0,
                                               value)):
            key = int(index) if str(index).isdigit() else 0
            # 重断/整理会打乱 index_map，但每句自带段落号；两者都失效才退回位置。
            if key in old_by_paragraph:
                olds = list(old_by_paragraph[key])
            else:
                olds = [old_cues[position] for position in old_map.get(index, [])
                        if 0 <= position < len(old_cues)]
            news = new_by_index.get(index, [])
            for position, cue in enumerate(news):
                # 段内句数没变时可以按位置沿用时间；句数变了只认文字完全相同的句子。
                base = None
                if position < len(olds) and (len(olds) == len(news)
                                             or olds[position].text == cue["text"]):
                    base = olds[position]
                rebuilt.append(docmod.Cue(text=cue["text"],
                                          style=base.style if base else "",
                                          motion=base.motion if base else "fade",
                                          kind=cue["kind"],
                                          content=cue.get("content") or "",
                                          paragraph=key,
                                          speaker=cue.get("speaker") or "",
                                          start=base.start if base else 0,
                                          end=base.end if base else 0))
                new_map.setdefault(index, []).append(len(rebuilt) - 1)
        self.document.cues = rebuilt
        meta.update(dialog.meta)
        meta["paragraphs"] = new_paragraphs
        meta["index_map"] = new_map
        meta["fetched_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.document.api = meta
        self.dirty = True
        self._refresh_all()
        self.statusBar().showMessage(
            T("增量更新：新增 %d 段 · 改动 %d 段 · 删除 %d 段（已打的时间保留）")
            % (len(added), len(changed), len(removed)))

    def check_manuscript(self, quiet: bool = False) -> None:
        """与稿件系统对账：同一篇的 ver/etag 是否变了（软删除不更新 modtime）。"""
        from . import api as api_mod

        meta = dict(self.document.api or {})
        doc_id = int(meta.get("id") or 0)
        if not doc_id:
            if not quiet:
                self.statusBar().showMessage(T("当前文档不是从稿件系统导入的"))
            return
        try:
            latest = api_mod.Client().meta(doc_id)
        except api_mod.ApiError as error:
            if not quiet:
                self.statusBar().showMessage(T("对账失败：%s") % error.message)
            return
        remote = {"id": doc_id, "ver": latest.get("ver"), "etag": latest.get("etag")}
        if api_mod.same_version(meta, remote):
            if not quiet:
                self.statusBar().showMessage(T("稿件已是最新（ver %s）") % (remote["ver"] or "?"))
            return
        self.statusBar().showMessage(
            T("稿件有更新：本地 ver %s → 远端 ver %s，可从稿件系统重新拉取")
            % (meta.get("ver") or "?", remote["ver"] or "?"))

    def _compositions(self) -> list:
        """媒体池里的节点合成（供编辑器下拉）；没连宿主时为空。"""
        try:
            items = self.kino.call("media.list").get("media") or []
        except Exception:
            return []
        return [str(item.get("name") or item.get("id") or "") for item in items
                if str(item.get("kind")) == "composition"]

    def open_library(self) -> None:
        """模板库：字幕样式与图文卡模板的统一入口。"""
        from .templatelib import TemplateLibrary

        dialog = TemplateLibrary(self, self.document.style or "",
                                 document=self.document,
                                 editor=self._edit_template_entry)
        accepted = dialog.exec() == QDialog.Accepted
        if accepted and dialog.chosen:
            if dialog.chosen != self.document.style:
                self._style_changed(dialog.chosen)
        if accepted and dialog.chosen_card:
            self.card_panel.add_card(dialog.chosen_card)
        if accepted and dialog.chosen_nameplate:
            self.document.nameplate_template = (
                "" if dialog.chosen_nameplate == "default" else dialog.chosen_nameplate)
            self.document.nameplate = True
            self.document.nameplate_override = {}
            self.dirty = True
            self._refresh_all()
        if dialog.saved_template:
            self._reload_styles()
            if accepted and dialog.chosen == dialog.saved_template:
                self._style_changed(dialog.saved_template)
        self._reload_card_presets()
        self.statusBar().showMessage(dialog.note or T("模板库已更新"))

    def _edit_template_entry(self, entry: dict) -> str:
        """编辑模板并保存；内置模板改后落到用户目录（同名覆盖，删除即回退内置）。"""
        loaded = docmod.load_template(entry["id"], entry["usage"])
        if loaded is None:
            return ""
        template, _source = loaded
        usage = entry["usage"]
        name = str(template.get("name") or entry["id"])
        target = entry["id"]
        holder = docmod.Document()
        if usage == "subtitle":
            holder.style = entry["id"]
        dialog = StyleDialog(holder, self, self._compositions(), template=template,
                             template_mode=True, usage=usage)
        if dialog.exec() != QDialog.Accepted:
            return ""
        full = dialog.full_template()
        if usage == "subtitle":
            docmod.save_template(full, target, name)
            self._reload_styles()
            if self.document.style == target:
                self._style_changed(target)
        elif usage == "nameplate":
            docmod.save_nameplate_template(target, full, name)
        else:
            docmod.save_card_template(target, full, name)
        return target

    def show_shortcuts(self, _checked: bool = False) -> None:
        dialog = getattr(self, "_shortcut_dialog", None)
        if dialog is None:
            dialog = QDialog(self)
            dialog.setWindowTitle(T("快捷键"))
            box = QVBoxLayout(dialog)
            box.setContentsMargins(8, 8, 8, 8)
            box.setSpacing(6)
            self.shortcut_tree = QTreeWidget(dialog)
            self.shortcut_tree.setColumnCount(2)
            self.shortcut_tree.setHeaderLabels([T("操作"), T("快捷键")])
            self.shortcut_tree.setRootIsDecorated(False)
            self.shortcut_tree.setAlternatingRowColors(True)
            self.shortcut_tree.setUniformRowHeights(True)
            self.shortcut_tree.setSelectionMode(QAbstractItemView.NoSelection)
            self.shortcut_tree.setFocusPolicy(Qt.NoFocus)
            self.shortcut_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            self.shortcut_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            box.addWidget(self.shortcut_tree, 1)
            buttons = QDialogButtonBox(QDialogButtonBox.Close, dialog)
            buttons.button(QDialogButtonBox.Close).setText(T("关闭"))
            buttons.rejected.connect(dialog.reject)
            box.addWidget(buttons)
            dialog.resize(420, 520)
            self._shortcut_dialog = dialog
        self._fill_shortcuts()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _fill_shortcuts(self) -> None:
        tree = self.shortcut_tree
        tree.clear()
        rows = [
            (T("播放 / 暂停"), "Space"),
            (T("设入点 / 出点"), "I / O"),
            (T("定位播放头"), "Z"),
            (T("新建字幕句"), "Ctrl+N"),
            (T("时间线全览"), T("双击波形")),
            (T("缩放到选中块"), "F"),
            (T("时间线缩放"), T("Shift+滚轮")),
            (T("重新定时本句"), "R"),
            (T("粘贴文本…"), "Ctrl+Shift+V"),
            (T("合并下一句"), "Ctrl+J"),
        ]
        actions = [self.act_new_document, self.act_save, self.act_undo, self.act_redo,
                   self.act_insert_snippet, self.act_save_snippet,
                   self.act_publish, self.act_export, self.act_check,
                   self.act_snap_one, self.act_snap_all,
                   self.act_resegment, self.act_resegment_all, self.act_tidy,
                   self.act_rebuild,
                   self.act_bottom_panel, self.act_focus_mode,
                   self.act_palette_visible, self.act_inspector_visible,
                   self.act_preview_pip, self.act_document_settings,
                   self.act_shortcuts]
        for lens in LENS_ORDER:
            actions.append(self.lens_actions[lens])
        actions.extend(self.tab_actions[key]
                       for key in ("list", "rundown", "conflict"))
        for action in actions:
            shortcut = action.shortcut().toString()
            if shortcut:
                rows.append((action.text().replace("&", ""), shortcut))
        seen = set()
        for label, shortcut in rows:
            key = (label, shortcut)
            if key in seen:
                continue
            seen.add(key)
            item = QTreeWidgetItem([label, shortcut])
            item.setFlags(Qt.ItemIsEnabled)
            tree.addTopLevelItem(item)
        tree.clearSelection()
        tree.setCurrentItem(None)

    def show_about(self) -> None:
        QMessageBox.about(
            self, T("关于 KeyTitler 键幕"),
            T("KeyTitler 键幕 — 字幕打轴与图文编排\n\n字幕打轴、样式设计、图文卡与发布均在单一文档中完成。\n\n插件目录：%s\n样式目录：%s\n当前文档：%s")
            % (docmod.PLUGIN_DIR, docmod.STYLE_DIR,
               self.document.path or T("（未保存）")))

    def _table_menu(self, position) -> None:
        if self.current_card >= 0:
            menu = QMenu(self)
            menu.addAction(T("编辑这张图文卡"), self.card_panel.edit_card)
            menu.addAction(T("删除这张图文卡"), self.card_panel.remove_card)
            menu.addSeparator()
            card = self.document.cards[self.current_card]
            menu.addAction(T("定位到起点 (Z)"),
                           lambda: self._seeked(card.start / max(self.document.fps, 1e-6)))
            menu.exec(self.table.viewport().mapToGlobal(position))
            return
        if self.current_external >= 0:
            menu = QMenu(self)
            clip = self._external[self.current_external]
            menu.addAction(T("接管为字幕"), lambda: self._takeover_external(False))
            menu.addAction(T("接管为图文卡"), lambda: self._takeover_external(True))
            menu.addSeparator()
            menu.addAction(T("定位到起点 (Z)"),
                           lambda: self._seeked(clip["start"] / max(self.document.fps, 1e-6)))
            menu.exec(self.table.viewport().mapToGlobal(position))
            return
        if self.current < 0:
            return
        menu = QMenu(self)
        menu.addAction(T("连续打轴"), lambda: self.begin_cue_run(self.current))
        menu.addAction(T("改文字…"), self.edit_current_text)
        menu.addSeparator()
        menu.addAction(T("撤销 (Ctrl+Z)"), self.undo)
        menu.addAction(T("重做 (Ctrl+Shift+Z)"), self.redo)
        menu.addSeparator()
        menu.addAction(T("播本句 (P)"), self.play_cue)
        menu.addAction(T("重新断句（本句）"), lambda: self.resegment(False))
        menu.addAction(T("重新断句（全部）"), lambda: self.resegment(True))
        menu.addAction(T("整理短句（≤6 字）"), self.tidy_cues)
        menu.addSeparator()
        menu.addAction(T("与下一句合并 (Ctrl+J)"), self.merge_next)
        menu.addAction(T("删除这句 (Delete)"), self.delete_cue)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def _table_double_clicked(self, index) -> None:
        row = index.row() if index is not None else -1
        if not (0 <= row < len(self._rows)):
            return
        kind, index = self._rows[row]
        if kind == "cue":
            self.begin_cue_run(index)
        elif kind == "card":
            self.current_card = index
            self.card_panel.set_selected(self.document.cards[index].id)
            self.card_panel.edit_card()
        elif kind == "external":
            self.current_external = index
            menu = QMenu(self)
            menu.addAction(T("接管为字幕"), lambda: self._takeover_external(False))
            menu.addAction(T("接管为图文卡"), lambda: self._takeover_external(True))
            menu.exec(self.table.viewport().mapToGlobal(
                self.table.viewport().mapFromGlobal(QCursor.pos())))

    def _takeover_external(self, as_card: bool) -> None:
        """把时间线上的外部标题读进文档，再删掉宿主原剪辑（下次发布按模板重绘）。"""
        if not (0 <= self.current_external < len(self._external)):
            return
        clip = self._external[self.current_external]
        answer = QMessageBox.question(
            self, T("接管外部标题"),
            T("将「%s」接管为%s？\n\n此操作会删除宿主上的原剪辑；下次发布将按当前模板重绘。")
            % (clip["name"], T("图文卡") if as_card else T("字幕句")),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        anchor = int(self.document.anchor)
        if as_card:
            template = docmod.load_card_template("lower_third")
            if not template:
                self.statusBar().showMessage(T("未找到 lower_third 卡片模板"))
                return
            fields = publish.title_card_fields(self.kino, clip, template)
            if not fields:
                self.statusBar().showMessage(T("该标题无可读文本，已跳过接管"))
                return
            card = docmod.Card(id=self.document.next_card_id(), kind="card",
                               start=max(0, clip["start"] - anchor),
                               end=max(1, clip["start"] + clip["duration"] - anchor),
                               template="lower_third", fields=fields,
                               track=clip["track"])
            try:
                self.kino.call("clip.delete", clip=[str(clip["id"])])
            except KinoError as error:
                self.statusBar().showMessage(T("无法删除宿主的旧剪辑：%s") % error.message)
                return
            self.document.cards.append(card)
            self.dirty = True
            self._refresh_all()
            self._select_card(len(self.document.cards) - 1)
            self.statusBar().showMessage(T("已接管为图文卡；下次发布将重绘"))
            return
        specs = publish.title_cue_specs(self.kino, clip)
        if not specs:
            self.statusBar().showMessage(T("该标题无可读文本，已跳过接管"))
            return
        self._snapshot()
        try:
            self.kino.call("clip.delete", clip=[str(clip["id"])])
        except KinoError as error:
            self.statusBar().showMessage(T("无法删除宿主的旧剪辑：%s") % error.message)
            return
        added = []
        for spec in specs:
            cue = docmod.Cue(start=max(0, spec["start"] - anchor),
                             end=max(1, spec["end"] - anchor),
                             text=spec["text"], kind="vo", motion="")
            self.document.cues.append(cue)
            added.append(cue)
        self.document.sort_by_time()
        self.dirty = True
        self._refresh_all()
        indexes = [index for index, cue in enumerate(self.document.cues) if cue in added]
        if indexes:
            self.select_cue(indexes[0])
        self.statusBar().showMessage(T("已接管 %d 句；下次发布将按模板重绘") % len(added))

    def takeover_from_timeline(self) -> None:
        """W1：扫描 V2+ 上未记录的标题，勾选后批量接管为字幕/图文卡。"""
        if not self._connect():
            return
        dialog = TakeoverDialog(self.kino, self.document, self)
        if dialog.exec() != QDialog.Accepted:
            return
        clips = dialog.selected_clips()
        if not clips:
            return
        self._snapshot()
        result = publish.adopt_titles(self.kino, self.document, clips,
                                      as_card=dialog.wants_card(),
                                      template_id=dialog.template_id())
        if result["errors"]:
            QMessageBox.warning(self, T("从时间线接管"), "\n".join(result["errors"][:12]))
        if not result["cues"] and not result["cards"]:
            self.statusBar().showMessage(T("未接管任何标题"))
            return
        self.dirty = True
        self._refresh_all()
        if result["new_cues"]:
            self.select_cue(self.document.cues.index(result["new_cues"][0]))
        elif result["new_cards"]:
            self._select_card(len(self.document.cards) - 1)
        self.statusBar().showMessage(
            T("已接管：%d 句字幕 / %d 张图文卡；下次发布将按模板重绘")
            % (result["cues"], result["cards"]))

    def resegment(self, all_cues: bool) -> None:
        """按「每句字数」重新断句；有时间就按字数比例分配（首片继承原剪辑）。"""
        if all_cues:
            targets = [cue for cue in self.document.cues if cue.text.strip()]
        else:
            cue = self._cue()
            if cue is None or not cue.text.strip():
                self.statusBar().showMessage(T("请先选中一句含文本的字幕"))
                return
            targets = [cue]
        if not targets:
            self.statusBar().showMessage(T("无可重新断句的字幕"))
            return
        wanted = {id(cue) for cue in targets}
        max_chars = self.document.cue_max_chars
        published = sum(1 for cue in targets if cue.clip)
        self._snapshot()
        rebuilt = []
        changed = 0
        for cue in self.document.cues:
            if id(cue) not in wanted:
                rebuilt.append(cue)
                continue
            parts = segmentation.split_cue_times(cue.text, cue.start, cue.end, max_chars)
            if len(parts) <= 1:
                rebuilt.append(cue)
                continue
            changed += 1
            for index, (text, start, end) in enumerate(parts):
                piece = docmod.Cue(start=start, end=end, text=text, kind=cue.kind,
                                   content=cue.content, paragraph=cue.paragraph,
                                   speaker=cue.speaker, style=cue.style, motion=cue.motion)
                if index == 0:
                    # 首片继承原剪辑：发布时靠它把旧剪辑/旧块删干净
                    piece.clip, piece.layer = cue.clip, cue.layer
                    piece.block, piece.pub = cue.block, cue.pub
                rebuilt.append(piece)
        if changed == 0:
            if self._undo:
                self._undo.pop()
            self.statusBar().showMessage(T("所有句子均未超过 %d 字，无需重新断句") % max_chars)
            return
        before = len(self.document.cues)
        self.document.cues = rebuilt
        self.dirty = True
        self._refresh_all()
        if self.document.cues:
            self.select_cue(min(self.current, len(self.document.cues) - 1))
        self.statusBar().showMessage(
            T("重新断句：%d 句 → %d 句%s")
            % (before, len(rebuilt),
               T("（含 %d 句已上屏，发布时将重建）") % published if published else ""))

    def _show_all_columns(self) -> None:
        self.document.hidden_columns = []
        self.dirty = True
        self._apply_columns()

    def _header_menu(self, position) -> None:
        header = self.table.horizontalHeader()
        menu = QMenu(self)
        for index, name in enumerate(COLUMNS):
            if index == 0:
                continue
            action = menu.addAction(T(name))
            action.setCheckable(True)
            action.setChecked(name not in self.document.hidden_columns)
            action.toggled.connect(
                lambda checked, column=name: self._toggle_column(column, checked))
        menu.addSeparator()
        menu.addAction(T("全部显示"), self._show_all_columns)
        menu.exec(header.mapToGlobal(position))

    def _toggle_column(self, name: str, visible: bool) -> None:
        hidden = set(self.document.hidden_columns)
        if visible:
            hidden.discard(name)
        else:
            hidden.add(name)
        self.document.hidden_columns = sorted(hidden)
        self.dirty = True
        self._apply_columns()

    def _apply_columns(self) -> None:
        hidden = set(self.document.hidden_columns)
        for index, name in enumerate(COLUMNS):
            self.table.setColumnHidden(index, name in hidden)

    def tidy_cues(self) -> None:
        """整理孤立短句：能合就合，合不下就并起来均分（时间守恒）。"""
        cues = self.document.cues
        if not cues:
            return
        # 按 (kind, speaker) 分段整理：导语/正文/同期声不能互相并句，
        # 否则并完的句子会带上错误的类型和署名。
        runs, current = [], []
        for index, cue in enumerate(cues):
            key = (cue.kind, cue.content, cue.speaker)
            if current and key != (cues[current[0]].kind, cues[current[0]].content,
                                   cues[current[0]].speaker):
                runs.append(current)
                current = []
            current.append(index)
        if current:
            runs.append(current)
        tidied, groups = [], []
        for run in runs:
            items = [(cues[index].text, cues[index].start, cues[index].end)
                     for index in run]
            part, members = segmentation.tidy(items, self.document.cue_max_chars)
            tidied.extend(part)
            groups.extend([[run[member] for member in group] for group in members])
        if len(tidied) == len(cues) and all(
                tidied[index] == (cue.text, cue.start, cue.end)
                for index, cue in enumerate(cues)):
            self.statusBar().showMessage(T("无短于 %d 字的句子，无需整理")
                                         % segmentation.MIN_TAIL)
            return
        self._snapshot()
        rebuilt = []
        for (text, start, end), members in zip(tidied, groups):
            first = cues[members[0]]
            piece = docmod.Cue(start=start, end=end, text=text, kind=first.kind,
                               content=first.content, paragraph=first.paragraph,
                               speaker=first.speaker, style=first.style, motion=first.motion,
                               clip=first.clip, layer=first.layer, block=first.block,
                               pub=first.pub)
            for extra in members[1:]:
                other = cues[extra]
                if other.clip and other.clip != piece.clip:
                    self.document.retired.append(other.clip)
                elif other.clip and other.clip == piece.clip:
                    # 同一个块里的两句并成一句：结构变了，让发布重建那个块
                    piece.layer = 0
                    piece.pub = None
            rebuilt.append(piece)
        before = len(self.document.cues)
        self.document.cues = rebuilt
        self.dirty = True
        self._refresh_all()
        self.select_cue(min(self.current, len(self.document.cues) - 1))
        note = ""
        if self.document.retired:
            note = T("；%d 个旧剪辑将在下次发布时清理") % len(set(self.document.retired))
        self.statusBar().showMessage(T("整理：%d 句 → %d 句%s") % (before, len(rebuilt), note))

    def skip_to_sync(self, direction: int) -> None:
        """跳到下（或上）一句同期声：正文段可以整段略过。"""
        if not self.document.cues:
            return
        index = self.current + direction
        while 0 <= index < len(self.document.cues) and self.document.cues[index].kind not in SPEECH_KINDS:
            index += direction
        if 0 <= index < len(self.document.cues):
            self.select_cue(index)
            self.statusBar().showMessage(T("跳到第 %d 句（%s）")
                                         % (index + 1,
                                            KIND_LABELS.get(self.document.cues[index].kind, "")))
        else:
            self.statusBar().showMessage(T("此方向已无同期声"))

    # ------------------------------------------------------------------ 视口
    def _tick(self) -> None:
        position = self.player.position() or 0.0
        self.wave.set_playhead(position)
        fps = max(self.document.fps, 1e-6)
        frames = int(round(position * fps))
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_playhead(frames)
        stamp = docmod.format_tc(max(0, frames), fps)
        if self.time_label.text() != stamp:
            self.time_label.setText(stamp)
        self._update_segment_bar()
        self._context_tick += 1
        if self._context_tick % 15 == 0:
            self._update_context_strip()
            if self._host_pending is not None:
                self._refresh_host_banner()
        label = T("暂停 (空格)") if self.player.playing else T("播放 (空格)")
        if self.play_button.text() != label:
            self.play_button.setText(label)
            self.play_button.setIcon(self._icon_pause if self.player.playing else self._icon_play)
        interval = 30 if self.player.playing else 200
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

    def _seeked(self, seconds: float) -> None:
        self.player.pause()
        self.player.seek(seconds)
        self.wave.set_cursor(seconds)
        self.wave.set_playhead(seconds)
        self._schedule_preview()

    def toggle_play(self) -> None:
        if self.player.playing:
            self.player.pause()
            self._schedule_preview()
            return
        if not self.document.media:
            self.open_media()
            return
        position = self.player.position() or 0.0
        if self.player.play(position):
            self._timer.setInterval(30)     # 别让暂停时的 200 ms 间隔拖慢起播
        else:
            self.statusBar().showMessage(self.player.error or T("播放失败"))

    def play_cue(self, long_preroll: bool = False) -> None:
        """逐句巡检：从入点前一段播到出点后 0.2 s。Shift+P 用 2 秒预卷。"""
        cue = self._cue()
        if cue is None or cue.duration() <= 0:
            self.statusBar().showMessage(T("当前句尚未设置时间"))
            return
        fps = max(self.document.fps, 1e-6)
        preroll = 2.0 if long_preroll else 0.3
        start = max(0.0, cue.start / fps - preroll)
        length = cue.duration() / fps + preroll + 0.2
        if self.player.play_segment(start, length):
            self._timer.setInterval(30)
        else:
            self.statusBar().showMessage(self.player.error or T("播放失败"))

    def merge_next(self) -> None:
        """把下一句并进当前句（文本用换行连接，结尾取更晚的那个）。"""
        if not (0 <= self.current < len(self.document.cues) - 1):
            self.statusBar().showMessage(T("无下一句可合并"))
            return
        self._snapshot()
        cue = self.document.cues[self.current]
        following = self.document.cues[self.current + 1]
        if following.clip > 0 and sum(1 for item in self.document.cues
                                      if item.clip == following.clip) == 1:
            self.document.retire_clip_ids([following.clip])
        cue.end = max(cue.end, following.end)
        cue.text = (cue.text + "\n" + following.text).strip("\n")
        if cue.style == "" and following.style:
            cue.style = following.style
        del self.document.cues[self.current + 1]
        self.dirty = True
        self._refresh_all()
        self.select_cue(self.current)
        self.statusBar().showMessage(T("已与下一句合并"))

    # ------------------------------------------------------------------ 打点
    def _now_frames(self) -> int:
        position = self.player.position() or 0.0
        return max(0, int(round(position * self.document.fps)))

    def _cue(self):
        if 0 <= self.current < len(self.document.cues):
            return self.document.cues[self.current]
        return None

    def tap_in(self) -> None:
        self._gap_hold = False
        cue = self._cue()
        if cue is None:
            self.add_cue()
            cue = self._cue()
            if cue is None:
                return
        self._snapshot()
        cue.start = self._now_frames()
        if cue.end <= cue.start:
            cue.end = cue.start + self.default_len
        self._cue_changed()

    def tap_out(self) -> None:
        cue = self._cue()
        if cue is None:
            return
        self._gap_hold = False
        self._snapshot()
        cue.end = max(cue.start + 1, self._now_frames())
        self._cue_changed()
        self._advance()

    def close_and_hold(self) -> None:
        """收当前句，留下空档；下一次回车才开下一句。"""
        now = self._now_frames()
        cue = self._cue()
        if cue is not None:
            self._snapshot()
            if cue.duration() <= 0:
                cue.start = min(cue.start, now)
            cue.end = max(cue.start + 1, now - self.document.gap_frames)
            self.model.refresh_cue(self.current)
            self._cue_changed()
        self._gap_hold = True
        self.statusBar().showMessage(T("已保留句尾留白 · 播放至下一句起始时按回车"))

    def step(self) -> None:
        """每按一次 = 一句的边界：关当前、开下一句。"""
        now = self._now_frames()
        if self._gap_hold:
            self._gap_hold = False
            self._advance(open_at=now, append=True)
            self._cue_changed()
            self.statusBar().showMessage(T("从当前帧起句"))
            return
        self._snapshot()
        cue = self._cue()
        if cue is not None:
            if cue.duration() <= 0:
                cue.start = min(cue.start, now)
            cue.end = max(cue.start + 1, now - self.document.gap_frames)
            self.model.refresh_cue(self.current)
        append = not self.document.cues
        self._advance(open_at=now, append=append)
        self._cue_changed()

    def _advance(self, open_at: int | None = None, append: bool = False) -> None:
        row = self.current + 1
        if row >= len(self.document.cues):
            if not append:
                self.statusBar().showMessage(T("已是最后一句 · Ctrl+N 新建"))
                return
            at = open_at if open_at is not None else self._now_frames()
            self.document.insert(len(self.document.cues), at, at + self.default_len)
            self._refresh_all()
            self.select_cue(len(self.document.cues) - 1)
            return
        if open_at is not None:
            next_cue = self.document.cues[row]
            next_cue.start = max(0, open_at)
            next_cue.end = max(next_cue.start + 1, next_cue.start + self.default_len)
        self.select_cue(row)
        done = sum(1 for cue in self.document.cues if cue.duration() > 0)
        message = T("第 %d/%d 句 · 已打 %d 句") % (row + 1, len(self.document.cues), done)
        if self._cue_running and hasattr(self, "bottom_drawer") \
                and self.bottom_drawer.isHidden():
            # 列表被收起时继续打轴不等于“看不见”，至少告诉用户怎么调回来。
            message += T(" · 列表已收起（Ctrl+Shift+B 展开）")
        self.statusBar().showMessage(message)

    def retime(self) -> None:
        self._gap_hold = False
        cue = self._cue()
        if cue is None:
            return
        self._snapshot()
        cue.start = self._now_frames()
        cue.end = cue.start + self.default_len
        self._cue_changed()

    def _cue_edge_pressed(self, index: int, edge: str) -> None:
        if not (0 <= index < len(self.document.cues)):
            return
        self._gap_hold = False
        self._edge_drag = {"index": index, "edge": edge, "moved": False}

    def _cue_edge_dragged(self, index: int, edge: str, frames: int) -> None:
        if not (0 <= index < len(self.document.cues)):
            return
        drag = self._edge_drag
        if drag is None or drag["index"] != index or drag["edge"] != edge:
            return
        cue = self.document.cues[index]
        previous_end = self.document.cues[index - 1].end if index > 0 else 0
        next_start = (self.document.cues[index + 1].start
                      if index + 1 < len(self.document.cues) else frames)
        if edge == "start":
            low, high = max(0, previous_end), cue.end - 1
            value = max(low, min(frames, high))
            if high < low:
                return
        else:
            low, high = cue.start + 1, max(cue.start + 1, next_start)
            value = max(low, min(frames, high))
        if not drag["moved"]:
            if self.player.playing:
                self.player.pause()
                self._schedule_preview()
            self._snapshot()
            drag["moved"] = True
        if edge == "start":
            cue.start = value
        else:
            cue.end = value
        self.dirty = True
        self.model.refresh_cue(index)
        self.wave.set_document(self.document)
        self._update_cue_label()
        self._update_title()

    def _cue_edge_released(self) -> None:
        drag, self._edge_drag = self._edge_drag, None
        if drag and drag["moved"]:
            self._cue_changed()
            cue = self._cue()
            if cue is not None:
                fps = max(self.document.fps, 1e-6)
                self.statusBar().showMessage(
                    T("当前句 %.2f – %.2f 秒") % (cue.start / fps, cue.end / fps))

    def nudge(self, frames: int) -> None:
        cue = self._cue()
        if cue is None:
            return
        self._snapshot()
        cue.start = max(0, cue.start + frames)
        cue.end = max(cue.start + 1, cue.end + frames)
        self._cue_changed()

    def new_cue_at_current(self) -> None:
        """停住播放头，在当前帧开一句空白字幕（沿用默认时长）。"""
        self.player.pause()
        self.add_cue()
        self.statusBar().showMessage(T("已在当前帧新建字幕句（%s）")
                                     % docmod.format_tc(self._now_frames(),
                                                        self.document.fps))

    def new_card_at_current(self) -> None:
        """停住播放头，以当前帧为起点新建图文卡（对话框里可 frame.view 看画面）。"""
        self.player.pause()
        self.card_panel.kino = self.kino
        self.card_panel.current_frame = self._now_frames
        self._focus_card(self.card_panel.add_card())

    def add_cue(self, start: int | None = None) -> None:
        self._snapshot()
        start = self._now_frames() if start is None else max(0, int(start))
        index = next((position for position, cue in enumerate(self.document.cues)
                      if cue.start > start), len(self.document.cues))
        self.document.insert(index, start, start + self.default_len)
        self._refresh_all()
        self.select_cue(index)

    def delete_cue(self) -> None:
        if not (0 <= self.current < len(self.document.cues)):
            return
        self._snapshot()
        cue = self.document.cues[self.current]
        if cue.clip > 0 and sum(1 for item in self.document.cues
                                if item.clip == cue.clip) == 1:
            self.document.retire_clip_ids([cue.clip])
        self.document.remove(self.current)
        self._refresh_all()
        self.current = min(self.current, len(self.document.cues) - 1)
        if self.current >= 0:
            self.select_cue(self.current)

    def _cue_changed(self) -> None:
        self.dirty = True
        if 0 <= self.current < len(self.document.cues):
            self.model.refresh_cue(self.current)
        self.wave.set_document(self.document)
        self.wave.set_cursor(self._now_frames() / max(self.document.fps, 1e-6))
        self._update_cue_label()
        self._update_title()

    # ------------------------------------------------------------------ 发布
    def _reset_host_tracking(self) -> None:
        self._host_project_path = ""
        self._host_timelines = 0
        self._host_identity = None
        self._host_seen_key = None
        self._host_seen_count = 0
        self._host_pending = None
        self._host_pending_matches = []
        self._host_pending_migration = {}
        self._host_dismissed = ""
        self._host_poll_ticks = 0
        self._refresh_host_banner()

    def _host_session_sig(self, ctx: dict, fps: float = 0.0) -> tuple:
        return (str((ctx or {}).get("project") or "").strip().casefold(),
                str((ctx or {}).get("timeline") or "").strip().casefold(),
                round(float(fps or 0.0), 3))

    def _identity_session_sig(self, identity: dict) -> tuple:
        return (str((identity or {}).get("name") or "").strip().casefold(),
                str((identity or {}).get("timeline") or "").strip().casefold(),
                round(float((identity or {}).get("fps") or 0.0), 3))

    def _refresh_host_project_path(self) -> str:
        if not hostctx.is_live(self.host_ctx or {}):
            self._host_project_path = ""
            self._host_timelines = 0
            return ""
        try:
            info = self.kino.project_info()
        except (KinoError, AttributeError, TypeError):
            return self._host_project_path
        if isinstance(info, dict):
            self._host_project_path = str(info.get("path") or "")
            timelines = info.get("timelines") or []
            self._host_timelines = len(timelines) if isinstance(timelines, list) else 0
        return self._host_project_path

    def _host_identity_snapshot(self, ctx: dict | None = None, path: str | None = None,
                                timeline: str | None = None) -> dict:
        ctx = self.host_ctx if ctx is None else ctx
        if not hostctx.is_live(ctx or {}):
            return {}
        project_path = self._host_project_path if path is None else path
        timeline_name = str(timeline if timeline is not None
                            else (ctx.get("timeline") or ""))
        name = str(ctx.get("project") or "")
        fps = float(ctx.get("fps") or self.host_fps or 0.0)
        binding = projectbind.host_binding(project_path, name, timeline_name)
        if not binding:
            return {}
        identity = projectbind.identity_from_binding(binding, name=name, fps=fps)
        if not identity:
            return {}
        identity["timelines"] = int(self._host_timelines or 0)
        return identity

    def _matching_host_docs(self, identity, exclude=None) -> list:
        binding = (identity or {}).get("binding") or {}
        path = binding.get("path") or ""
        if not path:
            return []
        excluded = self.document.path if exclude is None else exclude
        matches = projectbind.find_matching(
            path, (identity or {}).get("name") or "",
            (identity or {}).get("timeline") or "",
            exclude=excluded)
        if not matches and (self._host_timelines or 1) <= 1:
            legacy = projectbind.legacy_sidecar(path)
            if os.path.isfile(legacy) and (not excluded
                                           or projectbind.path_key(legacy)
                                           != projectbind.path_key(excluded)):
                if not projectbind.read_host(legacy):
                    matches = [{"path": legacy, "host": {}}]
        return matches

    def _fresh_host_identity(self) -> dict:
        if not hostctx.is_live(self.host_ctx or {}):
            return {}
        self._refresh_host_project_path()
        identity = self._host_identity_snapshot()
        if not identity:
            return {}
        old = self._host_identity
        if old is None or identity.get("key") != old.get("key"):
            self._observe_host_identity(identity, confirm=True)
        return identity

    def _observe_host_identity(self, identity: dict, confirm: bool = False) -> None:
        if not identity:
            return
        key = identity.get("key")
        old = self._host_identity
        if old is None:
            self._host_identity = identity
            self._host_seen_key = None
            self._host_seen_count = 0
            self._host_pending = None
            self._host_pending_matches = []
            self._host_pending_migration = {}
            self._host_dismissed = ""
            if self.document.host and projectbind.mismatch(
                    self.document.host, identity.get("binding") or {}):
                self._host_pending = identity
                self._host_pending_matches = self._matching_host_docs(identity)
            self._refresh_host_banner()
            return
        if key == old.get("key"):
            self._host_seen_key = None
            self._host_seen_count = 0
            if self._host_pending and self._host_pending.get("key") != key:
                self._host_pending = None
                self._host_pending_matches = []
                self._host_pending_migration = {}
            self._refresh_host_banner()
            return
        if confirm:
            ready = True
        else:
            if self._host_seen_key == key:
                self._host_seen_count += 1
            else:
                self._host_seen_key = key
                self._host_seen_count = 1
            ready = self._host_seen_count >= 2
        if not ready:
            return
        migration = self._rename_migration(old, identity)
        self._host_identity = identity
        self._host_seen_key = None
        self._host_seen_count = 0
        if self._host_dismissed and self._host_dismissed != key:
            self._host_dismissed = ""
        if projectbind.matches(self.document.host or {}, identity.get("binding") or {}):
            self._host_pending = None
            self._host_pending_matches = []
            self._host_pending_migration = {}
        else:
            self._host_pending = identity
            self._host_pending_matches = self._matching_host_docs(identity)
            self._host_pending_migration = migration
        self._refresh_host_banner()

    def _rename_migration(self, old: dict, new: dict) -> dict:
        """检测同一工程/时间线改名（没有稳定 timeline id 时的保守可迁移情形）。"""
        if not old or not new or not self.document.host:
            return {}
        old_binding = projectbind.normalize_binding(old.get("binding") or {})
        new_binding = projectbind.normalize_binding(new.get("binding") or {})
        if not old_binding or not new_binding:
            return {}
        if not projectbind.matches(self.document.host, old_binding):
            return {}
        old_path = old_binding.get("path") or ""
        new_path = new_binding.get("path") or ""
        if not old_path or not new_path:
            return {}
        old_timelines = int(old.get("timelines") or 0)
        new_timelines = int(new.get("timelines") or 0)
        old_timeline = old_binding.get("timeline") or ""
        new_timeline = new_binding.get("timeline") or ""
        if projectbind.path_key(old_path) == projectbind.path_key(new_path):
            if old_timeline and new_timeline \
                    and old_timeline.strip().casefold() != new_timeline.strip().casefold() \
                    and old_timelines <= 1 and new_timelines <= 1:
                target = self.document.path
                return {"kind": "timeline", "binding": new_binding,
                        "target": target}
            return {}
        if old_timeline.strip().casefold() != new_timeline.strip().casefold():
            return {}
        if old_timelines > 1 or new_timelines > 1:
            return {}
        old_dir = os.path.dirname(projectbind.norm_path(old_path))
        new_dir = os.path.dirname(projectbind.norm_path(new_path))
        if not old_dir or old_dir != new_dir:
            return {}
        if os.path.exists(projectbind.norm_path(old_path)):
            return {}
        doc_dir = os.path.dirname(projectbind.norm_path(self.document.path)) \
            if self.document.path else ""
        if not doc_dir or doc_dir != new_dir:
            return {}
        target = projectbind.sidecar_path(new_path, new_timeline, new_timelines or 1)
        if target and self.document.path \
                and projectbind.path_key(target) != projectbind.path_key(self.document.path) \
                and os.path.exists(target):
            return {}
        return {"kind": "project", "binding": new_binding,
                "target": target or self.document.path}

    def _style_host_banner(self) -> None:
        if not hasattr(self, "host_banner"):
            return
        colors = theme.colors()
        self.host_banner.setStyleSheet(
            "QFrame#host_banner { background: %s; border: 1px solid %s; border-radius: 4px; }"
            % (colors.get("surface_hover", colors.get("surface", "#232a38")),
               colors.get("border", "#2b3140")))

    def _refresh_host_banner(self) -> None:
        if not hasattr(self, "host_banner"):
            return
        pending = self._host_pending
        if not pending or not hostctx.is_live(self.host_ctx or {}):
            self.host_banner.hide()
            return
        if self._host_dismissed and self._host_dismissed == pending.get("key"):
            self.host_banner.hide()
            return
        if projectbind.matches(self.document.host or {}, pending.get("binding") or {}):
            self._host_pending = None
            self._host_pending_matches = []
            self._host_pending_migration = {}
            self.host_banner.hide()
            return
        if QApplication.activeModalWidget() not in (None, self) \
                or self._inline_edit is not None:
            return
        binding = pending.get("binding") or {}
        name = pending.get("name") or binding.get("project") or T("未命名工程")
        timeline_name = pending.get("timeline") or binding.get("timeline") or T("未指定")
        text = T("宿主已切换：工程「%s」· 时间线「%s」") % (name, timeline_name)
        if self.document.host:
            old = self.document.host
            text += "\n" + T("当前字幕文档属于工程「%s」· 时间线「%s」") % (
                old.get("project") or T("未命名"), old.get("timeline") or T("未指定"))
        self.host_banner_label.setText(text)
        migration = self._host_pending_migration or {}
        self.host_banner_migrate.setVisible(bool(migration))
        matches = self._host_pending_matches
        if matches:
            self.host_banner_open.setText(T("打开已有文档（%s）")
                                          % os.path.basename(matches[0]["path"]))
            self.host_banner_open.show()
            self.host_banner_new.setText(T("新建副本"))
        else:
            self.host_banner_open.hide()
            self.host_banner_new.setText(T("新建字幕文档"))
        self.host_banner.show()

    def _host_banner_open_clicked(self) -> None:
        matches = self._host_pending_matches
        if not matches:
            return
        self._open_document_path(matches[0]["path"], confirm=True, prepare=True)

    def _host_banner_migrate_clicked(self) -> bool:
        plan = self._host_pending_migration or {}
        binding = projectbind.normalize_binding(plan.get("binding") or {})
        if not binding:
            return False
        old_path = self.document.path
        target = plan.get("target") or old_path or ""
        target = projectbind.norm_path(target) if target else ""
        if target and old_path \
                and projectbind.path_key(target) != projectbind.path_key(old_path) \
                and os.path.exists(target):
            QMessageBox.warning(
                self, T("迁移当前文档"),
                T("目标字幕文档已存在：%s。\n未覆盖；请另存副本或先移动现有文件。") % target)
            return False
        previous_host = copy.deepcopy(self.document.host)
        previous_path = self.document.path
        self.document.host = binding
        try:
            if target and projectbind.path_key(target) != projectbind.path_key(old_path or ""):
                self.document.path = target
                self.document.save(target)
                if old_path and old_path.endswith(projectbind.DOC_SUFFIX) \
                        and os.path.isfile(old_path):
                    try:
                        os.remove(old_path)
                    except OSError:
                        pass
            elif old_path:
                self.document.path = target or old_path
                self.document.save()
            else:
                self.dirty = True
            self.dirty = False
        except (OSError, ValueError) as error:
            self.document.host = previous_host
            self.document.path = previous_path
            QMessageBox.critical(self, T("保存失败"), "%s" % error)
            return False
        self._host_pending = None
        self._host_pending_matches = []
        self._host_pending_migration = {}
        self._host_dismissed = ""
        if self.document.path:
            self._remember_recent_document(self.document.path)
        self._refresh_host_banner()
        self._update_title()
        self.statusBar().showMessage(
            T("已迁移当前字幕文档到「%s」") % self._host_binding_label(binding))
        return True

    def _host_banner_later_clicked(self) -> None:
        pending = self._host_pending
        if pending and pending.get("key"):
            self._host_dismissed = pending["key"]
        if hasattr(self, "host_banner"):
            self.host_banner.hide()
        self.statusBar().showMessage(
            T("已暂不切换；同步或发布前会再次检查宿主工程与时间线"), 4000)

    def _connect(self, quiet: bool = False) -> bool:
        ok, message = self.kino.connect()
        if not ok:
            self.kino_label.setText(T("○ 未连接"))
            self.host_ctx = {}
            self._host_timer.stop()
            self._reset_host_tracking()
            self._update_host_label()
            if not quiet:
                QMessageBox.information(self, T("无法连接 Kinoklip"), message)
            return False
        try:
            version = self.kino.version().get("version") or "?"
            session = self.kino.session_info()
            name = session.get("name") or T("工程")
            mode = session.get("mode") or ""
            timeline = session.get("timeline") or {}
            fps = 0.0
            try:
                fps = float(timeline.get("fps") or 0.0)
            except (TypeError, ValueError):
                fps = 0.0
            if not fps:
                try:
                    fps = float(self.kino.project_info().get("fps") or 0.0)
                except KinoError:
                    pass
            suffix = ""
            if mode and mode != "live":
                suffix = T(" · 非 live 模式")
                self.statusBar().showMessage(T("Kinoklip 未处于 live 模式，发布可能不生效"))
            self.kino_label.setText(T("● 已连接 · Kinoklip %s · %s%s%s ")
                                    % (version, name,
                                       " · %g fps" % fps if fps else "", suffix))
            self.host_ctx = hostctx.parse(session)
            self.host_fps = fps
            if hostctx.is_live(self.host_ctx):
                self._refresh_host_project_path()
                identity = self._host_identity_snapshot()
                if identity:
                    self._observe_host_identity(identity, confirm=True)
            else:
                self._reset_host_tracking()
            self._update_host_label()
            if hostctx.is_live(self.host_ctx):
                self._host_timer.start()
            else:
                self._host_timer.stop()
        except KinoError:
            self.kino_label.setText(T("● 已连接"))
            self.host_ctx = {}
            self._host_timer.stop()
            self._reset_host_tracking()
            self._update_host_label()
        return True

    def _poll_host(self) -> None:
        """一秒一次只读 `session.info`；连续失败就停下，不打扰发布。"""
        if not getattr(self.kino, "connected", True):
            self._host_timer.stop()
            return
        try:
            info = self.kino.session_info()
        except KinoError:
            self._host_failures += 1
            if self._host_failures >= 3:
                self._host_timer.stop()
                self.host_ctx = {}
                self._reset_host_tracking()
                self.act_locate_host.setEnabled(False)
                self.act_new_host.setEnabled(False)
                self.host_label.setText(T("宿主上下文不可用"))
            return
        self._host_failures = 0
        self.host_ctx = hostctx.parse(info)
        self._update_host_label()
        if not hostctx.is_live(self.host_ctx):
            self._host_timer.stop()
            self._reset_host_tracking()
            return
        self._host_poll_ticks += 1
        old = self._host_identity
        ctx = self.host_ctx or {}
        fps = float(ctx.get("fps") or self.host_fps or 0.0)
        if old is None or self._host_session_sig(ctx, fps) != self._identity_session_sig(old) \
                or self._host_poll_ticks % 5 == 0:
            self._refresh_host_project_path()
        identity = self._host_identity_snapshot(ctx=ctx)
        if identity:
            self._observe_host_identity(identity)

    def _update_context_strip(self) -> None:
        """一眼看到任务、文档、宿主、时间线、段落、选中与发布范围。"""
        if not hasattr(self, "context_label"):
            return
        task = T("打轴") if self.lens == "timing" else (
            T("发布") if self.lens == "publish" else T("卡片"))
        doc = os.path.basename(self.document.path) if self.document.path \
            else T("未命名文档")
        if self.dirty:
            doc += T("（未保存）")
        context = self.host_ctx or {}
        if hostctx.is_live(context):
            host = T("Live")
            if context.get("unsaved"):
                host += T("（未保存）")
        elif context.get("mode"):
            host = T("文件模式")
        else:
            host = T("未连接")
        timeline = str(context.get("timeline") or "")
        segment = T("未归属")
        for item in self.document.segments or []:
            if self._current_segment_id is not None \
                    and int(item.id) == int(self._current_segment_id):
                segment = item.name or T("未命名")
                break
        if 0 <= self.current < len(self.document.cues):
            text = self.document.cues[self.current].text.replace("\n", " ")
            selected = text[:12] + ("…" if len(text) > 12 else "")
        elif 0 <= self.current_card < len(self.document.cards):
            selected = T("卡片 %d") % (self.current_card + 1)
        elif 0 <= self.current_external < len(self._external):
            selected = str(self._external[self.current_external].get("name")
                           or T("外部标题"))
        else:
            selected = T("未选中")
        view = {"all": T("全部"), "cue": T("字幕"),
                "card": T("卡片")}.get(self.view_filter, self.view_filter)
        scope = self.publish_scope_box.currentText() \
            if hasattr(self, "publish_scope_box") else ""
        parts = [T("任务 %s") % task, T("文档 %s") % doc,
                 T("宿主 %s") % host,
                 T("时间线 %s · %g fps") % (timeline or "—", self.document.fps),
                 T("段落 %s") % segment, T("选中 %s") % selected,
                 T("视图 %s") % view]
        if scope:
            parts.append(T("发布 %s") % scope)
        self.context_label.setText(" · ".join(parts))
        lines = [
            T("文档：%s") % (self.document.path or T("未命名文档")),
            T("宿主：%s") % host,
            T("时间线：%s · %g fps") % (timeline or "—", self.document.fps),
            T("段落：%s") % segment,
            T("选中：%s") % selected,
            T("视图：%s") % view,
            T("发布范围：%s") % scope,
        ]
        if context.get("timecode"):
            lines.append(T("宿主播放头：%s") % context["timecode"])
        self.context_label.setToolTip("\n".join(lines))

    def _update_host_label(self) -> None:
        context = self.host_ctx or {}
        live = hostctx.is_live(context)
        self.act_locate_host.setEnabled(live)
        self.act_new_host.setEnabled(live)
        if not live:
            self.host_label.setText(T("宿主：文件模式") if context.get("mode") else T("宿主 —"))
            self.host_label.setToolTip(T("Kinoklip 当前播放头、选中对象与撤销位置"))
            self._update_context_strip()
            return
        count = len(context.get("selection") or [])
        text = T("宿主 %s") % (context.get("timecode") or "—")
        if count:
            text += T(" · 选中 %d") % count
        if context.get("unsaved"):
            text += T(" · 未保存")
        self.host_label.setText(text)
        lines = [T("工程 %s") % (context.get("project") or T("（未保存）")),
                 T("时间线 %s") % (context.get("timeline") or "—"),
                 T("播放头 %s") % (context.get("timecode") or "—"),
                 T("选中 %d 个") % count,
                 T("撤销 %d/%d %s") % (context.get("undo_index") or 0,
                                      context.get("undo_count") or 0,
                                      context.get("undo_text") or "")]
        if context.get("unsaved"):
            lines.append(T("工程尚未保存"))
        for item in context.get("selection") or []:
            lines.append("%s · %s" % (item.get("name") or item.get("id"), item.get("track") or ""))
        self.host_label.setToolTip("\n".join(lines))
        self._update_context_strip()

    def locate_host_selection(self) -> None:
        """选中宿主当前选中的标题；只选行，不 seek、不改文档。"""
        context = self.host_ctx or {}
        ids = hostctx.selected_ids(context)
        if not ids:
            self.statusBar().showMessage(T("宿主当前未选中标题"))
            return
        frame = int(context.get("frame") or 0) - int(self.document.anchor)
        candidates = [index for index, cue in enumerate(self.document.cues)
                      if cue.clip and int(cue.clip) in ids]
        picked = None
        for index in candidates:
            cue = self.document.cues[index]
            if cue.start <= frame < cue.end:
                picked = index
                break
        if picked is None and candidates:
            picked = candidates[0]
        if picked is not None:
            self.select_cue(picked)
            self.statusBar().showMessage(T("已定位到宿主选中的标题"))
            return
        for index, card in enumerate(self.document.cards):
            if any(int(value) in ids for value in card.clip_ids or []):
                self._select_card(index)
                self.statusBar().showMessage(T("已定位到宿主选中的图文卡"))
                return
        self.statusBar().showMessage(T("宿主当前选中的不是已记录的 KeyTitler 标题"))

    def new_cue_at_host(self) -> None:
        """以宿主当前播放头为起点新建一句；不移动宿主。"""
        context = self.host_ctx or {}
        if not hostctx.is_live(context):
            self.statusBar().showMessage(T("宿主未处于 live 模式，无法读取播放头"))
            return
        frame = int(context.get("frame") or 0) - int(self.document.anchor)
        if frame < 0:
            self.statusBar().showMessage(T("宿主播放头在文档起点之前"))
            return
        self.player.pause()
        self.add_cue(frame)
        self.statusBar().showMessage(T("已在宿主当前帧新建字幕句（%s）")
                                     % docmod.format_tc(frame, self.document.fps))

    def _mode_changed(self, _index: int) -> None:
        if self._loading:
            return
        self.document.mode = self.mode_box.currentData()
        self._sync_mode_to_clip()
        self.dirty = True
        self._update_title()

    def _sync_mode_to_clip(self) -> None:
        """顶部模式是剪辑 copies 的快捷方式：改模式就把字幕剪辑的 copies 一起改。"""
        clip = tplmod.clip_by_role(docmod.load_style(self.document.style), "subtitle")
        if not clip:
            return
        override = dict(self.document.style_override or {})
        if isinstance(override.get("template"), dict):
            return                      # 定稿模板由对话框自己改
        clips = dict(override.get("clips") or {})
        clips[clip["id"]] = dict(clips.get(clip["id"]) or {},
                                 copies="per_cue" if self.document.mode == "clips"
                                 else "per_block")
        override["clips"] = clips
        self.document.style_override = override

    def _style_changed(self, style_id: str) -> None:
        if self._loading or not style_id:
            return
        previous = self.document.style
        self.document.style = style_id
        if previous and previous != style_id:
            # 旧文档里的句子会带着当时的样式；切换后让它们回到“跟随文档”
            for cue in self.document.cues:
                if cue.style == previous:
                    cue.style = ""
        self.dirty = True
        self._sync_style_box()
        self._update_template_actions()

    def _style_label(self, style_id: str) -> str:
        template = docmod.load_style(style_id)
        name = str(template.get("name") or style_id)
        return "%s" % name

    def _sync_style_box(self) -> None:
        index = self.style_box.findData(self.document.style)
        if index >= 0 and index != self.style_box.currentIndex():
            self.style_box.blockSignals(True)
            self.style_box.setCurrentIndex(index)
            self.style_box.blockSignals(False)

    def set_language(self, language_id: str) -> None:
        """切换断句/稿件判定规则的语言（写在文档里，随发布生效）。"""
        if not language_id:
            return
        self.document.language = language_id
        docmod.apply_language(language_id)
        self._sync_language_actions()
        self._fill_kind_box()
        self.dirty = True
        profile = docmod.load_language(language_id)
        limit = docmod.cue_max_for_language(language_id)
        if self.document.cue_max_chars != limit:
            self.document.cue_max_chars = limit
            self.chars_spin.setValue(limit)
        self.statusBar().showMessage(T("规则语言：%s（%s，每句最多 %d）")
                                     % (profile.get("name") or language_id,
                                        profile.get("mode") or "chars", limit))

    def _sync_language_actions(self) -> None:
        action = self._language_actions.get(self.document.language)
        if action is not None and not action.isChecked():
            action.setChecked(True)

    def _update_template_actions(self) -> None:
        style_id = self.document.style or ""
        template = docmod.load_style(style_id) if style_id else {}
        name = str(template.get("name") or style_id or T("未选择"))
        kind = T("用户") if docmod.is_user_template(style_id) else T("内置")
        self.act_current_template.setText(T("当前模板：%s（%s）") % (name, kind))

    def edit_style(self) -> None:
        """字幕样式对话框：改文档级覆盖，发布时随基础层发送。"""
        dialog = StyleDialog(self.document, self, self._compositions())
        if dialog.exec() != QDialog.Accepted:
            return
        if dialog.reset:
            self.document.style_override = {}
            self.document.nameplate_override = {}
            self.document.nameplate = False
            note = T("样式覆盖已清空")
        else:
            self.document.style_override = dialog.override()
            self.document.nameplate_override = dialog.nameplate_override()
            self.document.nameplate = dialog.np_enabled.isChecked()
            note = T("样式已更新")
        self.dirty = True
        if dialog.saved_template:
            self._reload_styles()
            note += T("；已存为模板「%s」") % dialog.saved_template
        merged = tplmod.apply_override(docmod.load_style(self.document.style),
                                       self.document.style_override)
        clip = tplmod.clip_by_role(merged, "subtitle")
        if clip:
            self.document.mode = "clips" if clip.get("copies") == "per_cue" else "block"
        self._refresh_all()
        self.statusBar().showMessage(note + T("：下次发布生效（块内原地刷新，时间不变）"))

    def _reload_styles(self) -> None:
        current = self.document.style
        self.style_box.blockSignals(True)
        self.style_box.clear()
        for style_id in docmod.style_ids() or ["broadcast"]:
            self.style_box.addItem(self._style_label(style_id), style_id)
        index = self.style_box.findData(current)
        if index >= 0:
            self.style_box.setCurrentIndex(index)
        self.style_box.blockSignals(False)
        self._update_template_actions()
        self._reload_card_presets()

    def _reload_card_presets(self) -> None:
        if not hasattr(self, "card_preset_box"):
            return
        current = self.card_preset_box.currentData()
        self.card_preset_box.blockSignals(True)
        self.card_preset_box.clear()
        for entry in docmod.template_entries("card"):
            self.card_preset_box.addItem(entry["name"], entry["id"])
        if not self.card_preset_box.count():
            self.card_preset_box.addItem(T("（无卡片模板）"), "")
        index = self.card_preset_box.findData(current)
        self.card_preset_box.setCurrentIndex(index if index >= 0 else 0)
        self.card_preset_box.blockSignals(False)

    def _anchor_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.anchor = value
        self.dirty = True
        self.wave.set_document(self.document)

    def _block_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.block_max = value
        self.dirty = True

    def _gap_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.gap_frames = value
        self.dirty = True

    def _cue_len_changed(self, value: float) -> None:
        if self._loading:
            return
        seconds = max(0.5, min(10.0, float(value)))
        self.document.cue_default_seconds = seconds
        self.default_len = max(1, int(round(seconds * self.document.fps)))
        self.dirty = True
        self.statusBar().showMessage(T("新句默认时长 %.1f 秒（%d 帧）")
                                     % (seconds, self.default_len), 3000)

    def _chars_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.cue_max_chars = value
        self.dirty = True
        self.statusBar().showMessage(T("单句上限 %d 字；选中字幕后可按 Ctrl+Shift+D 重新断句") % value)

    def _lanes_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.lanes = value
        self.dirty = True

    def _slot_changed(self, _value: int = 0) -> None:
        if self._loading:
            return
        self.document.lane_slots = {
            "aux": self.slot_aux_spin.value(),
            "overlay": self.slot_overlay_spin.value(),
            "fullscreen": self.slot_fullscreen_spin.value(),
        }
        self.dirty = True
        self._update_slot_summary()
        self._refresh_conflict_tab()
        self.statusBar().showMessage(T("图文车道槽位已更新；发布时按顺序分配轨道"))

    def _reset_slot_defaults(self) -> None:
        """清空显式槽位，回到按车道数推导的默认值。"""
        self.document.lane_slots = {}
        slots = rundown.lane_slots(self.document)
        was_loading = self._loading
        self._loading = True
        try:
            self.slot_aux_spin.setValue(int(slots.get("aux") or 0))
            self.slot_overlay_spin.setValue(int(slots.get("overlay") or 0))
            self.slot_fullscreen_spin.setValue(int(slots.get("fullscreen") or 0))
        finally:
            self._loading = was_loading
        self.dirty = True
        self._update_slot_summary()
        self._refresh_conflict_tab()
        self.statusBar().showMessage(T("已恢复默认图文车道槽位（按车道数推导）"))

    def _update_slot_summary(self) -> None:
        if not hasattr(self, "slot_summary"):
            return
        labels = {"aux": T("辅助"), "overlay": T("叠加"), "fullscreen": T("全屏")}
        parts = []
        total = 0
        overflow = 0
        for row in rundown.lane_capacity(self.document):
            total += int(row["slots"])
            overflow += int(row["overflow"])
            text = T("%s 峰值 %d / 槽位 %d") % (
                labels.get(row["lane"], row["lane"]), row["peak"], row["slots"])
            if row["overflow"]:
                text += T("（溢出 %d）") % row["overflow"]
            parts.append(text)
        self.slot_summary.setText(
            "\n".join(parts + [T("共 %d 个槽位") % total]))
        self.slot_summary.setStyleSheet(
            theme.text_css("danger" if overflow else "muted"))

    def _latency_changed(self, value: int) -> None:
        if self._loading:
            return
        self.document.latency_ms = value
        self.player.set_latency(value)
        self.dirty = True

    def _markers_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.document.markers = bool(checked)
        self.dirty = True

    def _save_after_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.document.save_after = bool(checked)
        self.dirty = True

    def _punct_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.document.clean_punctuation = bool(checked)
        self.dirty = True
        self.statusBar().showMessage(T("上屏%s标点；下次发布生效（文档保留标点，SRT 导出仍带标点）")
                                     % (T("去") if checked else T("保留")))

    def _nameplate_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.document.nameplate = bool(checked)
        self.dirty = True
        self.statusBar().showMessage(T("人名条%s；下次发布时生成（需第二条视频轨）")
                                     % (T("开") if checked else T("关")))

    def check_host(self, auto: bool = False) -> bool:
        """轻对账：只比文档里已记录的标题，差异先列出来让用户选。"""
        if not getattr(self.kino, "connected", True):
            if not auto:
                QMessageBox.information(self, T("检查宿主改动"), T("请先连接 Kinoklip。"))
            return not auto
        try:
            diffs = publish.inspect_host(self.kino, self.document)
        except KinoError as error:
            self.statusBar().showMessage(T("检查宿主改动失败：%s") % error.message)
            return not auto
        if not diffs:
            if not auto:
                QMessageBox.information(self, T("检查宿主改动"),
                                        T("所涉标题与宿主一致。"))
            return True
        shown = diffs[:20]
        lines = [T("%s · %s：文档 %s；宿主 %s")
                 % (item["label"], item["field"], item["document"], item["host"])
                 for item in shown]
        if len(diffs) > len(shown):
            lines.append(T("… 还有 %d 处") % (len(diffs) - len(shown)))
        style_diffs = [item for item in diffs if item.get("readonly")]
        host_diffs = [item for item in diffs if not item.get("readonly")]
        box = QMessageBox(self)
        box.setWindowTitle(T("宿主与文档不一致"))
        box.setIcon(QMessageBox.Warning)
        box.setText(T("发现 %d 处差异，请选择以哪边为准。") % len(diffs))
        box.setInformativeText(
            T("以宿主为准将修改文档（块模式文本差异不套用）；以文档为准仅补写剪辑标记。")
            + T("样式差异不自动套用，可通过“按文档修宿主样式”写回。"))
        box.setDetailedText("\n".join(lines))
        doc_button = box.addButton(T("以文档为准"), QMessageBox.AcceptRole)
        host_button = box.addButton(T("以宿主为准"), QMessageBox.ActionRole)
        host_button.setEnabled(bool(host_diffs))
        style_button = None
        if style_diffs:
            style_button = box.addButton(T("按文档修宿主样式"), QMessageBox.ActionRole)
        cancel_button = box.addButton(T("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(doc_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is cancel_button:
            return False
        if clicked is style_button:
            try:
                fixed = publish.apply_style_to_host(self.kino, style_diffs)
            except KinoError as error:
                self.statusBar().showMessage(T("修正宿主样式失败：%s") % error.message)
                return False
            self.statusBar().showMessage(T("已按文档修正 %d 层的样式") % fixed)
        elif clicked is host_button:
            applied = publish.apply_host(self.document, diffs)
            self.dirty = True
            self._refresh_all()
            self.statusBar().showMessage(T("已按宿主更新 %d 处（块模式文本未改）") % applied)
        elif clicked is doc_button:
            fixed = publish.remark_titles(self.kino, self.document)
            if fixed:
                self.statusBar().showMessage(T("已按文档补写 %d 条剪辑标记") % fixed)
        return True

    def _rebuild_template_menu(self) -> None:
        """字幕模板与排布收进一个菜单，避免两个下拉常驻工具栏。"""
        menu = self.template_menu
        menu.clear()
        header = menu.addAction(T("字幕模板"))
        header.setEnabled(False)
        group = QActionGroup(menu)
        group.setExclusive(True)
        for style_id in docmod.style_ids() or ["broadcast"]:
            action = menu.addAction(self._style_label(style_id))
            action.setCheckable(True)
            action.setChecked(style_id == self.document.style)
            action.triggered.connect(
                lambda _checked=False, value=style_id: self._style_changed(value))
            group.addAction(action)
        menu.addSeparator()
        menu.addAction(T("编辑当前模板…"), self.edit_style)
        menu.addAction(T("模板库 / 标题设计器…"), self.open_library)
        menu.addSeparator()
        header = menu.addAction(T("字幕排布"))
        header.setEnabled(False)
        mode_group = QActionGroup(menu)
        mode_group.setExclusive(True)
        for label, value in ((T("块（一段一剪辑）"), "block"),
                             (T("逐条（一句一剪辑）"), "clips")):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.document.mode == value)
            action.triggered.connect(
                lambda _checked=False, mode=value: self._set_document_mode(mode))
            mode_group.addAction(action)

    def _set_document_mode(self, mode: str) -> None:
        index = self.mode_box.findData(mode)
        if index >= 0:
            self.mode_box.setCurrentIndex(index)

    def _rebuild_card_new_menu(self) -> None:
        menu = self.card_new_menu
        menu.clear()
        self._fill_card_template_menu(menu)

    def _fill_card_template_menu(self, menu: QMenu) -> None:
        entries = docmod.template_entries("card")
        if not entries:
            action = menu.addAction(T("（无卡片模板）"))
            action.setEnabled(False)
        for entry in entries:
            action = menu.addAction(entry["name"])
            action.setToolTip(T("以当前模板在当前帧新建卡片"))
            action.triggered.connect(
                lambda _checked=False, value=entry["id"]: self._new_card(value))
        menu.addSeparator()
        menu.addAction(T("模板库 / 标题设计器…"), self.open_library)

    def _rebuild_insert_type_menu(self) -> None:
        menu = self.insert_type_menu
        menu.clear()
        last_family = None
        for entry in docmod.insert_types():
            family = str(entry.get("family") or "")
            if last_family is not None and family != last_family:
                menu.addSeparator()
            last_family = family
            label = T(str(entry.get("label") or entry.get("id") or ""))
            action = menu.addAction(label)
            action.setToolTip(T("在当前位置新建：%s") % label)
            action.triggered.connect(
                lambda _checked=False, type_id=entry.get("id"):
                self.insert_type(str(type_id or "")))
        menu.addSeparator()
        template_menu = menu.addMenu(T("卡片模板"))
        self._fill_card_template_menu(template_menu)
        menu.addSeparator()
        menu.addAction(T("在当前帧新建字幕句"), self.new_cue_at_current)
        menu.addAction(T("粘贴文本…（Ctrl+Shift+V）"), self.paste_lines)
        menu.addAction(self.act_insert_snippet)

    def insert_type(self, type_id: str, frame: int | None = None,
                    lane: str = "") -> None:
        """按类型新建字幕/图文；frame=None 用播放头，否则用时间线落点。"""
        entry = next((item for item in docmod.insert_types()
                      if str(item.get("id") or "") == type_id), None)
        if entry is None:
            return
        self.player.pause()
        from_timeline = frame is not None
        frame = self._now_frames() if frame is None else max(0, int(frame))
        family = str(entry.get("family") or "")
        label = T(str(entry.get("label") or type_id))
        if family == "cue":
            self._snapshot()
            index = next((position for position, cue in enumerate(self.document.cues)
                          if cue.start > frame), len(self.document.cues))
            cue = docmod.Cue(uid=max([item.uid for item in self.document.cues] + [0]) + 1,
                             start=frame, end=frame, text="", style="", motion="fade",
                             kind=str(entry.get("kind") or ""),
                             content=str(entry.get("content") or ""))
            self.document.cues.insert(index, cue)
            self.dirty = True
            self._refresh_all()
            if from_timeline:
                self.current, self.current_card = index, -1
                self._rebuild_table()
                self.lane_timeline.set_selected("cue", index)
            else:
                self.set_lens("timing")
                self.select_cue(index)
                self.table.setFocus()
            self.statusBar().showMessage(
                T("已在当前位置新建%s（%s）")
                % (label, docmod.format_tc(frame, self.document.fps)))
        elif family == "card":
            template = str(entry.get("template") or "")
            target_lane = lane if lane in ("overlay", "fullscreen", "aux") else \
                str(entry.get("lane_class") or "")
            seconds = float(entry.get("duration") or 3)
            duration = max(1, int(round(self.document.fps * seconds)))
            before_filter = self.view_filter
            self.card_panel.kino = self.kino
            self.card_panel.current_frame = self._now_frames
            card_id = self.card_panel.add_card(
                template, target_lane, duration, before_add=self._snapshot,
                start_frame=frame if from_timeline else None)
            if card_id is not None:
                if from_timeline:
                    index = next((position for position, card in enumerate(self.document.cards)
                                  if int(card.id) == int(card_id)), -1)
                    self.current, self.current_card = -1, index
                    if self.view_filter != before_filter:
                        self._set_view_filter(before_filter)
                    else:
                        self._rebuild_table()
                    if index >= 0:
                        self.lane_timeline.set_selected("card", index)
                else:
                    self._focus_card(card_id)
                self.statusBar().showMessage(T("已在当前位置新建%s") % label)

    def _focus_card(self, card_id) -> None:
        """新建卡片后切到对应镜头并选中，避免“建完看不见”。"""
        if card_id is None:
            return
        index = next((position for position, card in enumerate(self.document.cards)
                      if int(card.id) == int(card_id)), -1)
        if index < 0:
            return
        lane = self.document.cards[index].lane_class or "overlay"
        self.set_lens("graphics" if lane == "fullscreen" else "bars")
        self._select_card(index)

    def _new_card(self, template_id: str) -> None:
        index = self.card_preset_box.findData(template_id)
        if index >= 0:
            self.card_preset_box.setCurrentIndex(index)
        self._focus_card(self.card_panel.add_card(template_id or ""))

    def _new_card_default(self, _checked: bool = False) -> None:
        self._focus_card(self.card_panel.add_card(self.card_preset_box.currentData() or ""))

    def set_lens(self, lens: str) -> None:
        """镜头是时间线之上的滤镜：只改强调、插入面板、底部默认页与发布默认值。"""
        lens = LENS_ALIASES.get(lens, lens)
        lens = lens if lens in LENS_ORDER else "timing"
        self.lens = lens
        if lens != "timing":
            self._cue_running = False
        if lens in ("graphics", "bars"):
            self._card_lens = lens
        self.workspace_mode = {"timing": "timing", "graphics": "graphics",
                               "bars": "graphics", "publish": "arrange"}[lens]
        action = getattr(self, "lens_actions", {}).get(lens)
        if action is not None and not action.isChecked():
            action.setChecked(True)
        self._update_task_buttons()
        if hasattr(self, "lane_timeline"):
            self.lane_timeline.set_emphasis(LENS_EMPHASIS[lens])
        if hasattr(self, "insert_palette"):
            self.insert_palette.set_filter(LENS_PALETTE[lens])
        self._set_view_filter(LENS_FILTER[lens])
        if hasattr(self, "template_button"):
            # 工具栏里的 QWidgetAction 必须一起隐藏，否则 QToolBar 会把控件重新显示。
            show_template = lens == "timing"
            show_more = lens in ("timing", "publish")
            self.template_action.setVisible(show_template)
            self.library_action.setVisible(show_template)
            self.card_new_action.setVisible(False)
            self.more_action.setVisible(show_more)
            self.check_action.setVisible(show_more)
            self.template_button.setVisible(show_template)
            self.library_button.setVisible(show_template)
            self.card_new_button.setVisible(False)
            self.more_button.setVisible(show_more)
            self.check_button.setVisible(show_more)
        if hasattr(self, "publish_scope_box"):
            self._set_publish_scope(LENS_PUBLISH[lens])
            if hasattr(self, "conflict_page"):
                self._refresh_conflict_tab()
        if hasattr(self, "bottom_tabs"):
            key = self._lens_bottom.get(lens, LENS_BOTTOM[lens])
            if not self.bottom_tabs.isHidden():
                self._select_bottom_tab(key)
                self._pending_bottom = None
            else:
                # 镜头只记住下次打开抽屉时的默认页，不静默改隐藏页签。
                self._pending_bottom = key
        self._update_publish_action()
        self.statusBar().showMessage("")

    def _update_task_buttons(self) -> None:
        if not hasattr(self, "task_buttons"):
            return
        self.task_buttons["timing"].setChecked(self.lens == "timing")
        self.task_buttons["cards"].setChecked(self.lens in ("graphics", "bars"))
        self.task_buttons["publish"].setChecked(self.lens == "publish")
        if hasattr(self, "card_task_button"):
            label = T("全屏图文") if self._card_lens == "graphics" else T("叠加条")
            self.card_task_button.setToolTip(T("卡片：%s（Alt+2 / Alt+3 切换）") % label)

    def set_workspace_mode(self, mode: str) -> None:
        """兼容旧调用：timing→打轴，graphics→图文，arrange→发布。"""
        self.set_lens({"timing": "timing", "graphics": "graphics",
                       "arrange": "publish"}.get(mode, "timing"))

    def _update_timeline_actions(self) -> None:
        if not hasattr(self, "act_takeover"):
            return
        count = len(getattr(self, "_external", []) or [])
        self.act_takeover.setText(T("从时间线接管…") + ("（%d）" % count if count else ""))
        if count:
            self.act_takeover.setToolTip(
                T("有 %d 条标题未接管") % count)
        else:
            self.act_takeover.setToolTip(
                T("获取时间线音频后，扫描画面轨以上未记录的标题，勾选后可接管为字幕句或图文卡"))

    def _set_publish_scope(self, key: str) -> None:
        if not hasattr(self, "publish_scope_box"):
            return
        index = self.publish_scope_box.findData(key)
        if index >= 0 and self.publish_scope_box.currentIndex() != index:
            self.publish_scope_box.blockSignals(True)
            self.publish_scope_box.setCurrentIndex(index)
            self.publish_scope_box.blockSignals(False)

    def _publish_scope_all(self) -> None:
        self._set_publish_scope("all")
        self.do_publish(False, "all")

    def _publish_scope_changed(self, _index: int = -1) -> None:
        self._update_publish_action()
        self._refresh_conflict_tab()

    def _update_publish_action(self) -> None:
        if not hasattr(self, "act_publish"):
            return
        scope = None
        if hasattr(self, "publish_scope_box"):
            scope = str(self.publish_scope_box.currentData() or "all")
        if scope is None:
            scope = "all" if self.lens == "publish" else (
                "card" if self.lens in ("graphics", "bars") else "subtitle")
        if scope == "subtitle":
            count = sum(1 for cue in self.document.cues
                        if cue.duration() > 0 and cue.text.strip())
            self.act_publish.setText(T("发布字幕（%d）") % count)
            self.act_publish.setToolTip(T("仅发布字幕"))
        elif scope == "card":
            count = len(self.document.timed_cards())
            self.act_publish.setText(T("发布卡片（%d）") % count)
            self.act_publish.setToolTip(T("仅发布图文卡与条"))
        else:
            self.act_publish.setText(T("发布全部"))
            self.act_publish.setToolTip(T("发布字幕与图文卡"))
        self._update_context_strip()

    def _conflict_text(self, issues, title: str = "") -> str:
        lines = [title] if title else []
        for issue in issues[:8]:
            lines.append(T("%s 与 %s：%s–%s") % (
                issue.first.title, issue.second.title,
                docmod.format_tc(issue.start, self.document.fps),
                docmod.format_tc(issue.end, self.document.fps)))
        if len(issues) > 8:
            lines.append(T("还有 %d 条…") % (len(issues) - 8))
        return "\n".join(lines)

    def _segment_text(self, problems) -> str:
        lines = []
        for problem in problems[:8]:
            lines.append(T("%s 与 %s：%s–%s") % (
                problem.first.name or T("未命名"),
                problem.second.name or T("未命名"),
                docmod.format_tc(problem.first.start, self.document.fps),
                docmod.format_tc(problem.first.end, self.document.fps)))
        if len(problems) > 8:
            lines.append(T("还有 %d 条…") % (len(problems) - 8))
        return "\n".join(lines)

    def do_publish(self, rebuild: bool = False, scope: str | None = None,
                   segment: int | None = None) -> None:
        self.document.ensure_defaults(self.document.style)
        if scope is None:
            if hasattr(self, "publish_scope_box"):
                scope = str(self.publish_scope_box.currentData() or "all")
            elif self.lens == "publish":
                scope = {"cue": "subtitle", "card": "card"}.get(self.view_filter, "all")
            elif self.lens in ("graphics", "bars"):
                scope = "card"
            else:
                scope = "subtitle"
        if not self._connect():
            return
        if hostctx.is_live(self.host_ctx or {}) and self.document.host:
            identity = self._fresh_host_identity()
            if identity and projectbind.mismatch(self.document.host,
                                                identity.get("binding") or {}):
                QMessageBox.warning(
                    self, T("宿主工程不一致"),
                    T("当前字幕文档属于「%s」，宿主当前为「%s」。\n\n发布已取消；请新建字幕文档或打开匹配的字幕文档。")
                    % (self._host_binding_label(self.document.host),
                       self._host_binding_label(identity.get("binding") or {})))
                self.statusBar().showMessage(
                    T("发布已取消：字幕文档与宿主工程/时间线不一致"), 4000)
                return
        context = self.host_ctx or {}
        if hostctx.is_live(context) and context.get("unsaved"):
            answer = QMessageBox.question(
                self, T("工程尚未保存"),
                T("Kinoklip 工程尚未保存。发布内容将写入宿主，但未保存的更改在关闭后不会保留。\n\n建议先保存工程。是否继续发布？"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        if self.host_fps and abs(self.host_fps - self.document.fps) > 1e-6:
            # 帧命令以工程帧率为单位；文档来自旧工程/导入时可能不一致。
            # 此时直接发会把 25fps 的句子按 50fps 播，长度差一倍。
            if not self._adopt_fps(self.host_fps):
                QMessageBox.warning(
                    self, T("帧率不一致"),
                    T("工程与文档帧率不一致，发布已取消。请先换算文档帧率或新建文档。"))
                return
        if not self.check_host(auto=True):
            return
        if scope in ("all", "subtitle"):
            segment_problems = rundown.segment_issues(self.document)
            if segment is not None:
                segment_problems = [
                    problem for problem in segment_problems
                    if (problem.first is not None and int(problem.first.id) == int(segment))
                    or (problem.second is not None and int(problem.second.id) == int(segment))]
            if segment_problems:
                self.open_rundown()
                QMessageBox.critical(self, T("段落重叠"),
                                     T("段落范围重叠，发布已停止：") + "\n"
                                     + self._segment_text(segment_problems))
                return
        issues = rundown.preflight(self.document, scope=scope, segment_id=segment)
        errors = [issue for issue in issues if issue.level == "error"]
        warnings = [issue for issue in issues if issue.level == "warning"]
        if errors:
            self.open_rundown()
            QMessageBox.critical(self, T("节目单冲突"),
                                 self._conflict_text(errors, T("发布已停止：")))
            return
        if warnings:
            answer = QMessageBox.question(
                self, T("节目单覆盖提示"),
                self._conflict_text(warnings, T("继续发布会覆盖以下内容：")) + "\n\n"
                + T("此操作仅覆盖画面，不删除字幕。是否继续发布？"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            self._snapshot()
            for issue in warnings:
                if issue.reason != "covers":
                    continue
                for entry in (issue.first, issue.second):
                    if entry.kind != "card":
                        continue
                    card = self.document.card_by_id(int(entry.refs[0]))
                    if card is not None:
                        card.conflict = "replace"
            self.dirty = True
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def progress(index: int, total: int) -> None:
            self.statusBar().showMessage(T("发布中 %d/%d") % (index, total))
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

        try:
            report = publish.publish(self.kino, self.document, self.mode_box.currentData(),
                                     progress=progress, rebuild=rebuild, scope=scope,
                                     segment=segment)
        except KinoError as error:
            partial = getattr(error, "report", None)
            detail = partial.summary() if partial is not None else ""
            QMessageBox.critical(
                self, T("发布中止"),
                T("%s\n\n%s\n已完成的命令保留在工程里。")
                % (error.message, (T("本次已做：") + detail + "\n") if detail else ""))
            self.save_document()
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.save_document()
        self._refresh_all()
        message = (T("按宿主样式重建完成：%s") if rebuild else T("发布完成：%s")) % report.summary()
        if report.notes:
            message += "\n" + "\n".join(report.notes)
            QMessageBox.information(self, T("发布完成"), message)
        else:
            self.statusBar().showMessage(message)

    def follow_block(self) -> None:
        """把「整体偏移」同步为已发布块现在的位置（拖过块之后用，避免重发时跳回去）。"""
        cues = [cue for cue in self.document.cues if cue.block > 0 and cue.clip > 0]
        if not cues:
            self.statusBar().showMessage(T("尚无已发布块"))
            return
        if not self._connect(quiet=True):
            return
        first = min(cues, key=lambda cue: cue.start)
        try:
            clips = {int(item.get("id") or 0): item for item in self.kino.clip_list()}
        except KinoError as error:
            QMessageBox.critical(self, T("读不到工程"), error.message)
            return
        clip = clips.get(first.clip)
        if not clip:
            self.statusBar().showMessage(T("第一个块已经不在时间线上了"))
            return
        anchor = int(clip.get("start") or 0) - int(first.start)
        self.anchor_spin.setValue(anchor)
        self.statusBar().showMessage(T("整体偏移已设为 %+d 帧（以第一个块为准）") % anchor)

    def run_checkup(self) -> None:
        samples = self.wave.samples
        if samples is None or len(samples) == 0:
            QMessageBox.information(self, T("对帧体检"),
                                    T("需先执行「获取时间轴声音」；体检基于时间线合成音频。"))
            return
        cues = [cue for cue in self.document.cues if cue.duration() > 0 and cue.text.strip()]
        if not cues:
            QMessageBox.information(self, T("对帧体检"), T("尚无已打轴的字幕句。"))
            return
        report = checkup.check(cues, self.document.fps, samples, self.wave.rate)
        text = report.text(self.document.fps)
        path = os.path.join(paths.ensure(paths.cache_dir()), "check.txt")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            text += T("\n（已写入 %s）") % path
        except OSError:
            pass
        QMessageBox.information(self, T("对帧体检"), text)
        self.statusBar().showMessage(report.text(self.document.fps).splitlines()[1]
                                     if len(report.text(self.document.fps).splitlines()) > 1
                                     else T("体检完成"))

    def snap(self, all_cues: bool) -> None:
        """把入点吸到语音段起点（结尾跟着平移，时长不变）。"""
        samples = self.wave.samples
        if samples is None or len(samples) == 0:
            QMessageBox.information(self, T("吸附"), T("需先执行「获取时间轴声音」；吸附基于时间线合成音频。"))
            return
        if all_cues:
            targets = [cue for cue in self.document.cues if cue.duration() > 0]
        else:
            cue = self._cue()
            if cue is None or cue.duration() <= 0:
                self.statusBar().showMessage(T("请先选中一句已打轴的字幕"))
                return
            targets = [cue]
        if not targets:
            self.statusBar().showMessage(T("尚无已打轴的字幕句"))
            return
        self._snapshot()
        report = checkup.snap(targets, self.document.fps, samples, self.wave.rate,
                              lead_frames=self.document.snap_lead,
                              window_s=self.document.snap_window_ms / 1000.0)
        if report.error or report.moved == 0:
            if self._undo:
                self._undo.pop()
            self.statusBar().showMessage(report.text(self.document.fps).splitlines()[0])
            return
        self.dirty = True
        self._refresh_all()
        self.statusBar().showMessage(report.text(self.document.fps).replace("\n", " ｜ "))

    def export_srt(self) -> None:
        base = self.document.path[:-len(".titlefx.json")] if self.document.path.endswith(
            ".titlefx.json") else (self.document.path or docmod.default_doc_path(self.document.media))
        path, _ = QFileDialog.getSaveFileName(self, T("导出 SRT"), base + ".srt",
                                              "SubRip (*.srt)")
        if not path:
            return
        try:
            self.document.write_srt(path)
        except OSError as error:
            QMessageBox.critical(self, T("导出失败"), "%s" % error)
            return
        self.statusBar().showMessage(T("已导出 %s") % path)

    # ------------------------------------------------------------------ 键盘
    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Resize and hasattr(self, "table") \
                and obj is self.table.viewport():
            self._place_empty_hint()
            return super().eventFilter(obj, event)
        if event.type() != QEvent.KeyPress:
            return super().eventFilter(obj, event)
        # 只处理“主窗口自己”的按键：对话框、输入框、表格、画布都不抢。
        if not self.isActiveWindow():
            return super().eventFilter(obj, event)
        if QApplication.activeModalWidget() not in (None, self):
            return super().eventFilter(obj, event)
        focus = QApplication.focusWidget()
        allowed = (self, self.table, self.table.viewport(), self.wave, self.preview)
        if focus is not None and focus not in allowed:
            return super().eventFilter(obj, event)
        keys = event.key()
        mods = event.modifiers()
        if keys == Qt.Key_Escape and mods == Qt.NoModifier:
            if hasattr(self, "inspector_panel") and not self.inspector_panel.isHidden() \
                    and not self.act_inspector_pin.isChecked():
                self._hide_inspector_by_user()
                return True
        if keys == Qt.Key_Space:
            self.toggle_play()
            return True
        if keys == Qt.Key_F2 and mods == Qt.NoModifier:
            self.edit_current_text()
            return True
        if keys == Qt.Key_I and mods == Qt.NoModifier:
            self.tap_in()
            return True
        if keys == Qt.Key_O and mods == Qt.NoModifier:
            self.tap_out()
            return True
        if keys in (Qt.Key_Return, Qt.Key_Enter):
            if mods == Qt.ShiftModifier:
                self.close_and_hold()
                return True
            if mods == Qt.NoModifier:
                self.step()
                return True
        if keys == Qt.Key_N and mods == Qt.ControlModifier:
            self._gap_hold = False
            self.add_cue()
            self.statusBar().showMessage(T("已在当前帧新建字幕句"))
            return True
        if keys == Qt.Key_R and mods == Qt.NoModifier:
            self.retime()
            return True
        if keys == Qt.Key_Z and mods == Qt.NoModifier:
            self._seeked(0.0)
            return True
        if keys == Qt.Key_F and mods == Qt.NoModifier:
            self.zoom_to_selection()
            return True
        if keys in (Qt.Key_Left, Qt.Key_Right) and mods == Qt.AltModifier:
            self.skip_to_sync(1 if keys == Qt.Key_Right else -1)
            return True
        if keys == Qt.Key_Left:
            self.nudge(-int(self.document.fps) if mods == Qt.ShiftModifier else -1)
            return True
        if keys == Qt.Key_Right:
            self.nudge(int(self.document.fps) if mods == Qt.ShiftModifier else 1)
            return True
        if keys == Qt.Key_Delete:
            if self.current_card >= 0:
                self.card_panel.remove_card()
            else:
                self.delete_cue()
            return True
        if keys == Qt.Key_P and mods == Qt.NoModifier:
            self.play_cue()
            return True
        if keys == Qt.Key_P and mods == Qt.ShiftModifier:
            self.play_cue(long_preroll=True)
            return True
        if keys == Qt.Key_J and mods == Qt.ControlModifier:
            self.merge_next()
            return True
        if keys == Qt.Key_V and mods == (Qt.ControlModifier | Qt.ShiftModifier):
            self.paste_lines()
            return True
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:
        if not self._confirm_discard():
            event.ignore()
            return
        self.player.stop()
        self.previewer.stop()
        self.kino.close()
        super().closeEvent(event)


def main() -> int:
    i18n.set_language(settings.load().get("ui_language"))
    app = QApplication(sys.argv)
    app.setApplicationName("keytitler-timing")
    theme.apply(app, settings.load().get(theme.SETTING_KEY))
    i18n.install(app)
    window = MainWindow()
    window.show()
    i18n.translate_widget_tree(window)
    return app.exec()
