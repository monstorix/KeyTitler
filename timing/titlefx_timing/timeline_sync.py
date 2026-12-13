# SPDX-License-Identifier: GPL-3.0-or-later
"""从时间线同步：一次读取声音/波形与标题候选。

默认只同步声音；接管标题是显式勾选的第二段，因为删除宿主剪辑不可撤销。
真正的混音与接管仍由 UI 调用 `take_timeline` / `publish.adopt_titles`。
"""

from __future__ import annotations

from .i18n import T

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QRadioButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import doc as docmod
from . import publish
from . import timeline
from .kino import KinoError


class TimelineSyncDialog(QDialog):
    """一个入口、两个可选段：声音/波形（默认）与接管标题（显式勾选）。"""

    def __init__(self, kino, document, parent=None):
        super().__init__(parent)
        self.kino = kino
        self.document = document
        self.cut = None
        self.rows: list = []
        self.setWindowTitle(T("从时间线同步"))
        self.setMinimumSize(900, 580)
        self.resize(1040, 660)

        outer = QVBoxLayout(self)
        self.summary = QLabel(T("正在读取时间线…"))
        self.summary.setWordWrap(True)
        outer.addWidget(self.summary)

        self.audio_check = QCheckBox(T("声音与波形"))
        self.audio_check.setToolTip(T("读取时间轴音频"))
        outer.addWidget(self.audio_check)

        self.title_check = QCheckBox(T("接管标题"))
        self.title_check.setToolTip(T("接管未记录的标题"))
        self.title_check.toggled.connect(self._toggle_titles)
        outer.addWidget(self.title_check)

        self.title_panel = QWidget(self)
        title_layout = QVBoxLayout(self.title_panel)
        title_layout.setContentsMargins(18, 0, 0, 0)
        self.table = QTableWidget(0, 5, self.title_panel)
        self.table.setHorizontalHeaderLabels([T("接管"), T("时间"), T("轨道"), T("来源"), T("内容")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 52)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 64)
        self.table.setColumnWidth(3, 80)
        self.table.horizontalHeader().setStretchLastSection(True)
        title_layout.addWidget(self.table, 1)

        tools = QHBoxLayout()
        self.check_all = QPushButton(T("全选"))
        self.check_none = QPushButton(T("全不选"))
        self.check_all.clicked.connect(lambda: self._set_all(True))
        self.check_none.clicked.connect(lambda: self._set_all(False))
        tools.addWidget(self.check_all)
        tools.addWidget(self.check_none)
        tools.addStretch(1)
        title_layout.addLayout(tools)

        mode_row = QHBoxLayout()
        self.as_subtitle = QRadioButton(T("接管为字幕"))
        self.as_card = QRadioButton(T("接管为图文卡"))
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
        mode_row.addWidget(QLabel(T("卡片模板")))
        mode_row.addWidget(self.card_box, 1)
        title_layout.addLayout(mode_row)
        outer.addWidget(self.title_panel, 1)

        hint = QLabel(T("接管会删除宿主上的原剪辑。"))
        hint.setWordWrap(True)
        outer.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText(T("开始同步"))
        buttons.button(QDialogButtonBox.Cancel).setText(T("取消"))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self.title_panel.setEnabled(False)
        self._load()
        self._toggle_titles(self.title_check.isChecked())

    # ------------------------------------------------------------------ 扫描
    def _load(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if self.cut is None:
                try:
                    self.cut = timeline.read(self.kino)
                except KinoError as error:
                    self.summary.setText(T("读不到时间线：%s") % error.message)
                    return
            clips = publish.scan_titles(self.kino, self.document, marked_only=False,
                                        candidates=self.cut.title_clips)
            for clip in clips:
                specs = publish.title_cue_specs(self.kino, clip, include_unkeyed=True)
                self.rows.append({"clip": clip, "specs": specs})
        finally:
            QApplication.restoreOverrideCursor()
        self._fill()
        self._update_summary()

    def _update_summary(self) -> None:
        if self.cut is None:
            self.summary.setText(T("读不到时间线。"))
            return
        fps = max(float(self.cut.fps), 1e-6)
        spans = self.cut.usable()
        marked = sum(1 for row in self.rows if row["clip"].get("marked"))
        self.summary.setText(
            T("工程 %s · %g fps · %s · %d 段可用音频。画面轨以上未记录标题：%d 条"
            "（%d 标记 / %d 未标记）。")
            % (self.cut.path or T("未命名"), fps,
               docmod.format_tc(max(0, self.cut.frames), fps),
               len(spans), len(self.rows), marked, len(self.rows) - marked))
        problem = timeline.compat_problem(self.cut)
        if problem:
            self.summary.setText(self.summary.text() + "\n" + problem)
        self.audio_check.setText(T("声音与波形（%d 段可用音频）") % len(spans))
        self.audio_check.setChecked(bool(spans) and not problem)
        self.audio_check.setEnabled(bool(spans) and not problem)
        self.title_check.setText(T("接管标题（%d 条未记录）") % len(self.rows))
        self.title_check.setEnabled(bool(self.rows))
        if not spans and self.rows:
            # 没有声音时，把接管标题作为默认动作；用户仍可取消。
            self.title_check.setChecked(True)
            self._toggle_titles(True)

    def _fill(self) -> None:
        fps = max(self.document.fps, 1e-6)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            clip = row["clip"]
            specs = row["specs"]
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            check.setCheckState(Qt.Checked if clip.get("marked") else Qt.Unchecked)
            self.table.setItem(index, 0, check)
            start = int(clip.get("start") or 0)
            end = start + max(1, int(clip.get("duration") or 1))
            self.table.setItem(index, 1, QTableWidgetItem(
                "%s – %s" % (docmod.format_tc(start, fps), docmod.format_tc(end, fps))))
            self.table.setItem(index, 2, QTableWidgetItem(str(clip.get("track") or "")))
            basis = str(clip.get("basis") or T("未标记"))
            source = QTableWidgetItem(basis)
            if not clip.get("marked"):
                source.setForeground(QBrush(QColor(255, 196, 120)))
            self.table.setItem(index, 3, source)
            texts = []
            for spec in specs:
                if spec["text"] not in texts:
                    texts.append(spec["text"])
            preview = " / ".join(texts)[:120] or T("（没有可读文字）")
            if len(specs) > 1:
                preview = T("%d 句：%s") % (len(specs), preview)
            item = QTableWidgetItem(preview)
            item.setToolTip(T("%s · %s · %d 帧")
                            % (clip.get("name") or T("（无名称）"), clip.get("track"),
                               clip.get("duration")))
            self.table.setItem(index, 4, item)
        self.table.resizeRowsToContents()

    def _toggle_titles(self, checked: bool) -> None:
        self.title_panel.setEnabled(bool(checked) and bool(self.rows))

    def _set_all(self, checked: bool) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    # ------------------------------------------------------------------ 结果
    def wants_audio(self) -> bool:
        return self.audio_check.isChecked()

    def wants_titles(self) -> bool:
        return self.title_check.isChecked() and bool(self.rows)

    def selected_clips(self) -> list:
        if not self.wants_titles():
            return []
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
        if not self.wants_audio() and not self.wants_titles():
            QMessageBox.information(self, T("从时间线同步"), T("至少选一段：声音/波形或接管标题。"))
            return
        clips = self.selected_clips()
        if self.wants_titles() and not clips:
            QMessageBox.information(self, T("从时间线同步"), T("勾选要接管的标题。"))
            return
        if clips:
            mode = T("图文卡") if self.wants_card() else T("字幕句")
            answer = QMessageBox.question(
                self, T("确认接管"),
                T("把选中的 %d 条标题接管为%s？\n\n会删除宿主上的原剪辑，且不能撤销；"
                "下次发布会按当前模板重绘。") % (len(clips), mode),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.accept()
