# SPDX-License-Identifier: GPL-3.0-or-later
"""「从稿件系统拉取…」对话框：按日期选稿 → 预览段落 → 导入为 cue。"""

from __future__ import annotations

from .i18n import T

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from . import api, manuscript, settings

STATUS = ((T("已通过"), 1), (T("未审"), 0), (T("未通过"), 2), (T("全部"), ""))


class ManuscriptDialog(QDialog):
    def __init__(self, parent=None, client=None, date=None, max_chars=18,
                 has_content: bool = False, has_published: bool = False,
                 doc_api: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle(T("从稿件系统拉取"))
        self.resize(760, 560)
        self.client = client or api.Client()
        self.max_chars = int(max_chars)
        self.doc_api = dict(doc_api or {})
        self.same_as_current = False
        self.items: list = []
        self.cues: list = []
        self.content: dict = {}
        self.meta: dict = {}
        self.mode = "append"
        self.has_content = has_content
        self.has_published = has_published

        outer = QVBoxLayout(self)
        top = QTableWidget(0, 4, self)
        top.setHorizontalHeaderLabels([T("标题"), T("记者"), T("更新时间"), T("版本")])
        top.horizontalHeader().setStretchLastSection(False)
        top.setColumnWidth(0, 420)
        top.setSelectionBehavior(QTableWidget.SelectRows)
        top.setEditTriggers(QTableWidget.NoEditTriggers)
        top.itemSelectionChanged.connect(self._select)

        controls = QHBoxLayout()
        self.date_edit = QDateEdit(self)
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate(date) if isinstance(date, QDate) else QDate.currentDate())
        self.status_box = QComboBox(self)
        for label, value in STATUS:
            self.status_box.addItem(label, value)
        self.refresh_button = QPushButton(T("刷新"), self)
        self.refresh_button.clicked.connect(self.refresh)
        controls.addWidget(QLabel(T("日期")))
        controls.addWidget(self.date_edit)
        controls.addWidget(self.status_box)
        controls.addWidget(self.refresh_button)
        controls.addStretch(1)
        outer.addLayout(controls)

        kinds_row = QHBoxLayout()
        kinds_row.addWidget(QLabel(T("导入内容")))
        saved = settings.load()
        wanted = saved.get("contents")
        if wanted is None:
            # 旧配置（kinds/lead_only）不做映射：默认全选，避免导语被意外排除
            wanted = [str(spec.get("id")) for spec in manuscript.content_types()]
        self.content_boxes = []
        for spec in manuscript.content_types():
            box = QCheckBox(str(spec.get("label") or spec.get("id")), self)
            box.setChecked(str(spec.get("id")) in wanted)
            box.setToolTip(T("只导入勾选的内容类型；取消勾选后不生成对应的 cue"))
            box.toggled.connect(lambda *_: self._filters_changed())
            kinds_row.addWidget(box)
            self.content_boxes.append((str(spec.get("id")), box))
        kinds_row.addStretch(1)
        outer.addLayout(kinds_row)
        outer.addWidget(top, 2)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText(T("选中一篇稿件后，这里显示段落统计与开头几行"))
        outer.addWidget(self.preview, 1)

        self.note = QLabel("", self)
        self.note.setWordWrap(True)
        outer.addWidget(self.note)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel(T("导入方式")))
        self.mode_box = QComboBox(self)
        self.mode_box.addItem(T("追加到末尾"), "append")
        self.mode_box.addItem(T("替换现有稿件"), "replace")
        self.mode_box.addItem(T("增量更新（同一篇）"), "update")
        if has_published:
            self.mode_box.setItemText(1, T("替换现有稿件（需先取消发布）"))
            self.mode_box.model().item(1).setEnabled(False)
            self.mode_box.model().item(2).setEnabled(False)
        self.mode_box.model().item(2).setEnabled(False)
        self.mode_box.setToolTip(T("替换会清空当前 cue 列表；已发布的文档不能直接替换"))
        bottom.addWidget(self.mode_box)
        bottom.addStretch(1)
        self.buttons = QDialogButtonBox(self)
        self.import_button = self.buttons.addButton(T("导入"), QDialogButtonBox.AcceptRole)
        self.buttons.addButton(T("取消"), QDialogButtonBox.RejectRole)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        bottom.addWidget(self.buttons)
        outer.addLayout(bottom)

        self._top = top
        self.refresh()

    # ---- 列表 ----
    def refresh(self) -> None:
        day = self.date_edit.date().toString("yyyy-MM-dd")
        status = self.status_box.currentData()
        busy(True)
        try:
            # “全部”传 ""：客户端会省略 status 参数（v1.5 起 status 是可选取值）
            self.items = self.client.docs(day, status=status)
            self.note.setText(T("共 %d 篇（%s）") % (len(self.items), day))
        except api.ApiError as error:
            self.items = []
            self.note.setText(T("读取失败：%s") % error.message)
        finally:
            busy(False)
        table = self._top
        table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            same = (int(item.get("id") or 0) == int(self.doc_api.get("id") or -1)
                    and int(item.get("ver") or 0) == int(self.doc_api.get("ver") or -2))
            version = str(item.get("ver") or "") + (T(" ✓已是最新") if same else "")
            if item.get("review_outdated"):
                version += T(" · 改稿待复审")
            values = [str(item.get("title") or ""),
                      str((item.get("reporter") or {}).get("name") or ""),
                      str(item.get("updated_at") or ""),
                      version]
            details = []
            platform = api.platform_label(item)
            if platform:
                details.append(T("平台：%s") % platform)
            tags = api.tag_label(item)
            if tags:
                details.append(T("标签：%s") % tags)
            note = api.review_note(item)
            if note:
                details.append(T("审核：%s") % note)
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == 3 and same:
                    tooltip = T("与当前文档同一篇、版本一致")
                elif column == 0 and details:
                    tooltip = text + "\n" + " ｜ ".join(details)
                else:
                    tooltip = text
                cell.setToolTip(tooltip)
                table.setItem(row, column, cell)
        if self.items:
            table.selectRow(0)
            self._select()
        else:
            self.cues, self.content, self.meta = [], {}, {}
            self.same_as_current = False
            self.preview.setPlainText("")

    def _selected_item(self) -> dict | None:
        row = self._top.currentRow()
        if 0 <= row < len(self.items):
            return self.items[row]
        return None

    def _select(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        busy(True)
        try:
            self.content = self.client.content(int(item.get("id") or 0))
            self.meta = {"id": int(item.get("id") or 0),
                         "ver": int(self.content.get("ver") or item.get("ver") or 0),
                         "etag": str(self.content.get("etag") or "")}
        except api.ApiError as error:
            self.content, self.cues, self.meta = {}, [], {}
            self.note.setText(T("读取正文失败：%s") % error.message)
        finally:
            busy(False)
        paragraphs = self.content.get("paragraphs") or []
        self.same_as_current = api.same_version(self.doc_api, self.meta)
        self.paragraph_texts = api.paragraph_map(paragraphs)
        same_doc = int(item.get("id") or 0) == int(self.doc_api.get("id") or -1)
        self._rebuild_cues()
        if same_doc and not self.has_published and self.all_contents_selected():
            self.mode_box.setCurrentIndex(2)

    def selected_contents(self) -> list:
        return [kind for kind, box in self.content_boxes if box.isChecked()]

    def all_content_ids(self) -> list:
        return [kind for kind, _box in self.content_boxes]

    def all_contents_selected(self) -> bool:
        return all(box.isChecked() for _kind, box in self.content_boxes)

    def _filters_changed(self) -> None:
        settings.save({"contents": self.selected_contents()})
        self._rebuild_cues()

    def _rebuild_cues(self) -> None:
        """按当前勾选的类型重建 cue（不重新请求正文）。"""
        paragraphs = self.content.get("paragraphs") or []
        title = self.content.get("title") or ""
        contents = self.selected_contents()
        self.cues = (api.to_cues(paragraphs, self.max_chars, title, contents)
                     if contents else [])
        update_item = self.mode_box.model().item(2)
        same_doc = int(self.meta.get("id") or 0) == int(self.doc_api.get("id") or -1)
        if update_item is not None and not self.has_published:
            update_item.setEnabled(same_doc and self.all_contents_selected())
        self._update_preview()

    def _update_preview(self) -> None:
        paragraphs = self.content.get("paragraphs") or []
        if not paragraphs:
            self.preview.setPlainText("")
            return
        kinds = {"signature": 0}
        for spec in manuscript.content_types():
            kinds[str(spec.get("id"))] = 0
        for paragraph in paragraphs:
            role = str(paragraph.get("role") or "")
            if role == "signature":
                kinds["signature"] += 1
                continue
            spec = manuscript.content_type(role, str(paragraph.get("kind") or ""))
            key = str(spec.get("id") or "vo")
            kinds[key] = kinds.get(key, 0) + 1
        summary = " ｜ ".join("%s %d" % (spec.get("label") or spec.get("id"),
                                          kinds.get(str(spec.get("id")), 0))
                               for spec in manuscript.content_types())
        labels = [str(spec.get("label") or spec.get("id")) for spec in manuscript.content_types()
                  if str(spec.get("id")) in self.selected_contents()]
        chosen = "、".join(labels) or T("无")
        item = self._selected_item() or {}
        lines = [T("段落 %d ｜ 生成 %d 句 ｜ %s ｜ 署名 %d（不导入）")
                 % (len(paragraphs), len(self.cues), summary, kinds["signature"]),
                 T("导入内容：%s") % chosen]
        details = []
        platform = api.platform_label(self.content) or api.platform_label(item)
        if platform:
            details.append(T("平台：%s") % platform)
        tags = api.tag_label(item) or api.tag_label(self.content)
        if tags:
            details.append(T("标签：%s") % tags)
        if details:
            lines.append(" ｜ ".join(details))
        note = api.review_note(item) or api.review_note(self.content)
        if note:
            lines.append(T("审核：%s") % note)
        if self.same_as_current:
            lines.insert(0, T("这篇与当前文档一致（ver %s）——追加会被拦住，需要重导请选“替换”。")
                         % (self.meta.get("ver") or "?"))
            lines.insert(1, "")
        lines.append("")
        for cue in self.cues[:8]:
            prefix = {"sync": T("同期"), "live": T("现场")}.get(cue["kind"], T("正文"))
            speaker = (" " + cue["speaker"]) if cue.get("speaker") else ""
            lines.append("[%s]%s %s" % (prefix, speaker, cue["text"]))
        self.preview.setPlainText("\n".join(lines))

    # ---- 结果 ----
    def _accept(self) -> None:
        if not self.cues:
            QMessageBox.information(self, T("没有可导入的内容"), T("这篇稿件没有生成任何句子。"))
            return
        self.mode = str(self.mode_box.currentData() or "append")
        super().accept()


def busy(enabled: bool) -> None:
    if enabled:
        QApplication.setOverrideCursor(Qt.WaitCursor)
    else:
        QApplication.restoreOverrideCursor()
