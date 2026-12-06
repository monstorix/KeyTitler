# SPDX-License-Identifier: GPL-3.0-or-later
"""可视化画布：在 16:9 帧上直接选元素、拖动、建元素。

约定借自 Kinoklip 的 `TransformGesture`：

* 控制点抓取半径 7 px；
* 控制点顺序 TL、T、TR、R、BR、B、BL、L；
* 命中优先级：控制点 → 元素本体 → 空；
* 拖动写回的是**位置参数**（这里是元素的 `dx/dy`，相对它的锚点），不是绝对坐标。

本模块只做“静态版式”：动画仍由外部素材/预设承担。
"""

from __future__ import annotations

from .i18n import T

import os

import copy

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPainterPath,
                           QPen)
from PySide6.QtWidgets import QLineEdit, QSizePolicy, QWidget

from . import template as tplmod

GRAB_RADIUS = 7.0
SNAP = 0.004          # 画面比例上的吸附阈值（≈7 px @1920）
MIN_SIZE = 0.02       # 新建形状的最小尺寸（画面比例）
TOOLS = ("select", "text", "rect", "rounded", "ellipse")


def frame_rect(width: float, height: float, margin: float = 12.0) -> QRectF:
    """在控件里放一个 16:9 的帧（居中）。"""
    avail_w = max(40.0, width - margin * 2)
    avail_h = max(30.0, height - margin * 2)
    w = min(avail_w, avail_h * 16 / 9)
    h = w * 9 / 16
    if h > avail_h:
        h = avail_h
        w = h * 16 / 9
    return QRectF((width - w) / 2, (height - h) / 2, w, h)


def to_fraction(point: QPointF, frame: QRectF) -> QPointF:
    """控件坐标 → 画面比例（x 从左，y 从**底部**，与 Kinoklip 一致）。"""
    x = (point.x() - frame.x()) / max(1.0, frame.width())
    y = 1.0 - (point.y() - frame.y()) / max(1.0, frame.height())
    return QPointF(x, y)


def snap_value(value: float, targets, threshold: float = SNAP) -> float:
    for target in targets:
        if abs(value - target) <= threshold:
            return target
    return value


def drag_offset(start: QPointF, current: QPointF, frame: QRectF) -> tuple:
    """拖动位移（画面比例）；y 轴向上为正。"""
    dx = (current.x() - start.x()) / max(1.0, frame.width())
    dy = -(current.y() - start.y()) / max(1.0, frame.height())
    return dx, dy


def new_shape(tool: str, start: QPointF, end: QPointF, frame: QRectF,
              element_id: str, group_x: float = 0.5, group_y: float = 0.1) -> dict:
    """按拖拽框生成一个形状元素（尺寸与位置都取绝对值）。"""
    x1, y1 = to_fraction(start, frame), to_fraction(end, frame)
    left, right = sorted((x1.x(), y1.x()))
    bottom, top = sorted((x1.y(), y1.y()))
    width = max(MIN_SIZE, right - left)
    height = max(MIN_SIZE, top - bottom)
    centre_x, centre_y = (left + right) / 2, (bottom + top) / 2
    element = dict(tplmod.SHAPE_DEFAULTS)
    element.update({"id": element_id, "name": T("形状"), "shape": tool,
                    "w": max(1, int(round(width * 1920))),
                    "h": max(1, int(round(height * 1080))),
                    "dx": centre_x - group_x, "dy": centre_y - group_y})
    return element


SAMPLE_LINES = (T("这是一条字幕示例"), T("看看位置对不对"))


def _as_rect(frame) -> QRectF:
    if isinstance(frame, QRectF):
        return frame
    x, y, w, h = frame
    return QRectF(x, y, w, h)


def element_rect_in(frame, scale: float, element: dict, lines=SAMPLE_LINES) -> QRectF:
    """元素在画布上的矩形（文字用字体度量，形状用 w/h）。"""
    frame = _as_rect(frame)
    centre = QPointF(frame.x() + float(element["x"]) * frame.width(),
                     frame.y() + (1.0 - float(element["y"])) * frame.height())
    if element.get("kind") == "shape":
        w = float(element.get("w") or 1200) * scale
        h = float(element.get("h") or 170) * scale
        return QRectF(centre.x() - w / 2, centre.y() - h / 2, w, h)
    font = QFont(str(element.get("font") or "Sans Serif"))
    font.setPixelSize(max(1, int(round(float(element.get("size") or 40) * scale))))
    font.setBold(bool(element.get("bold")))
    metrics = QFontMetricsF(font)
    width = max(metrics.horizontalAdvance(line) for line in lines)
    spacing = max(0.5, float(element.get("lineSpacing") or 100) / 100.0)
    height = metrics.height() * spacing * len(lines)
    align = str(element.get("align") or "center")
    left = centre.x() if align == "left" else (
        centre.x() - width if align == "right" else centre.x() - width / 2)
    return QRectF(left, centre.y() - height / 2, width, height)


def paint_element(painter: QPainter, frame, scale: float, element: dict,
                  lines=SAMPLE_LINES) -> None:
    """画一个元素（画布与模板缩略图共用，保证“库里看到 = 套用后看到”）。"""
    frame = _as_rect(frame)
    if element.get("kind") == "shape":
        if element.get("enabled", True) is False:
            return
        rect = element_rect_in(frame, scale, element, lines)
        radius = float(element.get("radius") or 0) * scale
        fill = QColor(str(element.get("fill") or "#10131a"))
        opacity = element.get("fillOpacity")
        alpha = max(0.0, min(1.0, float(60 if opacity is None else opacity) / 100.0))
        fill.setAlphaF(alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        if element.get("shape") == "ellipse":
            painter.drawEllipse(rect)
        else:
            painter.drawRoundedRect(rect, radius, radius)
        painter.setBrush(Qt.NoBrush)
        return

    font = QFont(str(element.get("font") or "Sans Serif"))
    font.setPixelSize(max(1, int(round(float(element.get("size") or 40) * scale))))
    font.setBold(bool(element.get("bold")))
    painter.setFont(font)
    metrics = QFontMetricsF(font)
    rect = element_rect_in(frame, scale, element, lines)
    spacing = max(0.5, float(element.get("lineSpacing") or 100) / 100.0)
    line_height = metrics.height() * spacing
    align = str(element.get("align") or "center")
    top = rect.top()
    outline = float(element.get("outlineWidth") or 0) * scale
    for index, line in enumerate(lines):
        width = metrics.horizontalAdvance(line)
        if align == "left":
            x = rect.left()
        elif align == "right":
            x = rect.right() - width
        else:
            x = rect.center().x() - width / 2
        baseline = top + line_height * index + (line_height + metrics.ascent()
                                                - metrics.descent()) / 2
        path = QPainterPath()
        path.addText(QPointF(x, baseline), font, line)
        if element.get("shadow"):
            offset = max(1.0, font.pixelSize() * 0.05)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.translate(offset, offset)
            painter.drawPath(path)
            painter.translate(-offset, -offset)
        if outline > 0.2:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(str(element.get("outlineColor") or "#000000")),
                                outline * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(str(element.get("color") or "#ffffff")))
        painter.drawPath(path)


class CanvasEditor(QWidget):
    """一块可编辑的 16:9 画布（当前剪辑的元素）。"""

    selectedChanged = Signal(str)
    moveRequested = Signal(str, float, float)      # element id, dx, dy（相对锚点）
    resizeRequested = Signal(str, int, int, float, float)  # id, w, h, dx, dy
    textRequested = Signal(str, str)               # id, 新文字
    createRequested = Signal(dict)                 # 完整元素字典（已算好位置尺寸）
    deleteRequested = Signal(str)
    undoRedoState = Signal(bool, bool)
    changed = Signal()                             # 撤销/重做后，表单要跟着重载

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.draft: dict | None = None
        self.clip_id = ""
        self.selected_id = ""
        self.tool = "select"
        self._undo: list = []
        self._redo: list = []
        self._drag: dict | None = None
        self._resize: dict | None = None
        self._text_edit: QLineEdit | None = None
        self._marquee: tuple | None = None
        self.guides = True
        self.lines = SAMPLE_LINES

    # ---- 数据 ----
    def set_template(self, draft: dict, clip_id: str, selected: str = "") -> None:
        self.draft = draft
        self.clip_id = clip_id
        self.selected_id = selected
        self._undo.clear()
        self._redo.clear()
        self._emit_undo_state()
        self.update()

    def snapshot(self) -> None:
        """外部改了草稿（加/删图层、改字）前压一份，供撤销。"""
        if self.draft:
            self._snapshot()

    def set_selected(self, element_id: str) -> None:
        if element_id == self.selected_id:
            return
        self.selected_id = element_id
        self.update()

    def set_tool(self, tool: str) -> None:
        if tool not in TOOLS:
            return
        self.tool = tool
        self.setCursor(Qt.CrossCursor if tool != "select" else Qt.ArrowCursor)

    def set_guides(self, visible: bool) -> None:
        self.guides = bool(visible)
        self.update()

    def set_lines(self, lines) -> None:
        """画布上的示例文字：用当前文档的第一句，而不是永远同一句示例。"""
        lines = tuple(line for line in (lines or ()) if str(line).strip())
        self.lines = lines or SAMPLE_LINES
        self.update()

    def lines_for(self, element: dict) -> tuple:
        if element.get("kind") == "shape":
            return self.lines
        fixed = str(element.get("text") or "").strip()
        lines = tuple(fixed.splitlines()) if fixed else self.lines
        width = int(element.get("wrap") or 0)
        return _wrap_preview(lines, width) if width > 0 else lines

    def handle_at(self, pos: QPointF) -> int:
        """选中的形状上，哪个控制点被按到（-1 = 没有）。"""
        element = self.element(self.selected_id) if self.selected_id else None
        if element is None or element.get("kind") != "shape":
            return -1
        for index, point in enumerate(self.handles(self.element_rect(element))):
            if abs(point.x() - pos.x()) <= GRAB_RADIUS and abs(point.y() - pos.y()) <= GRAB_RADIUS:
                return index
        return -1

    def _clip(self) -> dict:
        for clip in (self.draft or {}).get("clips") or []:
            if clip.get("id") == self.clip_id:
                return clip
        clips = (self.draft or {}).get("clips") or [{}]
        return clips[0]

    def elements(self) -> list:
        if not self.draft:
            return []
        return tplmod.clip_elements(self.draft, self._clip(), only_enabled=False)

    def ordered(self) -> list:
        """绘制/命中的顺序（底 → 顶）：底板类先画，其余按剪辑顺序。"""
        elements = self.elements()
        plates = [item for item in elements if item.get("role") == "plate"]
        rest = [item for item in elements if item.get("role") != "plate"]
        return plates + rest

    def element(self, element_id: str) -> dict | None:
        for item in self.elements():
            if item["id"] == element_id:
                return item
        return None

    # ---- 几何 ----
    def frame(self) -> QRectF:
        return frame_rect(self.width(), self.height())

    def element_rect(self, element: dict) -> QRectF:
        frame = self.frame()
        return element_rect_in(frame, frame.width() / 1920.0, element,
                               self.lines_for(element))

    def handles(self, rect: QRectF) -> list:
        """TL、T、TR、R、BR、B、BL、L（与 Kinoklip 同序）。"""
        cx, cy = rect.center().x(), rect.center().y()
        return [QPointF(rect.left(), rect.top()), QPointF(cx, rect.top()),
                QPointF(rect.right(), rect.top()), QPointF(rect.right(), cy),
                QPointF(rect.right(), rect.bottom()), QPointF(cx, rect.bottom()),
                QPointF(rect.left(), rect.bottom()), QPointF(rect.left(), cy)]

    def element_at(self, pos: QPointF) -> str:
        for element in reversed(self.ordered()):
            if self.element_rect(element).adjusted(-4, -4, 4, 4).contains(pos):
                return element["id"]
        return ""

    def align_selected(self, mode: str, margin: float = 0.05) -> None:
        """把选中元素对齐到画面：左/中/右、上/中/下、或画面正中。"""
        element = self.element(self.selected_id) if self.selected_id else None
        if element is None:
            return
        frame = self.frame()
        rect = self.element_rect(element)
        width = rect.width() / max(1.0, frame.width())
        height = rect.height() / max(1.0, frame.height())
        parent_x = float(element["x"]) - float(element.get("dx") or 0)
        parent_y = float(element["y"]) - float(element.get("dy") or 0)
        x, y = float(element["x"]), float(element["y"])
        if mode == "left":
            x = margin + width / 2
        elif mode == "right":
            x = 1.0 - margin - width / 2
        elif mode == "center_x":
            x = 0.5
        elif mode == "bottom":
            y = margin + height / 2
        elif mode == "top":
            y = 1.0 - margin - height / 2
        elif mode == "middle":
            y = 0.5
        elif mode == "center":
            x, y = 0.5, 0.5
        self._snapshot()
        self.moveRequested.emit(element["id"], x - parent_x, y - parent_y)

    def _snap_targets(self, skip_id: str) -> tuple:
        xs = [0.5]
        ys = [0.5]
        for element in self.elements():
            if element["id"] == skip_id:
                continue
            xs.append(float(element["x"]))
            ys.append(float(element["y"]))
        return xs, ys

    # ---- 绘制 ----
    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#12141a"))
        frame = self.frame()
        painter.fillRect(frame, QColor("#000000"))
        painter.setPen(QPen(QColor("#3a3f4a"), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(frame)
        painter.setPen(QPen(QColor(255, 255, 255, 40), 1, Qt.DashLine))
        painter.drawRect(frame.adjusted(frame.width() * 0.05, frame.height() * 0.05,
                                        -frame.width() * 0.05, -frame.height() * 0.05))
        if self.guides:
            painter.setPen(QPen(QColor(74, 163, 255, 70), 1, Qt.DashLine))
            painter.drawLine(QPointF(frame.center().x(), frame.top()),
                             QPointF(frame.center().x(), frame.bottom()))
            painter.drawLine(QPointF(frame.left(), frame.center().y()),
                             QPointF(frame.right(), frame.center().y()))

        scale = frame.width() / 1920.0
        for element in self.ordered():
            self._paint_element(painter, frame, scale, element)

        if self.selected_id:
            element = self.element(self.selected_id)
            if element is not None:
                rect = self.element_rect(element)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor("#4aa3ff"), 1.5, Qt.DashLine))
                painter.drawRect(rect.adjusted(-2, -2, 2, 2))
                painter.setPen(QPen(QColor("#4aa3ff"), 1.5))
                painter.setBrush(QColor("#12141a"))
                for point in self.handles(rect):
                    painter.drawRect(QRectF(point.x() - 3.5, point.y() - 3.5, 7, 7))

        if self._marquee is not None:
            start, end = self._marquee
            painter.setPen(QPen(QColor("#9ad0ff"), 1, Qt.DashLine))
            painter.setBrush(QColor(74, 163, 255, 40))
            painter.drawRect(QRectF(start, end).normalized())

    def plate_caption(self) -> str:
        """当前剪辑的底板来源（画布上只能画个示意，不去解视频）。"""
        for clip in self.draft.get("clips") or []:
            if str(clip.get("id") or "") != str(self.clip_id):
                continue
            media = str(clip.get("media") or "").strip()
            if media:
                return os.path.basename(media)
            composition = str(clip.get("composition") or "").strip()
            if composition:
                return T("合成 · %s") % composition
            generator = clip.get("generator") or {}
            if isinstance(generator, dict) and generator.get("type"):
                return T("生成 · %s") % generator.get("type")
        return ""

    def _paint_element(self, painter: QPainter, frame: QRectF, scale: float,
                       element: dict) -> None:
        paint_element(painter, frame, scale, element, self.lines_for(element))
        caption = self.plate_caption() if element.get("role") == "plate" else ""
        if not caption:
            return
        rect = element_rect_in(frame, scale, element, self.lines_for(element))
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1))
        step = max(8, int(18 * scale))
        x = rect.left() - rect.height()
        while x < rect.right():
            painter.drawLine(int(x), int(rect.bottom()),
                             int(x + rect.height()), int(rect.top()))
            x += step
        painter.setPen(QPen(QColor(255, 255, 255, 190), 1))
        painter.setFont(QFont("Sans Serif", max(7, int(10 * scale))))
        painter.drawText(rect.adjusted(6, 4, -6, -4),
                         Qt.AlignLeft | Qt.AlignBottom, caption)
        painter.restore()

    # ---- 交互 ----
    def mousePressEvent(self, event) -> None:
        self.setFocus()
        pos = event.position()
        frame = self.frame()
        if self.tool in ("rect", "rounded", "ellipse"):
            self._marquee = (pos, pos)
            self.update()
            return
        index = self.handle_at(pos)
        if index >= 0:
            self._start_resize(index)
            return
        element_id = self.element_at(pos)
        if self.tool == "text":
            point = to_fraction(pos, frame)
            group = (self.draft or {}).get("layout") or {}
            element = dict(tplmod.TEXT_DEFAULTS)
            element.update({"id": self._next_id(), "name": T("文字"), "text": T("文字"),
                            "size": 40,
                            "dx": point.x() - float(group.get("x", 0.5)),
                            "dy": point.y() - float(group.get("y", 0.1))})
            self.createRequested.emit(element)
            self.set_tool("select")
            return
        if not element_id:
            self.selected_id = ""
            self.selectedChanged.emit("")
            self.update()
            return
        self.selected_id = element_id
        self.selectedChanged.emit(element_id)
        element = self.element(element_id) or {}
        self._snapshot()
        self._drag = {"id": element_id, "start": pos,
                      "dx": float(element.get("dx") or 0),
                      "dy": float(element.get("dy") or 0),
                      "parent_x": float(element["x"]) - float(element.get("dx") or 0),
                      "parent_y": float(element["y"]) - float(element.get("dy") or 0),
                      "moved": False}
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._marquee is not None:
            self._marquee = (self._marquee[0], event.position())
            self.update()
            return
        if self._resize:
            self._apply_resize(event.position())
            return
        if not self._drag:
            return
        frame = self.frame()
        dx, dy = drag_offset(self._drag["start"], event.position(), frame)
        new_dx = self._drag["dx"] + dx
        new_dy = self._drag["dy"] + dy
        xs, ys = self._snap_targets(self._drag["id"])
        new_dx = snap_value(self._drag["parent_x"] + new_dx, xs) - self._drag["parent_x"]
        new_dy = snap_value(self._drag["parent_y"] + new_dy, ys) - self._drag["parent_y"]
        self._drag["moved"] = True
        self.moveRequested.emit(self._drag["id"], new_dx, new_dy)

    def mouseReleaseEvent(self, event) -> None:
        if self._marquee is not None:
            start, end = self._marquee
            self._marquee = None
            rect = QRectF(start, end).normalized()
            tool = self.tool
            self.set_tool("select")
            if rect.width() >= 6 and rect.height() >= 6:
                group = (self.draft or {}).get("layout") or {}
                element = new_shape(tool, start, end, self.frame(), self._next_id(),
                                    float(group.get("x", 0.5)), float(group.get("y", 0.1)))
                names = {"rect": T("矩形"), "rounded": T("圆角矩形"), "ellipse": T("椭圆")}
                element["name"] = names.get(tool, T("形状"))
                self.createRequested.emit(element)
            self.update()
            return
        if self._drag:
            self._drag = None
            self._emit_undo_state()
        if self._resize:
            self._resize = None
            self._emit_undo_state()

    def mouseDoubleClickEvent(self, event) -> None:
        element_id = self.element_at(event.position())
        element = self.element(element_id) if element_id else None
        if element is None or element.get("kind") != "text":
            return
        if self.selected_id != element_id:
            self.selected_id = element_id
            self.selectedChanged.emit(element_id)
        rect = self.element_rect(element)
        edit = QLineEdit(str(element.get("text") or ""), self)
        edit.setGeometry(int(rect.left()), int(rect.center().y() - 14),
                         max(80, int(rect.width())), 28)
        edit.selectAll()
        edit.setFocus()
        edit.editingFinished.connect(lambda: self._commit_text(element_id, edit))
        self._text_edit = edit
        self.update()

    def _commit_text(self, element_id: str, edit: QLineEdit) -> None:
        text = edit.text()
        edit.deleteLater()
        self._text_edit = None
        self.textRequested.emit(element_id, text)
        self.update()

    def _start_resize(self, index: int) -> None:
        element = self.element(self.selected_id)
        if element is None:
            return
        frame = self.frame()
        rect = self.element_rect(element)
        top_left = to_fraction(rect.topLeft(), frame)
        bottom_right = to_fraction(rect.bottomRight(), frame)
        self._snapshot()
        self._resize = {"index": index, "id": element["id"],
                        "left": top_left.x(), "top": top_left.y(),
                        "right": bottom_right.x(), "bottom": bottom_right.y(),
                        "parent_x": float(element["x"]) - float(element.get("dx") or 0),
                        "parent_y": float(element["y"]) - float(element.get("dy") or 0)}

    def _apply_resize(self, pos: QPointF) -> None:
        state = self._resize
        point = to_fraction(pos, self.frame())
        left, right = state["left"], state["right"]
        bottom, top = state["bottom"], state["top"]
        index = state["index"]
        if index in (0, 6, 7):
            left = min(point.x(), right - MIN_SIZE)
        if index in (2, 3, 4):
            right = max(point.x(), left + MIN_SIZE)
        if index in (0, 1, 2):
            top = max(point.y(), bottom + MIN_SIZE)
        if index in (4, 5, 6):
            bottom = min(point.y(), top - MIN_SIZE)
        centre_x = (left + right) / 2
        centre_y = (top + bottom) / 2
        width = max(1, int(round((right - left) * 1920)))
        height = max(1, int(round((top - bottom) * 1080)))
        self.resizeRequested.emit(state["id"], width, height,
                                 centre_x - state["parent_x"],
                                 centre_y - state["parent_y"])

    def keyPressEvent(self, event) -> None:
        frame = self.frame()
        step_x = 1.0 / max(1.0, frame.width())
        step_y = 1.0 / max(1.0, frame.height())
        if event.key() == Qt.Key_Delete and self.selected_id:
            self.deleteRequested.emit(self.selected_id)
            return
        if event.matches(QKeySequence.StandardKey.Undo) or (
                event.key() == Qt.Key_Z and event.modifiers() & Qt.ControlModifier):
            self.undo()
            return
        if event.key() == Qt.Key_Y or (event.key() == Qt.Key_Z
                                       and event.modifiers() & Qt.ShiftModifier):
            self.redo()
            return
        deltas = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                  Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}
        if event.key() in deltas and self.selected_id:
            element = self.element(self.selected_id) or {}
            mx, my = deltas[event.key()]
            factor = 10 if event.modifiers() & Qt.ShiftModifier else 1
            self._snapshot()
            self.moveRequested.emit(
                self.selected_id,
                float(element.get("dx") or 0) + mx * step_x * factor,
                float(element.get("dy") or 0) + my * step_y * factor)
            self._emit_undo_state()
            return
        super().keyPressEvent(event)

    # ---- 撤销 ----
    def _snapshot(self) -> None:
        if not self.draft:
            return
        self._undo.append(copy.deepcopy(self.draft))
        if len(self._undo) > 40:
            self._undo.pop(0)
        self._redo.clear()

    def _emit_undo_state(self) -> None:
        self.undoRedoState.emit(bool(self._undo), bool(self._redo))

    def undo(self) -> None:
        if not self.draft or not self._undo:
            return
        self._redo.append(copy.deepcopy(self.draft))
        snapshot = self._undo.pop()
        self.draft.clear()
        self.draft.update(snapshot)
        self._emit_undo_state()
        self.changed.emit()
        self.update()

    def redo(self) -> None:
        if not self.draft or not self._redo:
            return
        self._undo.append(copy.deepcopy(self.draft))
        snapshot = self._redo.pop()
        self.draft.clear()
        self.draft.update(snapshot)
        self._emit_undo_state()
        self.changed.emit()
        self.update()

    def _next_id(self) -> str:
        used = {element["id"] for element in (self.draft or {}).get("elements") or []}
        index = 1
        while "el%d" % index in used:
            index += 1
        return "el%d" % index


def _wrap_preview(lines, width: int) -> tuple:
    """设计器里的折行预览；发布时 publish 会再按同一字数折一次。"""
    out = []
    for line in lines:
        text = str(line)
        while len(text) > width:
            cut = max(text.rfind(mark, 0, width + 1)
                      for mark in ("，", "。", "、", "；", "：", "！", "？", " "))
            cut = cut + 1 if cut > 0 else width
            out.append(text[:cut])
            text = text[cut:]
        out.append(text)
    return tuple(out)
