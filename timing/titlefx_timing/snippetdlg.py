# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕片段库的两个轻量窗口：保存为片段 / 插入片段（搜索选择器）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QVBoxLayout)

from .i18n import T
from . import doc as docmod
from . import snippet as snippetmod


class SaveSnippetDialog(QDialog):
    """把当前文档的一段字幕（文本 + 相对时值）存进片段库。"""

    def __init__(self, document, current_index: int = -1, parent=None):
        super().__init__(parent)
        self.document = document
        self.current_index = current_index
        self.saved: snippetmod.Snippet | None = None
        total = len(document.cues)
        self.setWindowTitle(T("保存为片段"))
        self.setMinimumWidth(480)

        outer = QVBoxLayout(self)
        form = QFormLayout()
        range_row = QHBoxLayout()
        self.from_spin = QSpinBox()
        self.to_spin = QSpinBox()
        for spin in (self.from_spin, self.to_spin):
            spin.setRange(1, max(1, total))
            spin.setSuffix(T(" 句"))
        default_from = min(max(1, int(current_index) + 1), max(1, total)) if total else 1
        default_to = min(total, default_from + 2) if total else 1
        self.from_spin.setValue(default_from)
        self.to_spin.setValue(default_to)
        range_row.addWidget(self.from_spin)
        range_row.addWidget(QLabel(T("到")))
        range_row.addWidget(self.to_spin)
        range_row.addStretch(1)
        form.addRow(T("句范围"), range_row)
        self.range_label = QLabel("")
        form.addRow("", self.range_label)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(120)
        form.addRow(T("预览"), self.preview)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText(T("例如：开篇问候"))
        form.addRow(T("名称"), self.name_edit)
        self.desc_edit = QLineEdit(self)
        form.addRow(T("描述"), self.desc_edit)
        self.tags_edit = QLineEdit(self)
        self.tags_edit.setPlaceholderText(T("逗号或空格分隔，可留空"))
        form.addRow(T("标签"), self.tags_edit)
        self.keep_gaps_check = QCheckBox(T("保留句间空隙"))
        self.keep_gaps_check.setChecked(True)
        self.keep_gaps_check.setToolTip(T("取消则把句子紧贴重排"))
        form.addRow("", self.keep_gaps_check)
        outer.addLayout(form)

        buttons = QDialogButtonBox()
        self.save_button = buttons.addButton(T("保存片段"), QDialogButtonBox.AcceptRole)
        self.cancel_button = buttons.addButton(T("取消"), QDialogButtonBox.RejectRole)
        self.save_button.clicked.connect(self._accept)
        self.cancel_button.clicked.connect(self.reject)
        outer.addWidget(buttons)

        self.from_spin.valueChanged.connect(self._range_edited)
        self.to_spin.valueChanged.connect(self._update_preview)
        self.keep_gaps_check.toggled.connect(lambda _checked: self._update_preview())
        self.name_edit.textChanged.connect(lambda _text: self._refresh_save_button())
        self._range_edited()
        if total == 0:
            self.save_button.setEnabled(False)
        self.name_edit.setFocus()

    def _range_edited(self, *_args) -> None:
        start = self.from_spin.value()
        if self.to_spin.value() < start:
            self.to_spin.blockSignals(True)
            self.to_spin.setValue(start)
            self.to_spin.blockSignals(False)
        self._update_preview()

    def _range_bounds(self) -> tuple:
        start = max(0, self.from_spin.value() - 1)
        end = min(len(self.document.cues), self.to_spin.value())
        if end <= start:
            return start, start
        return start, end

    def _update_preview(self, *_args) -> None:
        start, end = self._range_bounds()
        picked = self.document.cues[start:end]
        fps = self.document.fps
        lines = []
        for number, cue in enumerate(picked, 1):
            lines.append("%d. %s  %s" % (number, docmod.format_tc(cue.duration(), fps),
                                         cue.text))
        self.preview.setPlainText("\n".join(lines))
        kept = snippetmod.from_cues(picked, fps=fps,
                                    keep_gaps=self.keep_gaps_check.isChecked())
        self.range_label.setText(T("共 %d 句 · 总长 %s")
                                 % (len(kept.cues), docmod.format_tc(kept.total(), fps)))
        self._refresh_save_button()

    def _refresh_save_button(self) -> None:
        self.save_button.setEnabled(bool(self.document.cues)
                                    and bool(self.name_edit.text().strip()))

    def snippet(self) -> snippetmod.Snippet | None:
        return self.saved

    def _accept(self) -> None:
        if not self.document.cues:
            return
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, T("保存为片段"), T("请填写片段名称。"))
            return
        start, end = self._range_bounds()
        built = snippetmod.from_cues(
            self.document.cues[start:end], fps=self.document.fps,
            keep_gaps=self.keep_gaps_check.isChecked(), name=name,
            description=self.desc_edit.text().strip(),
            tags=snippetmod.parse_tags(self.tags_edit.text()))
        if not built.cues:
            QMessageBox.warning(self, T("保存为片段"),
                                T("所选范围里没有带文本的字幕句。"))
            return
        self.saved = built
        self.accept()


class InsertSnippetDialog(QDialog):
    """搜索并选择片段；返回要插入的片段、起点与动作（插入 / 替换）。"""

    def __init__(self, document, current_index: int = -1, now_frame: int = 0, parent=None):
        super().__init__(parent)
        self.document = document
        self.current_index = current_index
        self.action = ""
        self.snippet: snippetmod.Snippet | None = None
        self.anchor = max(0, int(now_frame))
        self.replace_from = -1
        self._all: list = []
        self._items: dict = {}
        self.setWindowTitle(T("插入片段"))
        self.setMinimumSize(660, 440)

        outer = QVBoxLayout(self)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(T("搜索片段：名称、标签或台词…"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _text: self._reload())
        outer.addWidget(self.search_edit)

        body = QHBoxLayout()
        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.currentItemChanged.connect(lambda *_args: self._refresh_preview())
        self.list.itemDoubleClicked.connect(lambda _item: self._accept_action("insert"))
        body.addWidget(self.list, 1)

        side = QVBoxLayout()
        self.title_label = QLabel("", self)
        self.meta_label = QLabel("", self)
        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        side.addWidget(self.title_label)
        side.addWidget(self.meta_label)
        side.addWidget(self.preview, 1)
        body.addLayout(side, 1)
        outer.addLayout(body, 1)

        anchor_row = QHBoxLayout()
        anchor_row.addWidget(QLabel(T("起点"), self))
        self.anchor_edit = QLineEdit(docmod.format_tc(self.anchor, document.fps), self)
        self.anchor_edit.setMaximumWidth(140)
        self.anchor_edit.setToolTip(T("插入起点：HH:MM:SS:FF / 秒 / 帧（默认当前帧）"))
        anchor_row.addWidget(self.anchor_edit)
        anchor_row.addWidget(QLabel(T("时间码 / 秒 / 帧，默认当前帧"), self))
        anchor_row.addStretch(1)
        outer.addLayout(anchor_row)

        self.note_label = QLabel("", self)
        outer.addWidget(self.note_label)

        manage = QHBoxLayout()
        self.rename_button = QPushButton(T("重命名…"), self)
        self.delete_button = QPushButton(T("删除"), self)
        self.import_button = QPushButton(T("导入…"), self)
        self.export_button = QPushButton(T("导出…"), self)
        for button in (self.rename_button, self.delete_button,
                       self.import_button, self.export_button):
            manage.addWidget(button)
        manage.addStretch(1)
        self.rename_button.clicked.connect(self._rename)
        self.delete_button.clicked.connect(self._delete)
        self.import_button.clicked.connect(self._import)
        self.export_button.clicked.connect(self._export)
        outer.addLayout(manage)

        buttons = QDialogButtonBox()
        self.cancel_button = buttons.addButton(T("取消"), QDialogButtonBox.RejectRole)
        self.replace_button = buttons.addButton(T("替换当前句起 %d 句") % 1,
                                                QDialogButtonBox.ActionRole)
        self.insert_button = buttons.addButton(T("插入"), QDialogButtonBox.AcceptRole)
        self.insert_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.replace_button.clicked.connect(lambda: self._accept_action("replace"))
        self.insert_button.clicked.connect(lambda: self._accept_action("insert"))
        outer.addWidget(buttons)

        self._reload()
        self.search_edit.setFocus()

    # ---- 列表 ----
    @staticmethod
    def _matches(snippet: snippetmod.Snippet, query: str) -> bool:
        if not query:
            return True
        parts = [snippet.name, snippet.description, " ".join(snippet.tags)]
        parts.extend(cue.text for cue in snippet.cues)
        return query in "\n".join(parts).casefold()

    def _reload(self, select_id: str = "") -> None:
        self._all = snippetmod.list_snippets()
        current = self._selected()
        keep = select_id or (current.id if current is not None else "")
        query = self.search_edit.text().strip().casefold()
        matches = [item for item in self._all if self._matches(item, query)]
        self.list.blockSignals(True)
        self.list.clear()
        self._items = {}
        row = -1
        for index, item in enumerate(matches):
            text = "%s  ·  %d 句 · %s" % (
                item.name, len(item.cues), docmod.format_tc(item.total(), item.fps))
            entry = QListWidgetItem(text)
            entry.setData(Qt.UserRole, item.id)
            self.list.addItem(entry)
            self._items[item.id] = item
            if item.id == keep:
                row = index
        if row < 0 and matches:
            row = 0
        if row >= 0:
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self._refresh_preview()

    def _selected(self) -> snippetmod.Snippet | None:
        item = self.list.currentItem()
        if item is None:
            return None
        return self._items.get(str(item.data(Qt.UserRole) or ""))

    def _refresh_preview(self) -> None:
        snip = self._selected()
        has = snip is not None
        builtin = has and snippetmod.is_builtin(snip.id)
        for button in (self.insert_button, self.export_button):
            button.setEnabled(has)
        for button in (self.rename_button, self.delete_button):
            button.setEnabled(has and not builtin)
        self.replace_button.setEnabled(
            has and 0 <= int(self.current_index) < len(self.document.cues))
        if snip is not None:
            self.replace_button.setText(T("替换当前句起 %d 句") % len(snip.cues))
            self.title_label.setText(snip.name)
            meta = T("%d 句 · 总长 %s") % (
                len(snip.cues), docmod.format_tc(snip.total(), snip.fps))
            if builtin:
                meta += T(" · 内置")
            if snip.tags:
                meta += " · " + " ".join("#%s" % tag for tag in snip.tags)
            self.meta_label.setText(meta)
            lines = []
            if snip.description:
                lines.append(snip.description)
                lines.append("")
            for number, cue in enumerate(snip.cues, 1):
                lines.append("%d. %s  %s" % (
                    number, docmod.format_tc(cue.duration, snip.fps), cue.text))
            self.preview.setPlainText("\n".join(lines))
            return
        if not self._all:
            self.title_label.setText(T("片段库还是空的"))
            self.preview.setPlainText(
                T("在「编辑 → 保存为片段…」里把当前文档的一段存进来，或点「导入…」。"))
        else:
            self.title_label.setText(T("没有匹配的片段"))
            self.preview.setPlainText("")
        self.meta_label.setText("")
        self.replace_button.setText(T("替换当前句起 %d 句") % 1)

    # ---- 动作 ----
    def _accept_action(self, action: str) -> None:
        snip = self._selected()
        if snip is None:
            return
        frame = docmod.parse_time(self.anchor_edit.text(), self.document.fps)
        if frame is None:
            QMessageBox.warning(self, T("插入片段"),
                                T("起点不是有效的时间码 / 秒 / 帧。"))
            return
        self.anchor = max(0, int(frame))
        self.replace_from = -1
        if action == "replace":
            if 0 <= int(self.current_index) < len(self.document.cues):
                self.replace_from = int(self.current_index)
            else:
                action = "insert"
        self.action = action
        self.snippet = snip
        self.accept()

    def _rename(self) -> None:
        snip = self._selected()
        if snip is None:
            return
        if snippetmod.is_builtin(snip.id):
            QMessageBox.information(self, T("重命名片段"), T("内置片段只读。"))
            return
        name, ok = QInputDialog.getText(self, T("重命名片段"), T("新名称："),
                                        text=snip.name)
        name = (name or "").strip()
        if not ok or not name:
            return
        if snippetmod.rename(snip.id, name):
            self.note_label.setText(T("已重命名为「%s」") % name)
            self._reload(select_id=snip.id)

    def _delete(self) -> None:
        snip = self._selected()
        if snip is None:
            return
        if snippetmod.is_builtin(snip.id):
            QMessageBox.information(self, T("删除片段"), T("内置片段只读。"))
            return
        answer = QMessageBox.question(
            self, T("删除片段"), T("删除片段「%s」？") % snip.name,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        if snippetmod.delete(snip.id):
            self.note_label.setText(T("已删除片段「%s」") % snip.name)
            self._reload()

    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, T("导入片段"), "", "JSON (*.json)")
        if not path:
            return
        snip = snippetmod.import_file(path)
        if snip is None:
            QMessageBox.warning(self, T("导入失败"),
                                T("这个文件不是有效的片段 JSON。"))
            return
        self.note_label.setText(T("已导入片段「%s」") % snip.name)
        self._reload(select_id=snip.id)

    def _export(self) -> None:
        snip = self._selected()
        if snip is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, T("导出片段"), "%s.json" % snip.id, "JSON (*.json)")
        if not path:
            return
        if snippetmod.export_file(snip.id, path):
            self.note_label.setText(T("已导出到 %s") % path)
        else:
            QMessageBox.warning(self, T("导出失败"), T("写入失败：%s") % path)
