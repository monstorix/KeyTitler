# SPDX-License-Identifier: GPL-3.0-or-later
"""编排工作台的横向车道时间线（Phase 4c）。

只负责渲染、选中与定位；拖拽/改时长/跨车道留给后续迭代。
数据仍来自 `rundown.items()`，不新增持久化清单。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from . import rundown
from .i18n import T

LANE_ROWS = (
    ("subtitle", T("字幕")),
    ("overlay", T("叠加")),
    ("fullscreen", T("全屏")),
    ("aux", T("辅助")),
)
LANE_INDEX = {lane: index for index, (lane, _label) in enumerate(LANE_ROWS)}

BG = QColor("#151922")
LANE_BG = QColor("#1a1f2b")
LANE_ALT = QColor("#171b25")
GRID = QColor("#2b3140")
TEXT = QColor("#e6e9ef")
MUTED = QColor("#8a94a6")
BLOCK = QColor("#2a3140")
BLOCK_PUB = QColor("#26362d")
BLOCK_PLACE = QColor("#1f242e")
BLOCK_SUPP = QColor("#2e2a22")
BORDER = QColor("#3a4150")
BORDER_PUB = QColor("#4f8a5f")
DANGER = QColor("#ff7b72")
WARNING = QColor("#ffb86b")
BRAND = QColor("#5cf5a8")
SEG_BG = QColor("#232a38")
SEG_CURRENT = QColor("#2f3b2f")


class LaneTimeline(QWidget):
    """四车道时间线：标尺、段落带、条目块、播放头与选中同步。"""

    selected = Signal(str, int)      # cue/card, 文档下标
    activated = Signal(str, int)     # 双击：定位并进入编辑
    seeked = Signal(int)             # 帧

    HEADER_W = 56
    SEG_H = 22
    RULER_H = 22
    MIN_SPAN = 25

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document = None
        self.items: list = []
        self.segments: list = []
        self.issues: list = []
        self.suppressed = {"cues": set(), "cards": set()}
        self._cue_by_uid = {}
        self._card_by_id = {}
        self._error_keys = set()
        self._warning_keys = set()
        self.total = 1
        self.fps = 25.0
        self.playhead = 0
        self.selected_key = None
        self.view_start = 0.0
        self.view_span = 0.0
        self._hover = None
        self.setMinimumHeight(180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # ------------------------------------------------------------------ 数据
    def set_document(self, document) -> None:
        if document is not self.document:
            self.view_start, self.view_span = 0.0, 0.0
        self.document = document
        self.refresh()

    def refresh(self) -> None:
        if self.document is None:
            self.items, self.segments, self.total = [], [], 1
            self.update()
            return
        self.fps = max(float(self.document.fps or 25.0), 1e-6)
        self.items = rundown.items(self.document)
        self.segments = rundown.effective_segments(self.document)
        self.issues = rundown.preflight(self.document)
        self.suppressed = rundown.suppression_map(self.document)
        self._cue_by_uid = {int(cue.uid): cue for cue in self.document.cues}
        self._card_by_id = {int(card.id): card for card in self.document.cards}
        end = 0
        for item in self.items:
            end = max(end, int(item.end))
        for segment in self.segments:
            end = max(end, int(segment.end))
        self.total = max(1, end)
        self._error_keys, self._warning_keys = set(), set()
        for issue in self.issues:
            bucket = self._error_keys if issue.level == "error" else self._warning_keys
            bucket.add(self._key(issue.first))
            bucket.add(self._key(issue.second))
        self.update()

    @staticmethod
    def _key(item) -> tuple:
        return item.kind, tuple(int(value) for value in item.refs)

    def set_playhead(self, frame: int) -> None:
        frame = max(0, int(frame))
        if frame == self.playhead:
            return
        self.playhead = frame
        if self.view_span > 0 and self.total > 0:
            left, span = self._left(), self._span()
            if frame < left or frame > left + span:
                self.view_start = max(0.0, frame - span * 0.2)
        self.update()

    def set_selected(self, kind: str, index: int) -> None:
        self.selected_key = self._key_for(kind, index)
        self.update()

    def clear_selected(self) -> None:
        self.selected_key = None
        self.update()

    def _key_for(self, kind: str, index: int):
        if self.document is None:
            return None
        if kind == "cue" and 0 <= index < len(self.document.cues):
            uid = int(self.document.cues[index].uid)
            for item in self.items:
                if item.kind == "cue_run" and uid in item.refs:
                    return self._key(item)
        if kind == "card" and 0 <= index < len(self.document.cards):
            card_id = int(self.document.cards[index].id)
            for item in self.items:
                if item.kind == "card" and card_id in item.refs:
                    return self._key(item)
        return None

    def _object_of(self, item) -> tuple:
        if item.kind == "card":
            card = self._card_by_id.get(int(item.refs[0]))
            if card is None:
                return "", -1
            return "card", self.document.cards.index(card)
        uid = int(item.refs[0]) if item.refs else 0
        for index, cue in enumerate(self.document.cues):
            if int(cue.uid) == uid:
                return "cue", index
        return "", -1

    # ------------------------------------------------------------------ 坐标
    def _span(self) -> float:
        if self.total <= 0:
            return 1.0
        if self.view_span <= 0:
            return float(self.total)
        return max(min(self.MIN_SPAN, self.total), min(float(self.view_span), self.total))

    def _left(self) -> float:
        return max(0.0, min(float(self.view_start), max(0.0, self.total - self._span())))

    def _width(self) -> float:
        return max(1.0, self.width() - self.HEADER_W - 6)

    def _x(self, frame: float, left: float | None = None,
           span: float | None = None) -> float:
        left = self._left() if left is None else left
        span = self._span() if span is None else span
        return self.HEADER_W + (float(frame) - left) / span * self._width()

    def _frame_at(self, x: float) -> float:
        return self._left() + (x - self.HEADER_W) / self._width() * self._span()

    def _lane_height(self) -> int:
        top = self.SEG_H + self.RULER_H
        # 车道保持紧凑；多出来的高度留给后续的检查器/详情区。
        return max(26, min(44, (self.height() - top - 4) // 4))

    def _item_rect(self, item) -> QRectF:
        row = LANE_INDEX.get(item.lane_class, 0)
        lane_h = self._lane_height()
        y = self.SEG_H + self.RULER_H + row * lane_h + 3
        x1 = self._x(item.start)
        x2 = self._x(max(item.end, item.start + 1))
        return QRectF(x1, y, max(3.0, x2 - x1), lane_h - 6)

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), BG)
        left, span = self._left(), self._span()
        self._paint_segments(painter, left, span)
        self._paint_ruler(painter, left, span)

        lane_h = self._lane_height()
        lane_top = self.SEG_H + self.RULER_H
        painter.setFont(self._font(9))
        for row, (_lane, label) in enumerate(LANE_ROWS):
            y = lane_top + row * lane_h
            painter.fillRect(QRectF(0, y, self.width(), lane_h),
                             LANE_ALT if row % 2 else LANE_BG)
            painter.setPen(QPen(GRID, 1))
            painter.drawLine(QPointF(0, y + lane_h), QPointF(self.width(), y + lane_h))
            painter.setPen(MUTED)
            painter.drawText(QRectF(6, y, self.HEADER_W - 8, lane_h),
                             Qt.AlignVCenter | Qt.AlignLeft, label)

        for item in self.items:
            rect = self._item_rect(item)
            if rect.right() < self.HEADER_W or rect.left() > self.width():
                continue
            rect.setLeft(max(rect.left(), self.HEADER_W + 1))
            rect.setRight(min(rect.right(), self.width() - 2))
            if rect.width() < 1:
                continue
            self._paint_item(painter, item, rect)

        px = self._x(self.playhead, left, span)
        if self.HEADER_W <= px <= self.width():
            painter.setPen(QPen(WARNING, 1))
            painter.drawLine(QPointF(px, self.SEG_H), QPointF(px, self.height() - 2))
        painter.end()

    def _paint_segments(self, painter: QPainter, left: float, span: float) -> None:
        painter.setFont(self._font(8))
        for segment in self.segments:
            x1 = self._x(segment.start, left, span)
            x2 = self._x(segment.end, left, span)
            if x2 < self.HEADER_W:
                continue
            x1 = max(x1, self.HEADER_W)
            rect = QRectF(x1, 2, max(2.0, x2 - x1), self.SEG_H - 4)
            current = segment.start <= self.playhead < segment.end
            painter.setBrush(QBrush(SEG_CURRENT if current else SEG_BG))
            painter.setPen(QPen(BORDER_PUB if current else GRID, 1))
            painter.drawRoundedRect(rect, 4, 4)
            name = segment.name or (T("全片") if not self.document.segments else T("未命名"))
            label = T("段落 %02d  %s") % (segment.id, name)
            text = QFontMetrics(painter.font()).elidedText(
                label, Qt.ElideRight, max(8, int(rect.width()) - 10))
            painter.setPen(TEXT if current else MUTED)
            painter.drawText(rect.adjusted(6, 0, -4, 0),
                             Qt.AlignVCenter | Qt.AlignLeft, text)

    def _paint_ruler(self, painter: QPainter, left: float, span: float) -> None:
        y = self.SEG_H
        painter.setPen(QPen(GRID, 1))
        painter.drawLine(QPointF(self.HEADER_W, y + self.RULER_H),
                         QPointF(self.width(), y + self.RULER_H))
        step = self._tick_step(span)
        start = int(left / self.fps)
        end = int((left + span) / self.fps)
        first = (start // step) * step
        painter.setFont(self._font(8))
        for second in range(first, end + step, step):
            frame = int(round(second * self.fps))
            x = self._x(frame, left, span)
            if x < self.HEADER_W:
                continue
            painter.setPen(QPen(GRID, 1))
            painter.drawLine(QPointF(x, y + 5), QPointF(x, y + self.RULER_H))
            painter.setPen(MUTED)
            painter.drawText(QRectF(x + 3, y, 64, self.RULER_H),
                             Qt.AlignVCenter | Qt.AlignLeft, self._tc(second))

    def _paint_item(self, painter: QPainter, item, rect: QRectF) -> None:
        key = self._key(item)
        selected = key == self.selected_key
        error = key in self._error_keys
        warning = key in self._warning_keys
        suppressed = self._is_suppressed(item)
        placeholder = bool(item.placeholder)
        published = self._is_published(item)
        if placeholder:
            fill, border = BLOCK_PLACE, BORDER
        elif suppressed:
            fill, border = BLOCK_SUPP, WARNING
        elif error:
            fill, border = BLOCK, DANGER
        elif warning:
            fill, border = BLOCK, WARNING
        elif published:
            fill, border = BLOCK_PUB, BORDER_PUB
        else:
            fill, border = BLOCK, BORDER
        pen = QPen(BRAND if selected else border, 2 if selected else 1)
        if placeholder or suppressed:
            pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 4, 4)
        if rect.width() <= 22:
            return
        label = item.title or (T("待打轴") if placeholder else "")
        if item.kind == "card":
            card = self._card_by_id.get(int(item.refs[0]))
            values = [str(value).strip() for value in ((card.fields or {}).values()
                                                       if card is not None else [])
                      if str(value).strip()]
            if values:
                label = values[0]
        painter.setFont(self._font(8))
        text = QFontMetrics(painter.font()).elidedText(
            label, Qt.ElideRight, max(6, int(rect.width()) - 8))
        painter.setPen(MUTED if (suppressed or placeholder) else TEXT)
        painter.drawText(rect.adjusted(4, 0, -4, 0),
                         Qt.AlignVCenter | Qt.AlignLeft, text)

    def _is_suppressed(self, item) -> bool:
        if item.kind == "card":
            return int(item.refs[0]) in self.suppressed["cards"]
        return bool(item.refs) and all(
            int(uid) in self.suppressed["cues"] for uid in item.refs)

    def _is_published(self, item) -> bool:
        if item.kind == "card":
            card = self._card_by_id.get(int(item.refs[0]))
            return bool(card is not None and (card.clip_ids or card.sig))
        cue_ids = [int(uid) for uid in item.refs]
        cues = [self._cue_by_uid.get(uid) for uid in cue_ids]
        return bool(cues) and all(
            cue is not None and (cue.clip > 0 or cue.layer > 0) for cue in cues)

    def _font(self, size: int) -> QFont:
        font = QFont(self.font())
        font.setPointSize(size)
        return font

    def _tick_step(self, span: float) -> int:
        seconds = max(1.0, span / self.fps)
        for step in (1, 2, 5, 10, 15, 30, 60, 120, 300):
            if seconds / step <= 8:
                return step
        return 600

    def _tc(self, second: int) -> str:
        second = max(0, int(second))
        if second >= 3600:
            return "%d:%02d:%02d" % (second // 3600, (second // 60) % 60, second % 60)
        return "%02d:%02d" % (second // 60, second % 60)

    # ------------------------------------------------------------------ 交互
    def _item_at(self, position):
        row = int((position.y() - self.SEG_H - self.RULER_H) // self._lane_height())
        if not 0 <= row < len(LANE_ROWS):
            return None
        lane = LANE_ROWS[row][0]
        found = None
        for item in self.items:
            if item.lane_class != lane:
                continue
            rect = self._item_rect(item)
            if rect.left() <= position.x() <= max(rect.left() + 3, rect.right()):
                found = item
        return found

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        position = event.position()
        if position.y() < self.SEG_H:
            segment = self._segment_at(position.x())
            if segment is not None:
                self.seeked.emit(int(segment.start))
            return
        if position.y() < self.SEG_H + self.RULER_H:
            self.seeked.emit(int(self._frame_at(position.x())))
            return
        item = self._item_at(position)
        if item is not None:
            kind, index = self._object_of(item)
            if kind and index >= 0:
                self.set_selected(kind, index)
                self.selected.emit(kind, index)
            return
        self.seeked.emit(int(self._frame_at(position.x())))

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        item = self._item_at(event.position())
        if item is None:
            self.reset_view()
            return
        kind, index = self._object_of(item)
        if kind and index >= 0:
            self.activated.emit(kind, index)

    def mouseMoveEvent(self, event) -> None:
        item = self._item_at(event.position())
        self.setCursor(Qt.PointingHandCursor if item is not None else Qt.ArrowCursor)
        if item is not self._hover:
            self._hover = item
            if item is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    "%s\n%s – %s" % (item.title,
                                     self._tc_frame(item.start),
                                     self._tc_frame(item.end)),
                    self)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.setCursor(Qt.ArrowCursor)
        QToolTip.hideText()
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:
        if self.total <= 0:
            return
        delta = event.angleDelta().y()
        if not delta:
            return
        span, left = self._span(), self._left()
        if event.modifiers() & Qt.ShiftModifier:
            step = span * (0.15 if delta > 0 else -0.15)
            self.set_view(left + step, span)
        else:
            anchor = self._frame_at(event.position().x())
            factor = 0.8 if delta > 0 else 1.25
            new_span = max(min(self.MIN_SPAN, self.total),
                           min(span * factor, float(self.total)))
            start = anchor - (anchor - left) * (new_span / span)
            self.set_view(start, new_span)
        event.accept()

    def _segment_at(self, x: float):
        for segment in self.segments:
            if self._x(segment.start) <= x <= self._x(segment.end):
                return segment
        return None

    def set_view(self, start: float, span: float) -> None:
        if self.total <= 0:
            self.view_start, self.view_span = 0.0, 0.0
        else:
            span = max(min(self.MIN_SPAN, self.total),
                       min(float(span), float(self.total)))
            start = max(0.0, min(float(start), self.total - span))
            self.view_start, self.view_span = start, span
        self.update()

    def reset_view(self) -> None:
        self.view_start, self.view_span = 0.0, 0.0
        self.update()

    def _tc_frame(self, frame: int) -> str:
        return self._tc(int(round(max(0, int(frame)) / self.fps)))
