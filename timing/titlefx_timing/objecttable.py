# SPDX-License-Identifier: GPL-3.0-or-later
"""统一对象表的行模型：字幕句 / 图文卡 / 外部标题共用一张表。

D2 的第一步：把“行从哪里来、每列显示什么、哪些列能编辑”从 QTableWidget
搬到 QAbstractTableModel。UI 只负责选择、右键与恢复选中，不再逐格写 item。
"""

from __future__ import annotations

from .i18n import T

from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from . import doc as docmod
from . import manuscript
from . import rundown

COLUMNS = ["#", "类型", "入", "出", "时长", "字数", "CPS", "文本", "段落"]
COL_KIND, COL_IN, COL_OUT, COL_DUR, COL_CHARS, COL_CPS, COL_TEXT = 1, 2, 3, 4, 5, 6, 7
COL_SEGMENT = 8
NEWLINE = " ⏎ "

CARD_BG = QColor(34, 40, 51)
EXTERNAL_BG = QColor(26, 30, 39)
CPS_BG = QColor(75, 34, 34)
TEXT_OVER_BG = QColor(75, 34, 34)
TEXT_OVER_FG = QColor(255, 201, 201)
TEXT_LONG_BG = QColor(74, 61, 31)
TEXT_LONG_FG = QColor(255, 230, 168)

KIND_LABELS = {"vo": T("正文"), "sync": T("同期声"), "live": T("现场声")}


@dataclass(frozen=True)
class ObjectRow:
    kind: str          # cue | card | external
    index: int         # document.cues / document.cards / external 下标
    start: int
    order: int
    segment_id: int = -1   # 所属段落；-1 表示未归属


def _content_spec(cue) -> dict:
    specs = manuscript.content_types()
    for spec in specs:
        if cue.content and str(spec.get("id")) == cue.content:
            return spec
    for spec in specs:
        if cue.kind and str(spec.get("cue")) == cue.kind and str(spec.get("id")) != "lead":
            return spec
    return specs[0] if specs else {"id": "vo", "label": T("正文"), "cue": "vo"}


def content_label(cue) -> str:
    spec = _content_spec(cue)
    return str(spec.get("label") or KIND_LABELS.get(cue.kind, ""))


class ObjectTableModel(QAbstractTableModel):
    """按 view_filter 生成行；改字幕文本/时间用 setData（可撤销由 UI 注入）。"""

    edited = Signal(str, int, int)   # kind, index, column

    def __init__(self, document=None, external=None, view_filter: str = "all",
                 content_label_fn=None, before_edit=None, parent=None):
        super().__init__(parent)
        self.document = document
        self.external = list(external or [])
        self.view_filter = view_filter or "all"
        self.content_label_fn = content_label_fn or content_label
        self.before_edit = before_edit
        self.rows: list[ObjectRow] = []
        self.row_of_cue: dict = {}
        self.row_of_card: dict = {}
        self.row_of_external: dict = {}
        self._card_modes: dict = {}

    # ------------------------------------------------------------------ 行
    def set_context(self, document, external=(), view_filter: str = "all") -> None:
        self.document = document
        self.external = list(external or ())
        self.view_filter = view_filter or "all"
        self._card_modes = {}

    def rebuild(self) -> None:
        allowed = {"all": {"cue", "card", "external"},
                   "cue": {"cue"},
                   "card": {"card"}}.get(self.view_filter,
                                          {"cue", "card", "external"})
        segments = rundown.effective_segments(self.document) \
            if self.document is not None else []
        ranks = {int(segment.id): rank for rank, segment in enumerate(segments)}

        def object_row(kind: str, index: int, start: int, order: int) -> ObjectRow:
            segment_id = (rundown.segment_id_at(self.document, int(start))
                          if self.document is not None else -1)
            return ObjectRow(kind, index, int(start), order, int(segment_id))

        rows = []
        if self.document is not None:
            for index, cue in enumerate(self.document.cues):
                if "cue" in allowed:
                    rows.append(object_row("cue", index, cue.start, 0))
            for index, card in enumerate(self.document.cards):
                if "card" in allowed:
                    rows.append(object_row("card", index, card.start, 1))
        for index, clip in enumerate(self.external):
            if "external" in allowed:
                rows.append(object_row("external", index, int(clip.get("start") or 0), 2))
        # 先按段落顺序、再按时间；未归属的放在最后，与节目单一致。
        rows.sort(key=lambda row: (ranks.get(row.segment_id, len(ranks)),
                                   row.start, row.order, row.index))
        self._card_modes = {}
        self.beginResetModel()
        self.rows = rows
        self.row_of_cue = {row.index: row_no for row_no, row in enumerate(rows)
                           if row.kind == "cue"}
        self.row_of_card = {row.index: row_no for row_no, row in enumerate(rows)
                            if row.kind == "card"}
        self.row_of_external = {row.index: row_no for row_no, row in enumerate(rows)
                                if row.kind == "external"}
        self.endResetModel()

    def refresh_cue(self, index: int) -> None:
        row = self.row_of_cue.get(index)
        if row is not None:
            self._refresh_row(row)

    def refresh_card(self, index: int) -> None:
        row = self.row_of_card.get(index)
        if row is not None:
            self._refresh_row(row)

    def refresh_external(self, index: int) -> None:
        row = self.row_of_external.get(index)
        if row is not None:
            self._refresh_row(row)

    def _refresh_row(self, row: int) -> None:
        if 0 <= row < len(self.rows):
            self.dataChanged.emit(self.index(row, 0),
                                  self.index(row, len(COLUMNS) - 1))

    def row_at(self, row: int):
        if 0 <= row < len(self.rows):
            return self.rows[row]
        return None

    # ------------------------------------------------------------------ Qt
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return T(COLUMNS[section]) if 0 <= section < len(COLUMNS) else None
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        row = self.row_at(index.row())
        if row is not None and row.kind == "cue" \
                and index.column() in (COL_IN, COL_OUT, COL_TEXT):
            flags |= Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.row_at(index.row())
        if row is None:
            return None
        if row.kind == "cue" and 0 <= row.index < len(self.document.cues):
            return self._cue_data(self.document.cues[row.index], row.index,
                                  index.column(), role)
        if row.kind == "card" and 0 <= row.index < len(self.document.cards):
            return self._card_data(self.document.cards[row.index], row.index,
                                   index.column(), role)
        if row.kind == "external" and 0 <= row.index < len(self.external):
            return self._external_data(self.external[row.index], row.index,
                                       index.column(), role)
        return None

    def setData(self, index, value, role=Qt.EditRole) -> bool:
        if role != Qt.EditRole or not index.isValid():
            return False
        row = self.row_at(index.row())
        if row is None or row.kind != "cue" or not (0 <= row.index < len(self.document.cues)):
            return False
        column = index.column()
        if column not in (COL_IN, COL_OUT, COL_TEXT):
            return False
        cue = self.document.cues[row.index]
        if column == COL_TEXT:
            text = str(value or "").replace(NEWLINE, "\n")
            if cue.text == text:
                return True
            self._before_edit()
            cue.text = text
        else:
            frames = docmod.parse_time(str(value or ""), self.document.fps)
            if frames is None:
                return False
            if column == COL_IN:
                start = max(0, frames)
                if (cue.start, cue.end) == (start, cue.end) and cue.end > start:
                    return True
                self._before_edit()
                length = max(1, cue.end - cue.start)
                cue.start = start
                if cue.end <= cue.start:
                    cue.end = cue.start + length
            else:
                end = max(cue.start + 1, frames)
                if cue.end == end:
                    return True
                self._before_edit()
                cue.end = end
        self._refresh_row(index.row())
        self.edited.emit(row.kind, row.index, column)
        return True

    def _before_edit(self) -> None:
        if callable(self.before_edit):
            self.before_edit()

    # ------------------------------------------------------------------ 单元格
    def _segment_label(self, frame: int) -> str:
        segment = rundown.segment_at(self.document, int(frame))
        if segment is None:
            return T("未归属")
        return segment.name or (T("全片") if not self.document.segments else T("未命名"))

    def _cue_data(self, cue, cue_index: int, column: int, role: int):
        if role in (Qt.DisplayRole, Qt.EditRole):
            values = [str(cue_index + 1), self.content_label_fn(cue),
                      docmod.format_tc(cue.start, self.document.fps),
                      docmod.format_tc(cue.end, self.document.fps),
                      str(cue.duration()), str(cue.chars()),
                      "%.1f" % cue.cps(self.document.fps),
                      cue.text.replace("\n", NEWLINE),
                      self._segment_label(cue.start)]
            return values[column]
        if role == Qt.ToolTipRole:
            if column == COL_KIND:
                return cue.speaker or ""
            if column == COL_TEXT:
                return (T("%d 字 · %.1f 字/秒（阈值 %.1f）· %d 行")
                        % (cue.chars(), cue.cps(self.document.fps),
                           self.document.qc_cps, len(cue.text.split("\n"))))
            if column == COL_CPS:
                return (T("CPS 阈值 %.1f 字/秒；单行 ≤%d 字、最多 %d 行")
                        % (self.document.qc_cps, self.document.qc_line_chars,
                           self.document.qc_max_lines))
            return None
        if role == Qt.BackgroundRole:
            if column == COL_CPS and cue.cps(self.document.fps) > self.document.qc_cps:
                return QBrush(CPS_BG)
            if column == COL_TEXT:
                lines = cue.text.split("\n") if cue.text else []
                over = cue.cps(self.document.fps) > self.document.qc_cps
                long_line = any(len(line) > self.document.qc_line_chars for line in lines)
                many = len(lines) > self.document.qc_max_lines
                if over:
                    return QBrush(TEXT_OVER_BG)
                if long_line or many:
                    return QBrush(TEXT_LONG_BG)
            return None
        if role == Qt.ForegroundRole and column == COL_TEXT:
            lines = cue.text.split("\n") if cue.text else []
            over = cue.cps(self.document.fps) > self.document.qc_cps
            long_line = any(len(line) > self.document.qc_line_chars for line in lines)
            many = len(lines) > self.document.qc_max_lines
            if over:
                return QBrush(TEXT_OVER_FG)
            if long_line or many:
                return QBrush(TEXT_LONG_FG)
            return None
        if role == Qt.UserRole:
            return cue_index
        return None

    def _card_mode(self, card) -> str:
        key = str(card.template or "")
        if key not in self._card_modes:
            template = docmod.load_card_template(key)
            self._card_modes[key] = str((template.get("card") or {}).get("mode")
                                        or card.kind or "")
        return self._card_modes[key]

    def _card_data(self, card, card_index: int, column: int, role: int):
        if role in (Qt.DisplayRole, Qt.EditRole):
            pages = card.fields.get("pages") if isinstance(card.fields.get("pages"), list) else []
            if pages:
                summary = T("%d 页 · %s") % (len(pages), card.template or "")
            elif card.fields:
                summary = next((str(value) for value in card.fields.values()
                                if not isinstance(value, (list, dict)) and str(value).strip()),
                               card.template or "")
                summary = "%s · %s" % (card.template or "", summary[:28])
            else:
                summary = card.template or ""
            values = [T("卡%d") % (card_index + 1), T("图文卡"),
                      docmod.format_tc(card.start, self.document.fps),
                      docmod.format_tc(card.end, self.document.fps),
                      str(card.duration()), "", "",
                      summary.replace("\n", NEWLINE),
                      self._segment_label(card.start)]
            return values[column]
        if role == Qt.ToolTipRole and column == COL_TEXT:
            return (T("模板 %s · 模式 %s · 轨道 %s")
                    % (card.template or "—", self._card_mode(card) or "—",
                       card.track or T("自动")))
        if role == Qt.BackgroundRole:
            return QBrush(CARD_BG)
        if role == Qt.UserRole:
            return card.id
        return None

    def _external_data(self, clip, clip_index: int, column: int, role: int):
        if role in (Qt.DisplayRole, Qt.EditRole):
            fps = max(getattr(self.document, "fps", 25.0), 1e-6)
            end = int(clip.get("start") or 0) + int(clip.get("duration") or 0)
            values = [T("外%d") % (clip_index + 1), T("外部标题"),
                      docmod.format_tc(int(clip.get("start") or 0), fps),
                      docmod.format_tc(end, fps), str(int(clip.get("duration") or 0)),
                      "", "", str(clip.get("name") or ""),
                      self._segment_label(int(clip.get("start") or 0))]
            return values[column]
        if role == Qt.ToolTipRole:
            if column == 0:
                return T("右键或双击接管")
            if column == COL_TEXT:
                return T("%s · %s · %d 帧") % (clip.get("name") or "", clip.get("track") or "",
                                            int(clip.get("duration") or 0))
            return None
        if role == Qt.BackgroundRole:
            return QBrush(EXTERNAL_BG)
        if role == Qt.FontRole:
            font = QFont()
            font.setItalic(True)
            return font
        if role == Qt.UserRole:
            return clip_index
        return None
