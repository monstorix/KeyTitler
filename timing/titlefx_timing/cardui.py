# SPDX-License-Identifier: GPL-3.0-or-later
"""定时图文卡：列表页签与编辑对话框（M3）。

卡片是时间线上独立于台词表的对象：一张卡一条（或一组）Title 剪辑。
本模块只负责编辑 `doc.Card`，发布仍由 `publish.publish_cards` 完成。
"""

from __future__ import annotations

from .i18n import T

import copy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QInputDialog, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import doc as docmod
from . import template as tplmod
from . import theme
from .canvas import CanvasEditor
from .preview import PreviewLabel, Previewer
from .publish import _apply_card_positions, _cue_value, _wrap_card_text

TRANSITIONS = ("wipe", "push", "cross_dissolve")


def _clip_id(template: dict) -> str:
    for clip in template.get("clips") or []:
        if clip.get("id"):
            return str(clip["id"])
    return ""


def _clip(template: dict) -> dict:
    for clip in template.get("clips") or []:
        if clip.get("id") == _clip_id(template):
            return clip
    return {}


def _text_elements(template: dict) -> list:
    return [element for element in tplmod.clip_elements(template, _clip(template))
            if element.get("kind") == "text" and element.get("enabled", True)]


def _mode(template: dict) -> str:
    return str((template.get("card") or {}).get("mode") or "static")


def _as_text(value) -> str:
    if isinstance(value, (list, tuple)):
        return "\n".join(str(item) for item in value)
    return str(value or "")


def _scroll_hint(template: dict, text: str, fps: float) -> str:
    width = int((template.get("card") or {}).get("wrap") or 0)
    lines = 0
    for part in str(text or "").splitlines():
        wrapped = _wrap_card_text(part, width) if width > 0 else part
        lines += max(1, len(wrapped.splitlines()))
    if not lines:
        return T("滚动时长按行数估算")
    seconds = 3.0 + 2.0 * lines
    frames = int(round(max(1.0, fps) * seconds))
    return T("滚动速度：约 %d 行，建议至少 %d 帧（%.1f 秒）") % (lines, frames, seconds)


class CardDialog(QDialog):
    """一张图文卡的编辑框：模板、时间、字段、轨道、翻页转场、预览。"""

    def __init__(self, document, card=None, template_id: str = "", parent=None,
                 start_frame: int | None = None, kino=None, compositions=()):
        super().__init__(parent)
        self.document = document
        self.card = card
        self.kino = kino
        self.compositions = list(compositions or ())
        self._start_frame = (max(0, int(start_frame))
                             if start_frame is not None else None)
        self._fields = copy.deepcopy((card.fields if card else {}) or {})
        self._template_id = (card.template if card and card.template else
                             template_id or "")
        self._positions = copy.deepcopy((card.positions if card else {}) or {})
        self._result: dict | None = None
        self.setWindowTitle(T("卡片高级编辑") if card else T("新建图文卡"))
        self.resize(1080, 680)

        self.template_box = QComboBox()
        ids = docmod.card_template_ids()
        if self._template_id and self._template_id not in ids:
            ids.insert(0, self._template_id)
        for item in ids:
            self.template_box.addItem(item, item)
        if self._template_id:
            index = self.template_box.findData(self._template_id)
            if index >= 0:
                self.template_box.setCurrentIndex(index)
        self.template_box.currentIndexChanged.connect(self._on_template_changed)
        self.save_template_button = QPushButton(T("存为模板…"))
        self.save_template_button.setToolTip(T("另存为用户模板"))
        self.save_template_button.clicked.connect(self._save_template)
        self.edit_template_button = QPushButton(T("编辑模板…"))
        self.edit_template_button.setToolTip(T("编辑模板"))
        self.edit_template_button.clicked.connect(self._edit_template)
        template_row = QHBoxLayout()
        template_row.addWidget(self.template_box, 1)
        template_row.addWidget(self.edit_template_button)
        template_row.addWidget(self.save_template_button)

        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 10_000_000)
        self.start_spin.setSuffix(T(" 帧"))
        self.end_spin = QSpinBox()
        self.end_spin.setRange(0, 10_000_000)
        self.end_spin.setSuffix(T(" 帧"))
        start = card.start if card else (self._start_frame or 0)
        end = card.end if card else start + max(1, int(round(document.fps * 3)))
        self.start_spin.setValue(int(start))
        self.end_spin.setValue(int(end))

        self.track_edit = QLineEdit(card.track if card else "")
        self.track_edit.setPlaceholderText("auto / V4")

        document.ensure_cue_uids()
        self.cue_box = QComboBox()
        self.cue_box.addItem(T("不绑定"), -1)
        for index, cue in enumerate(document.cues):
            if not cue.text.strip():
                continue
            label = "%d  %s  %s" % (index + 1,
                                    docmod.format_tc(cue.start, document.fps),
                                    cue.text[:18])
            self.cue_box.addItem(label, int(cue.uid))
        if card:
            wanted = int(card.cue_uid or 0)
            if not wanted and 0 <= int(card.cue) < len(document.cues):
                wanted = int(document.cues[int(card.cue)].uid)
            at = self.cue_box.findData(wanted)
            if at >= 0:
                self.cue_box.setCurrentIndex(at)
        self.cue_box.currentIndexChanged.connect(self._update_preview)

        self.transition_box = QComboBox()
        for item in TRANSITIONS:
            self.transition_box.addItem(item, item)
        self.frames_spin = QSpinBox()
        self.frames_spin.setRange(1, 60)
        self.frames_spin.setValue(int(((card.transition if card else {}) or {}).get("frames") or 12))

        form = QFormLayout()
        form.addRow(T("模板"), template_row)
        form.addRow(T("开始"), self.start_spin)
        form.addRow(T("结束"), self.end_spin)
        form.addRow(T("轨道"), self.track_edit)
        form.addRow(T("绑定字幕句"), self.cue_box)
        form.addRow(T("转场"), self.transition_box)
        form.addRow(T("转场时长"), self.frames_spin)
        self.look_button = QPushButton(T("看开始帧"))
        self.look_button.setToolTip(T("预览开始帧"))
        self.look_button.clicked.connect(self._show_start_frame)
        self.now_button = QPushButton(T("用当前播放头"))
        self.now_button.setToolTip(T("设为当前帧"))
        self.now_button.clicked.connect(self._use_current_frame)
        frame_row = QHBoxLayout()
        frame_row.addWidget(self.look_button)
        frame_row.addWidget(self.now_button)
        frame_row.addStretch(1)
        form.addRow(T("画面"), frame_row)

        self.mode_label = QLabel("")
        self.mode_label.setWordWrap(True)
        self.fields_box = QGroupBox(T("卡片字段"))
        self.fields_host = QWidget(self.fields_box)
        self.fields_layout = QFormLayout(self.fields_host)
        self.fields_layout.setContentsMargins(0, 0, 0, 0)
        fields_outer = QVBoxLayout(self.fields_box)
        fields_outer.addWidget(self.mode_label)
        fields_outer.addWidget(self.fields_host)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        theme.muted(self.hint_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(T("保存"))
        buttons.button(QDialogButtonBox.Cancel).setText(T("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.fields_box, 1)
        left.addWidget(self.hint_label)
        left.addWidget(buttons)

        self.canvas = CanvasEditor()
        self.canvas.setMinimumWidth(460)
        self.canvas.moveRequested.connect(self._canvas_moved)
        self.canvas.resizeRequested.connect(self._canvas_resized)
        lines = [cue.text for cue in document.cues if cue.text.strip()][:1]
        self.canvas.set_lines(lines)

        right = QVBoxLayout()
        right.addWidget(QLabel(T("预览")))
        right.addWidget(self.canvas, 1)
        self.frame_preview = PreviewLabel()
        self.frame_preview.setMinimumHeight(150)
        self.frame_preview.setMaximumHeight(210)
        self.previewer = Previewer(self)
        self.previewer.ready.connect(self._preview_ready)
        self.previewer.failed.connect(self._preview_failed)
        right.addWidget(QLabel(T("Kinoklip 画面")))
        right.addWidget(self.frame_preview)

        row = QHBoxLayout(self)
        row.addLayout(left, 1)
        row.addLayout(right, 1)

        self.start_spin.valueChanged.connect(self._update_preview)
        self.end_spin.valueChanged.connect(self._update_preview)
        self._rebuild_fields()
        self._update_transition_state()
        if self.kino is not None:
            QTimer.singleShot(0, self._show_start_frame)

    # ------------------------------------------------------------------ 画面
    def _show_start_frame(self) -> None:
        """用 frame.view 确认开始帧画面；未连接时只提示，不阻塞编辑。"""
        if self.kino is None:
            self.frame_preview.set_message(T("连接 Kinoklip 后可预览这一帧"))
            return
        self.frame_preview.set_message(T("取帧中…"))
        self.previewer.request(self.kino, max(0, int(self.start_spin.value())), 640)

    def _use_current_frame(self) -> None:
        """把开始帧设为打轴台当前播放头；时长保持不变。"""
        length = max(1, int(self.end_spin.value()) - int(self.start_spin.value()))
        start = max(0, int(self._start_frame or 0))
        self.start_spin.setValue(start)
        self.end_spin.setValue(start + length)
        self._show_start_frame()

    def _preview_ready(self, _frame: int, png: bytes) -> None:
        image = QImage.fromData(png, "PNG")
        if image.isNull():
            self.frame_preview.set_message(T("无法解码当前帧"))
            return
        self.frame_preview.set_image(image)

    def _preview_failed(self, message: str) -> None:
        self.frame_preview.set_message(message or T("取帧失败"))

    def closeEvent(self, event) -> None:
        self.previewer.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------------ 模板
    def _template(self) -> dict:
        template = docmod.load_card_template(self.template_box.currentData() or "")
        if not template:
            template = docmod.load_card_template(self._template_id)
        return template

    def _on_template_changed(self) -> None:
        self._fields = self._collect_fields(quiet=True)
        self._template_id = self.template_box.currentData() or ""
        self._rebuild_fields()
        self._update_transition_state()
        self._update_preview()

    def _save_template(self) -> None:
        template = self._template()
        if not template:
            QMessageBox.warning(self, T("存为模板"), T("当前模板不存在，无法另存"))
            return
        base = docmod.unique_card_template_id(
            "card_%s" % str(self.template_box.currentData() or "copy").split("/")[-1])
        name, ok = QInputDialog.getText(self, T("存为模板"), T("模板 id（文件名）"), text=base)
        if not ok:
            return
        template_id = docmod.unique_card_template_id(name)
        draft = copy.deepcopy(template)
        values = self._preview_fields()
        for element in _text_elements(draft):
            text = _as_text(values.get(str(element.get("id")), ""))
            if text:
                element["text"] = text
        try:
            path = docmod.save_card_template(template_id, draft, name=template_id)
        except OSError as error:
            QMessageBox.warning(self, T("存为模板"), T("无法写入模板文件：%s") % error)
            return
        self.template_box.blockSignals(True)
        self.template_box.addItem(template_id, template_id)
        self.template_box.setCurrentIndex(self.template_box.count() - 1)
        self.template_box.blockSignals(False)
        self._template_id = template_id
        QMessageBox.information(self, T("存为模板"), T("已保存：\n%s") % path)

    def _edit_template(self) -> None:
        """编辑卡片模板并保存；内置模板改后落到用户目录（同名覆盖，删除即回退内置）。"""
        template_id = self.template_box.currentData() or self._template_id
        template = docmod.load_card_template(template_id)
        if not template:
            QMessageBox.warning(self, T("编辑模板"), T("当前卡片模板不存在。"))
            return
        from .styledlg import TitleDesigner

        name = str(template.get("name") or template_id)
        dialog = TitleDesigner(self.document, self, compositions=self.compositions,
                               template=template, template_mode=True, usage="card")
        if dialog.exec() != QDialog.Accepted:
            return
        docmod.save_card_template(template_id, dialog.full_template(), name)
        self._template_id = template_id
        self._rebuild_fields()
        self._update_transition_state()
        self._update_preview()

    def _update_transition_state(self) -> None:
        pages = _mode(self._template()) == "pages"
        self.transition_box.setEnabled(pages)
        self.frames_spin.setEnabled(pages)

    # ------------------------------------------------------------------ 字段
    def _clear_fields(self) -> None:
        while self.fields_layout.count():
            item = self.fields_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_fields(self) -> None:
        self._clear_fields()
        template = self._template()
        mode = _mode(template)
        elements = _text_elements(template)
        self.field_widgets: dict = {}
        self.pages_table: QTableWidget | None = None
        if not template:
            self.mode_label.setText(T("模板不存在，请检查 templates/cards 目录下的文件。"))
            return
        if mode == "pages":
            columns = [element for element in elements if element.get("id") != "page_label"]
            self.mode_label.setText(T("翻页卡：每行一页，页码由发布器自动生成。"))
            self.pages_table = QTableWidget(0, len(columns))
            self.pages_table.setHorizontalHeaderLabels(
                [str(element.get("name") or element.get("id")) for element in columns])
            self.pages_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            pages = self._fields.get("pages") if isinstance(self._fields.get("pages"), list) else []
            pages = pages or [{}]
            self.pages_table.setRowCount(len(pages))
            for row, page in enumerate(pages):
                for column, element in enumerate(columns):
                    value = _as_text(page.get(element.get("id")))
                    self.pages_table.setItem(row, column, QTableWidgetItem(value))
            self.pages_table.itemChanged.connect(self._update_preview)
            self.fields_layout.addRow(self.pages_table)
            add = QPushButton(T("加一页"))
            remove = QPushButton(T("删一页"))
            add.clicked.connect(lambda: self.pages_table.insertRow(self.pages_table.rowCount()))
            remove.clicked.connect(self._remove_page)
            bar = QHBoxLayout()
            bar.addWidget(add)
            bar.addWidget(remove)
            bar.addStretch(1)
            holder = QWidget()
            holder.setLayout(bar)
            self.fields_layout.addRow(holder)
            return
        self.mode_label.setText(T("单条卡：每个字段对应一个文字图层，留空则隐藏该层。"))
        for element in elements:
            key = str(element.get("id") or "")
            if not key:
                continue
            value = self._fields.get(key)
            label = str(element.get("name") or key)
            if key == "credits" or isinstance(value, list):
                widget = QPlainTextEdit()
                widget.setPlainText(_as_text(value))
                widget.setMinimumHeight(150)
                widget.textChanged.connect(self._update_preview)
            else:
                widget = QLineEdit(_as_text(value))
                widget.textChanged.connect(self._update_preview)
            self.field_widgets[key] = widget
            self.fields_layout.addRow(label, widget)
        if not self.field_widgets:
            self.fields_layout.addRow(QLabel(T("无文字图层")))

    def _remove_page(self) -> None:
        if self.pages_table is None:
            return
        row = self.pages_table.currentRow()
        if row < 0:
            row = self.pages_table.rowCount() - 1
        if self.pages_table.rowCount() <= 1:
            return
        self.pages_table.removeRow(row)

    # ------------------------------------------------------------------ 预览
    def _collect_fields(self, quiet: bool = False) -> dict:
        values: dict = {}
        try:
            if self.pages_table is not None:
                columns = [element for element in _text_elements(self._template())
                           if element.get("id") != "page_label"]
                pages = []
                for row in range(self.pages_table.rowCount()):
                    page = {}
                    for column, element in enumerate(columns):
                        item = self.pages_table.item(row, column)
                        text = item.text().strip() if item else ""
                        if text:
                            page[str(element.get("id"))] = text
                    if page:
                        pages.append(page)
                if pages:
                    values["pages"] = pages
                elif not quiet:
                    raise ValueError(T("翻页卡至少需要一页内容"))
            else:
                for key, widget in self.field_widgets.items():
                    if isinstance(widget, QPlainTextEdit):
                        lines = [line.strip() for line in widget.toPlainText().splitlines()
                                 if line.strip()]
                        if lines:
                            values[key] = lines
                    else:
                        text = widget.text().strip()
                        if text:
                            values[key] = text
        except (RuntimeError, AttributeError):
            return {}
        return values

    def _preview_fields(self) -> dict:
        values = self._collect_fields(quiet=True)
        pages = values.pop("pages", None)
        if pages:
            values.update(pages[0])
            values["page_label"] = "1 / %d" % len(pages)
        elif self.pages_table is not None:
            values["page_label"] = "1 / 1"
        cue = self._bound_cue()
        if cue is not None:
            for element in _text_elements(self._template()):
                key = str(element.get("id"))
                if values.get(key):
                    continue
                bind = str(element.get("bind") or "")
                if bind.startswith("cue."):
                    text = _cue_value(cue, bind[4:])
                    if text:
                        values[key] = text
        return values

    def _bound_cue(self):
        data = self.cue_box.currentData()
        if data is None:
            return None
        try:
            uid = int(data)
        except (TypeError, ValueError):
            return None
        if uid <= 0:
            return None
        return next((cue for cue in self.document.cues if int(cue.uid) == uid), None)

    def _update_preview(self, *_args) -> None:
        template = self._template()
        if not template:
            return
        draft = _apply_card_positions(copy.deepcopy(template), self._positions)
        values = self._preview_fields()
        for element in draft.get("elements") or []:
            if element.get("kind") != "text":
                continue
            value = values.get(str(element.get("id")), "")
            text = _as_text(value)
            prefix = str(element.get("prefix") or "")
            element["text"] = prefix + text
        self.canvas.set_template(draft, _clip_id(draft), self.canvas.selected_id)
        template_text = ""
        if "credits" in values:
            template_text = _as_text(values["credits"])
        elif values:
            template_text = _as_text(list(values.values())[0])
        if _mode(template) == "scroll":
            self.hint_label.setText(_scroll_hint(template, template_text, self.document.fps))
        else:
            self.hint_label.setText("")

    def _absolute_position(self, element_id: str, dx: float, dy: float) -> tuple:
        """画布发的是相对锚点的 dx/dy；卡片覆盖存的是画面绝对坐标。"""
        element = self.canvas.element(element_id)
        if element is None:
            return float(dx), float(dy)
        parent_x = float(element["x"]) - float(element.get("dx") or 0)
        parent_y = float(element["y"]) - float(element.get("dy") or 0)
        return parent_x + float(dx), parent_y + float(dy)

    def _canvas_moved(self, element_id: str, dx: float, dy: float) -> None:
        x, y = self._absolute_position(element_id, dx, dy)
        position = dict(self._positions.get(str(element_id)) or {})
        position["x"] = x
        position["y"] = y
        self._positions[str(element_id)] = position
        self._update_preview()

    def _canvas_resized(self, element_id: str, w: int, h: int,
                        dx: float, dy: float) -> None:
        x, y = self._absolute_position(element_id, dx, dy)
        position = dict(self._positions.get(str(element_id)) or {})
        position.update({"w": float(w), "h": float(h),
                         "x": x, "y": y})
        self._positions[str(element_id)] = position
        self._update_preview()

    # ------------------------------------------------------------------ 结果
    def values(self) -> dict:
        template = self._template()
        if not template:
            raise ValueError(T("模板不存在"))
        if self.end_spin.value() <= self.start_spin.value():
            raise ValueError(T("结束帧必须大于开始帧"))
        fields = self._collect_fields()
        transition = {}
        if _mode(template) == "pages":
            transition = {"type": self.transition_box.currentData() or "wipe",
                          "frames": int(self.frames_spin.value())}
        bound = self._bound_cue()
        return {
            "kind": _mode(template),
            "start": int(self.start_spin.value()),
            "end": int(self.end_spin.value()),
            "template": self.template_box.currentData() or "",
            "fields": fields,
            "track": self.track_edit.text().strip(),
            "transition": transition,
            "cue": (self.document.cues.index(bound) if bound is not None else -1),
            "cue_uid": int(bound.uid) if bound is not None else 0,
            "positions": copy.deepcopy(self._positions),
        }

    def accept(self) -> None:
        try:
            self._result = self.values()
        except ValueError as error:
            QMessageBox.warning(self, T("尚无法确定"), "%s" % error)
            return
        super().accept()

    def result_values(self) -> dict:
        return self._result or {}


class CardPanel(QWidget):
    """台词表之外的“图文卡”页签。"""

    def __init__(self, parent=None, on_changed=None):
        super().__init__(parent)
        self.document = None
        self._on_changed = on_changed
        self._selected_id = None
        self.kino = None
        self.current_frame = None
        self.compositions = ()
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([T("开始"), T("结束"), T("模板"), T("模式"), T("内容")])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for column in range(4):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.itemDoubleClicked.connect(lambda _item: self.edit_card())

        add = QPushButton(T("新建卡"))
        edit = QPushButton(T("编辑"))
        remove = QPushButton(T("删除"))
        add.clicked.connect(self.add_card)
        edit.clicked.connect(self.edit_card)
        remove.clicked.connect(self.remove_card)
        bar = QHBoxLayout()
        bar.addWidget(add)
        bar.addWidget(edit)
        bar.addWidget(remove)
        bar.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.table, 1)

    def set_document(self, document) -> None:
        self.document = document
        self.refresh()

    def refresh(self) -> None:
        cards = self.document.timed_cards() if self.document is not None else []
        self.table.setRowCount(len(cards))
        for row, card in enumerate(cards):
            template = docmod.load_card_template(card.template)
            mode = str((template.get("card") or {}).get("mode") or card.kind or "")
            pages = card.fields.get("pages") if isinstance(card.fields.get("pages"), list) else []
            if pages:
                summary = T("%d 页") % len(pages)
            else:
                summary = next((_as_text(value) for value in (card.fields or {}).values()
                                if _as_text(value).strip()), "")
            values = [docmod.format_tc(card.start, self.document.fps),
                      docmod.format_tc(card.end, self.document.fps),
                      card.template or "—", mode, summary[:40]]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(Qt.UserRole, card.id)
                self.table.setItem(row, column, item)

    def _selected_card(self):
        if self._selected_id is not None and self.document is not None:
            card = self.document.card_by_id(self._selected_id)
            if card is not None:
                return card
        row = self.table.currentRow()
        if row < 0 or self.document is None:
            return None
        item = self.table.item(row, 0)
        card_id = item.data(Qt.UserRole) if item else None
        return self.document.card_by_id(card_id) if card_id is not None else None

    def set_selected(self, card_id) -> None:
        """由统一对象列表选中一张卡；空字符串表示取消。"""
        self._selected_id = card_id if card_id not in ("", None) else None
        if self._selected_id is None:
            self.table.clearSelection()
            return
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == self._selected_id:
                self.table.selectRow(row)
                return

    def selected_id(self):
        return self._selected_id

    def add_card(self, template_id: str = "", lane_class: str = "",
                 duration_frames: int = 0, before_add=None, start_frame=None):
        if self.document is None:
            return None
        template = template_id or (
            "lower_third" if "lower_third" in docmod.card_template_ids() else (
                docmod.card_template_ids()[0] if docmod.card_template_ids() else ""))
        if not template:
            QMessageBox.warning(self, T("无模板"), T("templates/cards 目录下无可用卡片模板。"))
            return None
        if start_frame is None and callable(self.current_frame):
            try:
                start_frame = int(self.current_frame())
            except Exception:
                start_frame = None
        elif start_frame is not None:
            start_frame = max(0, int(start_frame))
        dialog = CardDialog(self.document, template_id=template, parent=self,
                            start_frame=start_frame, kino=self.kino,
                            compositions=self._composition_list())
        if int(duration_frames or 0) > 0:
            dialog.end_spin.setValue(int(dialog.start_spin.value())
                                     + int(duration_frames))
        if dialog.exec() != QDialog.Accepted:
            return None
        values = dialog.result_values()
        if lane_class:
            values["lane_class"] = lane_class
        if before_add is not None:
            before_add()
        card = docmod.Card(id=self.document.next_card_id(), **values)
        self.document.cards.append(card)
        self.document.cards.sort(key=lambda item: (item.start, item.end, item.id))
        self._selected_id = card.id
        self._changed()
        return card.id

    def edit_card(self) -> None:
        card = self._selected_card()
        if card is None:
            return
        start_frame = None
        if callable(self.current_frame):
            try:
                start_frame = int(self.current_frame())
            except Exception:
                start_frame = None
        dialog = CardDialog(self.document, card=card, parent=self,
                            start_frame=start_frame, kino=self.kino,
                            compositions=self._composition_list())
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.result_values()
        for key, value in values.items():
            setattr(card, key, value)
        card.sig = ""
        self._selected_id = card.id
        self._changed()

    def remove_card(self) -> None:
        card = self._selected_card()
        if card is None or self.document is None:
            return
        answer = QMessageBox.question(self, T("删除图文卡"), T("是否删除此卡片？下次发布时将清理其旧剪辑。"),
                                      QMessageBox.Yes | QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.document.cards = [item for item in self.document.cards if item.id != card.id]
        self._selected_id = None
        self._changed()

    def _composition_list(self) -> list:
        value = self.compositions
        if callable(value):
            try:
                return list(value())
            except Exception:
                return []
        return list(value or ())

    def _changed(self) -> None:
        self.refresh()
        if callable(self._on_changed):
            self._on_changed()
