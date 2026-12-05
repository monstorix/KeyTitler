# SPDX-License-Identifier: GPL-3.0-or-later
"""从时间线批量接管标题（W1）。

宿主里用 Titles 预设建好的 Title，打轴台读 `clip.list + title.layer_list +
keyframe.list` 还原文本与起止；本对话框只负责“选哪些、接管成字幕还是图文卡”，
真正的删除宿主剪辑与写文档由 `publish.adopt_titles()` 完成。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QRadioButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from . import doc as docmod
from . import publish


class TakeoverDialog(QDialog):
    """列出 V2+ 上未记录的标题；勾选后批量接管。"""

    def __init__(self, kino, document, parent=None):
        super().__init__(parent)
        self.kino = kino
        self.document = document
        self.rows: list = []
        self.setWindowTitle("从时间线接管")
        self.setMinimumSize(860, 520)
        self.resize(980, 600)

        outer = QVBoxLayout(self)
        self.summary = QLabel("正在扫描时间线…")
        outer.addWidget(self.summary)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["接管", "时间", "轨道", "来源", "内容"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 64)
        self.table.setColumnWidth(3, 80)
        self.table.horizontalHeader().setStretchLastSection(True)
        outer.addWidget(self.table, 1)

        tools = QHBoxLayout()
        self.check_all = QPushButton("全选")
        self.check_none = QPushButton("全不选")
        self.check_all.clicked.connect(lambda: self._set_all(True))
        self.check_none.clicked.connect(lambda: self._set_all(False))
        tools.addWidget(self.check_all)
        tools.addWidget(self.check_none)
        tools.addStretch(1)
        outer.addLayout(tools)

        mode_row = QHBoxLayout()
        self.as_subtitle = QRadioButton("接管为字幕")
        self.as_card = QRadioButton("接管为图文卡")
        self.as_subtitle.setChecked(True)
        self.card_box = QComboBox()
        for template_id in docmod.card_template_ids():
            self.card_box.addItem(template_id, template_id)
        if self.card_box.findData("lower_third") >= 0:
            self.card_box.setCurrentIndex(self.card_box.findData("lower_third"))
        self.card_box.setEnabled(False)
        self.as_card.toggled.connect(self.card_box.setEnabled)
        mode_row.addWidget(self.as_subtitle)
        mode_row.addWidget(self.as_card)
        mode_row.addWidget(QLabel("卡片模板"))
        mode_row.addWidget(self.card_box, 1)
        outer.addLayout(mode_row)

        hint = QLabel("接管会删除宿主上的原剪辑，下次发布按当前模板重绘；未标记的标题请先确认。")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._load()

    # ---- 扫描 ----
    def _load(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            clips = publish.scan_titles(self.kino, self.document, marked_only=False)
            for clip in clips:
                specs = publish.title_cue_specs(self.kino, clip, include_unkeyed=True)
                self.rows.append({"clip": clip, "specs": specs})
        finally:
            QApplication.restoreOverrideCursor()
        self._fill()
        marked = sum(1 for row in self.rows if row["clip"].get("marked"))
        self.summary.setText(
            "扫描到 %d 条候选（%d 条带 titlefx: 标记，%d 条未标记）。勾选后点「确定」接管。"
            % (len(self.rows), marked, len(self.rows) - marked))
        if not self.rows:
            self.summary.setText("时间线上没有可接管的标题（只扫描 V2 以上，V1 视为画面轨）。")

    def _fill(self) -> None:
        fps = max(self.document.fps, 1e-6)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            clip = row["clip"]
            specs = row["specs"]
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            # 我们自己的标记默认勾上；未标记的默认不勾，避免误删外部标题。
            check.setCheckState(Qt.Checked if clip.get("marked") else Qt.Unchecked)
            self.table.setItem(index, 0, check)
            start = int(clip.get("start") or 0)
            end = start + max(1, int(clip.get("duration") or 1))
            self.table.setItem(index, 1, QTableWidgetItem(
                "%s – %s" % (docmod.format_tc(start, fps), docmod.format_tc(end, fps))))
            self.table.setItem(index, 2, QTableWidgetItem(str(clip.get("track") or "")))
            basis = str(clip.get("basis") or "未标记")
            source = QTableWidgetItem(basis)
            if not clip.get("marked"):
                source.setForeground(QBrush(QColor(255, 196, 120)))
            self.table.setItem(index, 3, source)
            texts = []
            for spec in specs:
                if spec["text"] not in texts:
                    texts.append(spec["text"])
            preview = " / ".join(texts)[:120] or "（没有可读文字）"
            if len(specs) > 1:
                preview = "%d 句：%s" % (len(specs), preview)
            item = QTableWidgetItem(preview)
            item.setToolTip("%s · %s · %d 帧"
                            % (clip.get("name") or "（无名称）", clip.get("track"), clip.get("duration")))
            self.table.setItem(index, 4, item)
        self.table.resizeRowsToContents()

    def _set_all(self, checked: bool) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    # ---- 结果 ----
    def selected_clips(self) -> list:
        out = []
        for index, row in enumerate(self.rows):
            item = self.table.item(index, 0)
            if item is not None and item.checkState() == Qt.Checked:
                out.append(row["clip"])
        return out

    def wants_card(self) -> bool:
        return self.as_card.isChecked()

    def template_id(self) -> str:
        return str(self.card_box.currentData() or "lower_third")

    def _accept(self) -> None:
        clips = self.selected_clips()
        if not clips:
            QMessageBox.information(self, "从时间线接管", "先勾选要接管的标题。")
            return
        mode = "图文卡" if self.wants_card() else "字幕句"
        answer = QMessageBox.question(
            self, "确认接管",
            "把选中的 %d 条标题接管为%s？\n\n会删除宿主上的原剪辑，且不能撤销；"
            "下次发布会按当前模板重绘。" % (len(clips), mode),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.accept()
