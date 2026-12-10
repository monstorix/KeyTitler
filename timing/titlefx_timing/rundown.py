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
# 图文车道从低到高；aux 是预留辅助层，默认不占轨。
LANE_ORDER = ("aux", "overlay", "fullscreen")
DEFAULT_LANE_SLOTS = {"aux": 0, "overlay": 1, "fullscreen": 1}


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


def item_key(item) -> tuple:
    """节目单条目的稳定键：cue_run 用全部 uid，卡片用 id。"""
    return item.kind, tuple(int(value) for value in item.refs)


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


# ---------------------------------------------------------------------------
# 车道 → 宿主轨道池
# ---------------------------------------------------------------------------

def lane_slots(document) -> dict:
    """图文车道槽位：显式 lane_slots 优先，否则按旧 card_lanes 推导。

    只持久化车道顺序与槽位数，不持久化具体轨名，换工程仍可重新分配。
    """
    explicit = dict(getattr(document, "lane_slots", None) or {})
    if explicit:
        return {lane: max(0, int(explicit.get(lane) or 0)) for lane in LANE_ORDER}
    total = max(1, int(getattr(document, "card_lanes", 1) or 1))
    return {"aux": 0, "overlay": 1, "fullscreen": max(0, total - 1)}


def lane_pool_tracks(tracks, slots) -> dict:
    """把连续的图文轨按 aux → overlay → fullscreen 切成车道池。"""
    ordered = list(tracks)
    pools = {}
    cursor = 0
    for lane in LANE_ORDER:
        count = max(0, int((slots or {}).get(lane) or 0))
        pools[lane] = ordered[cursor:cursor + count]
        cursor += count
    return pools


def lane_track_plan(cards, tracks, slots) -> tuple:
    """给图文卡分配车道池内的轨道；返回 (计划, 提示)。

    同车道重叠本来应被预检拦住；发布仍要能进行，所以池满时先借其他车道的
    空轨，仍不够再复用最早结束的轨并记录 overflow。
    """
    ordered_tracks = list(tracks)
    if not ordered_tracks:
        return [], []
    pools = lane_pool_tracks(ordered_tracks, slots)
    rank = {lane: index for index, lane in enumerate(LANE_ORDER)}
    ordered = sorted(cards, key=lambda card: (int(card.start),
                                             rank.get(lane_of(card), 1),
                                             priority_of(card), int(card.id)))
    ends = {track: -1 for track in ordered_tracks}
    plan, notes = [], []

    for card in ordered:
        lane = lane_of(card)
        start = int(card.start)
        candidates = list(pools.get(lane) or [])
        chosen = None
        fallback = False
        if not candidates:
            # 该车道没有配置轨道：先借叠加，再借全屏。
            for backup in ("overlay", "fullscreen"):
                borrowed = pools.get(backup) or []
                chosen = next((track for track in borrowed if ends[track] <= start), None)
                if chosen is not None:
                    fallback = True
                    break
        if chosen is None and candidates:
            chosen = next((track for track in candidates if ends[track] <= start), None)
        if chosen is None:
            # 本车道池满：借其他车道的空轨，优先最上面。
            spare = [track for track in reversed(ordered_tracks)
                     if track not in candidates and ends[track] <= start]
            if spare:
                chosen = spare[0]
                fallback = True
        if chosen is None:
            pool = candidates or list(ordered_tracks)
            chosen = min(pool, key=lambda track: ends[track])
            notes.append({"card": int(card.id), "lane": lane, "track": chosen,
                          "reason": "overflow"})
        elif fallback:
            notes.append({"card": int(card.id), "lane": lane, "track": chosen,
                          "reason": "fallback"})
        ends[chosen] = int(card.end)
        plan.append({"card": card, "lane": lane, "track": chosen,
                     "fallback": fallback})
    return plan, notes


def lane_capacity(document, cards=None) -> list:
    """每个图文车道的并发峰值与槽位；峰值超过槽位即发布时会溢出。"""
    cards = [card for card in (cards if cards is not None else document.cards)
             if int(card.end) > int(card.start)]
    slots = lane_slots(document)
    result = []
    for lane in LANE_ORDER:
        events = []
        for card in cards:
            if lane_of(card) != lane:
                continue
            events.append((int(card.start), 1))
            events.append((int(card.end), -1))
        # 同一帧先结束再开始，半开区间 [start, end) 不会把首尾相接算成重叠。
        events.sort(key=lambda pair: (pair[0], pair[1]))
        active = peak = 0
        for _frame, delta in events:
            active += delta
            peak = max(peak, active)
        slot = max(0, int(slots.get(lane) or 0))
        result.append({"lane": lane, "peak": peak, "slots": slot,
                       "overflow": max(0, peak - slot)})
    return result


def suppression_map(document) -> dict:
    """被更高车道 suppress 卡**完整覆盖**的对象。

    v1 只处理完整覆盖；部分重叠仍交给预检提示，避免发布时拆剪辑。
    返回 {"cues": set(uid), "cards": set(id)}。
    """
    cues, cards = set(), set()
    suppressors = [card for card in document.timed_cards()
                   if conflict_of(card) == "suppress"]
    if not suppressors:
        return {"cues": cues, "cards": cards}

    def covered(card, pool) -> bool:
        for suppressor in pool:
            if suppressor is card:
                continue
            if (priority_of(suppressor) > priority_of(card)
                    and int(suppressor.start) <= int(card.start)
                    and int(card.end) <= int(suppressor.end)):
                return True
        return False

    for card in document.timed_cards():
        if covered(card, suppressors):
            cards.add(int(card.id))
    # 被更高层盖住的 suppress 卡不应继续盖别人。
    effective = [card for card in suppressors if int(card.id) not in cards]
    cues.clear()
    for cue in document.cues:
        if cue.duration() <= 0:
            continue
        for card in effective:
            if (priority_of(card) > LANE_PRIORITY["subtitle"]
                    and int(card.start) <= int(cue.start)
                    and int(cue.end) <= int(card.end)):
                cues.add(int(cue.uid))
                break
    return {"cues": cues, "cards": cards}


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


def published_map(document, entries=None) -> dict:
    """每个节目单条目是否完整发布；字幕按整 run、图文按整卡。"""
    cue_by_uid = {int(cue.uid): cue for cue in document.cues}
    result = {}
    for item in entries if entries is not None else items(document):
        if item.kind == "card":
            card = document.card_by_id(int(item.refs[0])) if item.refs else None
            done = bool(card is not None and (card.clip_ids or card.sig))
        else:
            done = bool(item.refs) and all(
                (cue := cue_by_uid.get(int(uid))) is not None
                and (int(cue.clip) > 0 or int(cue.layer) > 0)
                for uid in item.refs)
        result[item_key(item)] = done
    return result


def segment_summary(document, entries=None, issues=None) -> list:
    """按段落汇总字幕/图文/冲突/发布状态，供发布镜头使用。"""
    entries = list(entries if entries is not None else items(document))
    issues = list(issues if issues is not None else preflight(document, entries))
    published = published_map(document, entries)
    segments = effective_segments(document)
    buckets = {}
    for segment in segments:
        buckets[int(segment.id)] = {
            "id": int(segment.id), "name": segment.name,
            "start": int(segment.start), "end": int(segment.end),
            "cues": 0, "cards": 0, "items": 0, "published": 0,
            "unpublished": 0, "errors": 0, "warnings": 0, "placeholder": 0,
        }
    unassigned = {"id": -1, "name": "", "start": 0, "end": 0,
                  "cues": 0, "cards": 0, "items": 0, "published": 0,
                  "unpublished": 0, "errors": 0, "warnings": 0, "placeholder": 0}
    # 冲突按“问题”计数，同一问题两侧同段只算一次，避免一句重叠显示成两条。
    for issue in issues:
        for segment_id in {int(item.segment_id)
                           for item in (issue.first, issue.second)}:
            bucket = buckets.get(segment_id, unassigned)
            if issue.level == "error":
                bucket["errors"] += 1
            else:
                bucket["warnings"] += 1
    for item in entries:
        bucket = buckets.get(int(item.segment_id), unassigned)
        key = item_key(item)
        bucket["items"] += 1
        if item.kind == "cue_run":
            bucket["cues"] += len(item.refs)
        else:
            bucket["cards"] += 1
        if item.placeholder:
            bucket["placeholder"] += 1
        if published.get(key, False):
            bucket["published"] += 1
        else:
            bucket["unpublished"] += 1
    rows = [buckets[int(segment.id)] for segment in segments]
    if unassigned["items"]:
        rows.append(unassigned)
    return rows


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


def _cover_confirmed(document, first, second) -> bool:
    """跨层覆盖是否已被显式确认，或可被 suppress 完整隐藏。"""
    for entry in (first, second):
        if entry.kind != "card":
            continue
        card = document.card_by_id(int(entry.refs[0]))
        if card is None:
            continue
        if card.conflict == "replace":
            return True
        if card.conflict == "suppress":
            other = second if entry is first else first
            if (entry.priority > other.priority
                    and int(entry.start) <= int(other.start)
                    and int(other.end) <= int(entry.end)):
                return True
    return False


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
            if "fullscreen" in lanes and _cover_confirmed(document, first, second):
                continue
            if "aux" in lanes:
                issues.append(RundownIssue("warning", "aux", first.lane_class,
                                           first, second, start, end))
            elif "fullscreen" in lanes:
                issues.append(RundownIssue("warning", "covers", "fullscreen",
                                           first, second, start, end))
    return issues
