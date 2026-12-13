# SPDX-License-Identifier: GPL-3.0-or-later
"""编排工作台的横向车道时间线（Phase 4c）。

只负责渲染、选中与定位；拖拽/改时长/跨车道留给后续迭代。
数据仍来自 `rundown.items()`，不新增持久化清单。
"""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem,
                               QToolTip, QWidget)

from . import rundown
from .i18n import T

MIME_INSERT = "application/x-titlefx-insert"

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


class InsertPalette(QListWidget):
    """编排页左侧的类型面板；拖到时间线即在落点新建。

    镜头只过滤这里显示的类型，不改变“+ 新建”菜单与数据模型。
    """

    def __init__(self, entries, parent=None):
        super().__init__(parent)
        self.entries = list(entries or [])
        self.groups: tuple = ()
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self._populate()

    @staticmethod
    def group_of(entry) -> str:
        """cue=字幕；bar=叠加条；graphic=全屏图文。"""
        family = str(entry.get("family") or "")
        if family == "cue":
            return "cue"
        template = str(entry.get("template") or "")
        if template in ("lower_third", "news_bar", "nameplate"):
            return "bar"
        if template in ("announcement", "credits", "pages"):
            return "graphic"
        lane = str(entry.get("lane_class") or "")
        return "bar" if lane in ("overlay", "aux") else "graphic"

    def set_filter(self, groups=None) -> None:
        groups = tuple(groups or ())
        if groups == self.groups:
            return
        self.groups = groups
        self._populate()

    def _populate(self) -> None:
        self.clear()
        last_group = None
        for entry in self.entries:
            group = self.group_of(entry)
            if self.groups and group not in self.groups:
                continue
            label = T(str(entry.get("label") or entry.get("id") or ""))
            if last_group is not None and group != last_group:
                separator = QListWidgetItem("—")
                separator.setFlags(Qt.NoItemFlags)
                self.addItem(separator)
            last_group = group
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, str(entry.get("id") or ""))
            item.setToolTip(T("拖到时间线落点新建：%s") % label)
            self.addItem(item)

    def mimeData(self, items) -> QMimeData:
        data = QMimeData()
        if items:
            value = str(items[0].data(Qt.UserRole) or "")
            data.setData(MIME_INSERT, value.encode("utf-8"))
        return data


class LaneTimeline(QWidget):
    """四车道时间线：标尺、段落带、条目块、播放头与选中同步。"""

    selected = Signal(str, int)      # cue/card, 文档下标
    activated = Signal(str, int)     # 双击：定位并进入编辑
    seeked = Signal(int)             # 帧
    edited = Signal(object, int, int, str, bool)   # item, start, end, lane, ripple
    insertRequested = Signal(str, int, str)        # type_id, frame, lane
    viewChanged = Signal(float, float)             # 视窗起点/跨度（帧）

    HEADER_W = 56
    SEG_H = 22
    RULER_H = 22
    MIN_SPAN = 25
    HIT_PAD = 5.0        # 命中区左右外扩：微小块也抓得住
    EDGE_PX = 6.0        # 块够宽时，边缘多少像素内算改时长
    TINY_W = 18.0        # 窄于这个宽度的块改用左右半区判入/出点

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
        self.media_frames = 0
        self.fps = 25.0
        self.playhead = 0
        self.selected_key = None
        self.view_start = 0.0
        self.view_span = 0.0
        self._hover = None
        self._drag = None
        self._preview = None
        self._snap_line = None
        self.snap_points: list = []
        self.ripple = False
        self.emphasis: tuple = ()
        self.setMinimumHeight(180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)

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
        self.total = max(1, end, int(self.media_frames))
        self._error_keys, self._warning_keys = set(), set()
        for issue in self.issues:
            bucket = self._error_keys if issue.level == "error" else self._warning_keys
            bucket.add(self._key(issue.first))
            bucket.add(self._key(issue.second))
        self.update()

    @staticmethod
    def _key(item) -> tuple:
        return item.kind, tuple(int(value) for value in item.refs)

    def set_media_duration(self, seconds: float) -> None:
        """让时间线覆盖整段媒体，打轴时波形与车道共用同一时间轴。"""
        fps = max(float(getattr(self.document, "fps", 25.0) or 25.0), 1e-6)
        frames = max(0, int(round(max(0.0, float(seconds or 0.0)) * fps)))
        if frames == self.media_frames:
            return
        self.media_frames = frames
        self.refresh()

    def set_playhead(self, frame: int) -> None:
        frame = max(0, int(frame))
        if frame == self.playhead:
            return
        self.playhead = frame
        if self.view_span > 0 and self.total > 0:
            left, span = self._left(), self._span()
            if frame < left or frame > left + span:
                self.view_start = max(0.0, frame - span * 0.2)
                self.viewChanged.emit(self._left(), self._span())
        self.update()

    def set_selected(self, kind: str, index: int) -> None:
        self.selected_key = self._key_for(kind, index)
        self.update()

    def clear_selected(self) -> None:
        self.selected_key = None
        self.update()

    def set_ripple(self, enabled: bool) -> None:
        self.ripple = bool(enabled)

    def set_emphasis(self, lanes=None) -> None:
        """镜头强调：空表示全部正常；其余车道淡化但不隐藏。"""
        self.emphasis = tuple(lanes or ())
        self.update()

    def _lane_active(self, lane: str) -> bool:
        return not self.emphasis or lane in self.emphasis

    def set_snap_points(self, times) -> None:
        """语音段起点（秒），由主界面从波形同步过来。"""
        self.snap_points = [max(0.0, float(value)) for value in times or []]

    def _snap_candidates(self, exclude=None) -> set:
        exclude = set(exclude or ())
        frames = {0, int(self.playhead)}
        if self.document is not None:
            for cue in self.document.cues:
                key = ("cue", int(cue.uid))
                if key in exclude:
                    continue
                frames.add(int(cue.start))
                frames.add(int(cue.end))
            for card in self.document.cards:
                key = ("card", int(card.id))
                if key in exclude:
                    continue
                frames.add(int(card.start))
                frames.add(int(card.end))
        for segment in self.segments:
            frames.add(int(segment.start))
            frames.add(int(segment.end))
        for seconds in self.snap_points:
            frames.add(int(round(seconds * self.fps)))
        return frames

    def _snap_frame(self, frame: int, exclude=None) -> int:
        frame = int(frame)
        threshold = max(0.0, 8.0 / self._width() * self._span())
        best, distance = frame, threshold
        for value in self._snap_candidates(exclude):
            gap = abs(int(value) - frame)
            if gap <= distance:
                best, distance = int(value), gap
        return best

    def _exclude_for(self, item) -> set:
        if item.kind == "card":
            return {("card", int(item.refs[0]))}
        return {("cue", int(uid)) for uid in item.refs}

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

    def item_rect(self, kind: str, index: int):
        """返回指定对象在当前视图中的块矩形；找不到返回 None。"""
        for item in self.items:
            if self._object_of(item) == (kind, index):
                return self._item_rect(item)
        return None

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
        # 车道随高度伸展但不过高；多出来的空间留给后续的检查器/详情区。
        return max(26, min(64, (self.height() - top - 4) // 4))

    def _item_rect(self, item, start=None, end=None, lane=None) -> QRectF:
        row = LANE_INDEX.get(lane or item.lane_class, 0)
        lane_h = self._lane_height()
        y = self.SEG_H + self.RULER_H + row * lane_h + 3
        first = int(item.start if start is None else start)
        last = int(item.end if end is None else end)
        x1 = self._x(first)
        x2 = self._x(max(last, first + 1))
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
        for row, (lane, label) in enumerate(LANE_ROWS):
            active = self._lane_active(lane)
            painter.setOpacity(1.0 if active else 0.38)
            y = lane_top + row * lane_h
            painter.fillRect(QRectF(0, y, self.width(), lane_h),
                             LANE_ALT if row % 2 else LANE_BG)
            painter.setPen(QPen(GRID, 1))
            painter.drawLine(QPointF(0, y + lane_h), QPointF(self.width(), y + lane_h))
            painter.setPen(MUTED)
            painter.drawText(QRectF(6, y, self.HEADER_W - 8, lane_h),
                             Qt.AlignVCenter | Qt.AlignLeft, label)
            painter.setOpacity(1.0)

        for item in self.items:
            preview = self._preview if self._preview and self._preview[0] is item else None
            rect = (self._item_rect(item, preview[1], preview[2], preview[3])
                    if preview else self._item_rect(item))
            if rect.right() < self.HEADER_W or rect.left() > self.width():
                continue
            rect.setLeft(max(rect.left(), self.HEADER_W + 1))
            rect.setRight(min(rect.right(), self.width() - 2))
            if rect.width() < 1:
                continue
            # 非强调车道淡化；选中对象始终清晰，避免“选中了却像没选”。
            active = self._lane_active(item.lane_class) \
                or self._key(item) == self.selected_key
            opacity = 1.0 if active else 0.32
            if preview:
                opacity *= 0.68
            painter.setOpacity(opacity)
            self._paint_item(painter, item, rect)
            painter.setOpacity(1.0)

        if not self.items:
            painter.setOpacity(1.0)
            painter.setPen(MUTED)
            painter.setFont(self._font(10))
            painter.drawText(
                self.rect().adjusted(self.HEADER_W, self.SEG_H + self.RULER_H, 0, 0),
                Qt.AlignCenter,
                T("还没有内容：双击波形打轴，或按 + 新建添加字幕/图文"))

        px = self._x(self.playhead, left, span)
        if self.HEADER_W <= px <= self.width():
            painter.setPen(QPen(WARNING, 1))
            painter.drawLine(QPointF(px, self.SEG_H), QPointF(px, self.height() - 2))
        if self._snap_line is not None:
            sx = self._x(self._snap_line, left, span)
            if self.HEADER_W <= sx <= self.width():
                painter.setPen(QPen(BRAND, 1, Qt.DashLine))
                painter.drawLine(QPointF(sx, self.SEG_H), QPointF(sx, self.height() - 2))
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
        # 选中/悬停时画出左右缩放手柄：窄块也知道“两端可以拖”。
        if (selected or item is self._hover) and self._can_trim(item):
            self._paint_handles(painter, rect)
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

    @staticmethod
    def _paint_handles(painter: QPainter, rect: QRectF) -> None:
        """左右两端各画一条短竖条，窄块也看得见可拖的边缘。"""
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(BRAND))
        bar_h = max(4.0, rect.height() - 8.0)
        top = rect.top() + (rect.height() - bar_h) / 2
        width = 3.0
        painter.drawRoundedRect(QRectF(rect.left() + 1, top, width, bar_h), 1, 1)
        painter.drawRoundedRect(
            QRectF(rect.right() - width - 1, top, width, bar_h), 1, 1)

    @staticmethod
    def _can_trim(item) -> bool:
        """只有单句 cue 和 card 能单独改两端；多句 run 只能整体移动。"""
        return item.kind == "card" or (item.kind == "cue_run" and len(item.refs) == 1)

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
        found = []
        for item in self.items:
            if item.lane_class != lane:
                continue
            rect = self._item_rect(item)
            # 块很窄时命中区向外扩，避免长视频里 1–3 秒的字幕完全点不到。
            left = rect.left() - self.HIT_PAD
            right = max(rect.right(), rect.left() + 3) + self.HIT_PAD
            if not (left <= position.x() <= right):
                continue
            selected = self._key(item) == self.selected_key
            found.append((0 if selected else 1,
                          abs(position.x() - rect.center().x()), item))
        if not found:
            return None
        # 选中项优先；同一位置重叠时取离块中心最近的。
        found.sort(key=lambda entry: (entry[0], entry[1]))
        return found[0][2]

    def _lane_at(self, y: float) -> str:
        row = int((y - self.SEG_H - self.RULER_H) // self._lane_height())
        if 0 <= row < len(LANE_ROWS):
            return LANE_ROWS[row][0]
        return ""

    def _drag_mode(self, item, position, modifiers=Qt.NoModifier) -> str:
        if modifiers & Qt.AltModifier or not self._can_trim(item):
            return "move"
        rect = self._item_rect(item)
        if rect.width() > self.TINY_W:
            if position.x() - rect.left() <= self.EDGE_PX:
                return "trim_start"
            if rect.right() - position.x() <= self.EDGE_PX:
                return "trim_end"
            return "move"
        # 微小块没有可抓的边缘：左半区改入点、右半区改出点；整体移动按 Alt 拖。
        if position.x() <= rect.center().x():
            return "trim_start"
        return "trim_end"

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
                self._snap_line = None
                self._drag = {"item": item,
                              "mode": self._drag_mode(item, position, event.modifiers()),
                              "origin_x": position.x(), "moved": False}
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

    def _update_drag(self, position) -> None:
        drag = self._drag
        if drag is None:
            return
        item = drag["item"]
        delta = int(round((position.x() - drag["origin_x"]) / self._width() * self._span()))
        start, end = int(item.start), int(item.end)
        lane = item.lane_class
        mode = drag["mode"]
        exclude = self._exclude_for(item)
        snap_line = None
        if mode == "move":
            new_start = max(0, start + delta)
            new_end = new_start + max(0, end - start)
            if item.kind == "card":
                target = self._lane_at(position.y())
                if target in ("overlay", "fullscreen", "aux"):
                    lane = target
            start_snap = self._snap_frame(new_start, exclude)
            end_snap = self._snap_frame(new_end, exclude)
            start_shift = start_snap - new_start
            end_shift = end_snap - new_end
            if abs(start_shift) <= abs(end_shift):
                shift = start_shift
                snap_line = start_snap if start_shift else None
            else:
                shift = end_shift
                snap_line = end_snap if end_shift else None
            if shift:
                new_start += shift
                new_end += shift
        elif mode == "trim_start":
            new_start = max(0, min(start + delta, end - 1))
            new_end = end
            candidate = self._snap_frame(new_start, exclude)
            if candidate < new_end:
                if candidate != new_start:
                    snap_line = candidate
                new_start = candidate
        else:
            new_start = start
            new_end = max(start + 1, end + delta)
            candidate = self._snap_frame(new_end, exclude)
            if candidate > new_start:
                if candidate != new_end:
                    snap_line = candidate
                new_end = candidate
        if abs(position.x() - drag["origin_x"]) > 2:
            drag["moved"] = True
        self._snap_line = snap_line
        self._preview = (item, new_start, new_end, lane)
        self.setCursor(Qt.SizeHorCursor if mode != "move" else Qt.ClosedHandCursor)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            self._update_drag(event.position())
            event.accept()
            return
        item = self._item_at(event.position())
        if item is not None:
            mode = self._drag_mode(item, event.position(), event.modifiers())
            self.setCursor(Qt.SizeHorCursor if mode != "move" else Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)
        if item is not self._hover:
            self._hover = item
            self.update()
            if item is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    "%s\n%s – %s\n%s" % (item.title,
                                         self._tc_frame(item.start),
                                         self._tc_frame(item.end),
                                         T("拖动两端改时长 · Alt+拖动整体移动")),
                    self)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._drag is None:
            return
        drag, preview = self._drag, self._preview
        self._drag, self._preview, self._hover = None, None, None
        self._snap_line = None
        self.setCursor(Qt.ArrowCursor)
        if drag.get("moved") and preview is not None:
            item, start, end, lane = preview
            if (start, end, lane) != (int(item.start), int(item.end), item.lane_class):
                self.edited.emit(item, int(start), int(end), lane,
                                 bool(self.ripple and drag["mode"] == "move"))
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.setCursor(Qt.ArrowCursor)
        QToolTip.hideText()
        super().leaveEvent(event)

    # ---- 从左侧类型面板拖入 ----
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_INSERT):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_INSERT):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(MIME_INSERT):
            return
        type_id = bytes(event.mimeData().data(MIME_INSERT)).decode("utf-8", "ignore")
        if not type_id:
            return
        frame = max(0, int(self._frame_at(event.position().x())))
        lane = self._lane_at(event.position().y())
        self.insertRequested.emit(type_id, frame, lane)
        event.acceptProposedAction()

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
        self.viewChanged.emit(self._left(), self._span())

    def reset_view(self) -> None:
        self.view_start, self.view_span = 0.0, 0.0
        self.update()
        self.viewChanged.emit(0.0, float(self.total))

    def zoom_to(self, frame: int, duration: int = 0) -> None:
        """缩放到某一帧附近；长视频里的窄块先放大，拖边缘才有分辨率。"""
        if self.total <= 0:
            return
        length = max(1, int(duration))
        span = max(float(self.fps) * 4.0, length * 8.0, float(self.MIN_SPAN))
        span = min(span, float(self.total))
        center = float(frame) + length / 2.0
        self.set_view(center - span / 2.0, span)

    def _tc_frame(self, frame: int) -> str:
        return self._tc(int(round(max(0, int(frame)) / self.fps)))
