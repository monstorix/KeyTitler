# SPDX-License-Identifier: GPL-3.0-or-later
"""「字幕样式」对话框：三栏模板编辑器。

左栏是**输出剪辑**（来自模板的 `clips`）与当前剪辑的图层列表；中间是可编辑
画布与模板时间条；右栏是选中剪辑/元素的绑定、位置、动效、字段——字段由
`data/fields.json` 描述，所以加属性只改 JSON。

结构改动（增删剪辑/图层、改顺序）会把整份模板落成 `{"template": …}`；
只改值仍旧写稀疏覆盖，换样式文件时还能跟随。
"""

from __future__ import annotations

from .i18n import T

import copy
import re

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFontComboBox, QFormLayout,
                               QGridLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QMenu, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QStackedWidget, QStyle, QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from . import doc as docmod
from . import template as tplmod
from . import theme
from .canvas import CanvasEditor


def _icon(name: str, fallback):
    """优先用桌面主题图标（单色按明暗提亮），缺了回退到 Qt 标准图标。"""
    return theme.icon(name, fallback=fallback)


class Section(QWidget):
    """可折叠分区：标题一行，点箭头收起/展开正文。"""

    def __init__(self, title: str, parent=None, expanded: bool = True):
        super().__init__(parent)
        self.toggle = QToolButton(self)
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(expanded)
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.toggle.toggled.connect(self._apply)
        self.body = QWidget(self)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(4)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        outer.addWidget(self.toggle)
        outer.addWidget(self.body)
        self.body.setVisible(expanded)

    def _apply(self, expanded: bool) -> None:
        self.toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.body.setVisible(expanded)

    def add_widget(self, widget) -> None:
        self.body_layout.addWidget(widget)


class ColorButton(QPushButton):
    """一小块颜色按钮：点开取色器。"""

    changed = Signal()

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color) if QColor(color).isValid() else QColor(Qt.white)
        self.setFixedWidth(64)
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self) -> None:
        self.setText(self._color.name())
        text = "#000000" if self._color.lightness() > 140 else "#ffffff"
        self.setStyleSheet("background:%s;color:%s;" % (self._color.name(), text))

    def _pick(self) -> None:
        picked = QColorDialog.getColor(self._color, self, T("选择颜色"))
        if picked.isValid():
            self._color = picked
            self._paint()
            self.changed.emit()

    def value(self) -> str:
        return self._color.name()


GENERATOR_TYPES = ((T("不使用"), ""), (T("纯色"), "solid_color"),
                   (T("线性渐变"), "linear_gradient"), (T("径向渐变"), "radial_gradient"),
                   (T("四色渐变"), "four_color_gradient"))


def _parse_settings(text: str) -> list:
    return [piece.strip() for piece in (text or "").split(";") if piece.strip()]


def _parse_keys(text: str) -> list:
    """“param@帧=值;…” → [{"param", "at", "value"}]。"""
    keys = []
    for piece in _parse_settings(text):
        if "@" not in piece or "=" not in piece:
            continue
        param, rest = piece.split("@", 1)
        at, value = rest.split("=", 1)
        try:
            offset = int(at)
        except ValueError:
            continue
        keys.append({"param": param.strip(), "at": offset, "value": value.strip()})
    return keys


class GeneratorForm(QWidget):
    """程序化底板：类型 + 颜色 + 几何参数 + 关键帧（不用素材）。"""

    changed = Signal()

    def __init__(self, clip: dict, parent=None):
        super().__init__(parent)
        self.clip = clip
        generator = clip.get("generator") or {}
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.type_box = QComboBox(self)
        for label, value in GENERATOR_TYPES:
            self.type_box.addItem(label, value)
        index = self.type_box.findData(str(generator.get("type") or ""))
        self.type_box.setCurrentIndex(max(0, index))
        form.addRow(T("类型"), self.type_box)

        values = {}
        for piece in generator.get("set") or []:
            if "=" in piece:
                key, value = piece.split("=", 1)
                values[key.strip()] = value.strip()
        managed = {"color1", "color2", "color3", "color4", "angle", "length", "radius"}
        self._extra = [piece for piece in generator.get("set") or []
                       if piece.split("=", 1)[0].strip() not in managed]
        self.colors = []
        self._color_rows = []
        for number in range(1, 5):
            button = ColorButton(values.get("color%d" % number) or "#10131a", self)
            button.changed.connect(self._apply)
            form.addRow(T("颜色 %d") % number, button)
            self.colors.append(button)
            self._color_rows.append(form.rowCount() - 1)
            form.setRowVisible(form.rowCount() - 1, False)

        self.angle = QDoubleSpinBox(self)
        self.angle.setRange(-360, 360)
        self.angle.setDecimals(1)
        self.angle.setSuffix("°")
        self.angle.setValue(float(values.get("angle") or 0))
        form.addRow(T("角度"), self.angle)
        self.length = QSpinBox(self)
        self.length.setRange(1, 4000)
        self.length.setValue(int(float(values.get("length") or 1200)))
        form.addRow(T("长度"), self.length)
        self.radius = QSpinBox(self)
        self.radius.setRange(1, 4000)
        self.radius.setValue(int(float(values.get("radius") or 900)))
        form.addRow(T("半径"), self.radius)
        self._rows = {"angle": form.rowCount() - 3, "length": form.rowCount() - 2,
                      "radius": form.rowCount() - 1}

        self.keys = QTableWidget(0, 3, self)
        self.keys.setHorizontalHeaderLabels([T("参数"), T("帧"), T("值")])
        self.keys.setMaximumHeight(88)
        for key in generator.get("keys") or []:
            row = self.keys.rowCount()
            self.keys.insertRow(row)
            self.keys.setItem(row, 0, QTableWidgetItem(str(key.get("param") or "")))
            self.keys.setItem(row, 1, QTableWidgetItem(str(key.get("at") or 0)))
            self.keys.setItem(row, 2, QTableWidgetItem(str(key.get("value") or "")))
        form.addRow(T("关键帧"), self.keys)
        key_row = QHBoxLayout()
        add = QPushButton(_icon("list-add", QStyle.SP_FileDialogNewFolder), "", self)
        add.setToolTip(T("加一条关键帧"))
        add.clicked.connect(self._add_key)
        remove = QPushButton(_icon("edit-delete", QStyle.SP_TrashIcon), "", self)
        remove.setToolTip(T("删掉选中行"))
        remove.clicked.connect(self._remove_key)
        key_row.addStretch(1)
        key_row.addWidget(add)
        key_row.addWidget(remove)
        form.addRow("", key_row)

        self.type_box.currentIndexChanged.connect(self._refresh)
        for widget in (self.angle, self.length, self.radius):
            widget.valueChanged.connect(self._apply)
        self.keys.itemChanged.connect(lambda *_: self._apply())
        self._refresh()

    def _refresh(self) -> None:
        kind = str(self.type_box.currentData() or "")
        form = self.layout()
        colors = {"solid_color": 1, "linear_gradient": 2, "radial_gradient": 2,
                  "four_color_gradient": 4}.get(kind, 0)
        for position, row in enumerate(self._color_rows):
            form.setRowVisible(row, position < colors)
        for key, visible in (("angle", kind == "linear_gradient"),
                             ("length", kind == "linear_gradient"),
                             ("radius", kind == "radial_gradient")):
            form.setRowVisible(self._rows[key], visible)
        self._apply()

    def _add_key(self) -> None:
        row = self.keys.rowCount()
        self.keys.insertRow(row)
        self.keys.setItem(row, 0, QTableWidgetItem("angle"))
        self.keys.setItem(row, 1, QTableWidgetItem("0"))
        self.keys.setItem(row, 2, QTableWidgetItem("0"))

    def _remove_key(self) -> None:
        row = self.keys.currentRow()
        if row >= 0:
            self.keys.removeRow(row)
        self._apply()

    def _apply(self, *_args) -> None:
        kind = str(self.type_box.currentData() or "")
        if not kind:
            self.clip["generator"] = {}
            self.changed.emit()
            return
        settings = ["color%d=%s" % (number + 1, button.value())
                    for number, button in enumerate(self.colors)
                    if number < {"solid_color": 1, "linear_gradient": 2,
                                 "radial_gradient": 2, "four_color_gradient": 4}.get(kind, 0)]
        if kind == "linear_gradient":
            settings.append("angle=%g" % self.angle.value())
            settings.append("length=%d" % self.length.value())
        elif kind == "radial_gradient":
            settings.append("radius=%d" % self.radius.value())
        settings.extend(self._extra)
        keys = []
        for row in range(self.keys.rowCount()):
            param = self.keys.item(row, 0)
            at = self.keys.item(row, 1)
            value = self.keys.item(row, 2)
            if param is None or not param.text().strip():
                continue
            try:
                offset = int(float(at.text() if at else 0))
            except ValueError:
                offset = 0
            keys.append({"param": param.text().strip(), "at": offset,
                         "value": (value.text() if value else "").strip()})
        self.clip["generator"] = {"type": kind, "set": settings, "keys": keys}
        self.changed.emit()


class EffectsForm(QWidget):
    """剪辑特效链：一行一个 特效 id / 参数 / 关键帧。"""

    changed = Signal()

    def __init__(self, clip: dict, parent=None):
        super().__init__(parent)
        self.clip = clip
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels([T("特效 id"), T("参数（k=v;…）"), T("关键帧（param@帧=值;…）")])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMaximumHeight(110)
        for effect in clip.get("effects") or []:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(effect.get("type") or "")))
            self.table.setItem(row, 1, QTableWidgetItem("; ".join(effect.get("set") or [])))
            keys = ["%s@%s=%s" % (key.get("param"), key.get("at"), key.get("value"))
                    for key in effect.get("keys") or []]
            self.table.setItem(row, 2, QTableWidgetItem("; ".join(keys)))
        outer.addWidget(self.table)
        row = QHBoxLayout()
        add = QPushButton(_icon("list-add", QStyle.SP_FileDialogNewFolder), "", self)
        add.setToolTip(T("加一条特效"))
        add.clicked.connect(self._add)
        remove = QPushButton(_icon("edit-delete", QStyle.SP_TrashIcon), "", self)
        remove.setToolTip(T("删掉选中行"))
        remove.clicked.connect(self._remove)
        row.addStretch(1)
        row.addWidget(add)
        row.addWidget(remove)
        outer.addLayout(row)
        self.table.itemChanged.connect(lambda *_: self._apply())

    def _add(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem("plugin:io.github.monstorix.keytitler/glow"))
        self.table.setItem(row, 1, QTableWidgetItem("radius=20"))
        self.table.setItem(row, 2, QTableWidgetItem(""))

    def _remove(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
        self._apply()

    def _apply(self, *_args) -> None:
        effects = []
        for row in range(self.table.rowCount()):
            kind = self.table.item(row, 0)
            kind_text = kind.text().strip() if kind else ""
            if not kind_text:
                continue
            settings = _parse_settings(self.table.item(row, 1).text()
                                       if self.table.item(row, 1) else "")
            keys = _parse_keys(self.table.item(row, 2).text()
                               if self.table.item(row, 2) else "")
            effects.append({"type": kind_text, "set": settings, "keys": keys})
        self.clip["effects"] = effects
        self.changed.emit()


def _make_widget(spec: dict, value, parent=None):
    kind = spec.get("type")
    if kind == "text":
        widget = QLineEdit(parent)
        widget.setText(str(value or ""))
        return widget
    if kind == "int":
        widget = QSpinBox(parent)
        widget.setRange(int(spec.get("min", -100000)), int(spec.get("max", 100000)))
        widget.setValue(int(value or 0))
        return widget
    if kind == "float":
        widget = QDoubleSpinBox(parent)
        widget.setRange(float(spec.get("min", -100.0)), float(spec.get("max", 100.0)))
        widget.setDecimals(int(spec.get("decimals", 2)))
        widget.setSingleStep(float(spec.get("step", 0.1)))
        widget.setValue(float(value or 0))
        return widget
    if kind == "color":
        return ColorButton(str(value or "#ffffff"), parent)
    if kind == "font":
        widget = QFontComboBox(parent)
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        widget.setMinimumWidth(140)
        widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        widget.setMinimumContentsLength(8)
        if value:
            widget.setCurrentFont(QFont(str(value)))
        return widget
    if kind == "bool":
        widget = QCheckBox(parent)
        widget.setChecked(bool(value))
        return widget
    if kind == "combo":
        widget = QComboBox(parent)
        widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for label, option in spec.get("options") or []:
            widget.addItem(T(label), option)
        widget.setCurrentIndex(max(0, widget.findData(value)))
        return widget
    if kind == "animation":
        widget = QComboBox(parent)
        widget.addItem(T("无（硬切）"), "")
        for name in docmod.animation_names():
            widget.addItem(T(name), name)
        widget.setCurrentIndex(max(0, widget.findData(value or "")))
        return widget
    raise ValueError(T("未知字段类型：%s") % kind)


def _read_widget(spec: dict, widget):
    kind = spec.get("type")
    if kind == "text":
        return widget.text()
    if kind in ("int", "float"):
        return widget.value()
    if kind == "color":
        return widget.value()
    if kind == "font":
        return widget.currentFont().family()
    if kind == "bool":
        return widget.isChecked()
    if kind in ("combo", "animation"):
        return widget.currentData() or ""
    raise ValueError(T("未知字段类型：%s") % kind)


def _connect(spec: dict, widget, slot) -> None:
    kind = spec.get("type")
    if kind == "text":
        widget.textChanged.connect(slot)
    elif kind in ("int", "float"):
        widget.valueChanged.connect(slot)
    elif kind == "color":
        widget.changed.connect(slot)
    elif kind == "font":
        widget.currentFontChanged.connect(slot)
    elif kind == "bool":
        widget.toggled.connect(slot)
    elif kind in ("combo", "animation"):
        widget.currentIndexChanged.connect(slot)


class FieldForm(QGroupBox):
    """一组字段（来自 JSON）→ 一组控件。"""

    changed = Signal()

    def __init__(self, title: str, fields: list, values: dict, parent=None, columns: int = 0):
        super().__init__(title, parent)
        self.fields = list(fields)
        self.widgets: dict = {}
        columns = columns or (2 if len(self.fields) > 6 else 1)
        grid = QGridLayout(self)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        for index, spec in enumerate(self.fields):
            widget = _make_widget(spec, (values or {}).get(spec["key"], spec.get("default")))
            if spec.get("tooltip"):
                widget.setToolTip(T(spec["tooltip"]))
            if spec.get("type") == "text" and spec.get("placeholder") \
                    and hasattr(widget, "setPlaceholderText"):
                widget.setPlaceholderText(T(spec["placeholder"]))
            row, column = divmod(index, columns)
            label = spec.get("label") or spec["key"]
            if spec.get("key") == "radius" and label == "圆角":
                label = "圆角半径"
            grid.addWidget(QLabel(T(label)), row, column * 2)
            grid.addWidget(widget, row, column * 2 + 1)
            _connect(spec, widget, self.changed)
            self.widgets[spec["key"]] = widget
        for column in range(columns):
            grid.setColumnStretch(column * 2 + 1, 1)

    def values(self) -> dict:
        return {spec["key"]: _read_widget(spec, self.widgets[spec["key"]])
                for spec in self.fields}


class ClipPage(QWidget):
    """一个输出剪辑的编辑页：属性 + 图层（可增删/排序）。"""

    changed = Signal()
    selected = Signal(str)

    def __init__(self, template: dict, clip_id: str, fields: dict, lines=(), parent=None,
                 clip_fields: list | None = None, share: bool = False, compositions=(),
                 baseline: dict | None = None, snapshot=None):
        super().__init__(parent)
        self.fields = fields
        self.draft = template if share else tplmod.normalize(copy.deepcopy(template))
        # 覆盖要相对“样式文件本身”算 diff，而不是相对打开时的快照：否则没碰的键
        # 也会被写进 override，换样式文件就不再跟随。
        self.baseline = tplmod.normalize(copy.deepcopy(
            template if baseline is None else baseline))
        self.clip_id = clip_id
        self.lines = tuple(lines) or (T("这是一条字幕示例"), T("请检查显示位置"))
        self.original_structure = self.structure()
        self._element_forms: dict = {}
        self._slot_forms: dict = {}
        self._form_defaults: dict = {}
        self.snapshot = snapshot or (lambda: None)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        clip = self.clip()
        self.original_name = clip.get("name") or ""
        bind = str(clip.get("bind") or "cue.text")
        fixed = bind[6:] if bind.startswith("fixed:") else ""

        top = QWidget(self)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(4)
        self.info = QLabel(T("轨道：auto / above / V3"))
        self.info.setToolTip("")
        top_layout.addWidget(self.info)
        self.clip_form = FieldForm(T("剪辑"),
                                   clip_fields if clip_fields is not None
                                   else (fields.get("clip") or []),
                                   {"name": clip.get("name") or clip_id,
                                    "bind": "fixed" if fixed else bind,
                                    "fixed": fixed,
                                    "copies": clip.get("copies") or "per_block",
                                    "track": clip.get("track") or "auto",
                                    "plate_track": clip.get("plate_track") or "auto",
                                    "media": clip.get("media") or "",
                                    "composition": clip.get("composition") or ""},
                                   self, columns=2)
        self.clip_form.changed.connect(self.changed)
        top_layout.addWidget(self.clip_form)
        media_row = QHBoxLayout()
        media_row.setContentsMargins(0, 0, 0, 0)
        media_row.addStretch(1)
        self.browse_button = QPushButton(T("选择底板素材…"))
        self.browse_button.setIcon(_icon("document-open", QStyle.SP_DirOpenIcon))
        self.browse_button.setToolTip(T("选择素材"))
        self.browse_button.clicked.connect(self.browse_media)
        clear_button = QPushButton(T("清除"))
        clear_button.setIcon(_icon("edit-clear", QStyle.SP_DialogCloseButton))
        clear_button.setToolTip(T("不使用动画底板"))
        clear_button.clicked.connect(lambda: self._set_media(""))
        media_row.addWidget(self.browse_button)
        media_row.addWidget(clear_button)
        top_layout.addLayout(media_row)

        composition_row = QHBoxLayout()
        composition_row.setContentsMargins(0, 0, 0, 0)
        composition_row.addWidget(QLabel(T("节点合成")))
        self.composition_box = QComboBox()
        self.composition_box.setEditable(True)
        self.composition_box.addItem(T("（不使用）"), "")
        for name in compositions or []:
            self.composition_box.addItem(str(name), str(name))
        current = str(clip.get("composition") or "")
        if current and self.composition_box.findData(current) < 0:
            self.composition_box.addItem(current, current)
        index = self.composition_box.findData(current)
        self.composition_box.setCurrentIndex(max(0, index))
        self.composition_box.setToolTip(T("节点合成"))
        self.composition_box.currentTextChanged.connect(self._composition_changed)
        composition_row.addWidget(self.composition_box, 1)
        top_layout.addLayout(composition_row)
        outer.addWidget(top)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget(scroll)
        scroll.setWidget(body)
        inner = QVBoxLayout(body)
        inner.setContentsMargins(2, 2, 2, 2)
        inner.setSpacing(6)

        self.layout_form = FieldForm(T("组位置"), fields.get("layout") or [],
                                     self.draft.get("layout") or {}, self, columns=2)
        self.layout_form.changed.connect(self.changed)
        self.layout_section = Section(T("组位置"), body)
        self.layout_section.add_widget(self.layout_form)
        inner.addWidget(self.layout_section)

        anim_spec = dict(fields.get("animation") or {})
        anim_spec.setdefault("key", "animation")
        anim_spec.setdefault("label", T("入场"))
        anim_spec.setdefault("type", "animation")
        self.anim_form = FieldForm(T("动效"), [anim_spec],
                                   {"animation": self.draft.get("animation") or ""}, self,
                                   columns=1)
        self.anim_form.changed.connect(self.changed)
        self.anim_custom = isinstance(self.draft.get("animation"), dict)
        self.anim_form.changed.connect(self._anim_form_changed)
        self.anim_section = Section(T("动效"), body, expanded=False)
        self.anim_section.add_widget(self.anim_form)
        inner.addWidget(self.anim_section)

        self.element_host = QWidget(body)
        self.element_layout = QVBoxLayout(self.element_host)
        self.element_layout.setContentsMargins(0, 0, 0, 0)
        self.element_section = Section(T("选中元素的属性"), body)
        self.element_section.add_widget(self.element_host)
        inner.addWidget(self.element_section)

        self.generator_form = GeneratorForm(clip, body)
        self.generator_form.changed.connect(self.changed)
        self.generator_section = Section(T("程序化底板（渐变/纯色）"), body,
                                         expanded=bool(clip.get("generator")))
        self.generator_section.add_widget(self.generator_form)
        inner.addWidget(self.generator_section)

        self.effects_form = EffectsForm(clip, body)
        self.effects_form.changed.connect(self.changed)
        self.effects_section = Section(T("特效（plugin / OFX / DCTL）"), body,
                                       expanded=bool(clip.get("effects")))
        self.effects_section.add_widget(self.effects_form)
        inner.addWidget(self.effects_section)
        inner.addStretch(1)
        outer.addWidget(scroll, 1)

        elements_box = QGroupBox(T("图层（底 → 顶）"), self)
        elements_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        elements_layout = QVBoxLayout(elements_box)
        elements_layout.setContentsMargins(6, 4, 6, 4)
        elements_layout.setSpacing(3)
        self.list = QListWidget(elements_box)
        self.list.setMinimumHeight(120)
        self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.currentItemChanged.connect(lambda *_: self._show_element())
        elements_layout.addWidget(self.list)
        def layer_button(label, icon, fallback, slot, tip, text_only=False):
            button = QToolButton(elements_box)
            button.setText(label)
            if not text_only:
                button.setIcon(_icon(icon, fallback))
            button.setToolTip(tip)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setToolButtonStyle(Qt.ToolButtonTextOnly if text_only
                                      else Qt.ToolButtonTextBesideIcon)
            button.clicked.connect(slot)
            return button

        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.setSpacing(4)
        add_row.addWidget(layer_button(T("文字"), "insert-text", QStyle.SP_FileIcon,
                                       lambda: self.add_element("text"), T("新建文本图层")))
        add_row.addWidget(layer_button(T("形状"), "draw-rectangle",
                                       QStyle.SP_FileDialogDetailedView,
                                       lambda: self.add_element("shape"), T("新建形状图层")))
        elements_layout.addLayout(add_row)
        edit_row = QHBoxLayout()
        edit_row.setContentsMargins(0, 0, 0, 0)
        edit_row.setSpacing(4)
        edit_row.addWidget(layer_button(T("删除"), "", QStyle.SP_TrashIcon,
                                        self.remove_element, T("删除选中图层"), True))
        edit_row.addWidget(layer_button(T("上移"), "", QStyle.SP_ArrowUp,
                                        lambda: self.move_element(-1), T("向上（更靠前）"), True))
        edit_row.addWidget(layer_button(T("下移"), "", QStyle.SP_ArrowDown,
                                        lambda: self.move_element(1), T("向下（更靠后）"), True))
        elements_layout.addLayout(edit_row)
        self.warning = QLabel("")
        self.warning.setWordWrap(True)
        self.warning.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.warning.hide()
        elements_layout.addWidget(self.warning)
        self.list_box = elements_box
        outer.addWidget(elements_box)

        self._rebuild()

    # ---- 数据 ----
    def clip(self) -> dict:
        return self._clip_by_id()

    def _clip_by_id(self) -> dict:
        for clip in self.draft.get("clips") or []:
            if clip.get("id") == self.clip_id:
                return clip
        return (self.draft.get("clips") or [{}])[0]

    def element_ids(self) -> list:
        return list(self._clip_by_id().get("elements") or [])

    def structure(self, template: dict | None = None) -> tuple:
        template = self.draft if template is None else template
        return tuple((clip.get("id"), tuple(clip.get("elements") or []),
                      clip.get("bind"), clip.get("copies"), clip.get("track"),
                      clip.get("plate_track"))
                     for clip in tplmod.clips(template))

    def _names(self, template: dict | None = None) -> tuple:
        template = self.draft if template is None else template
        return tuple((clip.get("id"), clip.get("name") or "")
                     for clip in tplmod.clips(template))

    def _element(self, element_id: str) -> dict | None:
        for element in self.draft.get("elements") or []:
            if element.get("id") == element_id:
                return element
        return None

    # ---- 构建 ----
    def _rebuild(self, select: str = "") -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for element_id in self.element_ids():
            element = self._element(element_id) or {}
            label = "%s  %s" % (element_id, T(element.get("name") or ""))
            self.list.addItem(label)
        self.list.blockSignals(False)
        ids = self.element_ids()
        if not ids:
            return
        index = ids.index(select) if select in ids else 0
        self.list.setCurrentRow(index)
        self._show_element()

    def reload_from_draft(self, select: str = "") -> None:
        """撤销/重做后按草稿重载列表和表单，不能先用旧表单 _flush 覆盖回去。"""
        self._element_forms = {}
        self._slot_forms = {}
        self._form_defaults = {}
        self._rebuild(select=select)

    def _warn(self, text: str) -> None:
        self.warning.setText(text)
        self.warning.setVisible(bool(text))

    def _flush(self) -> None:
        """把当前图层的表单值写回草稿（切换图层/应用前调一次）。"""
        for element_id, form in self._element_forms.items():
            element = self._element(element_id)
            if element is None:
                continue
            defaults = self._form_defaults.get(element_id) or {}
            for key, value in form.values().items():
                if key == "enabled" and element.get("kind") != "shape":
                    continue
                # 表单会把缺省字段“物化”成控件默认值；模板里原本没有的键，
                # 只有真的改过才写回，避免打开对话框就钉死一堆默认值。
                if ((key not in element or element.get(key) in (None, ""))
                        and defaults.get(key) == value):
                    continue
                element[key] = value
        for element_id, form in self._slot_forms.items():
            element = self._element(element_id)
            if element is None:
                continue
            values = {key: str(value or "").strip()
                      for key, value in form.values().items()}
            if not values.get("source"):
                element.pop("slot", None)
                continue
            slot = {"source": values["source"]}
            if values.get("fallback"):
                slot["fallback"] = values["fallback"]
            if values.get("prefix"):
                slot["prefix"] = values["prefix"]
            element["slot"] = slot

    def _show_element(self) -> None:
        self._flush()
        while self.element_layout.count():
            item = self.element_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._element_forms = {}
        self._slot_forms = {}
        self._form_defaults = {}
        row = self.list.currentRow()
        ids = self.element_ids()
        if row < 0 or row >= len(ids):
            return
        element = self._element(ids[row]) or {}
        spec = (self.fields.get("kinds") or {}).get(element.get("kind"), [])
        if not spec:
            return
        form = FieldForm(T(element.get("name") or element["id"]), spec, element, self.element_host,
                         columns=1)
        form.changed.connect(self.changed)
        self.element_layout.addWidget(form)
        self._element_forms[element["id"]] = form
        self._form_defaults[element["id"]] = dict(form.values())
        slot_form = FieldForm(
            T("内容绑定"),
            [{"key": "source", "label": T("数据"),
              "type": "text",
              "placeholder": T("cue.text / cue.speaker.name / field:name / fixed:文字")},
             {"key": "fallback", "label": T("回退"), "type": "text",
              "placeholder": T("数据为空时使用")},
             {"key": "prefix", "label": T("前缀"), "type": "text",
              "placeholder": T("如「记者：」")}],
            element.get("slot") or {}, self.element_host, columns=1)
        slot_form.changed.connect(self.changed)
        self.element_layout.addWidget(slot_form)
        self._slot_forms[element["id"]] = slot_form
        self.selected.emit(element["id"])

    def _composition_changed(self, text: str) -> None:
        value = self.composition_box.currentData()
        if not value or value != text:
            value = text.strip()
        self.clip()["composition"] = str(value or "")
        self.changed.emit()

    # ---- 底板素材 ----
    def browse_media(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, T("选择动画底板"), self.current_media(),
            T("带 Alpha 的视频 (*.mov *.mp4 *.mkv *.webm);;图片 (*.png *.jpg);;所有文件 (*)"))
        if path:
            self._set_media(path)

    def current_media(self) -> str:
        widget = self.clip_form.widgets.get("media")
        return widget.text().strip() if widget is not None else ""

    def _set_media(self, path: str) -> None:
        widget = self.clip_form.widgets.get("media")
        if widget is None:
            return
        widget.blockSignals(True)
        widget.setText(path)
        widget.blockSignals(False)
        self._sync()
        self.changed.emit()

    def apply_offset(self, element_id: str, dx: float, dy: float) -> None:
        element = self._element(element_id)
        if element is None:
            return
        element["dx"] = float(dx)
        element["dy"] = float(dy)
        form = self._element_forms.get(element_id)
        if form is not None:
            for key, value in (("dx", dx), ("dy", dy)):
                widget = form.widgets.get(key)
                if widget is not None:
                    widget.blockSignals(True)
                    widget.setValue(value)
                    widget.blockSignals(False)
        self.changed.emit()

    def apply_resize(self, element_id: str, w: int, h: int, dx: float, dy: float) -> None:
        element = self._element(element_id)
        if element is None:
            return
        element.update({"w": int(w), "h": int(h), "dx": float(dx), "dy": float(dy)})
        form = self._element_forms.get(element_id)
        if form is not None:
            for key, value in (("w", w), ("h", h), ("dx", dx), ("dy", dy)):
                widget = form.widgets.get(key)
                if widget is not None:
                    widget.blockSignals(True)
                    widget.setValue(value)
                    widget.blockSignals(False)
        self.changed.emit()

    def set_element_text(self, element_id: str, text: str) -> None:
        element = self._element(element_id)
        if element is None:
            return
        element["text"] = text
        form = self._element_forms.get(element_id)
        if form is not None and "text" in form.widgets:
            widget = form.widgets["text"]
            widget.blockSignals(True)
            widget.setText(text)
            widget.blockSignals(False)
        self.changed.emit()

    def add_element_dict(self, element: dict) -> None:
        self.draft.setdefault("elements", []).append(element)
        self._clip_by_id().setdefault("elements", []).append(element["id"])
        self._warn("")
        self._rebuild(select=element["id"])
        self.changed.emit()

    def select_by_id(self, element_id: str) -> None:
        ids = self.element_ids()
        if element_id in ids:
            self.list.setCurrentRow(ids.index(element_id))

    def remove_by_id(self, element_id: str) -> None:
        self.select_by_id(element_id)
        self.remove_element()

    def state(self) -> dict:
        """当前剪辑的一层预览数据（供合成预览使用）。"""
        merged = tplmod.normalize(copy.deepcopy(self.draft))
        text, _extras = tplmod.clip_parts(merged, self._clip_by_id(), only_enabled=False)
        plate = tplmod.find(tplmod.resolve(merged), role="plate")
        return {"title": text or {}, "plate": plate or {"enabled": False}}

    # ---- 增删/排序 ----
    def add_element(self, kind: str) -> None:
        self._flush()
        self.snapshot()
        self._warn("")
        used = {element["id"] for element in self.draft.get("elements") or []}
        index = 1
        while "el%d" % index in used:
            index += 1
        element_id = "el%d" % index
        base = dict(tplmod.SHAPE_DEFAULTS if kind == "shape" else tplmod.TEXT_DEFAULTS)
        base.update({"id": element_id, "name": T("形状") if kind == "shape" else T("文字")})
        self.draft["elements"].append(base)
        self._clip_by_id().setdefault("elements", []).append(element_id)
        self.warning.setText("")
        self._rebuild(select=element_id)
        self.changed.emit()

    def remove_element(self) -> None:
        self._flush()
        self.snapshot()
        row = self.list.currentRow()
        ids = self.element_ids()
        if row < 0 or row >= len(ids):
            return
        element_id = ids[row]
        element = self._element(element_id) or {}
        texts = [self._element(value) for value in ids]
        text_count = sum(1 for item in texts if item and item.get("kind") == "text")
        if element.get("kind") == "text" and text_count <= 1:
            self._warn(T("剪辑至少要保留一个文本图层（发布时用它绑定字幕）。"))
            return
        self.draft["elements"] = [item for item in self.draft.get("elements") or []
                                  if item.get("id") != element_id]
        self._clip_by_id()["elements"] = [value for value in ids if value != element_id]
        self.warning.hide()
        self._rebuild()
        self.changed.emit()

    def move_element(self, delta: int) -> None:
        self._flush()
        row = self.list.currentRow()
        ids = self.element_ids()
        target = row + delta
        if row < 0 or not (0 <= target < len(ids)):
            return
        ids[row], ids[target] = ids[target], ids[row]
        self._clip_by_id()["elements"] = ids
        self._rebuild(select=ids[target])
        self.changed.emit()

    # ---- 结果 ----
    def _anim_form_changed(self) -> None:
        # 用户从下拉里换了预设，就以预设为准，丢掉时间条微调的帧数。
        self.anim_custom = False

    def _sync(self, global_fields: bool = True) -> None:
        self._flush()
        if global_fields:
            self.draft["layout"] = self.layout_form.values()
            name = self.anim_form.values().get("animation", "")
            if not self.anim_custom:
                self.draft["animation"] = name
        values = self.clip_form.values()
        clip = self._clip_by_id()
        if values.get("name"):
            clip["name"] = values["name"]
        if "bind" in values:
            bind = values.get("bind") or "cue.text"
            clip["bind"] = ("fixed:" + values.get("fixed", "")) if bind == "fixed" else bind
        if values.get("copies"):
            clip["copies"] = values["copies"]
        if "track" in values:
            clip["track"] = (values.get("track") or "auto").strip() or "auto"
        if "plate_track" in values:
            clip["plate_track"] = (values.get("plate_track") or "auto").strip() or "auto"
        if "media" in values:
            media = values["media"].strip()
            if media or "media" in clip:
                clip["media"] = media
        if "composition" in values:
            composition = values["composition"].strip()
            if composition or "composition" in clip:
                clip["composition"] = composition

    def values(self) -> dict:
        self._sync()
        # 增删剪辑/图层、改顺序/名称 → 结构变了，必须落整份模板；
        # 其余只把与样式文件不同的键写成稀疏覆盖。
        if (self.structure() != self.structure(self.baseline)
                or self._names() != self._names(self.baseline)):
            return {"template": self.draft}
        return tplmod.sparse_diff(self.baseline, self.draft)


def _sample_lines(document) -> tuple:
    """画布/缩略图用的示例文字：取当前文档第一句，按长度拆两行。"""
    for cue in getattr(document, "cues", []) or []:
        text = cue.text.strip()
        if not text:
            continue
        if len(text) <= 12:
            return (text,)
        middle = len(text) // 2
        cut = max(text.rfind("，", 0, middle + 3), text.rfind("。", 0, middle + 3),
                  text.rfind(" ", 0, middle + 3))
        cut = cut + 1 if cut >= 0 else middle
        return (text[:cut], text[cut:])
    return (T("这是一条字幕示例"), T("请检查显示位置"))


USAGE_NAMES = {"subtitle": T("字幕"), "card": T("图文卡"), "nameplate": T("人名条")}
ASSET_NAMES = {"procedural": T("程序化模板"), "composition": T("合成引用")}


class TemplateTimeline(QWidget):
    """模板的入场/出场时间条：拖两端手柄改淡入淡出帧数。

    模板动效原本只能选一个预设名；这里允许在不换预设的前提下微调
    in_frames/out_frames，发布器仍然用同一套关键帧。
    """

    changed = Signal(int, int)

    MARGIN = 10
    TOTAL = 3.0

    def __init__(self, fps: float = 25.0, parent=None):
        super().__init__(parent)
        self.fps = float(fps or 25.0)
        self.in_frames = 0
        self.out_frames = 0
        self.dragging = ""
        self.scope = T("基础文字层")
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(T("拖动两端调整入场/出场；模板动效仍按剪辑时长取关键帧"))

    def set_scope(self, text: str, enabled: bool = True) -> None:
        """说明这条时间条作用于哪些图层，并在能力不适用时禁用。"""
        self.scope = str(text or "")
        self.scope_enabled = enabled
        self.setEnabled(bool(enabled))
        self.setToolTip(T("作用于：%s") % self.scope if enabled
                        else T("%s，不使用入场/出场") % self.scope)

    def sizeHint(self) -> QSize:
        return QSize(420, 68)

    def set_values(self, in_frames: int, out_frames: int, fps: float | None = None) -> None:
        if fps:
            self.fps = float(fps)
        limit = int(self.TOTAL * self.fps * 0.45)
        self.in_frames = max(0, min(limit, int(in_frames or 0)))
        self.out_frames = max(0, min(limit, int(out_frames or 0)))
        self.update()

    def apply_frames(self, in_frames: int, out_frames: int) -> None:
        self.set_values(in_frames, out_frames)
        self.changed.emit(self.in_frames, self.out_frames)

    def _x(self, seconds: float) -> float:
        usable = max(1.0, self.width() - 2 * self.MARGIN)
        return self.MARGIN + usable * max(0.0, min(self.TOTAL, seconds)) / self.TOTAL

    def _seconds(self, x: float) -> float:
        usable = max(1.0, self.width() - 2 * self.MARGIN)
        return max(0.0, min(1.0, (x - self.MARGIN) / usable)) * self.TOTAL

    def _handles(self) -> tuple:
        end = self.TOTAL - self.out_frames / self.fps
        return self._x(self.in_frames / self.fps), self._x(end)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        frame = QRectF(1, 1, self.width() - 2, self.height() - 2)
        painter.setPen(QPen(theme.color("border")))
        painter.setBrush(theme.color("timeline_bg"))
        painter.drawRoundedRect(frame, 6, 6)

        active = self.isEnabled()
        painter.setPen(theme.color("lane_text") if active else theme.color("muted"))
        font = painter.font()
        font.setPointSize(8)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(self.MARGIN, 3, 90, 14), Qt.AlignLeft | Qt.AlignVCenter,
                         T("剪辑动画"))
        font.setBold(False)
        font.setPointSize(7)
        painter.setFont(font)
        colour = theme.color("warning") if T("文字") in self.scope else (
            theme.color("wave_cursor") if T("全部") in self.scope
            else theme.color("muted"))
        painter.setPen(colour if active else theme.color("muted"))
        painter.drawText(QRectF(self.width() - 250 - self.MARGIN, 3, 250, 14),
                         Qt.AlignRight | Qt.AlignVCenter, T("作用于 %s") % self.scope)

        for step in range(7):
            x = self._x(step * 0.5)
            painter.setPen(QPen(theme.color("border"), 1))
            painter.drawLine(QPointF(x, 34), QPointF(x, self.height() - 8))
            painter.setPen(theme.color("muted"))
            painter.drawText(QRectF(x - 16, 18, 32, 14), Qt.AlignCenter,
                             "%.1fs" % (step * 0.5))

        in_x = self._x(self.in_frames / self.fps)
        out_x = self._x(self.TOTAL - self.out_frames / self.fps)
        top = 36
        bottom = self.height() - 10
        painter.setPen(Qt.NoPen)
        in_colour = theme.color("wave_cursor")
        in_band = QColor(in_colour)
        in_band.setAlpha(90)
        painter.setBrush(in_band)
        painter.drawRect(QRectF(self.MARGIN, top, in_x - self.MARGIN, bottom - top))
        out_colour = theme.color("warning")
        out_band = QColor(out_colour)
        out_band.setAlpha(90)
        painter.setBrush(out_band)
        painter.drawRect(QRectF(out_x, top, self._x(self.TOTAL) - out_x, bottom - top))

        for x, color in ((in_x, in_colour), (out_x, out_colour)):
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(x, top - 4), QPointF(x, bottom + 2))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(x, bottom + 2), 4, 4)

        painter.setPen(theme.color("lane_text") if active else theme.color("muted"))
        font = painter.font()
        font.setPointSize(8)
        painter.setFont(font)
        painter.drawText(QRectF(self.MARGIN + 4, top + 2, 240, 16), Qt.AlignLeft | Qt.AlignVCenter,
                         T("入场 %.2fs · 出场 %.2fs") % (self.in_frames / self.fps,
                                                       self.out_frames / self.fps))

    def _hit(self, x: float) -> str:
        in_x, out_x = self._handles()
        if abs(x - in_x) <= 8:
            return "in"
        if abs(x - out_x) <= 8:
            return "out"
        return ""

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.dragging = self._hit(event.position().x())
            if self.dragging:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self.dragging:
            super().mouseMoveEvent(event)
            return
        seconds = self._seconds(event.position().x())
        if self.dragging == "in":
            self.in_frames = max(0, int(round(seconds * self.fps)))
        else:
            self.out_frames = max(0, int(round((self.TOTAL - seconds) * self.fps)))
        limit = int(self.TOTAL * self.fps * 0.45)
        self.in_frames = min(limit, self.in_frames)
        self.out_frames = min(limit, self.out_frames)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging:
            self.dragging = ""
            self.changed.emit(self.in_frames, self.out_frames)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class StyleDialog(QDialog):
    def __init__(self, document, parent=None, compositions=None, template=None,
                 template_mode: bool = False, usage: str = ""):
        super().__init__(parent)
        self.template_mode = bool(template_mode)
        self.usage = str(usage or (tplmod.infer_usage(template)
                                   if template is not None else "subtitle"))
        if self.usage not in USAGE_NAMES:
            self.usage = "subtitle"
        if self.template_mode:
            self.setWindowTitle(T("标题设计器 · %s模板") % USAGE_NAMES[self.usage])
        elif self.usage == "subtitle":
            self.setWindowTitle(T("标题设计器 · 字幕与人名条"))
        else:
            self.setWindowTitle(T("标题设计器 · %s") % USAGE_NAMES[self.usage])
        self.compositions = list(compositions or [])
        self.setMinimumSize(1240, 740)
        self.resize(1280, 800)
        self.document = document
        self.sample_lines = _sample_lines(document)
        self.reset = False
        self.saved_template = ""
        self.fields = docmod.load_fields()

        self.base_template = tplmod.normalize(
            copy.deepcopy(template) if template is not None
            else docmod.load_style(document.style or ""))
        self.style_template = (copy.deepcopy(self.base_template)
                               if template is not None
                               else tplmod.apply_override(
                                   copy.deepcopy(self.base_template),
                                   document.style_override))
        self.draft = self.style_template
        self.base_nameplate = tplmod.normalize(docmod.nameplate_spec_for(document))
        self.spec = docmod.nameplate_spec_for(document)
        self.page_for: dict = {}
        self.sub_page = None
        self.initial_structure = self._structure()
        self.card_form = None
        if self.usage == "card":
            self.card_form = FieldForm(T("卡片元数据"), self.fields.get("card") or [],
                                       self.draft.get("card") or {}, self, columns=2)
            self.card_form.changed.connect(self._refresh_shared)
        self.nameplate_form = None
        if self.usage == "nameplate" and self.template_mode:
            self.nameplate_form = FieldForm(
                T("人名条规则"),
                (self.fields.get("extras") or {}).get("nameplate") or [],
                self.draft, self, columns=2)
            self.nameplate_form.changed.connect(self._refresh_shared)
        self.asset = tplmod.template_asset(self.draft)
        self.designer_hint = QLabel("")
        self.designer_hint.setWordWrap(True)
        theme.muted(self.designer_hint)
        if self.usage == "subtitle" and not self.template_mode:
            usage_text = T("字幕 + 人名条")
        else:
            usage_text = USAGE_NAMES[self.usage]
        self.designer_hint.setText(T("用途：%s · %s · 资产：%s") % (
            usage_text,
            T("模板") if self.template_mode else T("文档覆盖"),
            ASSET_NAMES.get(self.asset, self.asset)))

        outer = QGridLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setHorizontalSpacing(6)
        outer.setVerticalSpacing(6)
        body = QWidget(self)
        body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer.addWidget(body, 0, 0)
        outer.setRowStretch(0, 1)
        columns = QHBoxLayout(body)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(8)

        self.clip_box = QComboBox(body)
        self.clip_box.setMinimumWidth(140)
        self.clip_box.setToolTip(T("输出剪辑"))

        self.stack = QStackedWidget(body)

        right = QWidget(body)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)
        tool_row = QHBoxLayout()
        tool_row.setContentsMargins(0, 0, 0, 0)
        self.tool_buttons = QButtonGroup(self)
        self.tool_buttons.setExclusive(True)
        for label, tool, icon_name, fallback, tip in (
                (T("选择"), "select", "transform-move", QStyle.SP_ArrowRight, T("选择/移动")),
                (T("文字"), "text", "insert-text", QStyle.SP_FileIcon, T("点击放置文本图层")),
                (T("矩形"), "rect", "draw-rectangle", QStyle.SP_FileDialogDetailedView,
                 T("拖拽画矩形")),
                (T("圆角"), "rounded", "draw-rounded-rectangle", QStyle.SP_FileDialogListView,
                 T("拖拽画圆角矩形")),
                (T("椭圆"), "ellipse", "draw-ellipse", QStyle.SP_DialogApplyButton,
                 T("拖拽画椭圆"))):
            button = QPushButton(label)
            button.setIcon(_icon(icon_name, fallback))
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setChecked(tool == "select")
            button.setFixedWidth(64)
            button.clicked.connect(lambda _checked=False, value=tool: self.canvas.set_tool(value))
            self.tool_buttons.addButton(button)
            tool_row.addWidget(button)
        undo_button = QToolButton()
        undo_button.setIcon(_icon("edit-undo", QStyle.SP_ArrowBack))
        undo_button.setToolTip(T("撤销（Ctrl+Z）"))
        undo_button.clicked.connect(lambda: self.canvas.undo())
        undo_button.setEnabled(False)
        self.undo_button = undo_button
        redo_button = QToolButton()
        redo_button.setIcon(_icon("edit-redo", QStyle.SP_ArrowForward))
        redo_button.setToolTip(T("重做（Ctrl+Y）"))
        redo_button.clicked.connect(lambda: self.canvas.redo())
        redo_button.setEnabled(False)
        self.redo_button = redo_button
        tool_row.addWidget(undo_button)
        tool_row.addWidget(redo_button)
        self.guides_box = QToolButton()
        self.guides_box.setCheckable(True)
        self.guides_box.setChecked(True)
        self.guides_box.setIcon(_icon("view-grid", QStyle.SP_FileDialogListView))
        self.guides_box.setToolTip(T("参考线"))
        tool_row.addWidget(self.guides_box)
        self.align_button = QToolButton()
        self.align_button.setText(T("对齐"))
        self.align_button.setFixedWidth(54)
        self.align_button.setPopupMode(QToolButton.InstantPopup)
        self.align_button.setIcon(_icon("format-justify-center", QStyle.SP_FileDialogListView))
        align_menu = QMenu(self.align_button)
        for label, mode, icon_name in ((T("左对齐"), "left", "format-justify-left"),
                                       (T("水平居中"), "center_x", "format-justify-center"),
                                       (T("右对齐"), "right", "format-justify-right"),
                                       (T("顶对齐"), "top", "go-top"),
                                       (T("垂直居中"), "middle", "format-justify-center"),
                                       (T("底对齐"), "bottom", "go-bottom"),
                                       (T("画面居中"), "center", "zoom-fit-best")):
            action = align_menu.addAction(theme.icon(icon_name), label)
            action.triggered.connect(lambda _checked=False, value=mode:
                                     self.canvas.align_selected(value))
        self.align_button.setMenu(align_menu)
        self.align_button.setToolTip(T("对齐画面"))
        tool_row.addWidget(self.align_button)
        right_layout.addLayout(tool_row)
        self.canvas = CanvasEditor(right)
        self.canvas.undoRedoState.connect(
            lambda undo, redo: (self.undo_button.setEnabled(undo),
                                self.redo_button.setEnabled(redo)))
        self.canvas.changed.connect(self._canvas_restored)
        self.canvas.setMinimumWidth(460)
        right_layout.addWidget(self.canvas, 1)
        self.timeline = TemplateTimeline(getattr(document, "fps", 25.0), right)
        self._timeline_page = None
        self.timeline.changed.connect(self._timeline_changed)
        right_layout.addWidget(self.timeline)
        np_page = QWidget(self)
        np_layout = QVBoxLayout(np_page)
        np_layout.setContentsMargins(0, 0, 0, 0)
        self.np_enabled = QCheckBox(T("启用（独立轨）"))
        self.np_enabled.setChecked(bool(document.nameplate))
        np_layout.addWidget(self.np_enabled)
        self.np_page = ClipPage(self.spec, "nameplate", self.fields,
                                (T("张三"), T("某村村民")), np_page,
                                clip_fields=[{"key": "name", "label": T("名称"), "type": "text"},
                                             {"key": "track", "label": T("轨道"), "type": "text",
                                              "placeholder": "auto / above / V3",
                                              "tooltip": T("auto=字幕轨上面一条；above=同 auto（兼容旧模板）；V3=指定轨（需已存在）")},
                                             {"key": "plate_track", "label": T("底板轨"),
                                              "type": "text", "placeholder": "auto / V2",
                                              "tooltip": T("仅对含动画或合成底板的剪辑生效；填写相同轨道可共享底板")},
                                             {"key": "media", "label": T("动画底板"),
                                              "type": "text"}],
                                compositions=self.compositions,
                                baseline=self.base_nameplate,
                                snapshot=lambda: self.canvas.snapshot())
        self.np_rules_form = FieldForm(
            T("合并规则"),
            (self.fields.get("extras") or {}).get("nameplate") or [],
            self.spec, np_page, columns=2)
        np_layout.addWidget(self.np_rules_form)
        np_layout.addWidget(self.np_page, 1)
        self.stack.addWidget(np_page)
        self.np_container = np_page
        self.np_enabled.toggled.connect(self._refresh_shared)
        self.np_page.changed.connect(self._refresh_shared)
        self.np_page.selected.connect(self.canvas.set_selected)
        if self.template_mode:
            # 模板编辑只改模板本身，人名条是文档级设置，不在这里出现。
            self.stack.removeWidget(np_page)
            np_page.hide()
            self.np_container.hide()
            self.np_page = None

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addWidget(QLabel(T("剪辑")))
        actions.addWidget(self.clip_box, 1)
        add_button = QPushButton()
        add_button.setIcon(_icon("list-add", QStyle.SP_FileDialogNewFolder))
        add_button.setFixedWidth(26)
        add_button.setToolTip(T("新增剪辑"))
        add_button.clicked.connect(self.add_static_clip)
        copy_button = QPushButton()
        copy_button.setIcon(_icon("edit-copy", QStyle.SP_FileIcon))
        copy_button.setToolTip(T("复制剪辑"))
        copy_button.clicked.connect(self.duplicate_clip)
        remove_button = QPushButton()
        remove_button.setIcon(_icon("edit-delete", QStyle.SP_TrashIcon))
        remove_button.setToolTip(T("删除剪辑"))
        remove_button.clicked.connect(self.remove_clip)
        actions.addWidget(add_button)
        actions.addWidget(copy_button)
        actions.addWidget(remove_button)
        self.clip_warning = QLabel("")
        self.clip_warning.setWordWrap(True)
        self.clip_warning.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clip_warning.hide()

        left = QWidget(body)
        left.setMinimumWidth(190)
        left.setMaximumWidth(250)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)
        left_layout.addLayout(actions)
        self.layer_host = QWidget(left)
        self.layer_layout = QVBoxLayout(self.layer_host)
        self.layer_layout.setContentsMargins(0, 0, 0, 0)
        self.layer_layout.setSpacing(4)
        left_layout.addWidget(self.layer_host, 1)
        left_layout.addWidget(self.clip_warning)
        self._mounted_box = None

        properties = QWidget(body)
        properties.setMinimumWidth(330)
        properties.setMaximumWidth(430)
        properties_layout = QVBoxLayout(properties)
        properties_layout.setContentsMargins(0, 0, 0, 0)
        properties_layout.setSpacing(4)
        properties_layout.addWidget(self.designer_hint)
        if self.card_form is not None:
            properties_layout.addWidget(self.card_form)
        if self.nameplate_form is not None:
            properties_layout.addWidget(self.nameplate_form)
        properties_layout.addWidget(self.stack, 1)
        columns.addWidget(left, 1)
        columns.addWidget(right, 3)
        columns.addWidget(properties, 2)

        self.clip_box.currentIndexChanged.connect(self._select_clip)
        self.canvas.selectedChanged.connect(self._canvas_selected)
        self.canvas.moveRequested.connect(self._canvas_move)
        self.canvas.resizeRequested.connect(self._canvas_resize)
        self.canvas.textRequested.connect(self._canvas_text)
        self.canvas.createRequested.connect(self._canvas_create)
        self.canvas.deleteRequested.connect(self._canvas_delete)
        self.guides_box.toggled.connect(self.canvas.set_guides)
        self._build_list()

        buttons = QDialogButtonBox()
        self.template_buttons = buttons
        self.apply_button = buttons.addButton(
            T("保存模板") if self.template_mode else T("应用"), QDialogButtonBox.AcceptRole)
        self.reset_button = buttons.addButton(T("恢复默认"), QDialogButtonBox.ResetRole)
        self.template_button = buttons.addButton(T("另存为模板…"), QDialogButtonBox.ActionRole)
        buttons.addButton(T("取消"), QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.template_button.clicked.connect(self._save_template)
        if self.template_mode:
            self.template_button.hide()
            self.reset_button.hide()
        self.reset_button.clicked.connect(self._reset)
        outer.addWidget(buttons, 1, 0)
        self._refresh_shared()

    def resizeEvent(self, event) -> None:
        """最大化/自由缩放后强制重排一次，避免旧几何遗留造成上下留白。"""
        super().resizeEvent(event)
        layout = self.layout()
        if layout is not None:
            layout.activate()

    def _refresh_shared(self, *_args) -> None:
        """画布是主编辑器：数据一变就重画。"""
        self.canvas.update()

    def current_page(self):
        index = self.clip_box.currentIndex()
        clips = tplmod.clips(self.draft)
        if 0 <= index < len(clips):
            return self.page_for.get(clips[index]["id"])
        return self.np_page

    def _canvas_selected(self, element_id: str) -> None:
        page = self.current_page()
        if page is not None:
            page.select_by_id(element_id)

    def _canvas_move(self, element_id: str, dx: float, dy: float) -> None:
        page = self.current_page()
        if page is not None:
            page.apply_offset(element_id, dx, dy)
        self.canvas.update()

    def _canvas_resize(self, element_id: str, w: int, h: int, dx: float, dy: float) -> None:
        page = self.current_page()
        if page is not None:
            page.apply_resize(element_id, w, h, dx, dy)
        self.canvas.update()

    def _canvas_text(self, element_id: str, text: str) -> None:
        self.canvas.snapshot()
        page = self.current_page()
        if page is not None:
            page.set_element_text(element_id, text)
        self.canvas.update()

    def _canvas_create(self, element: dict) -> None:
        self.canvas.snapshot()
        page = self.current_page()
        if page is not None:
            page.add_element_dict(element)
            self.canvas.set_selected(element["id"])
        self.canvas.update()

    def _canvas_restored(self) -> None:
        """画布撤销/重做后，右栏表单与图层列表跟着回到草稿状态。"""
        page = self.current_page()
        if page is not None:
            page.reload_from_draft(select=self.canvas.selected_id)
        self._refresh_shared()

    def _canvas_delete(self, element_id: str) -> None:
        self.canvas.snapshot()
        page = self.current_page()
        if page is not None:
            page.remove_by_id(element_id)
        self.canvas.update()

    def _pages_in_order(self) -> list:
        pages = []
        for clip in tplmod.clips(self.draft):
            page = self.page_for.get(clip["id"])
            if page is not None:
                pages.append(page)
        return pages

    def _ensure_page(self, clip: dict) -> ClipPage:
        page = self.page_for.get(clip["id"])
        if page is None:
            clip_fields = (self.fields.get("clip_card")
                           if self.usage in ("card", "nameplate") else None)
            page = ClipPage(self.draft, clip["id"], self.fields,
                            self.sample_lines, self, share=True,
                            clip_fields=clip_fields,
                            compositions=self.compositions,
                            baseline=self.base_template,
                            snapshot=lambda: self.canvas.snapshot())
            page.changed.connect(self._refresh_shared)
            page.selected.connect(self.canvas.set_selected)
            page.anim_form.changed.connect(lambda page=page: self._sync_timeline(page))
            self.stack.addWidget(page)
            self.page_for[clip["id"]] = page
        return page

    def _build_list(self, select: int = 0) -> None:
        clips = tplmod.clips(self.draft)
        for clip in clips:
            self._ensure_page(clip)
        self.clip_box.blockSignals(True)
        self.clip_box.clear()
        for clip in clips:
            self.clip_box.addItem(clip.get("name") or clip["id"], clip["id"])
        if not self.template_mode:
            self.clip_box.addItem(T("人名条"), "nameplate")
        self.clip_box.blockSignals(False)
        self.clip_box.setCurrentIndex(max(0, min(select, self.clip_box.count() - 1)))
        self._select_clip(self.clip_box.currentIndex())

    def _mount_layers(self, page) -> None:
        """把当前剪辑的图层列表挂到左侧；各页自己保留数据与按钮。"""
        box = getattr(page, "list_box", None)
        if box is None:
            return
        if box is self._mounted_box:
            return
        if self._mounted_box is not None:
            self._mounted_box.hide()
            self.layer_layout.removeWidget(self._mounted_box)
        layout = page.layout()
        if layout is not None:
            layout.removeWidget(box)
        box.setParent(self.layer_host)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.layer_layout.addWidget(box, 1)
        box.show()
        self._mounted_box = box

    def _select_clip(self, index: int) -> None:
        self._warn_clip("")
        clips = tplmod.clips(self.draft)
        if 0 <= index < len(clips):
            page = self._ensure_page(clips[index])
            self.sub_page = page
            self.stack.setCurrentWidget(page)
            self._mount_layers(page)
            self.canvas.set_lines(page.lines)
            self.canvas.set_template(page.draft, page.clip_id)
            self._sync_timeline(page)
        else:
            self.stack.setCurrentWidget(self.np_container)
            self._mount_layers(self.np_page)
            self.canvas.set_lines(self.np_page.lines)
            self.canvas.set_template(self.np_page.draft, "nameplate")
            self._sync_timeline(self.np_page)
        self._refresh_shared()

    def _sync_timeline(self, page) -> None:
        self._timeline_page = page
        anim = docmod.load_animation((page.draft or {}).get("animation"))
        anim = anim if isinstance(anim, dict) else {}
        self.timeline.set_values(int(anim.get("in_frames") or 0),
                                 int(anim.get("out_frames") or 0),
                                 getattr(self.document, "fps", 25.0))
        if page is getattr(self, "np_page", None):
            self.timeline.set_scope(T("文字层 + 底板"))
            return
        usage = tplmod.infer_usage(self.base_template)
        if usage == "card":
            if tplmod.presentation_of(self.base_template) == "pages":
                self.timeline.set_scope(T("翻页卡页间转场"), False)
            else:
                self.timeline.set_scope(T("全部图层（文字 + 形状）"))
        elif usage == "nameplate":
            self.timeline.set_scope(T("文字层 + 底板"))
        else:
            self.timeline.set_scope(T("基础文字层（底板按块）"))

    def _timeline_changed(self, in_frames: int, out_frames: int) -> None:
        page = self._timeline_page or getattr(self, "sub_page", None)
        if page is None:
            return
        page._sync()
        anim = docmod.load_animation((page.draft or {}).get("animation"))
        anim = dict(anim) if isinstance(anim, dict) else {}
        anim["in_frames"] = int(in_frames)
        anim["out_frames"] = int(out_frames)
        anim["name"] = str(page.anim_form.values().get("animation") or "")
        page.draft["animation"] = anim
        page.anim_custom = True
        page.changed.emit()

    def _warn_clip(self, text: str) -> None:
        self.clip_warning.setText(text)
        self.clip_warning.setVisible(bool(text))

    def add_static_clip(self) -> None:
        """新增“固定文本”剪辑：不复制、绑 fixed:…、放在字幕轨上面一条。"""
        clips = tplmod.clips(self.draft)
        used = {clip["id"] for clip in clips}
        index = 1
        while "label%d" % index in used:
            index += 1
        clip_id = "label%d" % index
        used_elements = {element["id"] for element in self.draft.get("elements") or []}
        element_index = 1
        while "el%d" % element_index in used_elements:
            element_index += 1
        element_id = "el%d" % element_index
        element = dict(tplmod.TEXT_DEFAULTS, id=element_id, name=T("固定文本"),
                       role="label", size=28, color="#ffffff")
        self.draft.setdefault("elements", []).append(element)
        clips.append({"id": clip_id, "name": T("固定文本"), "role": "label",
                      "elements": [element_id], "bind": T("fixed:直播中"),
                      "copies": "none", "track": "above"})
        self.draft["clips"] = clips
        self._warn_clip("")
        self._build_list(select=len(clips) - 1)

    def duplicate_clip(self) -> None:
        """复制当前剪辑：图层也克隆一份（新 id），改副本不影响原件。"""
        row = self.clip_box.currentIndex()
        clips = tplmod.clips(self.draft)
        if not (0 <= row < len(clips)):
            return
        source = clips[row]
        if source.get("role") == "subtitle":
            self._warn_clip(T("字幕剪辑不可复制（发布时仅使用第一个字幕剪辑）。"))
            return
        used_clips = {clip["id"] for clip in clips}
        used_elements = {element["id"] for element in self.draft.get("elements") or []}
        clip_index = 2
        while "%s-copy%d" % (source["id"], clip_index) in used_clips:
            clip_index += 1
        clones = []
        for element_id in source.get("elements") or []:
            element = next((item for item in self.draft["elements"]
                            if item["id"] == element_id), None)
            if element is None:
                continue
            element_index = 1
            while "el%d" % element_index in used_elements:
                element_index += 1
            clone_id = "el%d" % element_index
            used_elements.add(clone_id)
            clone = copy.deepcopy(element)
            clone["id"] = clone_id
            clone["name"] = T("%s 副本") % (element.get("name") or element_id)
            self.draft["elements"].append(clone)
            clones.append(clone_id)
        if not clones:
            return
        copy_clip = copy.deepcopy(source)
        copy_clip["id"] = "%s-copy%d" % (source["id"], clip_index)
        copy_clip["name"] = T("%s 副本") % (source.get("name") or source["id"])
        copy_clip["elements"] = clones
        clips.insert(row + 1, copy_clip)
        self.draft["clips"] = clips
        self._warn_clip("")
        self._build_list(select=row + 1)

    def remove_clip(self) -> None:
        row = self.clip_box.currentIndex()
        clips = tplmod.clips(self.draft)
        if not (0 <= row < len(clips)):
            return
        clip = clips[row]
        if clip.get("role") == "subtitle":
            self._warn_clip(T("字幕剪辑不可删除（发布时用于绑定字幕）。"))
            return
        shared = {element_id for other in clips if other is not clip
                  for element_id in other.get("elements") or []}
        for element_id in clip.get("elements") or []:
            if element_id in shared:
                continue
            self.draft["elements"] = [element for element in self.draft.get("elements") or []
                                      if element.get("id") != element_id]
        self.draft["clips"] = [other for other in clips if other is not clip]
        page = self.page_for.pop(clip["id"], None)
        if page is not None:
            self.stack.removeWidget(page)
            page.deleteLater()
        self._warn_clip("")
        self._build_list(select=max(0, row - 1))

    # ---- 结果 ----
    def _structure(self) -> tuple:
        return tuple((clip.get("id"), tuple(clip.get("elements") or []),
                      clip.get("bind"), clip.get("copies"), clip.get("track"),
                      clip.get("plate_track"))
                     for clip in tplmod.clips(self.draft))

    def override(self) -> dict:
        # 每个剪辑页都写回共享 draft：轨道/名称之类只改了非当前页时也要生效。
        # 非当前页只写自己的剪辑字段与图层，不拿旧表单覆盖全局 layout/animation。
        for page in self.page_for.values():
            page._sync(global_fields=False)
        if self.sub_page is not None:
            self.sub_page._sync()
        return self.sub_page.values() if self.sub_page is not None else {}

    def full_template(self) -> dict:
        """模板编辑模式下的完整模板（所有剪辑页先写回草稿）。"""
        for page in self.page_for.values():
            page._sync(global_fields=False)
        if self.sub_page is not None:
            self.sub_page._sync()
        if self.card_form is not None:
            card = dict(self.draft.get("card") or {})
            card.update(self.card_form.values())
            self.draft["card"] = card
            self.draft["usage"] = "card"
        if self.nameplate_form is not None:
            self.draft.update(self.nameplate_form.values())
            self.draft["usage"] = "nameplate"
        return tplmod.normalize(copy.deepcopy(self.draft))

    def nameplate_override(self) -> dict:
        values = self.np_page.values() if self.np_page is not None else {}
        if self.np_rules_form is not None:
            changed = {key: value for key, value in self.np_rules_form.values().items()
                       if self.spec.get(key) != value}
            if changed:
                if isinstance(values.get("template"), dict):
                    values["template"].update(changed)
                else:
                    values.update(changed)
        return values

    def _reset(self) -> None:
        self.reset = True
        self.accept()

    def _save_template(self) -> None:
        name, ok = QInputDialog.getText(self, T("另存为模板"), T("模板名字："))
        if not ok or not name.strip():
            return
        name = name.strip()
        slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", name).strip("-") or "template"
        merged = self.full_template()
        merged["name"] = name
        merged["template"] = True
        if self.usage == "card":
            candidate = docmod.unique_card_template_id(slug)
            merged["id"] = "cards/%s" % candidate
            merged["usage"] = "card"
            docmod.save_card_template(candidate, merged, name)
        elif self.usage == "nameplate":
            candidate = docmod.unique_nameplate_template_id(slug)
            merged["id"] = candidate
            merged["usage"] = "nameplate"
            docmod.save_nameplate_template(candidate, merged, name)
        else:
            existing = set(docmod.style_ids())
            candidate = slug
            index = 2
            while candidate in existing:
                candidate = "%s-%d" % (slug, index)
                index += 1
            merged["id"] = candidate
            docmod.save_template(merged, candidate, name)
        self.saved_template = candidate
        self.accept()


# 统一入口的新名字；旧代码继续用 StyleDialog（同一实现）。
TitleDesigner = StyleDialog
