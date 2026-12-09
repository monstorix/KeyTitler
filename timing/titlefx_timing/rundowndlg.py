# SPDX-License-Identifier: GPL-3.0-or-later
"""Rundown 节目单窗口：按段落看编排、插入卡片、做发布前冲突检查。

P1 只做视图与插入，不改发布器的轨道分配逻辑；内容仍由 Cue/Card 持有。
"""

from __future__ import annotations


from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from . import doc as docmod
from . import rundown
from .cardui import CardDialog
from .i18n import T


CONTENT_LABELS = {"": T("对白"), "vo": T("旁白"), "sync": T("同期声"), "live": T("现场声")}
ISSUE_LABELS = {
    "same_lane": T("同车道重叠"),
    "covers": T("跨层覆盖"),
    "aux": T("辅助层提示"),
}

CARD_LABELS = {"static": T("图文卡"), "scroll": T("滚动"), "pages": T("翻页")}
LANE_LABELS = {"subtitle": T("字幕"), "overlay": T("叠加"),
               "fullscreen": T("全屏"), "aux": T("辅助")}
STATUS_COLORS = {
    "error": QColor("#ff7b72"),
    "warning": QColor("#ffb86b"),
    "muted": QColor("#8a94a6"),
    "ok": QColor("#9ad39a"),
}


def _doc_end(document) -> int:
    end = 0
    for cue in document.cues:
        end = max(end, int(cue.end))
    for card in document.cards:
        end = max(end, int(card.end))
    for segment in document.segments:
        end = max(end, int(segment.end))
    return end


def _tc(frame: int, fps: float) -> str:
    return docmod.format_tc(max(0, int(frame)), max(float(fps or 25.0), 1e-6))


def _key(item) -> tuple:
    return item.kind, tuple(int(value) for value in item.refs)


class SegmentDialog(QDialog):
    """新建/编辑一个段落；只改时间范围，不移动 cue/card。"""

    def __init__(self, document, parent=None, segment=None, start_frame: int = 0):
        super().__init__(parent)
        self.document = document
        self.segment = segment
        self.setWindowTitle(T("编辑段落") if segment else T("新建段落"))
        self.resize(360, 170)
        form = QFormLayout(self)
        self.name_edit = QLineEdit(segment.name if segment else "")
        self.name_edit.setPlaceholderText(T("例如：导语 / 第一段访谈"))
        form.addRow(T("名称"), self.name_edit)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 10_000_000)
        self.start_spin.setSuffix(T(" 帧"))
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, 10_000_000)
        self.end_spin.setSuffix(T(" 帧"))
        start = int(segment.start if segment else max(0, start_frame))
        default_end = _doc_end(document) or (start + max(1, int(round(document.fps * 3))))
        if segment is None:
            later = [item.start for item in document.segments if item.start > start]
            if later:
                default_end = min(later)
        end = int(segment.end if segment else max(start + 1, default_end))
        self.start_spin.setValue(start)
        self.end_spin.setValue(max(start + 1, end))
        form.addRow(T("开始"), self.start_spin)
        form.addRow(T("结束"), self.end_spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText(T("保存"))
        buttons.button(QDialogButtonBox.Cancel).setText(T("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> dict:
        return {"name": self.name_edit.text().strip(),
                "start": int(self.start_spin.value()),
                "end": int(self.end_spin.value())}

    def accept(self) -> None:
        values = self.values()
        if not values["name"]:
            QMessageBox.warning(self, T("段落"), T("请填写段落名称。"))
            return
        if values["end"] <= values["start"]:
            QMessageBox.warning(self, T("段落"), T("结束帧必须大于开始帧。"))
            return
        for segment in self.document.segments:
            if self.segment is not None and segment.id == self.segment.id:
                continue
            if values["start"] < segment.end and segment.start < values["end"]:
                QMessageBox.warning(
                    self, T("段落重叠"),
                    T("与段落“%s”（%s–%s）重叠，请先调整范围。")
                    % (segment.name or T("未命名"),
                       _tc(segment.start, self.document.fps),
                       _tc(segment.end, self.document.fps)))
                return
        super().accept()


class ConflictDialog(QDialog):
    """冲突结果面板：逐条列出，双击行可在节目单里定位。"""

    def __init__(self, issues, fps: float, parent=None):
        super().__init__(parent)
        self.issues = list(issues)
        self.setWindowTitle(T("节目单冲突"))
        self.resize(780, 360)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(len(self.issues), 5, self)
        self.table.setHorizontalHeaderLabels(
            [T("级别"), T("时间"), T("对象 A"), T("对象 B"), T("说明")])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        for row, issue in enumerate(self.issues):
            level = T("错误") if issue.level == "error" else T("警告")
            reason = ISSUE_LABELS.get(issue.reason, issue.reason)
            values = [level,
                      "%s – %s" % (_tc(issue.start, fps), _tc(issue.end, fps)),
                      issue.first.title, issue.second.title, reason]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setForeground(QBrush(STATUS_COLORS[issue.level]))
                self.table.setItem(row, column, item)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.resizeColumnsToContents()
        layout.addWidget(self.table, 1)
        hint = QLabel(T("在节目单中改时间或切换卡片车道后再发布。"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText(T("关闭"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class RundownDialog(QDialog):
    """非模态节目单；由主窗口持有并负责刷新。"""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.document = main.document
        self._syncing = False
        self._items = {}
        self._issues = []
        self.setWindowTitle(T("节目单"))
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.resize(860, 620)
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.add_segment_button = QPushButton(T("+ 段落"), self)
        self.add_segment_button.setToolTip(T("新建一个段落/场景；不移动已有内容"))
        self.add_segment_button.clicked.connect(self.add_segment)
        bar.addWidget(self.add_segment_button)

        self.insert_button = QToolButton(self)
        self.insert_button.setText(T("+ 插入"))
        self.insert_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.insert_button)
        for label, template, lane, seconds in (
                (T("人名条"), "nameplate", "overlay", 3),
                (T("下三分之一"), "lower_third", "overlay", 4),
                (T("全屏公告"), "announcement", "fullscreen", 3),
                (T("滚动"), "credits", "fullscreen", 5),
                (T("翻页"), "pages", "fullscreen", 6)):
            action = QAction(label, self)
            action.triggered.connect(
                lambda _checked=False, value=(template, lane, seconds):
                self.insert_card(*value))
            menu.addAction(action)
        self.insert_button.setMenu(menu)
        bar.addWidget(self.insert_button)

        self.delete_segment_button = QPushButton(T("删除段落"), self)
        self.delete_segment_button.setEnabled(False)
        self.delete_segment_button.clicked.connect(self.delete_segment)
        bar.addWidget(self.delete_segment_button)
        self.check_button = QPushButton(T("冲突检查"), self)
        self.check_button.clicked.connect(self.check_conflicts)
        bar.addWidget(self.check_button)
        bar.addStretch(1)
        self.summary = QLabel("", self)
        self.summary.setStyleSheet("color:#8a94a6;")
        bar.addWidget(self.summary)
        layout.addLayout(bar)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels([T("时间"), T("类型"), T("内容"), T("车道"), T("状态")])
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        layout.addWidget(self.tree, 1)

        self.detail = QLabel("", self)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(42)
        self.detail.setStyleSheet("color:#c7cedb;")
        layout.addWidget(self.detail)
        self.hint = QLabel(T("单击只选中；双击定位并编辑。插入卡片不会移动已有字幕。"), self)
        self.hint.setStyleSheet("color:#8a94a6;")
        layout.addWidget(self.hint)

    # ------------------------------------------------------------------ 刷新
    def reload(self) -> None:
        self.document = self.main.document
        current = self._selected_key()
        self._syncing = True
        self.tree.clear()
        self._items = {}
        entries = rundown.items(self.document)
        self._issues = rundown.preflight(self.document, entries)
        error_keys, warning_keys = set(), set()
        for issue in self._issues:
            first, second = _key(issue.first), _key(issue.second)
            target = error_keys if issue.level == "error" else warning_keys
            target.add(first)
            target.add(second)
        cue_by_uid = {int(cue.uid): cue for cue in self.document.cues}
        roots = {}
        segments = rundown.effective_segments(self.document)
        explicit = bool(self.document.segments)
        for segment in segments:
            title = T("段落 %02d  %s") % (segment.id, segment.name or T("未命名"))
            root = QTreeWidgetItem([title, "%s – %s" % (_tc(segment.start, self.document.fps),
                                                        _tc(segment.end, self.document.fps)),
                                    "", "", ""])
            root.setData(0, Qt.UserRole, ("segment", int(segment.id)))
            root.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            font = QFont()
            font.setBold(True)
            for column in range(5):
                root.setFont(column, font)
            self.tree.addTopLevelItem(root)
            root.setFirstColumnSpanned(True)
            roots[int(segment.id)] = root
        unknown = None
        for item in entries:
            root = roots.get(int(item.segment_id))
            if root is None:
                if unknown is None:
                    unknown = QTreeWidgetItem([T("未归属段落"), "", "", "", ""])
                    unknown.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    self.tree.addTopLevelItem(unknown)
                    unknown.setFirstColumnSpanned(True)
                root = unknown
            key = _key(item)
            published, published_note = self._published(item, cue_by_uid)
            states = []
            if key in error_keys:
                states.append(T("冲突"))
            elif key in warning_keys:
                states.append(T("覆盖提示"))
            if not published:
                states.append(published_note)
            if self._crosses_segment(item):
                states.append(T("跨段"))
            if not states:
                states.append(T("OK"))
            status = " / ".join(states)
            row = QTreeWidgetItem([self._time(item), self._type(item), self._content(item),
                                   LANE_LABELS.get(item.lane_class, item.lane_class), status])
            row.setData(0, Qt.UserRole, ("item",) + key)
            row.setToolTip(2, item.title)
            if key in error_keys:
                row.setForeground(4, QBrush(STATUS_COLORS["error"]))
            elif key in warning_keys:
                row.setForeground(4, QBrush(STATUS_COLORS["warning"]))
            elif not published:
                row.setForeground(4, QBrush(STATUS_COLORS["muted"]))
            root.addChild(row)
            self._items[key] = row
        for root in roots.values():
            root.setExpanded(True)
        if unknown is not None:
            unknown.setExpanded(True)
        self._syncing = False
        if current is not None:
            self._select_by_key(*current)
        self._update_summary()

    def _selected_key(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        data = item.data(0, Qt.UserRole)
        if not data or data[0] != "item":
            return None
        return data[1], tuple(data[2])

    def _published(self, item, cue_by_uid):
        if item.kind == "card":
            card = self.document.card_by_id(int(item.refs[0]))
            if card is None:
                return False, T("未发布")
            if card.clip_ids or card.sig:
                return True, ""
            return False, T("未发布")
        published = 0
        for uid in item.refs:
            cue = cue_by_uid.get(int(uid))
            if cue is not None and (cue.clip > 0 or cue.layer > 0):
                published += 1
        if published == len(item.refs):
            return True, ""
        if published == 0:
            return False, T("未发布")
        return False, T("部分发布")

    def _crosses_segment(self, item) -> bool:
        if len(self.document.segments) == 0 or item.end <= item.start:
            return False
        return rundown.segment_id_at(self.document, item.start) != \
            rundown.segment_id_at(self.document, item.end - 1)

    def _time(self, item) -> str:
        return "%s – %s" % (_tc(item.start, self.document.fps),
                            _tc(item.end, self.document.fps))

    def _type(self, item) -> str:
        if item.kind == "card":
            card = self.document.card_by_id(int(item.refs[0]))
            kind = (card.kind if card else "") or ""
            return CARD_LABELS.get(kind, kind or T("图文卡"))
        cue = next((cue for cue in self.document.cues
                    if int(cue.uid) == int(item.refs[0])), None)
        content = (cue.content if cue else "") or (cue.kind if cue else "")
        return CONTENT_LABELS.get(content, content or T("对白"))

    def _content(self, item) -> str:
        if item.kind == "card":
            return item.title
        text = item.title
        if len(item.refs) > 1:
            text = "%s（%d 句）" % (text, len(item.refs))
        return text

    def _update_summary(self) -> None:
        errors = sum(1 for issue in self._issues if issue.level == "error")
        warnings = len(self._issues) - errors
        self.summary.setText(T("冲突 %d · 警告 %d") % (errors, warnings))
        if errors:
            issue = next(issue for issue in self._issues if issue.level == "error")
            self.detail.setText(T("错误：%s 与 %s 在 %s–%s 同车道重叠。")
                                % (issue.first.title, issue.second.title,
                                   _tc(issue.start, self.document.fps),
                                   _tc(issue.end, self.document.fps)))
        elif warnings:
            issue = next(issue for issue in self._issues if issue.level == "warning")
            self.detail.setText(T("提示：%s 与 %s 在 %s–%s 重叠，发布时可能覆盖。")
                                % (issue.first.title, issue.second.title,
                                   _tc(issue.start, self.document.fps),
                                   _tc(issue.end, self.document.fps)))
        elif not self.document.cues and not self.document.cards:
            self.detail.setText(T("还没有字幕或图文卡。"))
        else:
            self.detail.setText(T("没有发现冲突。"))

    # ------------------------------------------------------------------ 选择/定位
    def _selection_changed(self) -> None:
        if self._syncing:
            return
        item = self.tree.currentItem()
        if item is None:
            return
        data = item.data(0, Qt.UserRole)
        if not data:
            self.delete_segment_button.setEnabled(False)
            return
        if data[0] == "segment":
            self.delete_segment_button.setEnabled(bool(self.document.segments))
            return
        self.delete_segment_button.setEnabled(False)
        if data[0] == "item":
            kind, first = self._first_ref(data[1], data[2])
            if first is not None:
                self.main.select_rundown_object(kind, first, follow=False)

    def _first_ref(self, kind: str, refs) -> tuple:
        if kind == "card":
            card = self.document.card_by_id(int(refs[0]))
            if card is None:
                return "card", None
            return "card", self.document.cards.index(card)
        for index, cue in enumerate(self.document.cues):
            if int(cue.uid) == int(refs[0]):
                return "cue", index
        return "cue", None

    def _double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        if data[0] == "segment":
            self.edit_segment()
            return
        if data[0] == "item":
            kind, first = self._first_ref(data[1], data[2])
            if first is not None:
                self.main.select_rundown_object(kind, first, follow=True)

    def _select_by_key(self, kind: str, refs) -> None:
        item = self._items.get((kind, tuple(int(value) for value in refs)))
        if item is None:
            return
        self._syncing = True
        try:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        finally:
            self._syncing = False

    def highlight(self, kind: str, index: int) -> None:
        for item in self._items.values():
            data = item.data(0, Qt.UserRole)
            if not data or data[0] != "item":
                continue
            if data[1] != kind:
                continue
            _kind, first = self._first_ref(kind, data[2])
            if first == index:
                self._syncing = True
                try:
                    self.tree.setCurrentItem(item)
                    self.tree.scrollToItem(item)
                finally:
                    self._syncing = False
                return

    # ------------------------------------------------------------------ 操作
    def add_segment(self) -> None:
        dialog = SegmentDialog(self.document, self, start_frame=self.main._now_frames())
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        self.main._snapshot()
        segment = docmod.Segment(id=rundown.next_segment_id(self.document), **values)
        self.document.segments.append(segment)
        self.document.segments.sort(key=lambda item: (item.start, item.id))
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()

    def edit_segment(self) -> None:
        item = self.tree.currentItem()
        data = item.data(0, Qt.UserRole) if item else None
        if not data or data[0] != "segment":
            return
        segment = next((entry for entry in self.document.segments
                        if entry.id == int(data[1])), None)
        if segment is None:
            return
        dialog = SegmentDialog(self.document, self, segment=segment)
        if dialog.exec() != QDialog.Accepted:
            return
        self.main._snapshot()
        values = dialog.values()
        segment.name = values["name"]
        segment.start = values["start"]
        segment.end = values["end"]
        self.document.segments.sort(key=lambda entry: (entry.start, entry.id))
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()

    def delete_segment(self) -> None:
        item = self.tree.currentItem()
        data = item.data(0, Qt.UserRole) if item else None
        if not data or data[0] != "segment":
            return
        segment = next((entry for entry in self.document.segments
                        if entry.id == int(data[1])), None)
        if segment is None:
            return
        if QMessageBox.question(
                self, T("删除段落"),
                T("只删除段落记录，不删除字幕或图文卡。确定删除“%s”？")
                % (segment.name or T("未命名")),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.main._snapshot()
        self.document.segments.remove(segment)
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()

    def insert_card(self, template_id: str, lane: str, seconds: int) -> None:
        start = self.main._now_frames()
        dialog = CardDialog(self.document, template_id=template_id, parent=self,
                            start_frame=start, kino=self.main.kino,
                            compositions=self.main._compositions())
        dialog.end_spin.setValue(start + max(1, int(round(self.document.fps * seconds))))
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        self.main._snapshot()
        card = docmod.Card(id=self.document.next_card_id(), **values)
        card.lane_class = lane
        card.sig = ""
        card.clip_ids = []
        self.document.cards.append(card)
        self.document.sort_by_time()
        self.main.dirty = True
        self.main._refresh_all()
        self.main._select_card(self.document.cards.index(card))
        self.reload()

    def check_conflicts(self) -> None:
        self._issues = rundown.preflight(self.document)
        self.reload()
        if not self._issues:
            QMessageBox.information(self, T("冲突检查"), T("没有发现冲突。"))
            return
        ConflictDialog(self._issues, self.document.fps, self).exec()
