# SPDX-License-Identifier: GPL-3.0-or-later
"""Rundown 节目单窗口：按段落看编排、插入卡片、做发布前冲突检查。

P1 只做视图与插入，不改发布器的轨道分配逻辑；内容仍由 Cue/Card 持有。
"""

from __future__ import annotations

import csv

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox,
                               QComboBox, QFormLayout, QHBoxLayout, QHeaderView,
                               QFileDialog, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import doc as docmod
from . import rundown, theme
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


def status_color(level: str) -> QColor:
    """状态色跟随明暗主题；刷新节目单时重新取，切主题后重载即可。"""
    return theme.color({"error": "danger", "warning": "warning",
                        "muted": "muted", "ok": "ok"}.get(level, "text"))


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


def set_entry_time(document, entry, start: int, end: int, before_change=None) -> bool:
    """改一个节目单条目的时间：字幕段整体平移，图文卡改起止。

    返回是否真的改动；没有变化时不调用 before_change，避免留下空撤销步。
    """
    if entry is None:
        return False
    start = max(0, int(start))
    end = int(end)
    if end <= start:
        return False
    if entry.kind == "card":
        card = document.card_by_id(int(entry.refs[0]))
        if card is None or (int(card.start), int(card.end)) == (start, end):
            return False
        if before_change is not None:
            before_change()
        card.start, card.end = start, end
        return True
    wanted = {int(uid) for uid in entry.refs}
    cues = [cue for cue in document.cues if int(cue.uid) in wanted]
    if not cues:
        return False
    delta = int(start) - int(entry.start)
    delta = max(delta, -min(int(cue.start) for cue in cues))
    if delta == 0:
        return False
    if before_change is not None:
        before_change()
    for cue in cues:
        cue.start = int(cue.start) + delta
        cue.end = int(cue.end) + delta
    document.sort_by_time()
    return True


def trim_cue_time(document, entry, start: int, end: int, before_change=None) -> bool:
    """只调整单句字幕的起止；多句 run 只能整体平移。"""
    if entry is None or entry.kind != "cue_run" or len(entry.refs) != 1:
        return False
    wanted = int(entry.refs[0])
    cue = next((item for item in document.cues if int(item.uid) == wanted), None)
    if cue is None:
        return False
    start = max(0, int(start))
    end = int(end)
    if end <= start or (int(cue.start), int(cue.end)) == (start, end):
        return False
    if before_change is not None:
        before_change()
    cue.start, cue.end = start, end
    document.sort_by_time()
    return True


def move_entry_with_ripple(document, entry, start: int, end: int,
                           ripple: bool = False, before_change=None) -> bool:
    """改时间；ripple=True 时把本段后续条目一起平移。

    顺延只在条目所属段落内进行，且不允许把任何条目推出段落范围；推不出去
    就整体放弃，避免只移动一半。
    """
    if not ripple:
        return set_entry_time(document, entry, start, end, before_change)
    if entry is None:
        return False
    start = max(0, int(start))
    end = int(end)
    if end <= start:
        return False
    segment = rundown.segment_at(document, entry.start)
    if segment is None:
        return set_entry_time(document, entry, start, end, before_change)
    delta = start - int(entry.start)
    entry_end = end if entry.kind == "card" else int(entry.end) + delta
    if entry.kind == "card" and (int(entry.start), int(entry.end)) == (start, end):
        return False
    if entry.kind != "card" and delta == 0:
        return False
    if start < int(segment.start) or entry_end > int(segment.end):
        return False
    if entry.kind == "card":
        card = document.card_by_id(int(entry.refs[0]))
        if card is None:
            return False
        moved = [(card, start, end)]
        refs = set()
    else:
        wanted = {int(uid) for uid in entry.refs}
        cues = [cue for cue in document.cues if int(cue.uid) in wanted]
        if not cues:
            return False
        moved = [(cue, int(cue.start) + delta, int(cue.end) + delta) for cue in cues]
        refs = wanted
    followers_cues = [cue for cue in document.cues
                      if int(cue.uid) not in refs
                      and rundown.segment_id_at(document, cue.start) == int(segment.id)
                      and int(cue.start) >= int(entry.end)]
    followers_cards = [card for card in document.timed_cards()
                       if rundown.segment_id_at(document, card.start) == int(segment.id)
                       and int(card.start) >= int(entry.end)]
    for cue in followers_cues:
        if int(cue.start) + delta < int(segment.start) \
                or int(cue.end) + delta > int(segment.end):
            return False
    for card in followers_cards:
        if int(card.start) + delta < int(segment.start) \
                or int(card.end) + delta > int(segment.end):
            return False
    if before_change is not None:
        before_change()
    for item, first, last in moved:
        item.start, item.end = first, last
    for cue in followers_cues:
        cue.start = int(cue.start) + delta
        cue.end = int(cue.end) + delta
    for card in followers_cards:
        card.start = int(card.start) + delta
        card.end = int(card.end) + delta
    document.sort_by_time()
    return True


RUNDOWN_CSV_COLUMNS = ("segment_id", "segment_name", "segment_start", "segment_end",
                       "kind", "refs", "start", "end", "lane", "title")


def rundown_csv_rows(document, items=None) -> list:
    """节目单导出用的 CSV 行；段落信息在每一行重复，便于在表格里筛选。"""
    segments = {int(segment.id): segment for segment in rundown.effective_segments(document)}
    rows = [list(RUNDOWN_CSV_COLUMNS)]
    seen = set()
    for item in (items if items is not None else rundown.items(document)):
        segment = segments.get(int(item.segment_id))
        seen.add(int(item.segment_id))
        rows.append([int(item.segment_id),
                     segment.name if segment is not None else "",
                     int(segment.start) if segment is not None else 0,
                     int(segment.end) if segment is not None else 0,
                     item.kind, ";".join(str(value) for value in item.refs),
                     int(item.start), int(item.end), item.lane_class,
                     item.title or (T("待打轴") if item.placeholder else "")])
    for segment_id, segment in segments.items():
        if segment_id in seen:
            continue
        rows.append([segment_id, segment.name, int(segment.start), int(segment.end),
                     "segment", "", int(segment.start), int(segment.end), "", segment.name])
    return rows


def _csv_int(value, label: str) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        raise ValueError(T("段落数据无效：%s") % label)


def segments_from_csv(rows) -> list:
    """从导出 CSV 中读取段落；同一段落的多行自动去重。只导入段落，不动内容。"""
    if not rows:
        raise ValueError(T("CSV 没有数据行。"))
    missing = [key for key in ("segment_name", "segment_start", "segment_end")
               if key not in rows[0]]
    if missing:
        raise ValueError(T("CSV 缺少列：%s") % "、".join(missing))
    segments = []
    seen = set()
    for row in rows:
        name = str(row.get("segment_name") or "").strip()
        if not name:
            raise ValueError(T("段落数据无效：%s") % T("名称为空"))
        start = _csv_int(row.get("segment_start"), T("开始"))
        end = _csv_int(row.get("segment_end"), T("结束"))
        if start < 0 or end <= start:
            raise ValueError(T("段落数据无效：%s") % T("结束必须大于开始"))
        key = (name, start, end)
        if key in seen:
            continue
        seen.add(key)
        segments.append(docmod.Segment(id=len(segments) + 1, name=name,
                                       start=start, end=end))
    if not segments:
        raise ValueError(T("没有可导入的段落。"))
    ordered = sorted(segments, key=lambda segment: (segment.start, segment.id))
    for previous, current in zip(ordered, ordered[1:]):
        if current.start < previous.end:
            raise ValueError(T("段落“%s”与“%s”范围重叠。")
                             % (previous.name, current.name))
    return segments


class RundownTree(QTreeWidget):
    """内部拖拽只交给节目单处理，不让 QTreeWidget 自己搬行。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_drop = None

    def dropEvent(self, event) -> None:
        source = self.currentItem()
        target = self.itemAt(event.position().toPoint())
        if self.on_drop is not None and source is not None and target is not None:
            self.on_drop(source, target, self.dropIndicatorPosition())
            event.acceptProposedAction()
            return
        event.ignore()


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


class FramesDialog(QDialog):
    """改一个条目的时间；字幕段只改开始帧，整段一起平移。"""

    def __init__(self, title: str, fps: float, start: int, end: int,
                 parent=None, shift_only: bool = False):
        super().__init__(parent)
        self.fps = fps
        self.shift_only = shift_only
        self._span = max(1, int(end) - int(start))
        self.setWindowTitle(title)
        self.resize(360, 170)
        form = QFormLayout(self)
        self.start_spin = QSpinBox(self)
        self.start_spin.setRange(0, 10_000_000)
        self.start_spin.setSuffix(T(" 帧"))
        self.start_spin.setValue(max(0, int(start)))
        self.end_spin = QSpinBox(self)
        self.end_spin.setRange(1, 10_000_000)
        self.end_spin.setSuffix(T(" 帧"))
        self.end_spin.setValue(max(1, int(end)))
        self.end_spin.setEnabled(not shift_only)
        self.start_spin.valueChanged.connect(self._sync_end)
        form.addRow(T("开始"), self.start_spin)
        form.addRow(T("结束"), self.end_spin)
        hint = QLabel(T("字幕段只改开始时间，整段一起平移。") if shift_only
                      else T("只改这个条目的时间，不移动其他内容。"), self)
        hint.setWordWrap(True)
        form.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText(T("保存"))
        buttons.button(QDialogButtonBox.Cancel).setText(T("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _sync_end(self, value: int) -> None:
        if self.shift_only:
            self.end_spin.setValue(int(value) + self._span)

    def values(self) -> tuple:
        return int(self.start_spin.value()), int(self.end_spin.value())

    def accept(self) -> None:
        start, end = self.values()
        if end <= start:
            QMessageBox.warning(self, T("改时间"), T("结束帧必须大于开始帧。"))
            return
        super().accept()


class ConflictDialog(QDialog):
    """冲突面板：逐条列出，并就地改时间/换车道/确认覆盖。"""

    def __init__(self, document, issues, fps: float, parent=None, before_change=None):
        super().__init__(parent)
        self.document = document
        self.issues = list(issues)
        self.fps = fps
        self.before_change = before_change
        self.modified = False
        self.setWindowTitle(T("节目单冲突"))
        self.resize(900, 420)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            [T("级别"), T("时间"), T("对象 A"), T("对象 B"), T("说明")])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._sync_targets)
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        actions.addWidget(QLabel(T("处理对象"), self))
        self.target_box = QComboBox(self)
        self.target_box.currentIndexChanged.connect(self._update_buttons)
        actions.addWidget(self.target_box, 1)
        self.time_button = QPushButton(T("改时间"), self)
        self.time_button.clicked.connect(self._action_time)
        actions.addWidget(self.time_button)
        self.lane_button = QPushButton(T("换车道"), self)
        self.lane_button.setToolTip(T("只对图文卡生效；换车道后立即重新检查。"))
        self.lane_button.clicked.connect(self._action_lane)
        actions.addWidget(self.lane_button)
        self.override_button = QPushButton(T("确认覆盖"), self)
        self.override_button.setToolTip(
            T("只在跨层覆盖提示时可用；不删除字幕，只记录覆盖意图。"))
        self.override_button.clicked.connect(self._action_override)
        actions.addWidget(self.override_button)
        self.suppress_button = QPushButton(T("改为抑制"), self)
        self.suppress_button.setToolTip(
            T("只在完整覆盖时可用；让高车道卡片隐藏低车道内容，不删除字幕。"))
        self.suppress_button.clicked.connect(self._action_suppress)
        actions.addWidget(self.suppress_button)
        layout.addLayout(actions)

        hint = QLabel(T("改时间或换车道后立即重新检查；没有冲突时窗口自动关闭。"), self)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText(T("关闭"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._set_issues(self.issues)

    # ------------------------------------------------------------- 数据
    def _set_issues(self, issues) -> None:
        self.issues = list(issues)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.issues))
        for row, issue in enumerate(self.issues):
            level = T("错误") if issue.level == "error" else T("警告")
            reason = ISSUE_LABELS.get(issue.reason, issue.reason)
            values = [level,
                      "%s – %s" % (_tc(issue.start, self.fps), _tc(issue.end, self.fps)),
                      issue.first.title, issue.second.title, reason]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setForeground(QBrush(status_color(issue.level)))
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        if self.issues:
            self.table.selectRow(0)
        self._sync_targets()

    def _issue(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.issues):
            return self.issues[row]
        return None

    def _target(self):
        issue = self._issue()
        if issue is None:
            return None
        return issue.first if self.target_box.currentIndex() <= 0 else issue.second

    def _sync_targets(self) -> None:
        issue = self._issue()
        self.target_box.blockSignals(True)
        self.target_box.clear()
        if issue is not None:
            for label, entry in ((T("对象 A"), issue.first), (T("对象 B"), issue.second)):
                self.target_box.addItem("%s  %s" % (label, entry.title))
        self.target_box.blockSignals(False)
        self._update_buttons()

    def _update_buttons(self) -> None:
        issue = self._issue()
        target = self._target()
        self.time_button.setEnabled(issue is not None and target is not None)
        self.lane_button.setEnabled(target is not None and target.kind == "card")
        self.override_button.setEnabled(
            issue is not None and issue.level == "warning" and issue.reason == "covers"
            and any(entry.kind == "card" for entry in (issue.first, issue.second)))
        self.suppress_button.setEnabled(self._suppress_target(issue) is not None)

    # ------------------------------------------------------------- 操作
    def move_entry(self, entry, start: int, end: int) -> None:
        if not set_entry_time(self.document, entry, start, end, self.before_change):
            return
        self.modified = True
        self._reload()

    def change_lane(self, entry, lane: str) -> None:
        if entry is None or entry.kind != "card" or lane not in rundown.LANES:
            return
        card = self.document.card_by_id(int(entry.refs[0]))
        if card is None:
            return
        if self.before_change is not None:
            self.before_change()
        card.lane_class = lane
        self.modified = True
        self._reload()

    def _suppress_target(self, issue=None):
        """跨层覆盖里，优先级更高的那张图文卡（由它隐藏低层内容）。"""
        issue = issue or self._issue()
        if issue is None or issue.level != "warning" or issue.reason != "covers":
            return None
        cards = [entry for entry in (issue.first, issue.second) if entry.kind == "card"]
        if not cards:
            return None
        choice = max(cards, key=lambda entry: entry.priority)
        other = issue.second if choice is issue.first else issue.first
        if choice.priority <= other.priority:
            return None
        # v1 只支持完整覆盖；部分重叠请先改时间或换车道。
        if int(choice.start) > int(other.start) or int(other.end) > int(choice.end):
            return None
        return choice

    def suppress_override(self, issue=None) -> None:
        choice = self._suppress_target(issue)
        if choice is None:
            return
        card = self.document.card_by_id(int(choice.refs[0]))
        if card is None:
            return
        if self.before_change is not None:
            self.before_change()
        card.conflict = "suppress"
        self.modified = True
        self._reload()

    def confirm_override(self, issue=None) -> None:
        issue = issue or self._issue()
        if issue is None or issue.level != "warning" or issue.reason != "covers":
            return
        cards = [entry for entry in (issue.first, issue.second) if entry.kind == "card"]
        if not cards:
            return
        target = self._target()
        choice = target if target in cards else cards[0]
        card = self.document.card_by_id(int(choice.refs[0]))
        if card is None:
            return
        if self.before_change is not None:
            self.before_change()
        card.conflict = "replace"
        self.modified = True
        self._reload()

    def _reload(self) -> None:
        issues = rundown.preflight(self.document)
        if not issues:
            self.accept()
            return
        self._set_issues(issues)

    def _action_time(self) -> None:
        entry = self._target()
        if entry is None:
            return
        shift_only = entry.kind != "card"
        dialog = FramesDialog(T("改时间"), self.fps, entry.start, entry.end, self,
                              shift_only=shift_only)
        if dialog.exec() != QDialog.Accepted:
            return
        start, end = dialog.values()
        self.move_entry(entry, start, end)

    def _action_lane(self) -> None:
        entry = self._target()
        if entry is None or entry.kind != "card":
            return
        labels = [LANE_LABELS[lane] for lane in rundown.LANES]
        current = rundown.LANES.index(entry.lane_class) if entry.lane_class in rundown.LANES else 0
        _label, accepted = QInputDialog.getItem(
            self, T("换车道"), T("选择车道"), labels, current, False)
        if not accepted:
            return
        self.change_lane(entry, rundown.LANES[labels.index(_label)])

    def _action_override(self) -> None:
        self.confirm_override()

    def _action_suppress(self) -> None:
        self.suppress_override()


class RundownPanel(QWidget):
    """节目单面板：主界面停靠区与独立窗口共用同一套视图与操作。"""

    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.document = main.document
        self._syncing = False
        self._items = {}
        self._entries = {}
        self._issues = []
        self._segment_issues = []
        self._row_flags = {}
        self._collapsed = set()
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
                (T("角标"), "nameplate", "overlay", 4),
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
        self.time_button = QPushButton(T("改时间"), self)
        self.time_button.setToolTip(T("只改这个条目的时间，不移动其他内容。"))
        self.time_button.setEnabled(False)
        self.time_button.clicked.connect(self.edit_time)
        bar.addWidget(self.time_button)
        self.publish_button = QPushButton(T("发布本段"), self)
        self.publish_button.setToolTip(
            T("只发布当前段落的字幕与图文卡，不移动其他内容。"))
        self.publish_button.setEnabled(False)
        self.publish_button.clicked.connect(self.publish_segment)
        bar.addWidget(self.publish_button)
        self.ripple_check = QCheckBox(T("移动后顺延"), self)
        self.ripple_check.setToolTip(
            T("拖拽或改时间时，把本段后续内容一起后移/前移。"))
        bar.addWidget(self.ripple_check)
        self.io_button = QToolButton(self)
        self.io_button.setText(T("导入/导出"))
        self.io_button.setPopupMode(QToolButton.InstantPopup)
        io_menu = QMenu(self.io_button)
        io_menu.addAction(T("导出节目单 CSV…"), self.export_csv)
        io_menu.addAction(T("导入段落 CSV…"), self.import_segments)
        self.io_button.setMenu(io_menu)
        bar.addWidget(self.io_button)
        self.check_button = QPushButton(T("冲突检查"), self)
        self.check_button.clicked.connect(self.check_conflicts)
        bar.addWidget(self.check_button)
        self.filter_box = QComboBox(self)
        self.filter_box.setToolTip(T("按冲突/发布状态过滤节目单；不影响内容。"))
        self.filter_box.addItem(T("全部"), "all")
        self.filter_box.addItem(T("只看冲突"), "conflict")
        self.filter_box.addItem(T("只看未发布"), "unpublished")
        self.filter_box.currentIndexChanged.connect(self._filter_changed)
        bar.addWidget(self.filter_box)
        bar.addStretch(1)
        self.summary = QLabel("", self)
        theme.muted(self.summary)
        bar.addWidget(self.summary)
        layout.addLayout(bar)

        self.tree = RundownTree(self)
        self.tree.on_drop = self._drop_entry
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels([T("时间"), T("类型"), T("内容"), T("车道"), T("状态")])
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setAlternatingRowColors(True)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDropIndicatorShown(True)
        self.tree.setDragDropMode(QAbstractItemView.InternalMove)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemExpanded.connect(lambda item: self._expanded_changed(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._expanded_changed(item, False))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree, 1)

        self.detail = QLabel("", self)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(42)
        self.detail.setForegroundRole(QPalette.WindowText)
        layout.addWidget(self.detail)
        self.hint = QLabel(T("单击只选中；双击定位并编辑。插入卡片不会移动已有字幕。"), self)
        theme.muted(self.hint)
        layout.addWidget(self.hint)

    # ------------------------------------------------------------------ 刷新
    def reload(self) -> None:
        self.document = self.main.document
        current = self._selected_key()
        self._syncing = True
        self.tree.clear()
        self._items = {}
        self._entries = {}
        entries = rundown.items(self.document)
        self._issues = rundown.preflight(self.document, entries)
        self._segment_issues = rundown.segment_issues(self.document)
        bad_segments = set()
        for problem in self._segment_issues:
            for segment in (problem.first, problem.second):
                if segment is not None:
                    bad_segments.add(int(segment.id))
        error_keys, warning_keys = set(), set()
        for issue in self._issues:
            first, second = _key(issue.first), _key(issue.second)
            target = error_keys if issue.level == "error" else warning_keys
            target.add(first)
            target.add(second)
        cue_by_uid = {int(cue.uid): cue for cue in self.document.cues}
        roots = {}
        segments = rundown.effective_segments(self.document)
        stats = {int(segment.id): {"cues": 0, "cards": 0, "errors": 0,
                                   "warnings": 0, "unpublished": 0}
                 for segment in segments}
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
            if int(segment.id) in bad_segments:
                for column in range(5):
                    root.setForeground(column, QBrush(status_color("error")))
                root.setToolTip(0, T("与相邻段落范围重叠；发布前需要调整。"))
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
            bucket = stats.get(int(item.segment_id))
            if bucket is not None:
                if item.kind == "cue_run":
                    bucket["cues"] += len(item.refs)
                else:
                    bucket["cards"] += 1
                if key in error_keys:
                    bucket["errors"] += 1
                elif key in warning_keys:
                    bucket["warnings"] += 1
                if not published:
                    bucket["unpublished"] += 1
            states = []
            if item.placeholder:
                states.append(T("待打轴"))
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
                row.setForeground(4, QBrush(status_color("error")))
            elif key in warning_keys:
                row.setForeground(4, QBrush(status_color("warning")))
            elif not published:
                row.setForeground(4, QBrush(status_color("muted")))
            root.addChild(row)
            self._items[key] = row
            self._entries[key] = item
            self._row_flags[key] = (key in error_keys or key in warning_keys, published)
        for segment_id, root in roots.items():
            bucket = stats.get(int(segment_id))
            if bucket:
                parts = []
                if bucket["cues"]:
                    parts.append(T("%d 句") % bucket["cues"])
                if bucket["cards"]:
                    parts.append(T("%d 卡") % bucket["cards"])
                if bucket["errors"]:
                    parts.append(T("%d 冲突") % bucket["errors"])
                if bucket["warnings"]:
                    parts.append(T("%d 警告") % bucket["warnings"])
                if bucket["unpublished"]:
                    parts.append(T("%d 未发布") % bucket["unpublished"])
                if parts:
                    root.setText(0, "%s · %s" % (root.text(0), " · ".join(parts)))
            root.setExpanded(int(segment_id) not in self._collapsed)
        if unknown is not None:
            unknown.setExpanded(True)
        self._syncing = False
        self._apply_filter()
        if current is not None:
            self._select_by_key(*current)
        self.time_button.setEnabled(self._selected_key() is not None)
        self.publish_button.setEnabled(self._selected_segment_id() is not None)
        self._update_summary()

    def _filter_changed(self, _index: int) -> None:
        self._apply_filter()

    def _apply_filter(self) -> None:
        mode = self.filter_box.currentData() or "all"
        for index in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(index)
            visible = 0
            for child_index in range(root.childCount()):
                row = root.child(child_index)
                data = row.data(0, Qt.UserRole)
                key = (data[1], tuple(data[2])) if data else None
                flagged, published = self._row_flags.get(key, (False, False))
                show = (mode == "all" or (mode == "conflict" and flagged)
                        or (mode == "unpublished" and not published))
                row.setHidden(not show)
                visible += 1 if show else 0
            root.setHidden(mode != "all" and visible == 0)

    def _expanded_changed(self, item: QTreeWidgetItem, expanded: bool) -> None:
        if self._syncing:
            return
        data = item.data(0, Qt.UserRole)
        if data and data[0] == "segment":
            if expanded:
                self._collapsed.discard(int(data[1]))
            else:
                self._collapsed.add(int(data[1]))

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
        text = item.title or (T("待打轴") if item.placeholder else "")
        if len(item.refs) > 1:
            text = T("%s（%d 句）") % (text, len(item.refs))
        return text

    def _update_summary(self) -> None:
        errors = sum(1 for issue in self._issues if issue.level == "error")
        warnings = len(self._issues) - errors
        text = T("冲突 %d · 警告 %d") % (errors, warnings)
        if self._segment_issues:
            text += " · " + T("段落问题 %d") % len(self._segment_issues)
        self.summary.setText(text)
        if errors:
            issue = next(issue for issue in self._issues if issue.level == "error")
            self.detail.setText(T("错误：%s 与 %s 在 %s–%s 同车道重叠。")
                                % (issue.first.title, issue.second.title,
                                   _tc(issue.start, self.document.fps),
                                   _tc(issue.end, self.document.fps)))
        elif self._segment_issues:
            problem = self._segment_issues[0]
            self.detail.setText(T("段落范围重叠：%s 与 %s（%s–%s），发布前需要调整。")
                                % (problem.first.name or T("未命名"),
                                   problem.second.name or T("未命名"),
                                   _tc(problem.first.start, self.document.fps),
                                   _tc(problem.first.end, self.document.fps)))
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
        self.publish_button.setEnabled(self._selected_segment_id() is not None)
        item = self.tree.currentItem()
        if item is None:
            self.delete_segment_button.setEnabled(False)
            self.time_button.setEnabled(False)
            return
        data = item.data(0, Qt.UserRole)
        if not data:
            self.delete_segment_button.setEnabled(False)
            self.time_button.setEnabled(False)
            return
        if data[0] == "segment":
            self.delete_segment_button.setEnabled(bool(self.document.segments))
            self.time_button.setEnabled(False)
            return
        self.delete_segment_button.setEnabled(False)
        self.time_button.setEnabled(data[0] == "item")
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

    def _context_menu(self, position) -> None:
        item = self.tree.itemAt(position)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        menu = QMenu(self)
        if data[0] == "item":
            menu.addAction(T("改时间"), self.edit_time)
            menu.addAction(T("发布本段"), self.publish_segment)
        elif data[0] == "segment":
            menu.addAction(T("发布本段"), self.publish_segment)
            menu.addAction(T("编辑段落"), self.edit_segment)
            if self.document.segments:
                menu.addAction(T("删除段落"), self.delete_segment)
        if menu.actions():
            menu.exec(self.tree.viewport().mapToGlobal(position))

    def _select_by_key(self, kind: str, refs) -> None:
        item = self._items.get((kind, tuple(int(value) for value in refs)))
        if item is None or item.isHidden() or (
                item.parent() is not None and item.parent().isHidden()):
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
    def _drop_entry(self, source, target, position) -> None:
        """把拖拽条目移到目标条目的起点/终点；同段且勾选顺延时一起平移后续。"""
        if source is target:
            return
        source_data = source.data(0, Qt.UserRole)
        if not source_data or source_data[0] != "item":
            return
        entry = self._entries.get((source_data[1], tuple(int(value) for value in source_data[2])))
        if entry is None:
            return
        target_data = target.data(0, Qt.UserRole)
        if not target_data:
            return
        if target_data[0] == "segment":
            target_id = int(target_data[1])
            segment = next((item for item in rundown.effective_segments(self.document)
                            if int(item.id) == target_id), None)
            if segment is None:
                return
            new_start = int(segment.start)
        elif target_data[0] == "item":
            target_entry = self._entries.get(
                (target_data[1], tuple(int(value) for value in target_data[2])))
            if target_entry is None:
                return
            target_id = int(target_entry.segment_id)
            new_start = (int(target_entry.end)
                         if position == QAbstractItemView.DropIndicatorPosition.BelowItem
                         else int(target_entry.start))
        else:
            return
        duration = max(1, int(entry.end) - int(entry.start))
        ripple = (self.ripple_check.isChecked()
                  and int(entry.segment_id) == target_id)
        if not move_entry_with_ripple(self.document, entry, new_start,
                                      new_start + duration, ripple=ripple,
                                      before_change=self.main._snapshot):
            self.detail.setText(T("无法顺延：会把条目推出段落范围。"))
            return
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()

    def export_csv(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, T("导出节目单"), "rundown.csv", T("CSV 文件 (*.csv)"))
        if not path:
            return
        rows = rundown_csv_rows(self.document, rundown.items(self.document))
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:
                csv.writer(handle).writerows(rows)
        except OSError as error:
            QMessageBox.warning(self, T("导出节目单"), T("写不了文件：%s") % error)
            return
        self.detail.setText(T("已导出 %d 行到 %s") % (len(rows) - 1, path))

    def import_segments(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, T("导入段落"), "", T("CSV 文件 (*.csv)"))
        if not path:
            return
        try:
            with open(path, newline="", encoding="utf-8-sig") as handle:
                segments = segments_from_csv(list(csv.DictReader(handle)))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, T("导入段落"), str(error))
            return
        if QMessageBox.question(
                self, T("导入段落"),
                T("将用 %d 个段落替换当前段落；不移动字幕或图文卡。继续？")
                % len(segments),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.main._snapshot()
        self.document.segments = segments
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()
        self.detail.setText(T("已导入 %d 个段落。") % len(segments))

    def _selected_segment_id(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        data = item.data(0, Qt.UserRole)
        if not data:
            return None
        if data[0] == "segment":
            return int(data[1])
        if data[0] == "item":
            entry = self._entries.get((data[1], tuple(int(value) for value in data[2])))
            return int(entry.segment_id) if entry is not None else None
        return None

    def publish_segment(self) -> None:
        segment_id = self._selected_segment_id()
        if segment_id is None:
            return
        self.main.do_publish(scope="all", segment=segment_id)
        self.reload()

    def _current_entry(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        data = item.data(0, Qt.UserRole)
        if not data or data[0] != "item":
            return None
        return self._entries.get((data[1], tuple(int(value) for value in data[2])))

    def apply_time(self, entry, start: int, end: int, ripple: bool = False) -> bool:
        """改时间并刷新节目单；返回是否真的改动。"""
        if not move_entry_with_ripple(self.document, entry, start, end,
                                      ripple=ripple, before_change=self.main._snapshot):
            return False
        self.main.dirty = True
        self.main._refresh_all()
        self.reload()
        return True

    def edit_time(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        dialog = FramesDialog(T("改时间"), self.document.fps, entry.start, entry.end, self,
                              shift_only=entry.kind != "card")
        if dialog.exec() != QDialog.Accepted:
            return
        start, end = dialog.values()
        self.apply_time(entry, start, end, ripple=self.ripple_check.isChecked())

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
        key = ("card", (int(card.id),))
        related = [issue for issue in self._issues
                   if _key(issue.first) == key or _key(issue.second) == key]
        if related:
            lines = []
            for issue in related[:6]:
                lines.append(T("%s 与 %s：%s–%s") % (
                    issue.first.title, issue.second.title,
                    _tc(issue.start, self.document.fps),
                    _tc(issue.end, self.document.fps)))
            QMessageBox.warning(self, T("节目单冲突"),
                                T("新插入的卡片与这些条目冲突：\n%s") % "\n".join(lines))

    def check_conflicts(self) -> None:
        self.reload()
        if not self._issues:
            QMessageBox.information(self, T("冲突检查"), T("没有发现冲突。"))
            return
        panel = ConflictDialog(self.document, self._issues, self.document.fps, self,
                               before_change=self.main._snapshot)
        panel.exec()
        if panel.modified:
            self.main.dirty = True
            self.main._refresh_all()
            self.reload()


class RundownDialog(QDialog):
    """独立窗口入口：把节目单面板装进非模态对话框，保留旧入口。"""

    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle(T("节目单"))
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.resize(860, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.panel = RundownPanel(main, self)
        layout.addWidget(self.panel)

    def __getattr__(self, name: str):
        """窗口本身只负责外壳；视图与操作都在 panel 上。"""
        panel = self.__dict__.get("panel")
        if panel is not None:
            return getattr(panel, name)
        raise AttributeError(name)
