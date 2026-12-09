# SPDX-License-Identifier: GPL-3.0-or-later
"""节目单（Rundown）的派生模型、车道与发布前冲突检查。

这里不存第二份内容：Item 只引用 Cue/Card，时间与文本仍以原模型为准。
P0 只做纯函数，不依赖 Qt，也不发宿主命令。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import doc as docmod


LANES = ("subtitle", "overlay", "fullscreen", "aux")
LANE_PRIORITY = {"subtitle": 50, "overlay": 60, "fullscreen": 80, "aux": 30}
CONFLICT_VALUES = ("", "stack", "replace", "suppress", "error")
MAX_RUN = 20


@dataclass
class RundownItem:
    kind: str                 # cue_run | card
    refs: list                # cue.uid 列表，或 [card.id]
    start: int
    end: int
    segment_id: int
    lane_class: str
    priority: int
    title: str = ""
    status: str = "ok"
    conflict: str = ""        # 卡片的显式覆盖策略；cue_run 为空
    placeholder: bool = False  # 空文本或 0 时长的“待打轴”条目

    def contains(self, frame: int) -> bool:
        return self.start <= int(frame) < self.end


@dataclass
class RundownIssue:
    level: str                # error | warning
    reason: str               # same_lane | covers | aux | explicit_error
    lane: str
    first: RundownItem
    second: RundownItem
    start: int
    end: int


@dataclass
class SegmentIssue:
    reason: str               # overlap | empty | outside
    first: object = None      # Segment | None
    second: object = None     # Segment | None


def effective_segments(document) -> list:
    """显式段落；没有时返回一个覆盖全片的隐式段（不落盘）。"""
    if document.segments:
        return sorted(document.segments, key=lambda segment: (segment.start, segment.id))
    end = 0
    for cue in document.cues:
        end = max(end, cue.end)
    for card in document.cards:
        end = max(end, card.end)
    return [docmod.Segment(id=0, name="", start=0, end=end)]


def segment_at(document, frame: int):
    for segment in effective_segments(document):
        if segment.contains(frame):
            return segment
    return None


def segment_id_at(document, frame: int) -> int:
    segment = segment_at(document, frame)
    return segment.id if segment is not None else -1


def next_segment_id(document) -> int:
    return max([segment.id for segment in document.segments] + [0]) + 1


def overlapping_segments(document) -> list:
    ordered = sorted(document.segments, key=lambda segment: (segment.start, segment.id))
    issues = []
    owner = None
    furthest = -1
    for segment in ordered:
        if segment.start < furthest:
            issues.append((owner, segment))
        if segment.end > furthest:
            owner, furthest = segment, segment.end
    return issues


def segment_issues(document) -> list:
    issues = []
    for segment in document.segments:
        if segment.end <= segment.start:
            issues.append(SegmentIssue("empty", segment, None))
    for previous, current in overlapping_segments(document):
        issues.append(SegmentIssue("overlap", previous, current))
    return issues


def lane_of(card) -> str:
    value = (getattr(card, "lane_class", "") or "").strip()
    if value in LANES:
        return value
    kind = (getattr(card, "kind", "") or "").strip()
    if kind in ("scroll", "pages"):
        return "fullscreen"
    return "overlay"


def priority_of(card) -> int:
    value = int(getattr(card, "priority", 0) or 0)
    if 1 <= value <= 100:
        return value
    return LANE_PRIORITY[lane_of(card)]


def conflict_of(card) -> str:
    value = (getattr(card, "conflict", "") or "").strip()
    return value if value in CONFLICT_VALUES else ""


def _effective_style(document, cue) -> str:
    return cue.style or document.style


def block_groups(document, cues, max_size=None) -> list:
    """按段落 / 内容类型 / 样式 / 句数上限切块。

    与发布时实际块保持一致；返回的每组仍按时间排序。
    """
    limit = max(1, min(int(max_size or document.block_max or 20), 20))
    groups = []
    current = []
    current_key = None
    for cue in sorted(cues, key=lambda item: (item.start, item.end, item.uid)):
        key = (segment_id_at(document, cue.start),
               cue.content or cue.kind,
               _effective_style(document, cue))
        if current and (key != current_key or len(current) >= limit):
            groups.append(current)
            current = []
        if not current:
            current_key = key
        current.append(cue)
    if current:
        groups.append(current)
    return groups


def _cue_items(document, cues) -> list:
    cards = document.timed_cards()
    gap = max(1, int(round(float(document.fps or 25))))
    runs = []
    for cue in sorted(cues, key=lambda item: (item.start, item.end, item.uid)):
        key = (segment_id_at(document, cue.start),
               cue.content or cue.kind,
               _effective_style(document, cue))
        placeholder = cue.duration() <= 0 or not cue.text.strip()
        if placeholder:
            runs.append({"key": key, "refs": [cue.uid], "start": cue.start,
                         "end": cue.end, "text": cue.text, "placeholder": True})
            continue
        if runs:
            run = runs[-1]
            card_between = any(run["end"] <= card.start < cue.start for card in cards)
            # 重叠的 cue 不合并：否则 preflight 看不到同车道重叠，发布会出现双显/叠字。
            if (not run.get("placeholder") and run["key"] == key
                    and len(run["refs"]) < MAX_RUN
                    and cue.start >= run["end"]
                    and cue.start - run["end"] <= gap and not card_between):
                run["refs"].append(cue.uid)
                run["end"] = cue.end
                continue
        runs.append({"key": key, "refs": [cue.uid], "start": cue.start,
                     "end": cue.end, "text": cue.text})
    items = []
    for run in runs:
        title = run["text"]
        if len(run["refs"]) > 1:
            title = "%s …" % title
        items.append(RundownItem("cue_run", list(run["refs"]), run["start"], run["end"],
                                 run["key"][0], "subtitle", LANE_PRIORITY["subtitle"],
                                 title=title, placeholder=bool(run.get("placeholder"))))
    return items


def _card_items(document) -> list:
    items = []
    for card in document.timed_cards():
        lane = lane_of(card)
        title = card.template or card.kind
        values = [str(value).strip() for value in (card.fields or {}).values()
                  if str(value).strip()]
        if values:
            title = "%s · %s" % (title, values[0])
        items.append(RundownItem("card", [card.id], card.start, card.end,
                                 segment_id_at(document, card.start), lane,
                                 priority_of(card), title=title,
                                 conflict=conflict_of(card)))
    return items


def items(document) -> list:
    """从 cues/cards 派生节目单条目；相邻同段同内容同样式对白合并为 run。"""
    merged = _cue_items(document, document.cues) + _card_items(document)
    return sorted(merged, key=lambda item: (item.start, 0 if item.kind == "cue_run" else 1,
                                            item.end))


def _policy(first: RundownItem, second: RundownItem) -> str:
    values = [item.conflict for item in (first, second) if item.conflict]
    if "error" in values:
        return "error"
    if "stack" in values:
        return "stack"
    if "replace" in values or "suppress" in values:
        return "replace"
    return ""


def _in_scope(item, scope: str) -> bool:
    """条目是否属于本次发布范围；unknown scope 按全部处理。"""
    if scope in ("", "all"):
        return True
    if scope == "card":
        return item.kind == "card"
    if scope in ("subtitle", "nameplate"):
        return item.kind == "cue_run"
    return True


def _in_segment(item, segment_id) -> bool:
    """条目是否属于指定段落；segment_id=None 表示不限段落。"""
    return segment_id is None or int(item.segment_id) == int(segment_id)


def preflight(document, entries=None, scope=None, segment_id=None) -> list:
    """发布前冲突检查；只读文档，返回 error/warning 列表。

    scope 与发布范围一致：同车道 error 要求双方都在范围内，避免只发字幕时被
    卡片冲突挡住；跨层 warning 只要一方在范围内就保留，用于提示新发布内容会
    覆盖已有内容。explicit_error 视为显式约束，只要涉及本次发布对象就阻断。
    segment_id 进一步把范围收窄到一个段落；跨段警告仍保留另一侧作为参照。
    """
    scope = (scope or "all").strip().lower()
    ordered = entries if entries is not None else items(document)
    issues = []
    for index, first in enumerate(ordered):
        for second in ordered[index + 1:]:
            if second.start >= first.end:
                break
            if first.end <= first.start or second.end <= second.start:
                continue
            if not (first.start < second.end and second.start < first.end):
                continue
            first_in = _in_scope(first, scope) and _in_segment(first, segment_id)
            second_in = _in_scope(second, scope) and _in_segment(second, segment_id)
            if not (first_in or second_in):
                continue
            start = max(first.start, second.start)
            end = min(first.end, second.end)
            policy = _policy(first, second)
            if first.lane_class == second.lane_class:
                if not (first_in and second_in):
                    continue
                issues.append(RundownIssue("error", "same_lane", first.lane_class,
                                           first, second, start, end))
                continue
            if policy == "error":
                issues.append(RundownIssue("error", "explicit_error", first.lane_class,
                                           first, second, start, end))
                continue
            if policy == "stack":
                continue
            lanes = {first.lane_class, second.lane_class}
            if "fullscreen" in lanes:
                cards = [document.card_by_id(int(item.refs[0]))
                         for item in (first, second) if item.kind == "card"]
                if any(card is not None and card.conflict == "replace" for card in cards):
                    continue
            if "aux" in lanes:
                issues.append(RundownIssue("warning", "aux", first.lane_class,
                                           first, second, start, end))
            elif "fullscreen" in lanes:
                issues.append(RundownIssue("warning", "covers", "fullscreen",
                                           first, second, start, end))
    return issues
