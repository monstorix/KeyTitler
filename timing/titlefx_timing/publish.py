# SPDX-License-Identifier: GPL-3.0-or-later
"""把 cue 文档发布到 Kinoklip。

两种模式：

* `block`（默认，雷特式）：一段话 = **一个 Title 剪辑**，每句是它的一个文本图层，
  `layerOpacity` 用 hold 关键帧在句边界切换。时间线上只有少量剪辑要拖，内部自己播动画。
  每块最多 `block_max`（默认 20）句——Title 纹理缓存是 24 个状态，超了会每帧重栅格。
* `clips`：一句一个 Title 剪辑（兼容模式，便于逐条手改）。

两种模式都只碰文档记录过的 clip id；文档里没有的剪辑永不删除、永不修改。
"""

from __future__ import annotations

from .i18n import T

import copy
from dataclasses import dataclass, field

from . import doc as docmod
from . import template as tplmod
from . import segmentation
from . import rundown
from .kino import Kino, KinoError


MARK_PREFIX = "titlefx:"
MARK_SUBTITLE = MARK_PREFIX + "cues"
MARK_NAMEPLATE = MARK_PREFIX + "nameplate"
MARK_STATIC = MARK_PREFIX + "static"
MARK_AUX = MARK_PREFIX + "aux"
MARK_PLATE = MARK_PREFIX + "plate"


def added_clip_id(result: dict) -> int:
    """clip.add 返回 {"clips": [...]}，generator.add/title.add 返回 {"clip": {...}}。"""
    clip = result.get("clip") or {}
    if not clip:
        clips = result.get("clips") or []
        clip = clips[0] if clips else {}
    return int(clip.get("id") or 0)


def known_clip_ids(document) -> set:
    """文档记录过的剪辑 id（这些不算“外部”，不重复列）。"""
    ids = set()
    for cue in document.cues:
        if cue.clip:
            ids.add(int(cue.clip))
    for card in document.cards:
        ids.update(int(value) for value in card.clip_ids)
    ids.update(int(value) for value in document.card_clips)
    ids.update(int(value) for value in document.nameplate_clips)
    ids.update(int(value) for value in document.static_clips)
    ids.update(int(value) for value in document.aux_clips)
    ids.update(int(value) for value in document.plate_clips)
    return ids


def scan_titles(kino, document, marked_only: bool = False,
                candidates=None) -> list:
    """枚举 V2+ 上、当前文档没记录的标题剪辑。

    @p marked_only 为 True 时只看名字带 `titlefx:` 的（M5.3 外部行）；
    为 False 时把用户在宿主里新建的普通 Title 也列出来（W1 批量接管用）。
    V1 是画面轨，不扫描，避免把画面上的外部标题当字幕。
    @p candidates 是 `timeline.read()` 预读的 V2+ 标题；传入后不再发命令。
    """
    known = known_clip_ids(document)
    found = []
    if candidates is not None:
        items = list(candidates or [])
    else:
        try:
            tracks = kino.video_tracks()
        except KinoError:
            return found
        items = []
        for track in tracks:
            if track == "V1":
                continue
            try:
                items.extend(kino.clip_list(track) or [])
            except KinoError:
                continue
    for clip in items:
        track = str(clip.get("track") or "")
        if track == "V1":
            continue
        kind = str(clip.get("kind") or "")
        if kind and kind != "title":
            continue
        name = str(clip.get("name") or "")
        marked = name.startswith(MARK_PREFIX)
        if marked_only and not marked:
            continue
        clip_id = int(clip.get("id") or 0)
        if clip_id <= 0 or clip_id in known:
            continue
        found.append({"id": clip_id, "name": name, "track": track,
                      "start": int(clip.get("start") or 0),
                      "duration": max(1, int(clip.get("duration") or 1)),
                      "marked": marked,
                      "basis": T("标记") if marked else T("未标记")})
    found.sort(key=lambda item: (item["start"], item["id"]))
    return found


def scan_tool_titles(kino, document, candidates=None) -> list:
    """枚举时间线上带 `titlefx:` 名字、但文档没有记录的标题剪辑。"""
    return scan_titles(kino, document, marked_only=True, candidates=candidates)


def read_title_layers(kino, clip_id: int, with_params: bool = False) -> list:
    """可见文本层（含 id/文本）；形状层与隐藏层跳过。

    with_params 走 1.16 的 `title.layer_list --params`，带上该层的有效参数；
    旧宿主不认这个选项时退回到不带参数的调用，读不到样式而不是报错。
    """
    try:
        data = kino.call("title.layer_list", clip=clip_id, params=True) \
            if with_params else kino.call("title.layer_list", clip=clip_id)
    except KinoError:
        if not with_params:
            return []
        try:
            data = kino.call("title.layer_list", clip=clip_id)
        except KinoError:
            return []
    layers = []
    for item in data.get("layers") or []:
        if item.get("kind") != "text" or not item.get("visible", True):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        row = {"layer": int(item.get("layer") or 0), "text": text}
        if with_params and isinstance(item.get("params"), dict):
            row["params"] = dict(item["params"])
        layers.append(row)
    return layers


def _opacity_keys(kino, clip_id: int, layer: int) -> list:
    try:
        data = kino.call("keyframe.list", clip=clip_id, param="layerOpacity", layer=layer)
    except KinoError:
        return []
    for param in data.get("parameters") or []:
        if str(param.get("param") or "") != "layerOpacity":
            continue
        keys = []
        for key in param.get("keys") or []:
            keys.append((int(key.get("at") or 0), float(key.get("value") or 0)))
        return sorted(keys)
    return []


def title_cue_specs(kino, clip: dict, include_unkeyed: bool = False,
                    with_params: bool = False) -> list:
    """把一条标题剪辑读回句子：可见文本层 + layerOpacity 关键帧。

    返回绝对时间线帧的 [{start,end,text,layer}]；没有 layerOpacity 关键帧的层默认跳过。
    @p include_unkeyed 为 True 且整条剪辑一句关键帧都没有时，把每个可见文本层
    当作“整条剪辑一句话”（宿主里刚建的单条 Title 就是这种形态，W1 接管要用）。
    """
    clip_id = int(clip.get("id") or 0)
    out = []
    for item in read_title_layers(kino, clip_id, with_params=with_params):
        keys = _opacity_keys(kino, clip_id, item["layer"])
        spans = []
        start_at = None
        for at, value in keys:
            if value >= 50 and start_at is None:
                start_at = at
            elif value < 50 and start_at is not None:
                spans.append((start_at, max(start_at + 1, at)))
                start_at = None
        if start_at is not None:
            clip_end = int(clip.get("start") or 0) + max(1, int(clip.get("duration") or 1))
            spans.append((start_at, max(start_at + 1, clip_end)))
        if not spans:
            continue
        for start, end in spans:
            row = {"start": int(start), "end": int(end),
                   "text": item["text"], "layer": item["layer"]}
            if item.get("params") is not None:
                row["params"] = item["params"]
            out.append(row)
    if not out and include_unkeyed:
        start = int(clip.get("start") or 0)
        end = start + max(1, int(clip.get("duration") or 1))
        for item in read_title_layers(kino, clip_id, with_params=with_params):
            row = {"start": start, "end": end,
                   "text": item["text"], "layer": item["layer"]}
            if item.get("params") is not None:
                row["params"] = item["params"]
            out.append(row)
    out.sort(key=lambda row: (row["start"], row["end"], row["layer"]))
    # 同一层同一句可能读到重复关键帧；按 (start,end,text) 去重
    unique = []
    for row in out:
        key = (row["start"], row["end"], row["text"])
        if key not in {(item["start"], item["end"], item["text"]) for item in unique}:
            unique.append(row)
    return unique


def title_card_fields(kino, clip: dict, template: dict) -> dict:
    """把标题剪辑的可见文本层按模板顺序塞进卡片字段。"""
    layers = read_title_layers(kino, int(clip.get("id") or 0))
    base = tplmod.clip_by_role(tplmod.normalize(template), "card") \
        or (tplmod.clips(tplmod.normalize(template)) or [None])[0]
    if base is None:
        return {}
    elements = [item for item in tplmod.clip_elements(template, base)
                if item.get("kind") == "text"]
    fields = {}
    for element, layer in zip(elements, layers):
        fields[element["id"]] = layer["text"]
    return fields


def adopt_titles(kino, document, clips, as_card: bool = False,
                 template_id: str = "lower_third") -> dict:
    """把时间线上的标题批量读进文档，再删除宿主原剪辑（下次发布按模板重绘）。

    先读全部候选，再逐条“删宿主 → 写文档”；删不掉的不写文档，避免留下指向旧剪辑的记录。
    字幕接管按 `layerOpacity` 拆句；整条没有关键帧时按整条剪辑一句处理。
    返回 {"cues": n, "cards": n, "clips": n, "errors": [...]}。
    """
    anchor = int(document.anchor)
    template = docmod.load_card_template(template_id) if as_card else None
    if as_card and not template:
        return {"cues": 0, "cards": 0, "clips": 0,
                "errors": [T("找不到卡片模板 %s") % template_id]}
    plans = []
    errors = []
    seen = set()
    for clip in clips or []:
        clip_id = int((clip or {}).get("id") or 0)
        if clip_id <= 0 or clip_id in seen:
            continue
        seen.add(clip_id)
        if as_card:
            fields = title_card_fields(kino, clip, template)
            if not fields:
                errors.append(T("「%s」无可读文本，已跳过") % (clip.get("name") or clip_id))
                continue
            plans.append((clip, fields))
            continue
        specs = title_cue_specs(kino, clip, include_unkeyed=True)
        if not specs:
            errors.append(T("「%s」无可读文本，已跳过") % (clip.get("name") or clip_id))
            continue
        # 同一剪辑里多层同区间（无关键帧的姓名/职务）：合并成一条多行字幕
        grouped = {}
        for spec in specs:
            grouped.setdefault((spec["start"], spec["end"]), []).append(spec["text"])
        plans.append((clip, grouped))
    added_cues = 0
    added_cards = 0
    new_cues = []
    new_cards = []
    for clip, payload in plans:
        try:
            kino.call("clip.delete", clip=[str(clip["id"])])
        except KinoError as error:
            errors.append(T("无法删除「%s」：%s") % (clip.get("name") or clip["id"],
                                              error.message))
            continue
        if as_card:
            card = docmod.Card(
                id=document.next_card_id(), kind="card",
                start=max(0, int(clip["start"]) - anchor),
                end=max(1, int(clip["start"]) + int(clip["duration"]) - anchor),
                template=template_id, fields=payload,
                track=str(clip.get("track") or ""))
            document.cards.append(card)
            new_cards.append(card)
            added_cards += 1
        else:
            for (start, end), texts in sorted(payload.items()):
                cue = docmod.Cue(
                    start=max(0, int(start) - anchor),
                    end=max(1, int(end) - anchor),
                    text="\n".join(texts), kind="vo", motion="")
                document.cues.append(cue)
                new_cues.append(cue)
                added_cues += 1
    if not as_card and added_cues:
        document.sort_by_time()
    return {"cues": added_cues, "cards": added_cards, "clips": len(plans),
            "new_cues": new_cues, "new_cards": new_cards, "errors": errors}


def host_inventory(kino) -> dict:
    """当前时间线上所有视频剪辑：id → {track, clip}。"""
    index = {}
    for track in kino.video_tracks():
        try:
            items = kino.clip_list(track)
        except KinoError:
            continue
        for clip in items or []:
            clip_id = int(clip.get("id") or 0)
            if clip_id > 0:
                index[clip_id] = {"track": track, "clip": clip}
    return index


def expected_text(document, cue) -> str:
    """按当前去标点设置算上屏文本。"""
    if cue.pub and cue.pub.get("shown"):
        return str(cue.pub["shown"])
    if document.clean_punctuation:
        return segmentation.strip_punctuation(cue.text)
    return cue.text


STYLE_COMPARE_KEYS = (
    "font", "size", "color", "bold", "italic", "underline", "strikethrough",
    "align", "anchor", "tracking", "lineSpacing",
    "outlineColor", "outlineWidth", "shadow",
    "bgEnabled", "bgColor", "bgOpacity", "textPosX", "textPosY",
)
STYLE_COLOR_KEYS = {"color", "outlineColor", "bgColor"}


def _style_color(value) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("#") and len(text) == 7:
        return "#ff" + text[1:]
    return text


def _style_same(key: str, want, got) -> bool:
    if key in STYLE_COLOR_KEYS:
        return _style_color(want) == _style_color(got)
    if isinstance(want, bool) or isinstance(got, bool):
        return bool(want) == bool(got)
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(float(want) - float(got)) <= 0.01
    return str(want) == str(got)


def _style_expected(element: dict) -> dict:
    """模板文本元素的“应然”参数；空字体名不比较（宿主用自己的默认字体）。"""
    out = {}
    for key in tplmod.TEXT_KEYS:
        if key not in element:
            continue
        value = element.get(key)
        if key == "font" and not str(value or "").strip():
            continue
        out[key] = value
    if element.get("x") is not None:
        out["textPosX"] = element.get("x")
    if element.get("y") is not None:
        out["textPosY"] = element.get("y")
    return out


def _cue_style_element(document, cue) -> dict | None:
    if not str(cue.style or "").strip():
        return None
    style = docmod.load_style(cue.style)
    if not style:
        return None
    template = tplmod.normalize(style)
    clip = (tplmod.clips(template) or [None])[0]
    if not clip:
        return None
    for element in tplmod.clip_elements(template, clip):
        if element.get("kind") == "text" and element.get("enabled", True):
            return element
    return None


def style_changes(document, cue, params: dict | None) -> list:
    """按当前文档模板比较宿主层参数；返回 [(字段, 文档值, 宿主值)]。"""
    if not params:
        return []
    element = _cue_style_element(document, cue)
    if element is None:
        return []
    expected = _style_expected(element)
    out = []
    for key in STYLE_COMPARE_KEYS:
        if key not in expected or key not in params:
            continue
        want, got = expected[key], params[key]
        if not _style_same(key, want, got):
            out.append((key, want, got))
    return out


def _run_batch(kino, steps: list) -> int:
    """已知 id 的写命令按 200 步合并；旧宿主退回逐条。返回成功条数。"""
    done = 0
    for start in range(0, len(steps), 200):
        chunk = steps[start:start + 200]
        try:
            kino.call("batch.run", steps=chunk)
            done += len(chunk)
        except KinoError:
            for step in chunk:
                try:
                    kino.call(str(step.get("command") or ""),
                              **(step.get("arguments") or {}))
                    done += 1
                except KinoError:
                    continue
    return done


def apply_style_to_host(kino, diffs: list) -> int:
    """把样式差异按文档值写回宿主；只处理样式行，返回修过的层数。"""
    groups = {}
    for diff in diffs:
        if not diff.get("readonly") or not diff.get("params"):
            continue
        key = (int(diff.get("clip") or 0), int(diff.get("layer") or 0))
        if key[0] <= 0 or key[1] < 0:
            continue
        groups.setdefault(key, {}).update(diff["params"])
    steps = []
    for (clip, layer), params in groups.items():
        # Animated parameters belong to the keyframes, not to the static style;
        # writing them back would flatten the animation.  If the host cannot
        # tell us which parameters are animated, leave the layer alone.
        try:
            data = kino.call("title.layer_list", clip=clip, keyframes=True)
        except KinoError:
            continue
        animated = set()
        for item in data.get("layers") or []:
            if int(item.get("layer") or 0) == layer:
                animated = set((item.get("keyframes") or {}).keys())
                break
        values = []
        for key, value in params.items():
            if key == "text" or key in animated:
                continue
            if isinstance(value, bool):
                text = "true" if value else "false"
            elif isinstance(value, (int, float)):
                text = ("%.4f" % float(value)).rstrip("0").rstrip(".")
                text = text or "0"
            else:
                text = str(value)
            values.append("%s=%s" % (key, text))
        if values:
            steps.append({"command": "title.layer_set",
                          "arguments": {"clip": clip, "layer": layer, "set": values}})
    return _run_batch(kino, steps)


def inspect_host(kino, document) -> list:
    """轻对账：只比“本次文档里记录过、已发布”的对象，返回差异列表。

    可读范围：存在性、轨道、剪辑名、起止、可见文本层、卡片字段。
    样式不在核对范围（读不到，且约定以文档模板为准）。
    """
    index = host_inventory(kino)
    anchor = int(document.anchor)
    diffs = []
    layer_cache = {}

    def layers_for(clip_id):
        if clip_id not in layer_cache:
            layer_cache[clip_id] = read_title_layers(kino, clip_id, with_params=True)
        return layer_cache[clip_id]

    for position, cue in enumerate(document.cues):
        if not cue.clip:
            continue
        key = int(cue.clip)
        if key not in index:
            diffs.append({"kind": "cue", "key": position, "clip": key,
                          "label": T("第 %d 句") % (position + 1), "field": T("剪辑"),
                          "document": T("存在"), "host": T("缺失")})
            continue
        item = index[key]
        clip = item["clip"]
        name = str(clip.get("name") or "")
        if not name.startswith(MARK_PREFIX):
            diffs.append({"kind": "cue", "key": position, "clip": key,
                          "label": T("第 %d 句") % (position + 1), "field": T("剪辑名"),
                          "document": MARK_SUBTITLE, "host": name or T("（空）")})
        host_start = int(clip.get("start") or 0)
        host_end = host_start + max(1, int(clip.get("duration") or 1))
        want_start = anchor + int(cue.start)
        want_end = anchor + int(cue.end)
        if document.mode != "block" and (host_start, host_end) != (want_start, want_end):
            diffs.append({"kind": "cue", "key": position, "clip": key,
                          "label": T("第 %d 句") % (position + 1), "field": T("时间"),
                          "document": "%d-%d" % (want_start, want_end),
                          "host": "%d-%d" % (host_start, host_end)})
        want_text = expected_text(document, cue)
        if want_text:
            if document.mode != "block":
                layers = layers_for(key)
                host_text = layers[0]["text"] if layers else ""
                if host_text != want_text:
                    diffs.append({"kind": "cue", "key": position, "clip": key,
                                  "label": T("第 %d 句") % (position + 1), "field": T("文本"),
                                  "document": want_text, "host": host_text or T("（空）")})
                params = layers[0].get("params") if layers else None
                layer_id = int(layers[0]["layer"]) if layers else 0
                for style_key, want, got in style_changes(document, cue, params):
                    diffs.append({"kind": "cue", "key": position, "clip": key,
                                  "layer": layer_id, "field": T("样式 · %s") % style_key,
                                  "document": str(want), "host": str(got),
                                  "readonly": True,
                                  "params": {style_key: want}})
            else:
                specs = title_cue_specs(kino, clip, with_params=True)
                found = next((row for row in specs if row["text"] == want_text), None)
                if found is None:
                    diffs.append({"kind": "cue", "key": position, "clip": key,
                                  "label": T("第 %d 句") % (position + 1), "field": T("文本"),
                                  "document": want_text, "host": T("块内找不到这句")})
                else:
                    if (found["start"], found["end"]) != (want_start, want_end):
                        diffs.append({"kind": "cue", "key": position, "clip": key,
                                      "label": T("第 %d 句") % (position + 1), "field": T("时间"),
                                      "document": "%d-%d" % (want_start, want_end),
                                      "host": "%d-%d" % (found["start"], found["end"])})
                    for style_key, want, got in style_changes(
                            document, cue, found.get("params")):
                        diffs.append({"kind": "cue", "key": position, "clip": key,
                                      "layer": int(found["layer"]),
                                      "field": T("样式 · %s") % style_key,
                                      "document": str(want), "host": str(got),
                                      "readonly": True,
                                      "params": {style_key: want}})
    for card in document.cards:
        if not card.clip_ids:
            continue
        missing = [int(value) for value in card.clip_ids if int(value) not in index]
        if missing:
            diffs.append({"kind": "card", "key": card.id, "clip": missing[0],
                          "label": T("图文卡 %d") % card.id, "field": T("剪辑"),
                          "document": T("存在"), "host": T("缺失 %d 条") % len(missing)})
            continue
        first = index[int(card.clip_ids[0])]["clip"]
        last = index[int(card.clip_ids[-1])]["clip"]
        want_start = anchor + int(card.start)
        want_end = anchor + int(card.end)
        got_start = int(first.get("start") or 0)
        got_end = int(last.get("start") or 0) + max(1, int(last.get("duration") or 1))
        if (got_start, got_end) != (want_start, want_end):
            diffs.append({"kind": "card", "key": card.id, "clip": int(card.clip_ids[0]),
                          "label": T("图文卡 %d") % card.id, "field": T("时间"),
                          "document": "%d-%d" % (want_start, want_end),
                          "host": "%d-%d" % (got_start, got_end)})
        template = docmod.load_card_template(card.template)
        if template:
            if str((template.get("card") or {}).get("mode") or "") == "pages":
                continue
            host_fields = title_card_fields(kino, first, template)
            for name, value in card.fields.items():
                if not str(value or "").strip():
                    continue
                if host_fields.get(name) != str(value):
                    diffs.append({"kind": "card", "key": card.id,
                                  "clip": int(card.clip_ids[0]),
                                  "label": T("图文卡 %d") % card.id, "field": T("字段 %s") % name,
                                  "document": str(value),
                                  "host": host_fields.get(name) or T("（空）")})
    return diffs


def apply_host(document, diffs: list) -> int:
    """把可安全落地的差异改成宿主值；返回应用条数。块模式的文本差异不套用。"""
    applied = 0
    clip_field, time_field, text_field = T("剪辑"), T("时间"), T("文本")
    missing, empty = T("缺失"), T("（空）")
    field_prefix = T("字段 %s").split("%s", 1)[0]
    for diff in diffs:
        if diff.get("readonly"):
            continue
        field, host = diff["field"], str(diff["host"])
        if diff["kind"] == "cue":
            position = int(diff["key"])
            if not (0 <= position < len(document.cues)):
                continue
            cue = document.cues[position]
            if field == clip_field and host == missing:
                cue.clip, cue.layer, cue.block, cue.pub = 0, 0, 0, None
                applied += 1
            elif field == time_field:
                start, end = [int(value) for value in host.split("-")]
                cue.start = max(0, start - int(document.anchor))
                cue.end = max(cue.start + 1, end - int(document.anchor))
                if cue.pub:
                    cue.pub["start"], cue.pub["end"] = cue.start, cue.end
                applied += 1
            elif field == text_field and document.mode != "block":
                cue.text = host
                if cue.pub:
                    cue.pub["shown"] = cue.text
                applied += 1
        elif diff["kind"] == "card":
            card = document.card_by_id(int(diff["key"]))
            if card is None:
                continue
            if field == clip_field and host.startswith(missing):
                card.clip_ids, card.sig = [], ""
                applied += 1
            elif field == time_field:
                start, end = [int(value) for value in host.split("-")]
                card.start = max(0, start - int(document.anchor))
                card.end = max(card.start + 1, end - int(document.anchor))
                card.sig = ""
                applied += 1
            elif field.startswith(field_prefix):
                name = field[len(field_prefix):]
                card.fields[name] = "" if host == empty else host
                card.sig = ""
                applied += 1
    return applied


def remark_titles(kino, document) -> int:
    """按文档补写 `titlefx:` 剪辑名（只改名字，不动内容）。返回成功条数。"""
    steps = []
    for cue in document.cues:
        if cue.clip:
            steps.append({"command": "clip.set",
                          "arguments": {"clip": int(cue.clip),
                                        "name": MARK_SUBTITLE}})
    for card in document.cards:
        for clip_id in card.clip_ids:
            steps.append({"command": "clip.set",
                          "arguments": {"clip": int(clip_id),
                                        "name": MARK_PREFIX + "card:%d" % card.id}})
    return _run_batch(kino, steps)


@dataclass
class Report:
    mode: str = ""
    steps: int = 0
    added: int = 0
    updated: int = 0
    deleted: int = 0
    blocks: int = 0
    nameplates: int = 0
    statics: int = 0
    auxiliaries: int = 0
    plates: int = 0
    cards: int = 0
    skipped: int = 0
    undo_before: int = -1
    undo_after: int = -1
    errors: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def summary(self) -> str:
        parts = [T("%s 模式：%d 个命令") % (self.mode, self.steps)]
        if self.added:
            parts.append(T("新增 %d") % self.added)
        if self.updated:
            parts.append(T("更新 %d") % self.updated)
        if self.deleted:
            parts.append(T("删除 %d") % self.deleted)
        if self.blocks:
            parts.append(T("%d 个块") % self.blocks)
        if self.nameplates:
            parts.append(T("%d 条人名条") % self.nameplates)
        if self.statics:
            parts.append(T("%d 个固定文本") % self.statics)
        if self.auxiliaries:
            parts.append(T("%d 条辅助") % self.auxiliaries)
        if self.plates:
            parts.append(T("%d 条动画底板") % self.plates)
        if self.cards:
            parts.append(T("%d 张图文卡") % self.cards)
        if self.skipped:
            parts.append(T("跳过 %d") % self.skipped)
        if self.conflicts:
            parts.append(T("%d 条冲突") % len(self.conflicts))
        return "，".join(parts)


class _Session:
    """一次发布：统一的命令计数、错误收集与轨道准备。"""

    def __init__(self, kino: Kino, document: docmod.Document):
        self.kino = kino
        self.doc = document
        self.report = Report(mode=document.mode)
        self.styles: dict = {}
        self.progress = None      # (块序号, 块总数) → None，由界面注入进度
        self.rebuild = False     # True = 不用增量，全部按样式重建（改完样式后用）
        self.force = False       # True = 换了模式：把上一次的剪辑整批删掉重 来
        self._media_pool = None  # media.list 缓存（节点合成底板用）
        self.replanned = False    # 记录的字幕轨被删/改号，重新选过轨
        self.segment = None      # docmod.Segment；None = 整份文档
        if document.sanitize_tracks():
            self.replanned = True
            self.report.notes.append(
                T("旧文档将画面轨记录为字幕轨，已切换为自动选轨（不影响画面轨上的剪辑）"))

    # ---- 基础设施 ----
    def cue_selected(self, cue) -> bool:
        return self.segment is None or self.segment.contains(int(cue.start))

    def card_selected(self, card) -> bool:
        return self.segment is None or self.segment.contains(int(card.start))

    def call(self, command: str, **arguments) -> dict:
        self.report.steps += 1
        return self.kino.call(command, **arguments)

    def batch(self, steps: list, label: str = "") -> None:
        """把已知 id 的更新合并成 batch.run；失败时退回逐条，保持旧宿主可用。

        batch.run 整批一个撤销步，但一旦失败会整批回滚；退回逐条只为兼容旧宿主，
        此时撤销栈不再合并。
        """
        if not steps:
            return
        used = True
        for start in range(0, len(steps), 200):
            chunk = steps[start:start + 200]
            try:
                self.kino.call("batch.run", steps=chunk)
                self.report.steps += len(chunk)
            except KinoError as error:
                used = False
                self.report.notes.append(
                    T("批量更新不可用，已逐条执行：%s") % error.message)
                for step in chunk:
                    self.call(str(step.get("command") or ""),
                              **(step.get("arguments") or {}))
        if used and label:
            self.report.notes.append(
                T("%s：%d 条命令合并为批量更新（每批一个撤销步）")
                % (label, len(steps)))

    # ---- 上屏文本 ----
    def shown(self, cue, clip: dict | None = None, element: dict | None = None) -> str:
        """真正发到 Kinoklip 的文本：元素槽位 > 元素级 `bind` > 剪辑级 `bind` > cue.text。

        支持 `cue.text` / `cue.speaker` / `cue.speaker.name` / `cue.speaker.title` /
        `fixed:…`，这样人名条该一行还是两行由数据决定，不由代码写死。
        """
        return self.element_text(element, cue=cue, clip=clip,
                                 speaker=str(cue.speaker or ""))

    def element_text(self, element: dict | None, cue=None, clip: dict | None = None,
                     speaker: str = "", inherit_bind: bool = True) -> str:
        """按元素的槽位/绑定取字，供主文本层与额外文本层共用。

        槽位解析顺序：source → fallback → 元素自带 text → 空。
        没有槽位的旧模板继续走 `bind`，行为不变。
        """
        element = element or {}
        if cue is not None and not speaker:
            speaker = str(getattr(cue, "speaker", "") or "")
        slot = tplmod.slot_of(element)
        if slot:
            raw = _source_value(slot.get("source"), cue=cue,
                                strip=self.doc.clean_punctuation, speaker=speaker)
            if raw in (None, ""):
                raw = _source_value(slot.get("fallback"), cue=cue,
                                    strip=self.doc.clean_punctuation, speaker=speaker)
            if raw in (None, ""):
                raw = element.get("text")
            text = _value_text(raw, slot.get("prefix") or "")
            wrap = int(element.get("wrap") or 0)
            return _wrap_card_text(text, wrap) if wrap > 0 else text
        bind = element.get("bind")
        if not bind and inherit_bind:
            bind = (clip or {}).get("bind")
        if not bind:
            text = str(element.get("text") or "")
        else:
            text = self.text_for_bind(bind, speaker, cue)
        wrap = int(element.get("wrap") or 0)
        return _wrap_card_text(text, wrap) if wrap > 0 else text

    def text_for_bind(self, bind: str, speaker: str = "", cue=None) -> str:
        """按绑定取文本；speaker 用于人名条（没有 cue 的场合）。"""
        bind = bind or "cue.text"
        if bind == "cue.speaker":
            return speaker.strip() or (cue.text if cue else "")
        if bind in ("cue.speaker.name", "cue.speaker.title"):
            parts = speaker.split()
            if len(parts) >= 2:
                return parts[-1] if bind.endswith(".name") else " ".join(parts[:-1])
            return speaker.strip() or (cue.text if cue else "")
        if bind.startswith("fixed:"):
            return bind[6:]
        if cue is None:
            return ""
        if self.doc.clean_punctuation:
            return segmentation.strip_punctuation(cue.text)
        return cue.text
    
    def mark(self, cue, style=None, clip: dict | None = None,
             suppressed=None) -> None:
        """记住这次上屏的内容（含去标点后的文本、样式/特效指纹），供增量比对 。"""
        data = cue.snapshot()
        data["shown"] = self.shown(cue, clip)
        if style is not None:
            data["style_hash"] = docmod.style_hash(style)
            data["effects_hash"] = self.effects_hash(style, clip)
            data["structure_hash"] = self.structure_hash(style, clip)
        if suppressed is not None:
            data["suppressed"] = bool(suppressed)
        cue.pub = data

    def effects_hash(self, style: dict, clip: dict | None = None) -> str:
        """剪辑级特效也算指纹：模板 effects 与 clip.effects 任一变都要重建。"""
        return docmod.style_hash([style.get("effects") or [],
                                  (clip or {}).get("effects") or []])

    def structure_hash(self, style: dict, clip: dict | None = None) -> str:
        """图层的“身份”指纹：变了解释不了就整块重建，别拿增量硬套。

        含元素 id/kind/role/to/bind/slot/text/enabled 与剪辑的轨/底板来源/复制规则；
        字号、颜色这些可由 `title.set` 刷新的属性不算结构。
        """
        template = tplmod.normalize(style or {})
        spec = clip or tplmod.clip_by_role(template) or {}
        elements = {element.get("id"): element for element in template.get("elements") or []}
        identity = []
        for element_id in spec.get("elements") or []:
            element = elements.get(element_id) or {}
            identity.append({key: element.get(key) for key in
                             ("id", "kind", "role", "to", "bind", "slot", "text", "enabled")})
        payload = {"elements": identity,
                   "bind": spec.get("bind"),
                   "copies": spec.get("copies"),
                   "track": spec.get("track"),
                   "plate_track": spec.get("plate_track"),
                   "media": spec.get("media"),
                   "composition": spec.get("composition"),
                   "generator": spec.get("generator")}
        return docmod.style_hash(payload)

    # ---- 图层 ----
    def add_cue_layer(self, clip_id: int, cue, start: int, block_start: int,
                      duration: int, style: dict | None = None,
                      text: dict | None = None, clip: dict | None = None,
                      suppressed: bool = False) -> int:
        """一句 = 基础层的副本 + 文本 + 显隐（及可选动画）关键帧。"""
        layer = self.call("title.layer_add", clip=clip_id, duplicate=0,
                          text=self.shown(cue, clip, text))
        layer_id = int(layer.get("layer") or 0)
        if layer_id <= 0:
            raise KinoError("publish", T("title.layer_add 未返回图层 id"))
        # 副本会连“隐藏”一起继承（基础层是藏着的），必须显式打开。
        self.call("title.layer_set", clip=clip_id, layer=layer_id, visible=True)
        self.apply_cue_keys(clip_id, layer_id, cue, start, block_start, duration, style, text,
                            suppressed=suppressed)
        return layer_id

    def apply_cue_keys(self, clip_id: int, layer_id: int, cue, start: int,
                       block_start: int, duration: int, style: dict | None = None,
                       text: dict | None = None, suppressed: bool = False) -> None:
        """关键帧：句间硬切（hold）；模板带了 `animation` 就加淡入/上滑/缩放。"""
        hold = "hold"
        anim = docmod.load_animation((style or {}).get("animation"))
        title = text or {}
        in_frames = max(0, int(anim.get("in_frames") or 0))
        out_frames = max(0, int(anim.get("out_frames") or 0))
        in_interp = str(anim.get("in_interp") or "easeOut")
        out_interp = str(anim.get("out_interp") or "easeIn")
        cue_start = int(start + cue.start)
        cue_end = int(start + cue.end)
        block_at = int(start + block_start)
        local_start = cue.start - block_start
        local_end = cue.end - block_start

        def key(param: str, at: int, value, interp: str) -> None:
            self.call("keyframe.set", clip=clip_id, layer=layer_id, param=param,
                      at=int(at), value=docmod.value_text(value), interp=interp)

        if suppressed:
            # v1：整句被更高车道的 suppress 卡覆盖 → 图层全程透明，不进/出动画。
            if local_start > 0:
                key("layerOpacity", block_at, 0, hold)
            key("layerOpacity", cue_start, 0, hold)
            return

        if local_start > 0:
            key("layerOpacity", block_at, 0, hold)

        begin = max(block_at, cue_start - in_frames)
        if in_frames > 0 and begin < cue_start:
            key("layerOpacity", begin, 0, in_interp)
            if anim.get("in_shift_y") and title.get("y") is not None:
                base = float(title["y"])
                key("textPosY", begin, base + float(anim["in_shift_y"]), in_interp)
                key("textPosY", cue_start, base, hold)
            if anim.get("in_shift_x") and title.get("x") is not None:
                base = float(title["x"])
                key("textPosX", begin, base + float(anim["in_shift_x"]), in_interp)
                key("textPosX", cue_start, base, hold)
            if anim.get("in_scale") and title.get("size") is not None:
                base = float(title["size"])
                key("size", begin, base + float(anim["in_scale"]), in_interp)
                key("size", cue_start, base, hold)
        key("layerOpacity", cue_start, 100, hold)

        if local_end < duration:
            if out_frames > 0:
                fade_from = max(cue_start, cue_end - out_frames)
                key("layerOpacity", fade_from, 100, out_interp)
                key("layerOpacity", cue_end, 0, hold)
            else:
                key("layerOpacity", cue_end, 0, hold)

    def track_above(self, offset: int = 0) -> str:
        """字幕轨上面第 offset 条视频轨（不够就新建），给人名条/多个固定文本分轨。"""
        base = self.nameplate_track()
        if not base or not base.startswith("V") or not base[1:].isdigit():
            return ""
        number = int(base[1:]) + max(0, int(offset))
        existing = self.kino.video_tracks()
        while len(existing) < number:
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
        name = "V%d" % number
        return name if name in existing else ""

    # ---- 轨道选择（模板 clip.track / clip.plate_track） ----

    def track_names(self) -> list:
        return list(self.kino.video_tracks())

    def explicit_track(self, clip: dict | None, key: str = "track") -> str:
        """空 / auto / role / none / above → ""（按角色自动）；其余返回具体轨名。"""
        value = str((clip or {}).get(key) or "").strip()
        return "" if value.lower() in ("", "auto", "role", "none", "above") else value

    def require_track(self, name: str, role: str = "") -> str:
        names = self.track_names()
        if name not in names:
            raise KinoError("unknown_track", T("%s 指定的轨道 %s 不存在（现有：%s）")
                            % (role or T("剪辑"), name, ", ".join(names) or T("无")))
        return name

    def resolve_clip_track(self, clip: dict | None, default, role: str = "") -> str:
        """把 clip.track 解析成实际轨名：auto/above 按角色，V3 指定。"""
        value = str((clip or {}).get("track") or "").strip()
        if value.lower() in ("", "auto", "role", "none", "above"):
            return default() if callable(default) else default
        return self.require_track(value, role)

    def resolve_plate_track(self, clip: dict | None, default, text_track: str = "",
                            role: str = "") -> str:
        """把 clip.plate_track 解析成实际轨名；和文字同轨会导致盖字，直接拒绝。"""
        value = str((clip or {}).get("plate_track") or "").strip()
        if value.lower() in ("", "auto", "role", "none"):
            name = default() if callable(default) else default
        elif value.lower() == "above":
            self.report.notes.append(T("%s：底板轨不可设为 above，已按自动处理") % role)
            name = default() if callable(default) else default
        else:
            name = self.require_track(value, role + T("底板"))
        if name and text_track and name == text_track:
            self.report.notes.append(T("%s：底板轨不可与文字轨相同（%s），本次不添加底板")
                                     % (role, name))
            return ""
        return name

    def lane_tracks(self, base: str, count: int) -> list:
        """逐条模式：从 base 往上准备 count 条车道；缺号补不上就退回单轨。"""
        count = max(1, int(count))
        if count == 1:
            return [base]
        if not (base.startswith("V") and base[1:].isdigit()):
            self.report.notes.append(T("逐条模式：轨道 %s 不是 V 编号，重叠句将共用同一轨道") % base)
            return [base]
        number = int(base[1:])
        names = ["V%d" % (number + index) for index in range(count)]
        existing = set(self.track_names())
        missing = [name for name in names if name not in existing]
        if missing:
            numbers = sorted(int(name[1:]) for name in existing
                             if name.startswith("V") and name[1:].isdigit())
            next_number = (numbers[-1] + 1) if numbers else 1
            while missing and next_number == int(missing[0][1:]):
                self.call("track.add", type="video")
                existing.add("V%d" % next_number)
                missing.pop(0)
                next_number += 1
        missing = [name for name in names if name not in existing]
        if missing:
            self.report.notes.append(T("逐条模式：缺少车道轨 %s，已退回单轨 %s")
                                     % (", ".join(missing), base))
            return [base]
        return names

    def _has_foreign(self, track: str, own=()) -> bool:
        """这条轨上有没有不属于 own 的剪辑（拿不到就当作有，宁可换轨）。"""
        own = {int(value) for value in own}
        try:
            clips = self.kino.clip_list(track)
        except KinoError:
            return True
        return any(int(clip.get("id") or 0) not in own for clip in clips)

    def highest_clip_track(self, clip_ids) -> str:
        """这些剪辑里最高的那条轨；没有就返回空串。"""
        wanted = {int(value) for value in clip_ids}
        if not wanted:
            return ""
        for track in reversed(self.kino.video_tracks()):
            try:
                clips = self.kino.clip_list(track)
            except KinoError:
                continue
            if any(int(clip.get("id") or 0) in wanted for clip in clips):
                return track
        return ""

    def free_track_above(self, after: str, own=(), skip_busy: bool = True) -> str:
        """从 after 往上找轨；skip_busy 时跳过已有别人剪辑的轨，否则取紧邻的一条。"""
        tracks = self.kino.video_tracks()
        index = tracks.index(after) + 1 if after in tracks else len(tracks)
        for _attempt in range(24):
            if not skip_busy and index < len(tracks):
                return tracks[index]
            for track in tracks[index:]:
                if not self._has_foreign(track, own):
                    return track
            before = len(tracks)
            self.call("track.add", type="video")
            tracks = self.kino.video_tracks()
            if len(tracks) <= before:
                return ""
            index = before
        return ""

    def card_tracks(self, count: int, own=()) -> list:
        """图文卡用的独立轨：优先取最上面的空轨，绝不落到画面轨 V1。"""
        count = max(1, int(count))
        existing = self.kino.video_tracks()
        free = [track for track in existing
                if track != "V1" and not self._has_foreign(track, own)]
        while len(free) < count:
            before = len(existing)
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
            if len(existing) <= before:
                break
            free = [track for track in existing
                    if track != "V1" and not self._has_foreign(track, own)]
        return free[-count:]

    def free_track_between(self, low: str, high: str, own=()) -> str:
        """low 与 high 之间第一条空轨；只用于“文字轨已锁定”时的底板。"""
        tracks = self.kino.video_tracks()
        if low not in tracks or high not in tracks:
            return ""
        for track in tracks[tracks.index(low) + 1:tracks.index(high)]:
            if not self._has_foreign(track, own):
                return track
        return ""

    def validate_track_refs(self, template: dict) -> None:
        """发布前先校验模板里写死的轨道，避免删完旧剪辑才发现缺轨。"""
        names = set(self.track_names())
        missing = []
        for clip in tplmod.clips(tplmod.normalize(template)):
            for key in ("track", "plate_track"):
                value = str(clip.get(key) or "").strip()
                if value.lower() in ("", "auto", "role", "none", "above"):
                    continue
                if value not in names:
                    missing.append("%s.%s=%s" % (clip.get("id"), key, value))
        if missing:
            raise KinoError("unknown_track", T("模板指定的轨道不存在：%s（现有：%s）")
                            % (", ".join(missing), ", ".join(sorted(names)) or T("无")))

    def ensure_media(self, path: str) -> tuple:
        """素材已在媒体池就复用，否则导入；返回 (media id, 时长帧)。"""
        for item in self.call("media.list").get("media") or []:
            if str(item.get("path") or "") == path:
                return str(item.get("id") or ""), self._media_frames(item)
        result = self.call("media.import", file=[path])
        items = result.get("imported") or []
        if not items:
            return "", 0
        return str(items[0].get("id") or ""), self._media_frames(items[0])

    def _media_frames(self, item: dict) -> int:
        micro = int(item.get("durationUs") or 0)
        fps = max(1e-6, float(self.doc.fps))
        return int(round(micro * fps / 1000000.0))

    def place_media(self, path: str, track: str, start: int, duration: int) -> int:
        """把一条带 Alpha 的素材放到轨道上（底板）；返回剪辑 id。"""
        media_id, frames = self.ensure_media(path)
        if not media_id:
            self.report.notes.append(T("动画底板：素材导入失败（%s）") % path)
            return 0
        use = min(duration, frames) if frames > 0 else duration
        if use < duration:
            self.report.notes.append(T("动画底板：素材比剪辑短，已截断 %d/%d 帧")
                                     % (use, duration))
        try:
            result = self.call("clip.add", media=media_id, track=track, at=int(start),
                               **{"source-in": 0, "source-out": int(max(1, use))})
        except KinoError as error:
            self.report.notes.append(T("动画底板：%s") % error.message)
            return 0
        clip_id = added_clip_id(result)
        self.mark_clip(clip_id, MARK_PLATE)
        return clip_id

    def clip_media(self, clip: dict) -> str:
        """剪辑自己的底板素材（每个输出各自设计，没有全局默认）。"""
        return str((clip or {}).get("media") or "").strip()

    def clip_plate(self, clip: dict, style: dict | None = None) -> dict:
        """剪辑的底板来源：生成器 > 节点合成 > 带 Alpha 的媒体文件。

        样式里的底板元素被关掉时，剪辑上残留的 media/generator 也不该再发布。
        """
        if style is not None:
            plate_element = next(
                (item for item in tplmod.normalize(style).get("elements") or []
                 if item.get("role") == "plate"), None)
            if plate_element is not None and not plate_element.get("enabled", True):
                return {}
        generator = (clip or {}).get("generator") or {}
        if isinstance(generator, dict) and str(generator.get("type") or "").strip():
            return {"kind": "generator", "type": str(generator["type"]).strip(),
                    "set": list(generator.get("set") or []),
                    "keys": list(generator.get("keys") or [])}
        composition = str((clip or {}).get("composition") or "").strip()
        if composition:
            return {"kind": "composition", "value": composition}
        path = self.clip_media(clip)
        if path:
            return {"kind": "media", "path": path}
        return {}

    def find_composition(self, value: str) -> dict | None:
        """按 id 或名称找媒体池里的合成（每轮发布只查一次）。

        Kinoklip 的媒体池 kind 是 file/timeline/compound/fusion/...；
        旧文档写的 "composition" 从来不是真实 kind，这里两种都认。
        """
        if self._media_pool is None:
            self._media_pool = list(self.call("media.list").get("media") or [])
        for item in self._media_pool:
            if str(item.get("kind")) not in ("composition", "compound", "timeline", "fusion"):
                continue
            if value in (str(item.get("id") or ""), str(item.get("name") or "")):
                return item
        return None

    def place_plate(self, plate: dict, track: str, start: int, duration: int) -> int:
        """底板：生成器 / 节点合成 / 媒体剪辑，放在给定轨道上。"""
        if not plate:
            return 0
        if plate.get("kind") == "composition":
            item = self.find_composition(str(plate.get("value") or ""))
            if item is None:
                self.report.notes.append(T("节点合成底板：媒体池中无「%s」（需先在宿主合成页创建）")
                                         % plate.get("value"))
                return 0
            length = self._media_frames(item)
            use = min(duration, length) if length > 0 else duration
            if use < duration:
                self.report.notes.append(T("节点合成底板：合成比块短，已截断 %d/%d 帧")
                                         % (use, duration))
            try:
                result = self.call("clip.add", media=str(item.get("id") or ""),
                                   track=track, at=int(start),
                                   **{"source-in": 0, "source-out": int(max(1, use))})
            except KinoError as error:
                self.report.notes.append(T("节点合成底板：%s") % error.message)
                return 0
            clip_id = added_clip_id(result)
            self.mark_clip(clip_id, MARK_PLATE)
            return clip_id
        if plate.get("kind") != "generator":
            return self.place_media(plate.get("path") or "", track, start, duration)
        try:
            result = self.call("generator.add", generator=plate["type"], track=track,
                               at=int(start), duration=int(max(1, duration)),
                               set=list(plate.get("set") or []))
        except KinoError as error:
            self.report.notes.append(T("程序化底板：%s") % error.message)
            return 0
        clip_id = int((result.get("clip") or {}).get("id") or 0)
        if clip_id <= 0:
            return 0
        for key in plate.get("keys") or []:
            param = str(key.get("param") or "").strip()
            if not param:
                continue
            arguments = {"clip": clip_id, "param": param,
                         "at": int(start) + int(key.get("at") or 0),
                         "value": str(key.get("value", ""))}
            if key.get("interp"):
                arguments["interp"] = key["interp"]
            try:
                self.call("keyframe.set", **arguments)
            except KinoError as error:
                self.report.notes.append(T("程序化底板关键帧：%s") % error.message)
        self.mark_clip(clip_id, MARK_PLATE)
        return clip_id

    def migrate_for_plate(self) -> str:
        """给动画底板腾一条轨：字幕整体上移一条，返回腾出来的轨名。"""
        document = self.doc
        tracks = self.tracks()
        base = tracks[0]
        if not (base.startswith("V") and base[1:].isdigit()):
            return ""
        number = int(base[1:])
        if number < 2:
            # 字幕已经在最底的 V1，没有更低的轨可放底板；硬腾会把底板放到文字轨上。
            self.report.notes.append(T("动画底板：字幕位于画面轨，无更低轨道可用作底板，本次不调整轨道"))
            return ""
        before = set(self.kino.video_tracks())
        self.call("track.add", type="video")
        existing = self.kino.video_tracks()
        created = [name for name in existing if name not in before]
        if not created:
            self.report.notes.append(T("动画底板：宿主未报告新轨，本次不调整轨道"))
            return ""
        new_track = max(created, key=lambda name: int(name[1:]) if name[1:].isdigit() else 0)
        if _vnum(new_track) <= number:
            self.report.notes.append(T("动画底板：新轨 %s 不在字幕轨 %s 上方，本次不调整轨道")
                                     % (new_track, base))
            return ""
        if self.kino.clip_list(new_track):
            self.report.notes.append(T("动画底板：新轨 %s 上已有剪辑，本次不调整轨道") % new_track)
            return ""
        starts = {int(clip.get("id") or 0): int(clip.get("start") or 0)
                  for clip in self.kino.clip_list(base)}
        for clip_id in sorted({cue.clip for cue in document.cues if cue.clip}):
            if clip_id not in starts:
                continue
            self.call("clip.move", clip=clip_id, **{"to": starts[clip_id], "track": new_track})
        document.tracks = [new_track]
        self.report.notes.append(T("动画底板：字幕已上移至 %s，%s 释放为底板轨") % (new_track, base))
        return base

    def plate_spans(self) -> list:
        """字幕底板要盖住的区间：块模式按块，逐条模式按句。"""
        document = self.doc
        timed = sorted([cue for cue in document.cues
                        if cue.duration() > 0 and self.cue_selected(cue)],
                       key=lambda cue: cue.start)
        if not timed:
            return []
        if document.mode != "block":
            return [(int(document.anchor + cue.start), int(cue.duration()))
                    for cue in timed if cue.text.strip()]
        spans = []
        spoken = [cue for cue in timed if cue.text.strip()]
        for group in rundown.block_groups(document, spoken):
            first = min(cue.start for cue in group)
            last = max(cue.end for cue in group)
            spans.append((int(document.anchor + first), int(last - first)))
        return spans

    def apply_plate_keys(self, clip_id: int, plate_id: int, plate: dict, anim_name: str,
                         start: int, block_start: int, duration: int) -> None:
        """新闻式固定的条：尺寸不随句子变，只在**整块**的首尾出入场。"""
        anim = docmod.load_animation(anim_name or plate.get("animation"))
        if not anim or plate_id <= 0:
            return
        hold = "hold"
        in_frames = max(0, int(anim.get("in_frames") or 0))
        out_frames = max(0, int(anim.get("out_frames") or 0))
        in_interp = str(anim.get("in_interp") or "easeOut")
        out_interp = str(anim.get("out_interp") or "easeIn")
        block_at = int(start + block_start)
        block_end = int(start + block_start + duration)

        def key(param: str, at: int, value, interp: str) -> None:
            self.call("keyframe.set", clip=clip_id, layer=plate_id, param=param,
                      at=int(at), value=docmod.value_text(value), interp=interp)

        if in_frames > 0:
            # 合法帧是 [block_at, block_end-1]；入场比块还长时就到最后一帧
            finish = min(block_end - 1, block_at + in_frames)
            if finish > block_at:
                key("layerOpacity", block_at, 0, in_interp)
                if anim.get("in_shift_y"):
                    base = float(plate.get("y") or 0.86)
                    key("textPosY", block_at, base + float(anim["in_shift_y"]), in_interp)
                    key("textPosY", finish, base, hold)
                if anim.get("in_shift_x"):
                    base = float(plate.get("x") or 0.5)
                    key("textPosX", block_at, base + float(anim["in_shift_x"]), in_interp)
                    key("textPosX", finish, base, hold)
                key("layerOpacity", finish, 100, hold)
        if out_frames > 0:
            last = block_end - 1
            fade_from = max(block_at, last - out_frames)
            if fade_from < last:
                key("layerOpacity", fade_from, 100, out_interp)
                key("layerOpacity", last, 0, hold)

    # ---- 人名条 ----
    def nameplate_track(self) -> str:
        """人名条放在**字幕轨上面一条**；没有就新建（不能落到画面轨上）。"""
        existing = self.kino.video_tracks()
        if self.doc.nameplate_track:
            return self.doc.nameplate_track if self.doc.nameplate_track in existing else ""
        numbers = [int(name[1:]) for name in self.doc.tracks
                   if name.startswith("V") and name[1:].isdigit()]
        base = max(numbers) if numbers else len(existing)
        name = "V%d" % (base + 1)
        if name not in existing:
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
        return name if name in existing else ""

    def apply_intro_outro(self, clip_id: int, layer_id: int, anim: dict, origin: int,
                          duration: int, base_x=None, base_y=None, base_size=None) -> None:
        """一个剪辑的首尾动画（人名条用；块的逐层动画由 apply_cue_keys 负责）。"""
        if not anim:
            return
        hold = "hold"
        in_frames = max(0, int(anim.get("in_frames") or 0))
        out_frames = max(0, int(anim.get("out_frames") or 0))
        in_interp = str(anim.get("in_interp") or "easeOut")
        out_interp = str(anim.get("out_interp") or "easeIn")

        def key(param: str, offset: int, value, interp: str) -> None:
            self.call("keyframe.set", clip=clip_id, layer=layer_id, param=param,
                      at=int(origin + offset), value=docmod.value_text(value), interp=interp)

        if 0 < in_frames < duration:
            key("layerOpacity", 0, 0, in_interp)
            if anim.get("in_shift_x") and base_x is not None:
                key("textPosX", 0, float(base_x) + float(anim["in_shift_x"]), in_interp)
                key("textPosX", in_frames, base_x, hold)
            if anim.get("in_shift_y") and base_y is not None:
                key("textPosY", 0, float(base_y) + float(anim["in_shift_y"]), in_interp)
                key("textPosY", in_frames, base_y, hold)
            if anim.get("in_scale") and base_size is not None:
                key("size", 0, float(base_size) + float(anim["in_scale"]), in_interp)
                key("size", in_frames, base_size, hold)
            key("layerOpacity", in_frames, 100, hold)
        else:
            key("layerOpacity", 0, 100, hold)
        if 0 < out_frames < duration:
            last = duration - 1
            key("layerOpacity", max(0, last - out_frames), 100, out_interp)
            key("layerOpacity", last, 0, hold)

    def ensure_plate_bottom(self, clip_id: int, plate_id: int) -> None:
        """底板必须在最底层：先查层序，需要才移动（已是最底时 layer_move 会报错）。

        命令名要小心：`title.layer_move` 的参数是 **`by`**（正数上移），不是 `delta`。
        """
        if plate_id <= 0:
            return
        layers = self.call("title.layer_list", clip=clip_id).get("layers") or []
        index = next((position for position, item in enumerate(layers)
                      if int(item.get("layer") or 0) == plate_id), -1)
        if index > 0:
            self.call("title.layer_move", clip=clip_id, layer=plate_id, by=-index)

    def validate_published(self) -> int:
        """宿主里被删掉的剪辑：句子退回“未发布”，本次发布重建。

        用户在时间线里删了字幕条，文档里还留着 clip id；不先校对就会对着不存在的
        剪辑发命令（no clip），或者干脆被当成已发布跳过。
        """
        existing = set()
        for track in self.kino.video_tracks():
            for item in self.kino.clip_list(track):
                existing.add(int(item.get("id") or 0))
        lost = 0
        for cue in self.doc.cues:
            if not self.cue_selected(cue):
                continue
            if cue.clip and int(cue.clip) not in existing:
                cue.clip = 0
                cue.layer = 0
                cue.block = 0
                cue.pub = None
                lost += 1
        if self.segment is None:
            self.doc.nameplate_clips = [value for value in self.doc.nameplate_clips
                                        if int(value) in existing]
        return lost

    def block_layer_state(self, clip_id: int, plate: dict | None) -> tuple:
        """(基础层还在?, 底板层序需要修?, 现有图层 id 集合)——一次 layer_list 拿齐。"""
        layers = self.call("title.layer_list", clip=clip_id).get("layers") or []
        ids = {int(item.get("layer") or 0) for item in layers}
        has_base = 0 in ids
        kinds = [item.get("kind") for item in layers]
        plate_fix = False
        if plate is not None:
            if "shape" not in kinds:
                plate_fix = True
            else:
                plate_fix = kinds.index("shape") > 0
        return has_base, plate_fix, ids

    def refresh_block(self, clip_id: int, group: list, style: dict, start: int,
                      apply_style: bool = False, clip: dict | None = None) -> None:
        """保留剪辑与基础层，只把文本副本重做。

        副本的样式是创建那一刻从基础层复制的，所以样式变了必须重做一次副本，
        但**不能删剪辑**——删了就回到文档时间，也把基础层的改动丢了。

        @p apply_style 为 True（台子/文件为准）时先把新样式写到基础层；
        为 False（宿主为准）时基础层不动，副本直接按它复制。
        """
        suppressed_cues = rundown.suppression_map(self.doc)["cues"]
        layers = self.call("title.layer_list", clip=clip_id).get("layers") or []
        # 只删“这些句子的旧副本”，用户手加的图层与模板 extras 全部保留。
        # 旧代码把非 0 文本层一律删掉，刷新一次就把人名/固定文本/手改图层吃光。
        own = {int(cue.layer) for cue in group if cue.clip == clip_id and cue.layer}
        for item in layers:
            layer_id = int(item.get("layer") or 0)
            if layer_id in own and item.get("kind") == "text":
                self.call("title.layer_remove", clip=clip_id, layer=layer_id)
        text, extras, plate = self.parts(style, clip=clip)
        shapes = [int(item.get("layer") or 0) for item in layers if item.get("kind") == "shape"]
        plate_id = shapes[0] if shapes else 0
        if plate is not None and not shapes:
            plate_layer = self.call("title.layer_add", clip=clip_id, kind="shape",
                                    shape=plate.get("shape", "rect"),
                                    set=tplmod.shape_params(plate))
            plate_id = int(plate_layer.get("layer") or 0)
        elif apply_style and plate is not None and plate_id:
            self.call("title.layer_set", clip=clip_id, layer=plate_id,
                      set=tplmod.shape_params(plate))
        if apply_style and text is not None:
            # 以台子为准：新样式写到基础层，副本（已删）随后重新复制
            self.call("title.set", clip=clip_id, set=tplmod.text_params(text))
        block_start = group[0].start
        duration = max(1, max(cue.end for cue in group) - block_start)
        for cue in group:
            suppressed = int(cue.uid) in suppressed_cues
            layer_id = self.add_cue_layer(clip_id, cue, start, block_start, duration, style,
                                          text, clip, suppressed=suppressed)
            cue.clip = clip_id
            cue.layer = layer_id
            self.report.updated += 1
            self.mark(cue, style, clip, suppressed=suppressed)
        # 副本插在基础层上方，会把底板顶到最上层；把底板压回最底
        if plate_id:
            self.ensure_plate_bottom(clip_id, plate_id)
            self.apply_plate_keys(clip_id, plate_id, plate or {}, style.get("animation"),
                                  start, block_start, duration)
        self.mark_clip(clip_id, MARK_SUBTITLE)

    def style_changed(self, cue) -> bool:
        """样式文件内容改过（同一个 id、值变了也算）、或上次发布没记指纹。"""
        digest = docmod.style_hash(self.style(cue.style))
        return (cue.pub or {}).get("style_hash") != digest

    def style(self, style_id: str) -> dict:
        key = style_id or self.doc.style
        if key not in self.styles:
            # 模板 + 文档级覆盖（布局/元素/动画）
            self.styles[key] = tplmod.apply_override(docmod.load_style(key),
                                                    self.doc.style_override)
        return self.styles[key]

    def parts(self, template: dict, role: str = "subtitle",
              clip: dict | None = None) -> tuple:
        """按剪辑取图层：(文本元素, 其他元素, 底板元素)——位置已解析成绝对值。"""
        template = tplmod.normalize(template)
        clip = clip or (tplmod.clip_by_role(template, role)
                        or (tplmod.clips(template) or [None])[0])
        if clip is None:
            return None, [], None
        text, extras = tplmod.clip_parts(template, clip)
        plate = next((item for item in extras if item.get("role") == "plate"), None)
        return text, extras, plate

    def track_plan_stale(self) -> bool:
        """记录的字幕轨是否已经不能代表上次发布时的那条轨。

        宿主只给轨道名（V1、V2…），删轨后后面的轨会改号。光看名字分不清
        “同一条轨”还是“改号后的别的轨”，所以再看我们上次发布的剪辑还在不在：
        记录轨都在、但一条自己的剪辑都没有、轨上却有别人的剪辑 → 轨被删/改号了。
        """
        recorded = [name for name in self.doc.tracks if name]
        if not recorded:
            return False
        existing = set(self.kino.video_tracks())
        if any(name not in existing for name in recorded):
            return True
        published = {cue.clip for cue in self.doc.cues if cue.clip}
        found = False
        foreign = 0
        for name in recorded:
            for clip in self.kino.clip_list(name):
                if int(clip.get("id") or 0) in published:
                    found = True
                else:
                    foreign += 1
        if not published:
            # 还没发过：轨是用户显式记录的，占用要照常报错，不能替他改轨。
            return False
        # 发过，但记录轨上一条自己的剪辑都没有：轨被删/改号（剪辑可能跟着
        # 改名后的轨活了下来，也可能被删了）。都按“换了轨”重建。
        return not found

    def replan_tracks_if_stale(self) -> None:
        if not self.track_plan_stale():
            return
        old = ", ".join(self.doc.tracks)
        self.doc.tracks = []
        self.doc.nameplate_track = ""
        self.doc.plate_track = ""
        self.replanned = True
        self.report.notes.append(
            T("字幕轨 %s 已被删除或变更，本次重新选择字幕轨（旧剪辑按丢失重建）") % old)

    def tracks(self) -> list:
        existing = self.kino.video_tracks()
        lanes = max(1, int(self.doc.lanes))
        if self.doc.mode == "block":
            lanes = 1
        if self.doc.tracks:
            missing = [name for name in self.doc.tracks if name not in existing]
            if missing:
                raise KinoError("unknown_track",
                                T("轨道不存在：%s（现有：%s）")
                                % (", ".join(missing), ", ".join(existing) or T("无")))
            names = list(self.doc.tracks)
            # 逐条模式车道不够时，在**上面**加轨，绝不回到画面轨
            while len(names) < lanes:
                self.call("track.add", type="video")
                existing = self.kino.video_tracks()
                names.append("V%d" % len(existing))
            return names
        if self.replanned:
            # 被删/改号后不回到 V1 画面轨：不够就补，顶上被占就再往上加。
            while len(existing) < lanes + 1:
                self.call("track.add", type="video")
                existing = self.kino.video_tracks()
            while any(self.kino.clip_list(name) for name in existing[-lanes:]):
                self.call("track.add", type="video")
                existing = self.kino.video_tracks()
            result = existing[-lanes:]
            self.doc.tracks = list(result)
            return result
        # 没记录过轨道：确保画面轨 V1 之上至少有一条可用的字幕轨。
        while len(existing) < lanes + 1:
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
        # 如果有旧剪辑，先认领它们所在的那条轨，避免重复叠字幕。
        published = {cue.clip for cue in self.doc.cues if cue.clip}
        if published:
            holders = []
            for name in existing:
                if any(int(clip.get("id") or 0) in published
                       for clip in self.kino.clip_list(name)):
                    holders.append(name)
            if holders:
                names = holders[-lanes:]
                while len(names) < lanes:
                    self.call("track.add", type="video")
                    existing = self.kino.video_tracks()
                    names.append("V%d" % len(existing))
                self.doc.tracks = list(names)
                return names
        while len(existing) < lanes + 1:
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
        # 顶上被别人的剪辑占着就加新轨；自动模式不能一上来就报 track_busy。
        while any(self.kino.clip_list(name) for name in existing[-lanes:]):
            self.call("track.add", type="video")
            existing = self.kino.video_tracks()
        result = existing[-lanes:]
        # 记住字幕轨：否则以后加一条人名条轨，块会跟着“最上层”漂移
        self.doc.tracks = list(result)
        return result

    def delete_clip(self, clip_id: int) -> None:
        if clip_id <= 0:
            return
        try:
            self.call("clip.delete", clip=[str(clip_id)])
            self.report.deleted += 1
        except KinoError as error:
            if error.code != "unknown_clip":
                raise

    def mark_clip(self, clip_id: int, label: str) -> None:
        """给宿主剪辑写一个 `titlefx:` 名字，扫描时间线时据此认领。"""
        if int(clip_id or 0) <= 0:
            return
        try:
            self.call("clip.set", clip=int(clip_id), name=label)
        except KinoError as error:
            self.report.notes.append(T("未能写入剪辑 %d 的标记：%s") % (clip_id, error.message))

    def own_plate(self, owner: str, clip_id: int) -> None:
        """登记一块底板，记住是谁铺的；清理时只删自己的那批。"""
        clip_id = int(clip_id or 0)
        if clip_id <= 0:
            return
        self.doc.plate_clips.append(clip_id)
        self.doc.plate_owners[str(clip_id)] = owner

    def delete_plates(self, owner: str) -> None:
        """删掉某个属主上次铺的底板（老文档没记属主的按字幕底板处理）。"""
        mine = [int(clip_id) for clip_id in self.doc.plate_clips
                if self.doc.plate_owners.get(str(clip_id), "subtitle") == owner]
        for clip_id in mine:
            self.delete_clip(clip_id)
            try:
                self.doc.plate_clips.remove(clip_id)
            except ValueError:
                pass
            self.doc.plate_owners.pop(str(clip_id), None)

    def check_occupancy(self, ranges_by_track: dict, extra_own=()) -> None:
        """目标范围里不能有别人的剪辑（不然 title.add 会把它盖掉）。"""
        own = {cue.clip for cue in self.doc.cues if cue.clip} | {int(v) for v in extra_own}
        for track, ranges in ranges_by_track.items():
            for clip in self.kino.clip_list(track):
                clip_id = int(clip.get("id") or 0)
                if clip_id in own:
                    continue
                start = int(clip.get("start") or 0)
                end = start + int(clip.get("duration") or 0)
                for first, last in ranges:
                    if first < end and start < last:
                        raise KinoError(
                            "track_busy",
                            T("%s 的 %d–%d 帧已有其他剪辑（id %d）：请更换轨道或移开冲突剪辑")
                            % (track, start, end, clip_id))

    # ---- 样式与动效 ----
    def reset_representation(self) -> None:
        """模式变了：把上一次的剪辑（块或逐条）整批删掉，句子回到未发布。"""
        for clip_id in sorted({cue.clip for cue in self.doc.cues if cue.clip}):
            self.delete_clip(clip_id)
        for cue in self.doc.cues:
            cue.clip = 0
            cue.layer = 0
            cue.block = 0
            cue.pub = None
        self.clear_markers()

    def clips_exist(self, clip_ids, tracks) -> bool:
        """这些剪辑是否都还在给定的轨道上（用于跳过没变化的人名条/固定文本）。"""
        ids = {int(value) for value in clip_ids if int(value or 0) > 0}
        if not ids:
            return False
        found = set()
        for track in {track for track in tracks if track}:
            try:
                found.update(int(clip.get("id") or 0) for clip in self.kino.clip_list(track))
            except KinoError:
                return False
        return ids <= found

    def clear_retired(self) -> None:
        """整理/重断时合并掉的旧剪辑：发布时先删，别在时间线上留孤儿。"""
        if self.segment is not None:
            return
        for clip_id in sorted(set(self.doc.retired)):
            self.delete_clip(clip_id)
        self.doc.retired = []

    def clear_markers(self) -> None:
        """自己的块标记先删再建：否则反复发布会堆出一串。

        关掉“块首标记”后再发布也要走这里，把上一次留下的标记清掉。
        """
        try:
            markers = self.call("marker.list").get("markers") or []
        except KinoError:
            return
        for item in markers:
            frame = int(item.get("frame") or 0)
            local = frame - int(self.doc.anchor)
            if self.segment is not None and not self.segment.contains(local):
                continue
            if (item.get("name") or "").startswith(T("字幕块")):
                self.call("marker.delete", at=frame)

    def marker(self, at: int, name: str) -> None:
        """块首标记：让句边界在时间线上也看得见（可在工具栏关掉）。"""
        if not self.doc.markers:
            return
        self.call("marker.add", at=int(at), name=name)

    def move_clip(self, cue, old: dict) -> None:
        """就地改时间：移动 + 改尾，保留剪辑上已有的手改（特效、图层、关键帧）。"""
        anchor = self.doc.anchor
        if cue.start != old.get("start"):
            self.call("clip.move", clip=cue.clip, to=int(anchor + cue.start), unlinked=True)
        old_length = int(old.get("end") or 0) - int(old.get("start") or 0)
        delta = cue.duration() - old_length
        if delta:
            self.call("clip.trim", clip=cue.clip, edge="tail", delta=int(delta), unlinked=True)

    def apply_effects(self, clip_id: int, style: dict) -> None:
        for effect in style.get("effects") or []:
            arguments = {"clip": clip_id, "type": effect.get("type")}
            params = effect.get("params") or {}
            if params:
                arguments["set"] = ["%s=%s" % (key, docmod.value_text(value))
                                    for key, value in params.items()]
            self.call("effect.add", **arguments)

    def clip_effects(self, clip_id: int, clip: dict, start: int) -> None:
        """剪辑自己的特效链 + 参数关键帧（`at` 是相对剪辑头的偏移）。"""
        for spec in (clip or {}).get("effects") or []:
            kind = str(spec.get("type") or "").strip()
            if not kind:
                continue
            result = self.call("effect.add", clip=clip_id, type=kind,
                               set=list(spec.get("set") or []))
            instance = int(((result.get("effect") or {}).get("id")) or 0)
            if instance <= 0:
                continue
            for key in spec.get("keys") or []:
                param = str(key.get("param") or "").strip()
                if not param:
                    continue
                arguments = {"clip": clip_id, "effect": instance, "param": param,
                             "at": int(start) + int(key.get("at") or 0),
                             "value": str(key.get("value", ""))}
                if key.get("interp"):
                    arguments["interp"] = key["interp"]
                try:
                    self.call("keyframe.set", **arguments)
                except KinoError as error:
                    self.report.notes.append(T("特效关键帧：%s") % error.message)


# ---------------------------------------------------------------------------
# 一句一个剪辑
# ---------------------------------------------------------------------------


def _lanes(cues: list, count: int) -> list:
    ends = [None] * count
    out = []
    for cue in cues:
        chosen = 0
        for index in range(count):
            if ends[index] is None or cue.start >= ends[index]:
                chosen = index
                break
        else:
            chosen = min(range(count), key=lambda i: ends[i] if ends[i] is not None else -1)
        ends[chosen] = cue.end
        out.append(chosen)
    return out


def _render_title(session: _Session, *, track: str, start: int, duration: int,
                  elements: list, base: dict | None, base_text: str,
                  text_of, preset: str = "", mark_label: str = "",
                  reorder: bool = False, plate: dict | None = None,
                  plate_animation: str = "", effects_style: dict | None = None,
                  clip_spec: dict | None = None,
                  fade_animation: dict | None = None,
                  cue_animation: bool = False) -> int:
    """建一条 Title：基础层 → 其它层 → 排序/底板 → 动效 → 标记。

    字幕、人名条、图文卡最后落到的宿主对象都是同一种东西，只是取字、
    层序和动效不同。这里收拢“建对象 + 加层 + 可见 + 压底板 + 标记”，
    调用方只负责准备元素、文本和收尾参数。
    """
    base_set = tplmod.text_params(base) if base is not None else []
    result = session.call("title.add", preset=preset or session.doc.preset,
                          track=track, at=int(start), duration=int(duration),
                          text=base_text, set=base_set)
    clip_id = added_clip_id(result)
    if clip_id <= 0:
        return 0
    if mark_label:
        session.mark_clip(clip_id, mark_label)
    layer_ids = {}
    if base is not None:
        layer_ids[base.get("id")] = 0
    for element in elements:
        if base is not None and element is base:
            continue
        if element.get("kind") == "shape":
            layer = session.call("title.layer_add", clip=clip_id, kind="shape",
                                 shape=element.get("shape", "rect"),
                                 set=tplmod.shape_params(element))
        else:
            value = text_of(element)
            if not value:
                continue
            layer = session.call("title.layer_add", clip=clip_id, kind="text",
                                 duplicate=0, text=value,
                                 set=tplmod.text_params(element))
        layer_id = int(layer.get("layer") or 0)
        if layer_id <= 0:
            continue
        session.call("title.layer_set", clip=clip_id, layer=layer_id, visible=True)
        layer_ids[element.get("id")] = layer_id
    order = [layer_ids[element.get("id")] for element in elements
             if element.get("id") in layer_ids]
    if reorder:
        _order_layers(session, clip_id, order)
    plate_id = layer_ids.get(plate.get("id")) if plate is not None else 0
    if plate_id:
        session.ensure_plate_bottom(clip_id, plate_id)
        session.apply_plate_keys(clip_id, plate_id, plate,
                                 plate_animation, start, 0, duration)
    if cue_animation and base is not None:
        session.apply_intro_outro(clip_id, 0,
                                  docmod.load_animation(plate_animation),
                                  start, duration,
                                  base_x=base.get("x"), base_y=base.get("y"),
                                  base_size=base.get("size"))
    if fade_animation:
        _apply_card_fade(session, clip_id, order, start, duration, fade_animation)
    if effects_style is not None:
        session.apply_effects(clip_id, effects_style)
    if clip_spec is not None:
        session.clip_effects(clip_id, clip_spec, start)
    return clip_id


def publish_clips(session: _Session, clip: dict | None = None) -> None:
    document = session.doc
    tracks = session.tracks()
    base = session.resolve_clip_track(clip, lambda: tracks[0], T("字幕"))
    tracks = session.lane_tracks(base, len(tracks))
    chosen = [cue for cue in document.cues if session.cue_selected(cue)]
    todo = [cue for cue in chosen if cue.duration() > 0 and cue.text.strip()]
    suppressed_cues = rundown.suppression_map(document)["cues"]
    visible = [cue for cue in todo if int(cue.uid) not in suppressed_cues]
    session.report.skipped = len(chosen) - len(visible)
    # 被完整覆盖的逐条字幕：删旧剪辑、记下抑制状态，不占车道。
    for cue in todo:
        if int(cue.uid) not in suppressed_cues:
            continue
        if cue.clip:
            session.delete_clip(int(cue.clip))
        cue.clip, cue.layer, cue.block = 0, 0, 0
        style = session.style(cue.style)
        local_clip = clip or tplmod.clip_by_role(tplmod.normalize(style))
        session.mark(cue, style, local_clip, suppressed=True)
    lanes = _lanes(visible, len(tracks))

    ranges = {}
    for cue, lane in zip(visible, lanes):
        ranges.setdefault(tracks[lane], []).append(
            (document.anchor + cue.start, document.anchor + cue.end))
    session.clear_retired()
    session.check_occupancy(ranges)
    if session.rebuild:
        session.report.notes.append(T("逐条模式：每句对应一个剪辑，样式可直接修改剪辑；无需重建发布"))

    pending = []
    for cue, lane in zip(visible, lanes):
        style = session.style(cue.style)
        local_clip = clip or tplmod.clip_by_role(tplmod.normalize(style))
        text_element, _extras, _plate = session.parts(style, clip=local_clip)
        shown = session.shown(cue, local_clip, text_element)
        if (cue.is_published(shown) and not session.rebuild
                and not session.style_changed(cue)):
            session.report.skipped += 1
            continue
        old = cue.pub or {}
        if session.rebuild and cue.clip and cue.block == 0:
            # 逐条模式一句一个剪辑，样式就在剪辑上，没有“副本”可重建
            session.report.skipped += 1
            continue
        if cue.clip and old and cue.block == 0 and not session.rebuild:
            same_time = old.get("start") == cue.start and old.get("end") == cue.end
            same_look = (old.get("style") == cue.style and old.get("motion") == cue.motion
                         and not session.style_changed(cue))
            same_shown = old.get("shown") == shown
            if same_look and same_time and not same_shown:
                # 只改字（或改了去标点开关）：title.set + 标记，稍后合并成 batch
                pending.append({
                    "command": "title.set",
                    "arguments": {"clip": int(cue.clip), "text": shown},
                })
                pending.append({
                    "command": "clip.set",
                    "arguments": {"clip": int(cue.clip), "name": MARK_SUBTITLE},
                })
                session.report.updated += 1
                session.mark(cue, style, local_clip)
                continue
            if same_look and same_shown and not same_time:
                # 只改了时间：移动 + 改尾，不重建
                session.move_clip(cue, old)
                session.mark_clip(cue.clip, MARK_SUBTITLE)
                session.report.updated += 1
                session.mark(cue, style, local_clip)
                continue
            if same_look and same_time:
                # 只动了标点（去标点后上屏内容没变）：不必改剪辑
                session.mark(cue, style, local_clip)
                continue
        if pending:
            session.batch(pending, T("逐条改字"))
            pending = []
        if cue.clip:
            session.delete_clip(cue.clip)
            session.report.updated += 1
        else:
            session.report.added += 1
        start = document.anchor + cue.start
        duration = int(cue.duration())
        extras, plate = _extras, _plate
        clip_id = _render_title(
            session, track=tracks[lane], start=start, duration=duration,
            elements=extras, base=text_element, base_text=shown,
            text_of=lambda element: session.element_text(
                element, cue=cue, clip=local_clip, inherit_bind=False),
            preset=document.preset, mark_label=MARK_SUBTITLE,
            plate=plate, plate_animation=str(style.get("animation") or ""),
            effects_style=style, clip_spec=local_clip, cue_animation=True)
        if clip_id <= 0:
            raise KinoError("publish", T("宿主未返回新标题的剪辑 id"))
        cue.clip = clip_id
        cue.layer = 0
        cue.block = 0
        session.mark(cue, style, local_clip)

    if pending:
        session.batch(pending, T("逐条改字"))


# ---------------------------------------------------------------------------
# 一段话一个剪辑（块模式）
# ---------------------------------------------------------------------------


def publish_blocks(session: _Session, clip_spec: dict | None = None) -> None:
    document = session.doc
    suppressed_cues = rundown.suppression_map(document)["cues"]
    tracks = session.tracks()
    track = session.resolve_clip_track(clip_spec, lambda: tracks[0], T("字幕"))
    chosen = [cue for cue in document.cues if session.cue_selected(cue)]
    todo = [cue for cue in chosen if cue.duration() > 0 and cue.text.strip()]
    session.report.skipped = len(chosen) - len(todo)
    if not todo:
        return
    if session.segment is not None:
        clip_ids = {int(cue.clip) for cue in chosen if cue.clip}
        mixed = [cue for cue in document.cues
                 if cue.clip and int(cue.clip) in clip_ids and not session.cue_selected(cue)]
        if mixed:
            raise KinoError("segment_publish_mixed",
                            T("段落发布遇到跨段共享剪辑，请改用整体发布"))

    start = document.anchor
    groups = rundown.block_groups(document, todo)
    session.clear_retired()
    session.check_occupancy({track: [(start + group[0].start,
                                      start + max(cue.end for cue in group))
                                    for group in groups]})
    if len(groups) > 1:
        session.report.notes.append(T("分 %d 块（按段落/内容/样式，每块最多 %d 句）")
                                    % (len(groups), max(len(group) for group in groups)))
    session.clear_markers()

    # 一个块能不能就地改文本：结构没变、且这个剪辑只被这几句用。
    by_clip = {}
    for cue in document.cues:
        if cue.clip:
            by_clip.setdefault(cue.clip, []).append(cue)
    plan = []
    for index, group in enumerate(groups, start=1):
        clip = group[0].clip
        members = by_clip.get(clip, []) if clip else []
        style = session.style(group[0].style)
        text, extras, plate = session.parts(style, clip=clip_spec)
        digest = docmod.style_hash(style)
        effects = session.effects_hash(style, clip_spec)
        structure = session.structure_hash(style, clip_spec)
        # 结构没变 = 位置/样式 id/动效都与上次一致（文本不算：可就地改）。
        # 基础层/某句副本被删、底板不在最底：都不能直接走增量
        has_base, plate_fix, layer_ids = ((True, False, set()) if clip <= 0
                                          else session.block_layer_state(clip, plate))
        layers_ok = all(int(cue.layer) in layer_ids for cue in group)
        structure_same = (has_base
                          and len(members) == len(group)
                          and {id(cue) for cue in members} == {id(cue) for cue in group}
                          and all(cue.clip == clip and cue.layer > 0 and cue.block > 0
                                  and cue.pub
                                  and cue.pub.get("start") == cue.start
                                  and cue.pub.get("end") == cue.end
                                  and cue.pub.get("style") == cue.style
                                  and cue.pub.get("motion") == cue.motion
                                  and cue.pub.get("structure_hash") == structure
                                  and bool(cue.pub.get("suppressed"))
                                  == (int(cue.uid) in suppressed_cues)
                                  for cue in group))
        style_same = all((cue.pub or {}).get("style_hash") == digest for cue in group)
        effects_same = all((cue.pub or {}).get("effects_hash") == effects for cue in group)
        # 底板启用却不在最底（或根本没建）：旧版本踩过这个坑，自动修一次
        patchable = bool(clip > 0 and structure_same and layers_ok and style_same
                         and effects_same and not session.rebuild and not plate_fix)
        # refresh 只刷基础层文字与底板；模板里还有别的元素时它顾不过来，整块重建
        extras_ok = not any(element is not plate and element.get("enabled", True)
                            for element in extras)
        # 原地刷新：结构没变、只是样式变了（或要求按宿主重做）；特效变了走整块重建
        refresh = bool(clip > 0 and members and structure_same and not patchable
                       and effects_same and extras_ok)
        plan.append((index, group, clip, patchable, refresh, text, extras, plate))

    # 要重建的块：先删它们共用的剪辑，再把记录清掉。
    doomed = {}
    for _index, group, clip, patchable, refresh, _text, _extras, _plate in plan:
        if patchable or refresh or clip <= 0:
            continue
        doomed.setdefault(clip, []).extend(group)
    for clip, cues in doomed.items():
        session.delete_clip(clip)
        # 这条剪辑上记录过的所有句子都清掉，不然同组里没被收集的 cue 还挂着死 id
        for cue in by_clip.get(clip, cues):
            cue.clip = 0
            cue.layer = 0
            cue.block = 0
            cue.pub = None

    pending = []
    for index, group, clip, patchable, refresh, text, extras, plate in plan:
        if session.progress is not None:
            session.progress(index, len(plan))
        style = session.style(group[0].style)
        if patchable:
            for cue in group:
                shown = session.shown(cue, clip_spec)
                if (cue.pub or {}).get("shown") != shown:
                    pending.append({
                        "command": "title.layer_set",
                        "arguments": {"clip": int(clip), "layer": int(cue.layer),
                                      "text": shown},
                    })
                    session.report.updated += 1
                cue.block = index
                session.mark(cue, style, clip_spec,
                             suppressed=int(cue.uid) in suppressed_cues)
            continue

        if pending:
            session.batch(pending, T("块内改字"))
            pending = []

        if refresh:
            # 原地刷新：剪辑与基础层保留；以台子/文件为准时先把样式写到基础层
            session.refresh_block(clip, group, style, start, apply_style=not session.rebuild,
                                  clip=clip_spec)
            for cue in group:
                cue.block = index
            continue

        block_start = group[0].start
        block_end = max(cue.end for cue in group)
        duration = max(1, block_end - block_start)

        # 空文本 → 基础层依然拿到剪辑名（时间线上看得见是哪一块），随后被隐藏。
        result = session.call("title.add", preset=document.preset, track=track,
                              at=int(start + block_start), duration=int(duration),
                              text=T("字幕块 %d") % index,
                              set=tplmod.text_params(text))
        clip_id = int((result.get("clip") or {}).get("id") or 0)
        if clip_id <= 0:
            raise KinoError("publish", T("宿主未返回新标题的剪辑 id"))
        session.mark_clip(clip_id, MARK_SUBTITLE)
        session.report.blocks += 1
        session.report.added += len(group)
        session.marker(start + block_start, T("字幕块 %d") % index)

        # 基础层只当画布兼“唯一款式源”：隐藏它，所有句子都是它的副本。
        session.call("title.layer_set", clip=clip_id, layer=0, visible=False)
        # 特效是剪辑级的，所以一块共用第一句的样式栈（块内句子不能各自带特效）。
        session.apply_effects(clip_id, style)
        session.clip_effects(clip_id, clip_spec or {}, int(start + block_start))

        # 底板与其他元素：按模板顺序加层（底板最后再压回最底）
        plate_id = 0
        for element in extras:
            if element.get("kind") == "shape":
                layer = session.call("title.layer_add", clip=clip_id, kind="shape",
                                     shape=element.get("shape", "rect"),
                                     set=tplmod.shape_params(element))
            else:
                first_cue = group[0] if group else None
                text_value = (session.element_text(element, cue=first_cue, clip=clip_spec,
                                                   inherit_bind=False)
                              if first_cue else element.get("text", ""))
                if not text_value:
                    continue
                layer = session.call("title.layer_add", clip=clip_id, kind="text",
                                     text=text_value, duplicate=0,
                                     set=tplmod.text_params(element))
                session.call("title.layer_set", clip=clip_id,
                             layer=int(layer.get("layer") or 0), visible=True)
            if element is plate:
                plate_id = int(layer.get("layer") or 0)

        for cue in group:
            # 一句 = 基础层的副本 + 文本 + 显隐关键帧
            suppressed = int(cue.uid) in suppressed_cues
            layer_id = session.add_cue_layer(clip_id, cue, start, block_start, duration,
                                             style, text, clip_spec, suppressed=suppressed)
            cue.clip = clip_id
            cue.layer = layer_id
            cue.block = index
            session.mark(cue, style, clip_spec, suppressed=suppressed)

        # 副本会把底板顶到最上层；把底板压回最底（并重打底板的出入场）
        if plate_id:
            session.ensure_plate_bottom(clip_id, plate_id)
            session.apply_plate_keys(clip_id, plate_id, plate or {}, style.get("animation"),
                                     start, block_start, duration)

    if pending:
        session.batch(pending, T("块内改字"))


# ---------------------------------------------------------------------------


def _representation_mismatch(document) -> bool:
    """已发布的形态与当前模式不符（比如块发布的还在，却切到了逐条）。"""
    if document.mode == "block":
        return any(cue.clip and cue.block == 0 for cue in document.cues)
    return any(cue.block > 0 for cue in document.cues)


def _nameplate_groups(document, merge_gap: int) -> list:
    """把同一人的连续句子并成一条：返回 [{speaker, start, end}]。"""
    groups: list = []
    for cue in sorted(document.cues, key=lambda item: item.start):
        if cue.kind not in ("sync", "live") or not cue.speaker.strip() or cue.duration() <= 0:
            continue
        if groups and groups[-1]["speaker"] == cue.speaker \
                and cue.start - groups[-1]["end"] <= merge_gap:
            groups[-1]["end"] = cue.end
            continue
        groups.append({"speaker": cue.speaker, "start": cue.start, "end": cue.end})
    return groups


def publish_nameplates(session: _Session) -> None:
    """同期声/现场声的姓名条：第二条视频轨上的独立 Title，同人连续句合并。

    没变化时原地跳过：反复发布会把旧剪辑全删了重建，宿主里手调的出入点/关键帧
    会丢；时间、说话人、样式或轨道任一变化才重建。
    """
    document = session.doc
    spec = docmod.nameplate_spec_for(document)
    clip = tplmod.clip_by_role(spec, "nameplate") or {}
    text_element, extras, plate = session.parts(spec, "nameplate")
    anim = docmod.load_animation(spec.get("animation"))
    groups = _nameplate_groups(document, int(spec.get("merge_gap_frames") or 50))
    old = [int(value) for value in document.nameplate_clips]
    old_plates = [int(value) for value in document.plate_clips
                  if document.plate_owners.get(str(value), "") == "nameplate"]
    if not document.nameplate or not groups:
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("nameplate")
        document.nameplate_clips = []
        document.nameplate_sig = ""
        if document.nameplate and not groups:
            session.report.notes.append(T("人名条：无带说话人的同期声/现场声，已跳过"))
        return
    plate_source = session.clip_plate(clip, style=spec)
    pinned = bool(session.explicit_track(clip, "track"))
    base = document.tracks[-1] if document.tracks else "V1"
    own = set(old)
    # 人名条自己的旧轨不算“更高”，否则每次重发都会往上爬一条。
    mine = own | set(old_plates)
    used = [value for value in
            list(document.card_clips) + list(document.static_clips) + list(document.plate_clips)
            if int(value) not in mine]
    top = session.highest_clip_track(used)
    if top and base.startswith("V") and base[1:].isdigit() and top.startswith("V") \
            and top[1:].isdigit() and int(top[1:]) > int(base[1:]):
        base = top
    plate_track = ""
    if document.nameplate_track:
        track = document.nameplate_track if document.nameplate_track in session.track_names() else ""
        if not track:
            session.report.notes.append(T("人名条：指定的轨道不存在，暂不生成"))
            return
        if plate_source:
            plate_track = session.resolve_plate_track(clip, lambda: "", track, T("人名条"))
            if not plate_track and not session.explicit_track(clip, "plate_track"):
                plate_track = session.free_track_between(base, track, own)
            if not plate_track:
                session.report.notes.append(
                    T("人名条：文字轨已锁定，下方无可用空轨作底板，本次不添加底板"))
    elif pinned:
        try:
            track = session.require_track(session.explicit_track(clip, "track"), T("人名条"))
        except KinoError:
            session.report.notes.append(T("人名条：指定的轨道不存在，暂不生成"))
            return
        if plate_source:
            plate_track = session.resolve_plate_track(clip, lambda: "", track, T("人名条"))
            if not plate_track and not session.explicit_track(clip, "plate_track"):
                plate_track = session.free_track_between(base, track, own)
            if not plate_track:
                session.report.notes.append(
                    T("人名条：文字轨已锁定，下方无可用空轨作底板，本次不添加底板"))
    else:
        if plate_source:
            plate_track = session.resolve_plate_track(
                clip, lambda: session.free_track_above(base, own, skip_busy=False), "", T("人名条"))
        track = session.resolve_clip_track(
            clip, lambda: session.free_track_above(plate_track or base, own, skip_busy=False),
            T("人名条"))
    if not track:
        session.report.notes.append(T("人名条：指定的轨道不存在，暂不生成"))
        return
    if plate_track and plate_track == track:
        session.report.notes.append(T("人名条：底板轨与文字轨相同，本次不添加底板"))
        plate_track = ""
    bind = (text_element or {}).get("bind") or clip.get("bind") or "cue.speaker"
    lead = int(spec.get("lead_frames") or 0)
    lag = int(spec.get("lag_frames") or 0)
    spans = []
    for group in groups:
        origin = max(0, int(document.anchor) + group["start"] - lead)
        duration = max(1, group["end"] - group["start"] + lead + lag)
        spans.append((origin, origin + duration))
    # 先确认轨上没别人的剪辑，再删旧的；否则旧条删了、新条放不下，留下半发布状态。
    ranges = {track: spans}
    if plate_track:
        ranges[plate_track] = spans
    session.check_occupancy(ranges, old + old_plates)
    sig = docmod.style_hash([tplmod.normalize(spec), groups, track, plate_track, bind,
                             lead, lag, document.preset, document.clean_punctuation,
                             document.anchor])
    if document.nameplate_sig == sig \
            and session.clips_exist(old + old_plates, [track, plate_track or track]):
        session.report.notes.append(T("人名条：%d 条无变化，跳过重建") % len(old))
        return
    for clip_id in old:
        session.delete_clip(int(clip_id))
    session.delete_plates("nameplate")
    document.nameplate_clips = []
    built_ok = True
    for group in groups:
        origin = max(0, int(document.anchor) + group["start"] - lead)
        duration = max(1, group["end"] - group["start"] + lead + lag)
        text = session.element_text(text_element, cue=None, clip=clip,
                                    speaker=group["speaker"])
        result = session.call("title.add", preset=document.preset, track=track,
                              at=int(origin), duration=int(duration), text=text,
                              set=tplmod.text_params(text_element))
        clip_id = int((result.get("clip") or {}).get("id") or 0)
        if clip_id <= 0:
            built_ok = False
            session.report.errors.append(
                T("人名条「%s」创建失败（宿主返回 id 0）") % group["speaker"])
            continue
        session.mark_clip(clip_id, MARK_NAMEPLATE)
        document.nameplate_clips.append(clip_id)
        session.report.nameplates += 1
        # 额外文本层（比如职务单独一层）：各自按自己的 bind 取字，不硬性换行
        for element in extras:
            if element.get("kind") != "text":
                continue
            text = session.element_text(element, cue=None, clip=clip,
                                        speaker=group["speaker"], inherit_bind=False)
            if not text:
                continue
            layer = session.call("title.layer_add", clip=clip_id, kind="text",
                                 text=text, duplicate=0,
                                 set=tplmod.text_params(element))
            session.call("title.layer_set", clip=clip_id,
                         layer=int(layer.get("layer") or 0), visible=True)
        if plate_track:
            media_clip = session.place_plate(plate_source, plate_track, origin, duration)
            if media_clip:
                session.own_plate("nameplate", media_clip)
        # 基础层就是文字：直接给它首尾动画
        session.apply_intro_outro(clip_id, 0, anim, origin, duration,
                                  base_x=text_element.get("x"),
                                  base_y=text_element.get("y"),
                                  base_size=text_element.get("size"))
        session.clip_effects(clip_id, clip, origin)
        if plate is not None:
            layer = session.call("title.layer_add", clip=clip_id, kind="shape",
                                 shape=plate.get("shape", "rect"),
                                 set=tplmod.shape_params(plate))
            plate_id = int(layer.get("layer") or 0)
            session.ensure_plate_bottom(clip_id, plate_id)
            session.apply_intro_outro(clip_id, plate_id, anim, origin, duration,
                                      base_x=plate.get("x"), base_y=plate.get("y"))
    document.nameplate_sig = sig if built_ok else ""


def publish_statics(session: _Session, template: dict) -> None:
    """不复制、绑固定文本的剪辑（角标/台标）：整段一条，放字幕轨上面一条。

    与字幕同一套规则：先确认轨可用，再删旧的；指纹没变就跳过，不反复删建。
    """
    document = session.doc
    normalized = tplmod.normalize(template)
    timed = [cue for cue in document.cues if cue.duration() > 0]
    clips = [clip for clip in tplmod.clips(normalized)
             if clip.get("copies") == "none"
             and str(clip.get("bind") or "").startswith("fixed:")]
    old = [int(value) for value in document.static_clips]
    old_plates = [int(value) for value in document.plate_clips
                  if document.plate_owners.get(str(value), "") == "static"]
    if not timed or not clips:
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("static")
        document.static_clips = []
        document.static_sig = ""
        return
    base = document.tracks[-1] if document.tracks else "V1"
    mine = set(old) | set(old_plates)
    top = session.highest_clip_track(
        [value for value in list(document.card_clips) + list(document.plate_clips)
         + list(document.nameplate_clips) if int(value) not in mine])
    if top and top.startswith("V") and top[1:].isdigit() and base.startswith("V") \
            and base[1:].isdigit() and int(top[1:]) > int(base[1:]):
        base = top
    if base == "V1":
        session.report.notes.append(T("固定文本：需要第二条视频轨，暂不生成"))
        return
    first = min(cue.start for cue in timed)
    last = max(cue.end for cue in timed)
    start = int(document.anchor + first)
    duration = max(1, last - first)
    plans = []
    cursor = base
    for index, clip in enumerate(clips):
        text_element, extras, plate = session.parts(template, clip=clip)
        if text_element is None:
            continue
        plate_source = session.clip_plate(clip, style=template)
        pinned = bool(session.explicit_track(clip, "track"))
        plate_track = ""
        if pinned:
            track_for_clip = session.resolve_clip_track(clip, lambda: "", T("固定文本"))
            if not track_for_clip:
                continue
            if plate_source:
                plate_track = session.resolve_plate_track(
                    clip, lambda: "", track_for_clip, T("固定文本"))
                if not plate_track and not session.explicit_track(clip, "plate_track"):
                    plate_track = session.free_track_between(base, track_for_clip, old)
                if not plate_track:
                    session.report.notes.append(
                        T("固定文本：文字轨已锁定，下方无可用空轨作底板，本次不添加底板"))
        else:
            if plate_source:
                plate_track = session.resolve_plate_track(
                    clip, lambda: session.free_track_above(cursor, old, skip_busy=False),
                    "", T("固定文本"))
            track_for_clip = session.resolve_clip_track(
                clip, lambda: session.free_track_above(plate_track or cursor, old,
                                                       skip_busy=False), T("固定文本"))
        if not track_for_clip:
            continue
        if plate_track and plate_track == track_for_clip:
            session.report.notes.append(T("固定文本：底板轨与文字轨相同，本次不添加底板"))
            plate_track = ""
        cursor = track_for_clip
        plans.append((clip, text_element, extras, plate_source, plate_track, track_for_clip))
    if not plans:
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("static")
        document.static_clips = []
        document.static_sig = ""
        return
    ranges = {}
    for clip, text_element, extras, plate_source, plate_track, track_for_clip in plans:
        ranges.setdefault(track_for_clip, []).append((start, start + duration))
        if plate_track:
            ranges.setdefault(plate_track, []).append((start, start + duration))
    session.check_occupancy(ranges, old + old_plates)
    sig = docmod.style_hash([normalized, first, last, document.preset, document.anchor,
                             [(item[0].get("id"), item[5], item[4], item[1].get("bind"))
                              for item in plans]])
    if document.static_sig == sig and session.clips_exist(old + old_plates, list(ranges)):
        session.report.notes.append(T("固定文本：%d 条无变化，跳过重建") % len(old))
        return
    for clip_id in old:
        session.delete_clip(clip_id)
    session.delete_plates("static")
    document.static_clips = []
    built_ok = True
    for clip, text_element, extras, plate_source, plate_track, track_for_clip in plans:
        result = session.call("title.add", preset=document.preset, track=track_for_clip,
                              at=start, duration=duration,
                              text=str(clip.get("bind"))[6:],
                              set=tplmod.text_params(text_element))
        clip_id = int((result.get("clip") or {}).get("id") or 0)
        if clip_id <= 0:
            built_ok = False
            session.report.errors.append(
                T("固定文本「%s」创建失败（宿主返回 id 0）") % clip.get("id"))
            continue
        session.mark_clip(clip_id, MARK_STATIC)
        document.static_clips.append(clip_id)
        session.report.statics += 1
        if plate_track and plate_source:
            media_clip = session.place_plate(plate_source, plate_track, start, duration)
            if media_clip:
                session.own_plate("static", media_clip)
        plate_id = 0
        for element in extras:
            if element.get("kind") == "shape":
                layer = session.call("title.layer_add", clip=clip_id, kind="shape",
                                     shape=element.get("shape", "rect"),
                                     set=tplmod.shape_params(element))
                plate_id = int(layer.get("layer") or 0)
        if plate_id:
            session.ensure_plate_bottom(clip_id, plate_id)
        session.apply_effects(clip_id, template)
        session.clip_effects(clip_id, clip, start)
    document.static_sig = sig if built_ok else ""


def _vnum(name) -> int:
    return int(name[1:]) if name and name[:1] == "V" and name[1:].isdigit() else 0


def publish_aux_per_cue(session: _Session, template: dict) -> None:
    """非字幕剪辑的 `copies: per_cue`：一个 cue 一条，落在字幕之上的独立轨。

    与固定文本同一套规则：先确认轨道可用，再删旧的；指纹没变就跳过，不反复删建。
    每条 clip 各占一组车道（`document.lanes` 条），文本按元素级/剪辑级 `bind` 取值。
    """
    document = session.doc
    normalized = tplmod.normalize(template)
    timed = sorted((cue for cue in document.cues
                    if cue.duration() > 0 and cue.text.strip()),
                   key=lambda cue: (cue.start, cue.end))
    clips = [clip for clip in tplmod.clips(normalized)
             if clip.get("role") != "subtitle" and clip.get("copies") == "per_cue"]
    old = [int(value) for value in document.aux_clips]
    old_plates = [int(value) for value in document.plate_clips
                  if document.plate_owners.get(str(value), "") == "aux"]
    if not timed or not clips:
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("aux")
        document.aux_clips = []
        document.aux_sig = ""
        return

    base = document.tracks[-1] if document.tracks else "V1"
    mine = set(old) | set(old_plates)
    top = session.highest_clip_track(
        [value for value in list(document.card_clips) + list(document.plate_clips)
         + list(document.nameplate_clips) + list(document.static_clips)
         if int(value) not in mine])
    if top and _vnum(top) > _vnum(base):
        base = top
    if base == "V1":
        session.report.notes.append(T("辅助逐条：需要第二条视频轨，暂不生成"))
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("aux")
        document.aux_clips = []
        document.aux_sig = ""
        return

    lanes = max(1, int(document.lanes))
    own = set(old)
    cursor = base
    plans = []
    for clip in clips:
        text_element, extras, plate = session.parts(normalized, clip=clip)
        if text_element is None:
            continue
        bind = text_element.get("bind") or clip.get("bind") or "cue.text"
        rows = []
        for cue in timed:
            text = session.element_text(text_element, cue=cue, clip=clip)
            if text.strip():
                rows.append((cue, text))
        if not rows:
            continue
        plate_source = session.clip_plate(clip, style=normalized)
        pinned = bool(session.explicit_track(clip, "track"))
        tracks = []
        if pinned:
            first = session.resolve_clip_track(clip, lambda: "", T("辅助逐条"))
            if first:
                tracks = session.lane_tracks(first, lanes)
        else:
            for _ in range(lanes):
                track = session.free_track_above(cursor, own, skip_busy=False)
                if not track:
                    break
                tracks.append(track)
                cursor = track
        tracks = [track for track in tracks if track]
        if not tracks:
            session.report.notes.append(T("辅助逐条 %s：未找到可用轨道，已跳过") % clip.get("id"))
            continue
        plate_track = ""
        if plate_source:
            if pinned:
                plate_track = session.resolve_plate_track(
                    clip, lambda: "", tracks[0], T("辅助逐条"))
                if not plate_track and not session.explicit_track(clip, "plate_track"):
                    plate_track = session.free_track_between(base, tracks[0], own)
                if not plate_track:
                    session.report.notes.append(
                        T("辅助逐条 %s：文字轨已锁定，下方无可用空轨作底板") % clip.get("id"))
            else:
                plate_track = session.resolve_plate_track(
                    clip, lambda: session.free_track_above(base, own, skip_busy=False),
                    "", T("辅助逐条"))
            if plate_track and plate_track in tracks:
                session.report.notes.append(
                    T("辅助逐条 %s：底板轨与文字轨相同，本次不添加底板") % clip.get("id"))
                plate_track = ""
        lane_of = _lanes([cue for cue, _text in rows], len(tracks))
        ranges = {}
        for (cue, _text), lane in zip(rows, lane_of):
            ranges.setdefault(tracks[lane], []).append(
                (document.anchor + cue.start, document.anchor + cue.end))
        if plate_track:
            for cue, _text in rows:
                ranges.setdefault(plate_track, []).append(
                    (document.anchor + cue.start, document.anchor + cue.end))
        session.check_occupancy(ranges, own | set(old_plates))
        plans.append((clip, text_element, extras, plate, plate_source, plate_track,
                      tracks, rows, lane_of, bind))
    if not plans:
        for clip_id in old:
            session.delete_clip(clip_id)
        session.delete_plates("aux")
        document.aux_clips = []
        document.aux_sig = ""
        return

    sig = docmod.style_hash([
        normalized,
        [(cue.start, cue.end, cue.text, cue.speaker) for cue in timed],
        [(item[0].get("id"), item[5], item[6], item[9]) for item in plans],
        document.preset, document.clean_punctuation, document.anchor,
    ])
    all_tracks = {track for item in plans for track in item[6]}
    all_tracks |= {item[5] for item in plans if item[5]}
    if document.aux_sig == sig and session.clips_exist(old + old_plates, all_tracks):
        session.report.notes.append(T("辅助逐条：%d 条无变化，跳过重建") % len(old))
        return
    for clip_id in old:
        session.delete_clip(clip_id)
    session.delete_plates("aux")
    document.aux_clips = []
    anim = docmod.load_animation(normalized.get("animation"))
    built_ok = True
    for clip, text_element, extras, plate, plate_source, plate_track, tracks, rows, lane_of, bind in plans:
        for (cue, text), lane in zip(rows, lane_of):
            start = int(document.anchor + cue.start)
            duration = int(cue.duration())
            result = session.call("title.add", preset=document.preset, track=tracks[lane],
                                  at=start, duration=duration, text=text,
                                  set=tplmod.text_params(text_element))
            clip_id = int((result.get("clip") or {}).get("id") or 0)
            if clip_id <= 0:
                built_ok = False
                session.report.errors.append(
                    T("辅助逐条「%s」创建失败（宿主返回 id 0）") % clip.get("id"))
                continue
            session.mark_clip(clip_id, MARK_AUX)
            document.aux_clips.append(clip_id)
            session.report.auxiliaries += 1
            session.apply_intro_outro(clip_id, 0, anim, start, duration,
                                      base_x=text_element.get("x"),
                                      base_y=text_element.get("y"),
                                      base_size=text_element.get("size"))
            # 额外文本层（如第二条说明）：各自按自己的 bind 取值，不硬性换行
            for element in extras:
                if element.get("kind") != "text":
                    continue
                extra_text = session.element_text(element, cue=cue, clip=clip,
                                                  inherit_bind=False)
                if not extra_text:
                    continue
                layer = session.call("title.layer_add", clip=clip_id, kind="text",
                                     text=extra_text, duplicate=0,
                                     set=tplmod.text_params(element))
                session.call("title.layer_set", clip=clip_id,
                             layer=int(layer.get("layer") or 0), visible=True)
            if plate_track and plate_source:
                media_clip = session.place_plate(plate_source, plate_track, start, duration)
                if media_clip:
                    session.own_plate("aux", media_clip)
            plate_id = 0
            for element in extras:
                if element.get("kind") == "shape":
                    layer = session.call("title.layer_add", clip=clip_id, kind="shape",
                                         shape=element.get("shape", "rect"),
                                         set=tplmod.shape_params(element))
                    plate_id = int(layer.get("layer") or 0)
            if plate_id:
                session.ensure_plate_bottom(clip_id, plate_id)
            session.clip_effects(clip_id, clip, start)
    document.aux_sig = sig if built_ok else ""


def publish_plate_media(session: _Session, template: dict) -> None:
    """字幕剪辑的动画底板：按块放到指定/腾出来的那条轨上。"""
    document = session.doc
    clip = tplmod.clip_by_role(tplmod.normalize(template), "subtitle") or {}
    plate = session.clip_plate(clip, style=template)
    if not plate:
        session.delete_plates("subtitle")
        return
    pinned = session.explicit_track(clip, "track")
    track = session.resolve_plate_track(clip, lambda: document.plate_track or "",
                                        pinned, T("字幕底板"))
    if not track:
        if pinned and not session.explicit_track(clip, "plate_track"):
            session.report.notes.append(T("字幕底板：字幕轨已锁定，底板需指定「底板轨」"))
        return
    text_tracks = {pinned} if pinned else set(document.tracks)
    if track in text_tracks:
        session.report.notes.append(T("字幕底板：底板轨不可与文字轨相同（%s）") % track)
        return
    spans = list(session.plate_spans())
    if not spans:
        return
    old_plates = [int(value) for value in document.plate_clips
                  if document.plate_owners.get(str(value), "subtitle") == "subtitle"]
    ranges = {track: [(start, start + duration) for start, duration in spans]}
    session.check_occupancy(ranges, old_plates)
    session.delete_plates("subtitle")
    for start, duration in spans:
        clip_id = session.place_plate(plate, track, start, duration)
        if clip_id:
            session.own_plate("subtitle", clip_id)
            session.report.plates += 1


def _cue_value(cue, key: str) -> str:
    """把 `cue.text` / `cue.speaker[.name|.title]` 解析成字符串。"""
    if cue is None:
        return ""
    if key == "text":
        return str(cue.text or "")
    if key == "speaker":
        return str(cue.speaker or "")
    if key == "kind":
        return str(cue.kind or "")
    if key in ("speaker.name", "speaker.title"):
        parts = str(cue.speaker or "").split()
        if not parts:
            return ""
        if key == "speaker.name":
            return parts[-1]
        return " ".join(parts[:-1])
    return ""


def _source_value(source: str, cue=None, strip: bool = False, speaker: str = "") -> str | None:
    """槽位数据源：cue.* / fixed:*；field:* 由卡片文本自己查字段。

    返回 None 表示“没有取到”，让调用方继续走 fallback / 元素自带文本；
    返回空串表示“明确为空”，同样会被当作无值处理。
    """
    source = str(source or "").strip()
    if not source:
        return None
    if source.startswith("fixed:"):
        return source[6:]
    if source.startswith("field:"):
        return None
    if not source.startswith("cue."):
        return None
    key = source[4:]
    if cue is None:
        if key == "speaker":
            return speaker or None
        if key in ("speaker.name", "speaker.title"):
            parts = str(speaker or "").split()
            if not parts:
                return None
            return parts[-1] if key == "speaker.name" else " ".join(parts[:-1])
        return None
    value = _cue_value(cue, key)
    if not value:
        return None
    if strip and key == "text":
        value = segmentation.strip_punctuation(value)
    return value


def _value_text(value, prefix: str = "") -> str:
    """把槽位值转成上屏文本：列表按行，前缀只在有值时拼。"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        text = "\n".join(str(item) for item in value)
    else:
        text = str(value)
    if text and prefix:
        text = str(prefix) + text
    return text


def _slot_value(spec: str, data: dict | None, cue=None):
    """槽位取值的单点入口：field:* 查字段，其余走 _source_value。"""
    spec = str(spec or "").strip()
    if spec.startswith("field:"):
        return (data or {}).get(spec[6:])
    return _source_value(spec, cue=cue)


def _card_text(card, element: dict, fields: dict | None = None, cue=None) -> str:
    """元素槽位优先；旧规则：元素 id 就是字段名，也支持 bind/文本。"""
    data = card.fields if fields is None else fields
    slot = tplmod.slot_of(element)
    if slot:
        value = _slot_value(slot.get("source"), data, cue)
        if value in (None, ""):
            value = _slot_value(slot.get("fallback"), data, cue)
        if value in (None, ""):
            value = element.get("text")
        text = _value_text(value, slot.get("prefix") or "")
        wrap = int(element.get("wrap") or 0)
        return _wrap_card_text(text, wrap) if wrap > 0 else text
    value = None
    element_id = element.get("id")
    if element_id in (data or {}):
        value = data[element_id]
    if value is None:
        bind = str(element.get("bind") or "")
        if bind.startswith("field:"):
            value = (data or {}).get(bind[6:])
        elif bind.startswith("fixed:"):
            value = bind[6:]
        elif bind.startswith("cue."):
            value = _cue_value(cue, bind[4:]) or None
        else:
            value = element.get("text")
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        text = "\n".join(str(item) for item in value)
    else:
        text = str(value)
    if text and element.get("prefix"):
        text = str(element["prefix"]) + text
    wrap = int(element.get("wrap") or 0)
    return _wrap_card_text(text, wrap) if wrap > 0 else text


def _wrap_card_text(text: str, width) -> str:
    """按字符数折行：宿主不会自动换行，滚动字幕必须自己切。"""
    try:
        width = int(width or 0)
    except (TypeError, ValueError):
        width = 0
    if width <= 0:
        return text
    lines = []
    for raw in text.split("\n"):
        rest = raw
        while len(rest) > width:
            window = rest[:width]
            cut = width
            for index in range(len(window) - 1, 0, -1):
                if window[index] in "，。、；：！？,.;:!?）】」』 ":
                    cut = index + 1
                    break
            lines.append(rest[:cut].rstrip())
            rest = rest[cut:].lstrip()
        lines.append(rest)
    return "\n".join(lines)


def _apply_card_positions(template: dict, positions: dict | None) -> dict:
    """把卡片自己的位置覆盖写进模板（绝对坐标，不修改共享模板文件）。"""
    data = positions if isinstance(positions, dict) else {}
    if not data:
        return template
    for element in template.get("elements") or []:
        override = data.get(str(element.get("id")))
        if not isinstance(override, dict):
            continue
        if "x" in override or "y" in override:
            element["to"] = "frame"
            if "x" in override:
                element["dx"] = float(override["x"]) - 0.5
            if "y" in override:
                element["dy"] = float(override["y"]) - 0.5
        for key in ("w", "h"):
            if key in override:
                element[key] = float(override[key])
    return template


def _order_layers(session: _Session, clip_id: int, desired: list) -> None:
    """把图层排成模板里的顺序（底 → 顶）；`title.add` 的基础层先占 0。"""
    current = [int(item.get("layer") or 0) for item in
               (session.call("title.layer_list", clip=clip_id).get("layers") or [])]
    for target, layer_id in enumerate(desired):
        if layer_id not in current:
            continue
        source = current.index(layer_id)
        delta = target - source
        if delta:
            session.call("title.layer_move", clip=clip_id, layer=layer_id, by=delta)
            current.insert(target, current.pop(source))


def _apply_card_fade(session: _Session, clip_id: int, layer_ids: list,
                     start: int, duration: int, anim: dict) -> None:
    """卡片整体淡入/淡出；关键帧只落在剪辑内部，末端用 end-1。"""
    if not anim or not layer_ids:
        return
    in_frames = max(0, int(anim.get("in_frames") or 0))
    out_frames = max(0, int(anim.get("out_frames") or 0))
    in_interp = str(anim.get("in_interp") or "easeOut")
    out_interp = str(anim.get("out_interp") or "easeIn")
    end = int(start + duration)
    last = max(start + 1, end - 1)
    for layer_id in layer_ids:
        def key(at, value, interp):
            session.call("keyframe.set", clip=clip_id, layer=layer_id,
                         param="layerOpacity", at=int(at),
                         value=docmod.value_text(value), interp=interp)
        if in_frames > 0:
            begin = min(start + in_frames, last)
            if begin > start:
                key(start, 0, in_interp)
                key(begin, 100, in_interp)
        if out_frames > 0:
            begin = max(start + 1, end - out_frames)
            if begin > start + in_frames and begin < last:
                key(begin, 100, out_interp)
                key(last, 0, out_interp)


def _build_static_card(session: _Session, card, template: dict, track: str,
                       start: int, duration: int, fields: dict | None = None,
                       fade: bool = True, cue=None) -> list:
    spec = tplmod.clip_by_role(template, "card") or \
        ((tplmod.clips(template) or [{}])[0])
    elements = tplmod.clip_elements(template, spec, only_enabled=True)
    texts = [element for element in elements if element.get("kind") != "shape"]
    if not texts:
        session.report.notes.append(T("图文卡 %d：模板中无文本元素") % card.id)
        return []
    base = None
    base_text = ""
    for element in texts:
        value = _card_text(card, element, fields, cue)
        if value:
            base, base_text = element, value
            break
    if base is None:
        session.report.notes.append(T("图文卡 %d：主文本为空，跳过") % card.id)
        return []
    clip_id = _render_title(
        session, track=track, start=start, duration=duration,
        elements=elements, base=base, base_text=base_text,
        text_of=lambda element: _card_text(card, element, fields, cue),
        preset=session.doc.preset,
        mark_label="%scard:%d" % (MARK_PREFIX, card.id),
        reorder=True,
        fade_animation=(docmod.load_animation(template.get("animation"))
                        if fade else None))
    return [clip_id] if clip_id else []


def _build_pages_card(session: _Session, card, template: dict, track: str,
                      start: int, duration: int, cue=None) -> list:
    """翻页公告：一条卡拆成 N 条相邻剪辑，页间用宿主转场。"""
    pages = (card.fields or {}).get("pages")
    if not isinstance(pages, list) or not pages:
        session.report.notes.append(T("图文卡 %d：pages 模板缺少 pages 列表") % card.id)
        return []
    count = len(pages)
    step = int(duration) // count
    if step < 1:
        session.report.notes.append(T("图文卡 %d：时长不足，无法分为 %d 页") % (card.id, count))
        return []
    base_fields = {key: value for key, value in (card.fields or {}).items()
                   if key != "pages"}
    config = dict(template.get("card") or {})
    transition = card.transition if isinstance(card.transition, dict) else {}
    kind = str(transition.get("type") or config.get("transition") or "wipe")
    frames = max(1, int(transition.get("frames") or 12))
    clip_ids = []
    previous = False
    for index, page in enumerate(pages):
        fields = copy.deepcopy(base_fields)
        if isinstance(page, dict):
            fields.update(copy.deepcopy(page))
        elif isinstance(page, str):
            fields["body"] = page
        fields["page_label"] = "%d / %d" % (index + 1, count)
        fields["page_index"] = index + 1
        fields["page_count"] = count
        wrap = (template.get("card") or {}).get("wrap")
        for key, value in list(fields.items()):
            if isinstance(value, str) and key not in ("page_label", "page_index", "page_count"):
                fields[key] = _wrap_card_text(value, wrap)
        at = int(start) + index * step
        length = step if index < count - 1 else max(1, int(duration) - step * (count - 1))
        built = _build_static_card(session, card, template, track, at, length,
                                   fields=fields, fade=False, cue=cue)
        if not built:
            session.report.notes.append(
                T("图文卡 %d：第 %d 页无可显示文本，已跳过") % (card.id, index + 1))
            previous = False
            continue
        clip_ids.extend(built)
        if previous:
            if length <= 1:
                session.report.notes.append(
                    T("图文卡 %d：第 %d 页时长不足，无法容纳转场") % (card.id, index + 1))
            else:
                try:
                    session.call("transition.add", clip=built[0], edge="head",
                                 type=kind, duration=min(frames, length - 1))
                except KinoError as error:
                    session.report.notes.append(
                        T("图文卡 %d：第 %d 页转场时长超出（%s），已跳过转场")
                        % (card.id, index + 1, error.message))
        previous = True
    return clip_ids


def _build_scroll_card(session: _Session, card, template: dict, track: str,
                       start: int, duration: int, cue=None) -> list:
    spec = tplmod.clip_by_role(template, "card") or \
        ((tplmod.clips(template) or [{}])[0])
    elements = tplmod.clip_elements(template, spec, only_enabled=True)
    element = tplmod.find(elements, "credits", "") or tplmod.find(elements, "", "text")
    if element is None:
        session.report.notes.append(T("图文卡 %d：滚动模板中无文本元素") % card.id)
        return []
    text = _card_text(card, element, cue=cue)
    if not text:
        session.report.notes.append(T("图文卡 %d：滚动文本为空，跳过") % card.id)
        return []
    text = _wrap_card_text(text, (template.get("card") or {}).get("wrap"))
    clip_id = _render_title(
        session, track=track, start=start, duration=duration,
        elements=[element], base=element, base_text=text,
        text_of=lambda _element: "", preset="title_scroll",
        mark_label="%scard:%d" % (MARK_PREFIX, card.id),
        fade_animation=docmod.load_animation(template.get("animation")))
    if clip_id <= 0:
        return []
    session.call("title.layer_set", clip=clip_id, layer=0, visible=True,
                 set=tplmod.text_params(element) + ["scroll=true"])
    return [clip_id]


def publish_cards(session: _Session) -> None:
    """定时图文卡：人名条/标题条/滚动字幕/翻页公告。"""
    document = session.doc
    document.ensure_cue_uids()
    cards = [card for card in document.timed_cards() if session.card_selected(card)]
    suppressed_cards = rundown.suppression_map(document)["cards"]
    if suppressed_cards:
        kept = []
        for card in cards:
            if int(card.id) not in suppressed_cards:
                kept.append(card)
                continue
            for clip_id in card.clip_ids:
                session.delete_clip(int(clip_id))
                document.card_clips = [value for value in document.card_clips
                                       if int(value) != int(clip_id)]
            card.clip_ids = []
            card.sig = ""
            session.report.skipped += 1
        cards = kept
    # 车道决定叠放顺序：aux < overlay < fullscreen；同车道低优先级在下、
    # 高优先级在上。重叠时 _lanes 会依次给它们不同轨道，于是“车道/优先级”
    # 真正影响宿主轨道，而不只是冲突提示。
    lane_rank = {"aux": 0, "overlay": 1, "fullscreen": 2}
    cards.sort(key=lambda card: (int(card.start),
                                 lane_rank.get(rundown.lane_of(card), 1),
                                 rundown.priority_of(card), int(card.id)))
    if not cards:
        if session.segment is not None:
            session.report.notes.append(
                T("按段落发布：本段无图文卡，未清理其他段落卡片"))
            return
        for clip_id in document.card_clips:
            session.delete_clip(int(clip_id))
        document.card_clips = []
        return
    try:
        slots = rundown.lane_slots(document)
        total = max(1, sum(slots.values()))
        # 先认领旧卡片所在轨：人名条/固定文本后来在上面加轨时，卡片不能被顶走。
        own = {int(value) for card in cards for value in card.clip_ids}
        holders = []
        if own:
            for name in session.kino.video_tracks():
                if any(int(clip.get("id") or 0) in own
                       for clip in session.kino.clip_list(name)):
                    holders.append(name)
        auto_tracks = holders[-total:] if len(holders) >= total \
            else session.card_tracks(total, own)
        track_plan, track_notes = rundown.lane_track_plan(cards, auto_tracks, slots)
        by_card = {int(item["card"].id): item for item in track_plan}
        for note in track_notes:
            if note["reason"] == "fallback":
                session.report.notes.append(
                    T("图文卡 %d：车道 %s 未配置轨道，暂用 %s")
                    % (note["card"], note["lane"], note["track"]))
            else:
                session.report.notes.append(
                    T("图文卡 %d：车道 %s 轨道池已满，暂用 %s（请先在节目单中处理重叠）")
                    % (note["card"], note["lane"], note["track"]))
        plans = []
        for card in cards:
            template = docmod.load_card_template(card.template)
            if not template:
                session.report.notes.append(
                    T("图文卡 %d：找不到模板 %s") % (card.id, card.template or T("（空）")))
                continue
            if not tplmod.supports_driver(template, "single"):
                session.report.notes.append(
                    T("图文卡 %d：模板 %s 不支持单条图文（driver=%s）")
                    % (card.id, card.template or T("（空）"),
                       "/".join(tplmod.infer_driver(template))))
                continue
            mode = tplmod.presentation_of(template)
            if "presentation" not in template \
                    and not (template.get("card") or {}).get("mode") \
                    and str(card.kind) in tplmod.PRESENTATIONS:
                mode = str(card.kind)
            if mode not in tplmod.PRESENTATIONS:
                session.report.notes.append(
                    T("图文卡 %d：未知模式 %s") % (card.id, mode))
                continue
            if card.track:
                track = session.require_track(card.track, T("图文卡"))
            else:
                planned = by_card.get(int(card.id))
                track = planned["track"] if planned is not None else auto_tracks[0]
            start = max(0, int(document.anchor) + int(card.start))
            duration = int(card.end - card.start)
            if duration <= 0:
                continue
            plans.append((card, template, mode, track, start, duration))
        if not plans:
            return
        ranges = {}
        for _card, _template, _mode, track, start, duration in plans:
            ranges.setdefault(track, []).append((start, start + duration))
        # 段落发布时只把本段旧卡当作 own；其他段落的卡片必须被当作占用，避免覆盖。
        session.check_occupancy(
            ranges, own if session.segment is not None else document.card_clips)
        # 已不在任何卡里的旧剪辑先清掉；仍在用的按指纹决定是否重建。
        # 段落发布时无法把“已删除的卡片”映射回段落，因此只做本段内的清理。
        if session.segment is None:
            active = {int(value) for card in cards for value in card.clip_ids}
            for clip_id in document.card_clips:
                if int(clip_id) not in active:
                    session.delete_clip(int(clip_id))
        published = []
        for card, template, mode, track, start, duration in plans:
            cue = None
            if int(card.cue_uid or 0):
                cue = next((item for item in document.cues
                            if int(item.uid) == int(card.cue_uid)), None)
                if cue is None:
                    session.report.errors.append(
                        T("图文卡 %d：绑定的字幕句已不存在，本次按模板字段发布") % card.id)
            elif 0 <= int(card.cue) < len(document.cues):
                cue = document.cues[int(card.cue)]
            template = _apply_card_positions(template, card.positions)
            sig = docmod.style_hash([template, card.fields, card.kind, card.transition,
                                     card.cue_uid, card.positions, start, duration, track,
                                     cue.snapshot() if cue is not None else None,
                                     cue.speaker if cue is not None else None])
            if card.sig == sig and session.clips_exist(card.clip_ids, [track]):
                published.extend(card.clip_ids)
                session.report.skipped += 1
                continue
            for clip_id in card.clip_ids:
                session.delete_clip(int(clip_id))
            card.clip_ids = []
            try:
                if mode == "scroll":
                    built = _build_scroll_card(session, card, template, track, start, duration,
                                               cue=cue)
                elif mode == "pages":
                    built = _build_pages_card(session, card, template, track, start, duration,
                                              cue=cue)
                else:
                    built = _build_static_card(session, card, template, track, start, duration,
                                               cue=cue)
            except KinoError as error:
                built = []
                session.report.errors.append(T("图文卡 %d：%s") % (card.id, error.message))
                session.report.notes.append(T("图文卡 %d 发布失败，已跳过") % card.id)
            card.clip_ids = list(built)
            card.sig = sig if built else ""
            published.extend(built)
            if built:
                session.report.cards += 1
        if session.segment is None:
            document.card_clips = published
        else:
            # 保留其他段落的剪辑，以及本段里因模板缺失而未进入 plans 的旧剪辑。
            planned = {int(plan[0].id) for plan in plans}
            merged = [int(value) for value in document.card_clips
                      if int(value) not in own]
            for card in cards:
                if int(card.id) not in planned:
                    merged.extend(int(value) for value in card.clip_ids)
            merged.extend(int(value) for value in published)
            document.card_clips = list(dict.fromkeys(merged))
    except KinoError as error:
        session.report.errors.append(T("图文卡：%s") % error.message)
        session.report.notes.append(T("图文卡发布中止，字幕不受影响"))
    except Exception as error:      # 卡片是附加功能：坏一张也不能拖垮字幕发布
        session.report.errors.append(T("图文卡：%s") % error)
        session.report.notes.append(T("图文卡发布中止，字幕不受影响"))


def _undo_index(kino) -> int:
    """读宿主当前撤销位置；旧宿主/文件模式读不到就返回 -1。"""
    try:
        return int(kino.call("undo.info").get("index") or 0)
    except KinoError:
        return -1


def _resolve_segment(document, segment):
    """把段落 id 解析成 Segment；None 表示整份文档。"""
    if segment is None:
        return None
    value = int(segment)
    for item in rundown.effective_segments(document):
        if int(item.id) == value:
            return item
    raise KinoError("unknown_segment", T("段落不存在：%s") % value)


def publish(kino: Kino, document: docmod.Document, mode: str | None = None,
            progress=None, rebuild: bool = False, force: bool = False,
            scope: str | None = None, segment=None) -> Report:
    scope = scope if scope in ("all", "subtitle", "nameplate", "card") else "all"
    selected = _resolve_segment(document, segment)
    segment_id = int(selected.id) if selected is not None else None
    docmod.apply_language(document.language or "zh-Hans")
    document.mode = mode or document.mode or "block"
    session = _Session(kino, document)
    session.segment = selected
    session.report.undo_before = _undo_index(kino)
    session.report.conflicts = rundown.preflight(document, scope=scope,
                                                 segment_id=segment_id)
    chosen_cues = [cue for cue in document.cues if session.cue_selected(cue)]
    has_cues = any(cue.duration() > 0 and cue.text.strip() for cue in chosen_cues)
    wants_subtitle = scope in ("all", "subtitle") and (selected is None or has_cues)
    wants_nameplate = scope in ("all", "subtitle", "nameplate") and selected is None
    if selected is not None:
        session.report.notes.append(
            T("按段落发布：仅更新本段字幕与图文卡；人名条、固定文本、辅助逐条、动画底板与已删除的孤立剪辑不作处理"))
    session.progress = progress
    session.rebuild = rebuild
    wants_card = scope in ("all", "card")
    # 轨道引用先校验（含会发布的 cue 样式与人名条）：缺轨时一条命令都不发，别删完旧剪辑才发现。
    style_ids = ({cue.style or document.style for cue in chosen_cues
                  if cue.duration() > 0 and cue.text.strip()} or {document.style})
    if wants_subtitle:
        for style_id in style_ids:
            style = session.style(style_id)
            session.validate_track_refs(style)
            if not tplmod.supports_driver(style, "sequence"):
                session.report.notes.append(
                    T("样式 %s 不支持连续字幕（driver=%s），仍按旧路径发布")
                    % (style_id, "/".join(tplmod.infer_driver(style))))
    has_speaker = any(cue.kind in ("sync", "live") and cue.speaker.strip()
                      and cue.duration() > 0 for cue in chosen_cues)
    if wants_nameplate and document.nameplate and has_speaker:
        spec = docmod.nameplate_spec_for(document)
        session.validate_track_refs(spec)
        if not tplmod.supports_driver(spec, "merged"):
            session.report.notes.append(
                T("人名条模板不支持合并驱动（driver=%s），仍按旧路径发布")
                % "/".join(tplmod.infer_driver(spec)))
    # copies 是唯一真源，必须先于 force 判断：否则“块 → 逐条”切换时会沿用
    # 旧 mode 算出 force=False，旧块剪辑不删，新逐条剪辑叠上去变重影。
    first_cue = min(chosen_cues, key=lambda cue: (cue.start, cue.end, cue.uid)) \
        if chosen_cues else None
    first_style = (session.style(first_cue.style or document.style)
                   if first_cue is not None else {})
    clip_spec = tplmod.clip_by_role(tplmod.normalize(first_style), "subtitle")
    copies = (clip_spec or {}).get("copies")
    if wants_subtitle and copies in ("per_block", "per_cue"):
        document.mode = "clips" if copies == "per_cue" else "block"
    session.report.mode = document.mode
    moved = (document.anchor_published >= 0
             and int(document.anchor_published) != int(document.anchor))
    if selected is not None and (force or session.replanned or moved
                                 or session.track_plan_stale()
                                 or _representation_mismatch(document)):
        raise KinoError(
            "segment_publish_requires_full",
            T("按段落发布需整体发布：模式、锚点或轨道已变化"))
    if wants_subtitle or wants_nameplate:
        session.replan_tracks_if_stale()
    if wants_subtitle:
        # 轨道被删/改号后，旧剪辑可能还挂在改名后的轨上：整批删掉重建，
        # 否则会继续 title.set 那些“换了轨”的剪辑，新记录的轨道名与实际不符。
        session.force = (force or session.replanned or moved
                         or _representation_mismatch(document))
        if moved:
            session.report.notes.append(T("发布锚点从 %d 改为 %d，整批重建")
                                        % (document.anchor_published, document.anchor))
        if session.force:
            session.reset_representation()
        lost = session.validate_published()
        if lost:
            session.report.notes.append(T("与 %d 句对应的剪辑已在宿主中删除，本次将重建") % lost)
            if rebuild:
                session.report.notes.append(T("已删除的剪辑只能按样式文件重建（无基础层可参照）"))
    try:
        if wants_subtitle:
            # 底板按属主各自清；这里不再全局删光，否则跳过重建的人名条/固定文本底板会永久消失。
            pinned = session.explicit_track(clip_spec, "track")
            explicit_plate = session.explicit_track(clip_spec, "plate_track")
            if (clip_spec and session.clip_plate(clip_spec, style=first_style)
                    and not document.plate_track and not explicit_plate):
                if pinned:
                    session.report.notes.append(
                        T("字幕轨道已锁定 %s：底板需指定「底板轨」，本次不自动调整轨道") % pinned)
                else:
                    freed = session.migrate_for_plate()
                    if freed:
                        document.plate_track = freed
            if document.mode == "block":
                publish_blocks(session, clip_spec)
            else:
                publish_clips(session, clip_spec)
        if wants_nameplate:
            publish_nameplates(session)
        if wants_subtitle and selected is None:
            publish_statics(session, first_style)
            publish_aux_per_cue(session, first_style)
            publish_plate_media(session, first_style)
        if wants_card:
            publish_cards(session)
    except KinoError as error:
        session.report.errors.append(error.message)
        session.report.notes.append(T("发布中止在：%s") % error.code)
        try:
            error.report = session.report    # UI 至少能把“已经做到哪一步”报出来
        except Exception:
            pass
        raise
    document.anchor_published = int(document.anchor)
    if session.report.undo_before >= 0:
        after = _undo_index(kino)
        session.report.undo_after = after
        if after >= session.report.undo_before:
            used = after - session.report.undo_before
            if used:
                session.report.notes.append(
                    T("撤销栈 +%d 步（创建、修改时间等单步操作仍逐条记录）") % used)
    if document.save_after:
        try:
            kino.call("project.save")
            session.report.notes.append(T("已请求 Kinoklip 保存工程"))
        except KinoError as error:
            session.report.notes.append(T("工程保存失败：%s") % error.message)
    return session.report
