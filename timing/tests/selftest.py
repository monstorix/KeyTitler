# SPDX-License-Identifier: GPL-3.0-or-later
"""无界面自检：文档、时间码、发布命令序列（假 Kinoklip）。

    python3 tests/selftest.py

这些断言盯的是“发布出去的东西对不对”：一条命令都不多、不少，
块模式真的把多句装进一个剪辑，增量发布只碰变了的句子。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import wave
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from titlefx_timing import doc as docmod
from titlefx_timing import i18n
from titlefx_timing import theme
import re
from titlefx_timing import audio, build_label, cardui, checkup, hostctx, manuscript, media, publish, rundown, segmentation, template, timeline
from titlefx_timing.kino import KinoError

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

FAILED = []


def check(name, condition, detail=""):
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILED.append(name)


def table_text(window, row, column):
    """统一对象表已迁到 QAbstractTableModel；测试读 model.data。"""
    model = window.model
    return str(model.data(model.index(row, column)) or "")


def tree_text(tree):
    """发布审阅树转成文本，便于断言结构而不是具体像素。"""
    lines = []

    def walk(item, depth=0):
        cells = [item.text(column) for column in range(tree.columnCount())]
        lines.append("  " * depth + " | ".join(cells))
        for index in range(item.childCount()):
            walk(item.child(index), depth + 1)

    for index in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(index))
    return "\n".join(lines)


def tree_data(tree):
    """收集发布审阅树里可点击行的定位数据（Qt.UserRole）。"""
    values = []

    def walk(item):
        data = item.data(0, 0x0100)
        if data:
            values.append(data)
        for index in range(item.childCount()):
            walk(item.child(index))

    for index in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(index))
    return values


class FakeKino:
    """记录命令，模拟 title.add / title.layer_add 的返回值。"""

    def __init__(self, tracks=("V1", "V2"), clips=None, info=None, media=None, track_list=None,
                 markers=None):
        self.calls = []
        self.tracks = list(tracks)
        self.clips = dict(clips or {})
        self.info = dict(info or {"fps": 25.0, "name": "示例", "timelines": [
            {"active": True, "durationFrames": 0}]})
        self.media_items = list(media or [])
        self.markers = list(markers or [])
        self.deleted_markers = []
        self.track_items = list(track_list or [
            {"track": name, "type": "video" if name.startswith("V") else "audio",
             "muted": False, "solo": False} for name in tracks])
        self.clip_id = 100
        self.layer_id = 0
        self.deleted = []
        self.moved = []
        self.media_clips = []
        self.media_frames = 0
        self.effect_id = 0
        self.generators = []
        self.layers = {}      # clip id -> [{"layer": id, "kind": "text"|"shape"}]
        self.names = {}       # clip id -> 宿主剪辑名（titlefx: 标记）
        self.keyframes = {}   # (clip id, layer id) -> [(at, value)]
        self.transition_error = ""
        self.lookups = 0
        self.batch_error = False

    def video_tracks(self):
        self.lookups += 1
        return list(self.tracks)

    def project_info(self):
        return dict(self.info)

    def session_info(self):
        return {"mode": "file", "fps": 25.0, "name": self.info.get("name") or ""}

    def track_list(self):
        return [dict(item) for item in self.track_items]

    def media_list(self):
        return [dict(item) for item in self.media_items]

    def clip_list(self, track=None):
        self.lookups += 1
        if track:
            return list(self.clips.get(track, []))
        return [clip for items in self.clips.values() for clip in items]

    def call(self, command, **arguments):
        self.calls.append((command, arguments))
        if command == "batch.run":
            if self.batch_error:
                raise KinoError("unknown_command", "batch.run not supported")
            steps = list(arguments.get("steps") or [])
            for step in steps:
                self.call(str(step.get("command") or ""),
                          **(step.get("arguments") or {}))
            return {"steps": len(steps)}
        if command == "track.add":
            self.tracks.append("V%d" % (len(self.tracks) + 1))
            return {}
        if command == "title.add":
            self.clip_id += 1
            self.layers[self.clip_id] = [{"layer": 0, "kind": "text",
                                          "text": arguments.get("text", ""),
                                          "visible": True}]
            track = arguments.get("track") or "V1"
            self.clips.setdefault(track, []).append({
                "id": self.clip_id, "start": int(arguments.get("at") or 0),
                "duration": int(arguments.get("duration") or 0)})
            return {"clip": {"id": self.clip_id}}
        if command == "title.layer_add":
            self.layer_id += 1
            clip = int(arguments.get("clip") or 0)
            kind = "shape" if arguments.get("kind") == "shape" else "text"
            self.layers.setdefault(clip, [{"layer": 0, "kind": "text"}]).append(
                {"layer": self.layer_id, "kind": kind,
                 "text": arguments.get("text", ""), "visible": True})
            return {"layer": self.layer_id}
        if command == "title.layer_list":
            clip = int(arguments.get("clip") or 0)
            return {"layers": [dict(item) for item in self.layers.get(clip, [])]}
        if command == "title.layer_move":
            clip = int(arguments.get("clip") or 0)
            layer = int(arguments.get("layer") or 0)
            items = self.layers.get(clip, [])
            ids = [item["layer"] for item in items]
            if layer in ids:
                source = ids.index(layer)
                target = max(0, min(source + int(arguments.get("by") or 0), len(ids) - 1))
                items.insert(target, items.pop(source))
            return {}
        if command == "clip.set":
            raw = arguments.get("clip")
            if isinstance(raw, (list, tuple)) or raw is None:
                raise KinoError("bad_arguments",
                                'parameter "clip": a value of type integer is expected')
            clip_id = int(raw)
            name = str(arguments.get("name") or "")
            if name:
                self.names[clip_id] = name
                for items in self.clips.values():
                    for item in items:
                        if int(item.get("id") or 0) == clip_id:
                            item["name"] = name
            return {}
        if command == "keyframe.list":
            clip = int(arguments.get("clip") or 0)
            layer = int(arguments.get("layer") or 0)
            keys = [{"at": at, "value": value}
                    for at, value in self.keyframes.get((clip, layer), [])]
            return {"parameters": [{"param": "layerOpacity", "keys": keys}]}
        if command == "title.layer_remove":
            clip = int(arguments.get("clip") or 0)
            layer = int(arguments.get("layer") or 0)
            self.layers[clip] = [item for item in self.layers.get(clip, [])
                                 if item["layer"] != layer]
            return {}
        if command == "generator.add":
            self.clip_id += 1
            track = arguments.get("track") or "V1"
            start = int(arguments.get("at") or 0)
            duration = int(arguments.get("duration") or 0)
            self.clips.setdefault(track, []).append(
                {"id": self.clip_id, "start": start, "duration": duration})
            self.generators.append((track, start, duration, arguments.get("generator"),
                                    list(arguments.get("set") or [])))
            return {"clip": {"id": self.clip_id}}
        if command == "transition.add":
            if self.transition_error:
                raise KinoError(self.transition_error, "transition refused")
            return {}
        if command == "effect.add":
            self.effect_id += 1
            return {"effect": {"id": self.effect_id, "type": arguments.get("type")}}
        if command == "media.list":
            return {"media": [dict(item) for item in self.media_items]}
        if command == "media.import":
            imported = []
            for path in arguments.get("file") or []:
                item = {"id": "m%d" % (len(self.media_items) + 1), "path": path,
                        "durationUs": int(self.media_frames * 40000)}
                self.media_items.append(item)
                imported.append(dict(item))
            return {"imported": imported}
        if command == "clip.add":
            self.clip_id += 1
            track = arguments.get("track") or "V1"
            start = int(arguments.get("at") or 0)
            source_in = int(arguments.get("source-in") or 0)
            source_out = arguments.get("source-out")
            duration = int(source_out) - source_in if source_out is not None else 0
            self.clips.setdefault(track, []).append(
                {"id": self.clip_id, "start": start, "duration": duration,
                 "mediaId": arguments.get("media")})
            self.media_clips.append((track, start, duration, arguments.get("media")))
            return {"clips": [{"id": self.clip_id}]}
        if command == "clip.move":
            clip_id = int(arguments.get("clip") or 0)
            track = arguments.get("track")
            to = int(arguments.get("to") or 0)
            for name in list(self.clips):
                for item in list(self.clips[name]):
                    if int(item["id"]) != clip_id:
                        continue
                    self.clips[name].remove(item)
                    item["start"] = to
                    self.clips.setdefault(track or name, []).append(item)
                    self.moved.append((clip_id, track or name, to))
                    return {}
            return {}
        if command == "clip.delete":
            removed = [int(value) for value in arguments.get("clip") or []]
            self.deleted.extend(arguments.get("clip") or [])
            for track, items in self.clips.items():
                self.clips[track] = [item for item in items
                                     if int(item.get("id") or 0) not in removed]
            return {}
        if command == "marker.list":
            return {"markers": [dict(item) for item in self.markers]}
        if command == "marker.delete":
            self.deleted_markers.append(int(arguments.get("at") or 0))
            return {}
        return {}

    def named(self, command):
        return [args for name, args in self.calls if name == command]


def make_doc(mode="block", count=3):
    document = docmod.Document(fps=25.0, mode=mode, style="variety")
    for index in range(count):
        document.insert(index, 25 + index * 50, 60 + index * 50, "第%d句" % (index + 1),
                        style="variety")
    return document


def make_style(size=40, y=0.1, plate=None, animation="", effects=None, x=0.5,
               copies="per_block"):
    """一份最小 v2 模板（测试用）：字幕文字 + 可选底板。"""
    built = {"id": "test", "version": 2, "layout": {"x": x, "y": y},
             "elements": [{"id": "sub", "kind": "text", "role": "subtitle",
                           "to": "group", "size": size, "color": "#ffffff",
                           "outlineColor": "#000000", "outlineWidth": 0,
                           "align": "center", "anchor": "center"}],
             "clips": [{"id": "subtitle", "name": "字幕", "role": "subtitle",
                        "elements": ["sub"], "bind": "cue.text",
                        "copies": copies, "track": "auto"}],
             "animation": animation, "effects": effects or []}
    if plate:
        element = {"id": "plate", "kind": "shape", "role": "plate", "to": "sub"}
        element.update(dict(plate))
        built["elements"].append(element)
        built["clips"][0]["elements"].append("plate")
    return built


def test_time():
    print("时间码")
    check("格式", docmod.format_tc(125, 25) == "00:00:05:00")
    check("解析 4 段", docmod.parse_time("00:00:05:12", 25) == 137)
    check("解析秒", docmod.parse_time("2.5", 25) == 63)
    check("解析帧", docmod.parse_time("125", 25) == 125)
    check("坏值", docmod.parse_time("abc", 25) is None)


def test_doc():
    print("文档")
    document = make_doc("clips", 2)
    check("两句", len(document.cues) == 2)
    check("时长", document.cues[0].duration() == 35)
    check("CPS", abs(document.cues[0].cps(25) - 3 / 1.4) < 0.01, document.cues[0].cps(25))
    srt = document.to_srt()
    check("srt 序号", srt.startswith("1\n00:00:01,000 --> 00:00:02,400\n"), srt[:48])
    check("srt 两句", srt.count("-->") == 2)

    path = "/tmp/titlefx_timing_selftest.titlefx.json"
    document.save(path)
    again = docmod.Document.load(path)
    os.unlink(path)
    check("往返", again.cues[1].text == "第2句" and again.fps == 25.0)
    check("样式列表", "variety" in docmod.style_ids(), docmod.style_ids())
    style = docmod.load_style("variety")
    check("样式有特效", len(style.get("effects") or []) == 2)
    check("set 列表有字号",
          any(item.startswith("size=") for item in
              template.text_params(template.subtitle_parts(style)[0])))


def test_publish_clips():
    print("发布 · 逐条")
    original = docmod.load_style
    docmod.load_style = lambda style_id: make_style(
        size=40, y=0.1, animation="fade", copies="per_cue",
        effects=[{"type": "a", "params": {}}, {"type": "b", "params": {}}])
    try:
        kino = FakeKino()
        document = make_doc("clips", 2)
        report = publish.publish(kino, document, "clips")
    finally:
        pass
    adds = kino.named("title.add")
    check("两句两个剪辑", len(adds) == 2, len(adds))
    check("参数齐全", all({"preset", "track", "at", "duration", "text", "set"} <= set(a)
                          for a in adds), adds)
    check("位置含偏移", adds[0]["at"] == 25 and adds[1]["at"] == 75, [a["at"] for a in adds])
    check("动效关键帧", len(kino.named("keyframe.set")) >= 4, len(kino.named("keyframe.set")))
    check("样式里的特效", len(kino.named("effect.add")) == 4, kino.named("effect.add"))
    check("报告条数", report.added == 2 and report.deleted == 0, report.summary())
    check("记住了 clip id", all(cue.clip > 0 and cue.is_published() for cue in document.cues))

    kino.calls.clear()
    report = publish.publish(kino, document, "clips")
    check("第二次是 0 条", not kino.named("title.add") and report.added == 0, report.summary())

    old = document.cues[0].clip
    document.cues[0].text = "改过了"
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "clips")
    check("改文本只发一条 title.set",
          len(kino.named("title.set")) == 1 and not kino.named("title.add"), kino.calls)
    check("改文本不删剪辑", not kino.deleted, kino.deleted)
    check("clip id 不变", document.cues[0].clip == old, document.cues[0].clip)
    check("逐条改字走批量", len(kino.named("batch.run")) == 1, kino.named("batch.run"))

    document.cues[1].text = "第二句也改"
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    multi = kino.named("batch.run")
    check("逐条改字合并成一批",
          len(multi) == 1 and len(multi[0].get("steps") or []) == 2, multi)

    document.cues[0].end += 50
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    trims = kino.named("clip.trim")
    check("改时间只移动/改尾", bool(trims) and not kino.named("title.add"), kino.calls)
    check("改尾的增量正确", trims and trims[0]["delta"] == 50, trims)
    docmod.load_style = original


def test_publish_blocks():
    print("发布 · 块")
    kino = FakeKino()
    document = make_doc("block", 3)
    report = publish.publish(kino, document, "block")
    adds = kino.named("title.add")
    check("一段话一个剪辑", len(adds) == 1, len(adds))
    check("时长盖住整段", adds[0]["duration"] == 135, adds[0]["duration"])
    check("基础层隐藏", kino.named("title.layer_set")[0]["visible"] is False,
          kino.named("title.layer_set"))
    check("三句三个图层", len(kino.named("title.layer_add")) == 3)
    layers = kino.named("title.layer_add")
    check("每句都是基础层副本", all(item.get("duplicate") == 0 for item in layers), layers)
    check("不再逐层下发整套样式", all(not item.get("set") for item in layers), layers)
    shown = [a for a in kino.named("title.layer_set") if a.get("visible") is True]
    check("副本显式打开可见", len(shown) == 3, shown)
    effects = kino.named("effect.add")
    check("块也带上样式里的特效", len(effects) == 2, effects)
    check("特效参数是 set 列表", all(isinstance(a.get("set"), list) and a["set"] for a in effects),
          effects)
    holds = [k for k in kino.named("keyframe.set") if k["param"] == "layerOpacity"]
    check("每句两到三个 hold 关键帧", 6 <= len(holds) <= 9, len(holds))
    check("全部 hold", all(k["interp"] == "hold" for k in holds), holds[:3])
    check("同一个剪辑 id", len({cue.clip for cue in document.cues}) == 1)
    check("记住了块号", [cue.block for cue in document.cues] == [1, 1, 1],
          [cue.block for cue in document.cues])
    check("报告", report.blocks == 1 and report.added == 3, report.summary())

    old = document.cues[0].clip
    layer = document.cues[1].layer
    kino.calls.clear()
    kino.deleted.clear()
    document.cues[1].text = "改了第二句"
    publish.publish(kino, document, "block")
    batches = kino.named("batch.run")
    check("块内改字走批量", len(batches) == 1, batches)
    patches = [step.get("arguments", {}).get("layer")
               for step in (batches[0].get("steps") if batches else [])]
    check("改文本就地改图层", patches == [layer], patches)
    check("不重建块", not kino.named("title.add") and not kino.deleted, kino.calls)
    check("clip id 不变", document.cues[0].clip == old, document.cues[0].clip)

    document.cues[0].text = "第一句也改"
    document.cues[2].text = "第三句也改"
    kino.calls.clear()
    publish.publish(kino, document, "block")
    multi = kino.named("batch.run")
    check("多句改字合并成一批", len(multi) == 1 and len(multi[0].get("steps") or []) == 2,
          multi)

    document.cues[0].text = "回退测试"
    kino.batch_error = True
    kino.calls.clear()
    report = publish.publish(kino, document, "block")
    kino.batch_error = False
    check("旧宿主不支持 batch 时逐条回退",
          bool(kino.named("title.layer_set"))
          and any("逐条执行" in note for note in report.notes),
          (kino.named("title.layer_set"), report.notes))

    kino.calls.clear()
    kino.deleted.clear()
    document.cues[1].start += 10
    publish.publish(kino, document, "block")
    check("结构变了才重建那块",
          kino.deleted == [str(old)] and len(kino.named("title.add")) == 1,
          (kino.deleted, kino.named("title.add")))
    check("重建后 layer 重新记下", all(cue.layer > 0 for cue in document.cues),
          [cue.layer for cue in document.cues])

    big = make_doc("block", 25)
    kino = FakeKino()
    publish.publish(kino, big, "block")
    check("超过 20 句自动切块", len(kino.named("title.add")) == 2,
          len(kino.named("title.add")))
    kino.calls.clear()
    kino.deleted.clear()
    big.cues[22].start += 10
    publish.publish(kino, big, "block")
    check("只重建变化的那一块",
          len(kino.named("title.add")) == 1 and len(kino.deleted) == 1,
          (kino.deleted, kino.named("title.add")))


def test_plate():
    print("底板")
    original = docmod.load_style
    docmod.load_style = lambda style_id: make_style(size=40, y=0.9, plate={
        "enabled": True, "shape": "rect", "w": 1200, "h": 160,
        "radius": 24, "dy": -0.04, "fill": "#10131a", "fillOpacity": 55})
    try:
        kino = FakeKino()
        document = make_doc("block", 2)
        style = docmod.load_style("test")
        clip_spec = template.clip_by_role(template.normalize(style), "subtitle")
        disabled = copy.deepcopy(style)
        for element in disabled.get("elements") or []:
            if element.get("role") == "plate":
                element["enabled"] = False
        check("关掉底板元素后不返回底板",
              publish._Session(kino, document).clip_plate(clip_spec, style=disabled) == {})
        publish.publish(kino, document, "block")
        layers = list(kino.named("title.layer_add"))
        clip_id = document.cues[0].clip
        kino.calls.clear()
        publish.publish(kino, document, "block", rebuild=True)
        stack = [item["kind"] for item in kino.layers.get(clip_id, [])]
    finally:
        docmod.load_style = original
    check("先加底板再加文本", bool(layers) and layers[0].get("kind") == "shape", layers[:2])
    check("底板形状是 rect", layers[0].get("shape") == "rect", layers[0])
    values = dict(item.split("=", 1) for item in layers[0].get("set") or [])
    check("底板尺寸与圆角", values.get("shapeWidth") == "1200"
          and values.get("cornerRadius") == "24", values)
    check("底板填充", values.get("color") == "#10131a"
          and values.get("fillOpacity") == "55", values)
    check("底板位置", values.get("textPosY") == "0.86", values)
    check("文本层仍是基础层副本",
          all(item.get("duplicate") == 0 for item in layers[1:]), layers[1:])
    check("底板压在最底层", stack[0] == "shape", stack)
    check("文字都在底板之上", stack.count("text") == 1 + len(document.cues), stack)
    check("重建后底板不重复", stack.count("shape") == 1, stack)
    check("重建后底板仍在最底", stack[0] == "shape", stack)
    moves = kino.named("title.layer_move")
    check("层序用 by 参数", all("by" in item and "delta" not in item for item in moves), moves)


def test_plate_repair():
    print("底板层序自愈")
    original = docmod.load_style
    docmod.load_style = lambda style_id: make_style(size=40, y=0.87, plate={
        "enabled": True, "shape": "rounded", "w": 1500, "h": 150,
        "radius": 18, "fill": "#10131a", "fillOpacity": 60})
    try:
        kino = FakeKino()
        document = make_doc("block", 2)
        style = docmod.load_style("test")
        clip_spec = template.clip_by_role(template.normalize(style), "subtitle")
        disabled = copy.deepcopy(style)
        for element in disabled.get("elements") or []:
            if element.get("role") == "plate":
                element["enabled"] = False
        check("关掉底板元素后不返回底板",
              publish._Session(kino, document).clip_plate(clip_spec, style=disabled) == {})
        publish.publish(kino, document, "block")
        clip_id = document.cues[0].clip
        # 模拟旧版本留下的错误层序：底板被顶到了最上
        items = kino.layers[clip_id]
        kino.layers[clip_id] = ([item for item in items if item["kind"] != "shape"]
                                + [item for item in items if item["kind"] == "shape"])
        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        stack = [item["kind"] for item in kino.layers[clip_id]]
        check("发布时自动修正底板层序", stack[0] == "shape", stack)
        check("修正不删剪辑", not kino.deleted, kino.deleted)
    finally:
        docmod.load_style = original


def test_style_follow():
    print("样式跟随")
    original = docmod.load_style
    state = {"size": 40}

    def fake(style_id):
        return make_style(size=state["size"], y=0.9)

    docmod.load_style = fake
    try:
        kino = FakeKino()
        document = make_doc("block", 2)
        style = docmod.load_style("test")
        clip_spec = template.clip_by_role(template.normalize(style), "subtitle")
        disabled = copy.deepcopy(style)
        for element in disabled.get("elements") or []:
            if element.get("role") == "plate":
                element["enabled"] = False
        check("关掉底板元素后不返回底板",
              publish._Session(kino, document).clip_plate(clip_spec, style=disabled) == {})
        publish.publish(kino, document, "block")
        check("首次发布建块", len(kino.named("title.add")) == 1)

        kino.calls.clear()
        publish.publish(kino, document, "block")
        check("样式没变就走增量", not kino.named("title.add"), kino.calls)

        state["size"] = 52          # 只改样式文件内容，id 不变
        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        check("样式变了原地刷新", not kino.named("title.add") and not kino.deleted, kino.calls)
        sets = kino.named("title.set")
        check("基础层拿到新字号", bool(sets) and "size=52" in (sets[0].get("set") or []),
              sets)
        check("副本也重做了", len(kino.named("title.layer_add")) == len(document.cues),
              kino.named("title.layer_add"))

        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block", rebuild=True)
        check("重建发布不删剪辑", not kino.named("title.add") and not kino.deleted, kino.calls)
        clip_id = document.cues[0].clip
        kinds = [item["kind"] for item in kino.layers.get(clip_id, [])]
        check("重建发布只重做副本", kinds.count("text") == 1 + len(document.cues), kinds)
        check("副本没有越积越多", len(kino.layers[clip_id]) == 1 + len(document.cues),
              kino.layers[clip_id])
    finally:
        docmod.load_style = original


def test_style_override():
    print("样式覆盖")
    base = make_style(size=40, y=0.1, plate={"enabled": False, "w": 800},
                      effects=[{"type": "a"}])
    merged = template.apply_override(base, {"layout": {"y": 0.2},
                                            "elements": {"sub": {"size": 60}}})
    check("覆盖改指定项", template.find(template.resolve(merged), role="subtitle")["size"] == 60,
          merged)
    check("没碰的项保留",
          template.find(template.resolve(merged), role="subtitle")["color"] == "#ffffff",
          merged)
    check("覆盖组位置", merged["layout"]["y"] == 0.2, merged["layout"])
    check("覆盖底板",
          template.find(template.resolve(template.apply_override(
              base, {"elements": {"plate": {"w": 900}}})), role="plate")["w"] == 900)
    check("空覆盖原样返回", template.apply_override(base, {}) is base)

    kino = FakeKino()
    document = make_doc("block", 2)
    document.style_override = {"elements": {"sub": {"size": 60}}}
    publish.publish(kino, document, "block")
    adds = kino.named("title.add")
    check("基础层带覆盖值", bool(adds) and "size=60" in (adds[0].get("set") or []),
          adds[0].get("set") if adds else None)

    kino.calls.clear()
    kino.deleted.clear()
    document.style_override = {"elements": {"sub": {"size": 72}}}
    publish.publish(kino, document, "block")
    check("覆盖变化原地刷新", not kino.named("title.add") and not kino.deleted, kino.calls)
    sets = kino.named("title.set")
    check("基础层收到新覆盖", bool(sets) and "size=72" in (sets[0].get("set") or []), sets)


def test_template():
    print("模板")
    check("插件自带模板可列出", "newsbar" in docmod.style_ids(), docmod.style_ids())
    shipped = docmod.load_style("newsbar")
    shipped_plate = template.find(template.resolve(shipped), role="plate")
    check("自带模板带底板", bool(shipped_plate) and shipped_plate.get("enabled", True),
          shipped_plate)
    import shutil
    import tempfile
    original = docmod.TEMPLATE_DIRS
    folder = tempfile.mkdtemp(prefix="titlefx-tpl-")
    docmod.TEMPLATE_DIRS = (os.path.join(docmod.PLUGIN_DIR, "templates"), folder)
    try:
        path = docmod.save_template(make_style(size=66), "mybar", "我的条")
        check("模板文件写成", os.path.isfile(path), path)
        check("模板可列出", "mybar" in docmod.style_ids(), docmod.style_ids())
        loaded = docmod.load_style("mybar")
        check("模板读回来",
              template.subtitle_parts(loaded)[0]["size"] == 66 and loaded.get("template") is True,
              loaded)
        check("另存模板标成字幕用途", loaded.get("usage") == "subtitle", loaded.get("usage"))
        # 用户目录优先：同名模板覆盖插件自带模板
        docmod.save_template(make_style(size=77), "broadcast")
        check("同名用户模板覆盖插件模板",
              docmod.load_style("broadcast")["elements"][0]["size"] == 77,
              docmod.load_style("broadcast")["elements"][0])
        check("同名模板来源是用户", docmod.load_template("broadcast")[1] == "user")
        card = docmod.load_card_template("lower_third")
        check("图文卡模板用途是 card", card.get("usage") == "card", card.get("usage"))
        path = docmod.save_card_template("mine", card, "我的卡")
        check("另存卡片模板标成 card",
              docmod.load_card_template("mine").get("usage") == "card", path)
        check("nameplate 不进样式列表", "nameplate" not in docmod.style_ids())
    finally:
        docmod.TEMPLATE_DIRS = original
        shutil.rmtree(folder, ignore_errors=True)


def test_animation():
    print("动画入场")
    original = docmod.load_style

    def publish_with(animation):
        docmod.load_style = lambda style_id: make_style(size=40, y=0.1, animation=animation)
        try:
            kino = FakeKino()
            document = make_doc("block", 2)
            publish.publish(kino, document, "block")
        finally:
            docmod.load_style = original
        return kino

    kino = publish_with("")
    keys = kino.named("keyframe.set")
    check("没动画时全是 hold", keys and all(k["interp"] == "hold" for k in keys), keys[:3])

    kino = publish_with("fade")
    opacity = [k for k in kino.named("keyframe.set") if k["param"] == "layerOpacity"]
    starts = [k for k in opacity if k["value"] == "0" and k["interp"] == "easeOut"]
    check("淡入从提前帧开始", bool(starts) and starts[0]["at"] == 69, starts)
    check("淡入到句首满亮", any(k["value"] == "100" and k["at"] == 75 for k in opacity),
          opacity[:6])
    check("句尾淡出用 easeIn", any(k["interp"] == "easeIn" for k in opacity), opacity)

    kino = publish_with("slide_up")
    moves = [k for k in kino.named("keyframe.set") if k["param"] == "textPosY"]
    check("上滑动位置", len(moves) == 2 and moves[0]["value"] == "0.04", moves)

    kino = publish_with("pop")
    sizes = [k for k in kino.named("keyframe.set") if k["param"] == "size"]
    check("弹跳动字号", len(sizes) == 2 and sizes[0]["value"] == "28", sizes)

    check("动画配置可从文件读", docmod.load_animation("fade").get("in_frames") == 6,
          docmod.load_animation("fade"))


def test_plate_animation():
    print("底板出入")
    original = docmod.load_style
    docmod.load_style = lambda style_id: make_style(size=40, y=0.87, plate={
        "enabled": True, "shape": "rounded", "w": 1500, "h": 150,
        "radius": 18, "fill": "#10131a", "fillOpacity": 60, "animation": "fade"})
    try:
        kino = FakeKino()
        document = make_doc("block", 2)
        style = docmod.load_style("test")
        clip_spec = template.clip_by_role(template.normalize(style), "subtitle")
        disabled = copy.deepcopy(style)
        for element in disabled.get("elements") or []:
            if element.get("role") == "plate":
                element["enabled"] = False
        check("关掉底板元素后不返回底板",
              publish._Session(kino, document).clip_plate(clip_spec, style=disabled) == {})
        publish.publish(kino, document, "block")
    finally:
        docmod.load_style = original
    clip_id = document.cues[0].clip
    plate_id = [item["layer"] for item in kino.layers.get(clip_id, [])
                if item["kind"] == "shape"][0]
    keys = [k for k in kino.named("keyframe.set") if k["layer"] == plate_id]
    fade_in = [k for k in keys if k["value"] == "0" and k["interp"] == "easeOut"]
    check("底板按块入场（不是按句）", len(fade_in) == 1, fade_in)
    check("底板入场后满亮", any(k["value"] == "100" and k["interp"] == "hold" for k in keys),
          keys)
    check("底板出场淡出", any(k["interp"] == "easeIn" for k in keys), keys)
    check("底板尺寸固定不随句变",
          all(k["param"] != "shapeWidth" for k in keys), keys)


def test_follow_style():
    print("跟随文档样式")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    document.insert(0, 25, 60, "一句")
    check("新句不写死样式", document.cues[0].style == "", document.cues[0].style)
    kino = FakeKino()
    publish.publish(kino, document, "block")
    first = kino.named("title.add")[0].get("set") or []
    check("首次用文档样式", "size=58" in first, first)

    document.style = "film"
    kino.calls.clear()
    publish.publish(kino, document, "block")
    adds = kino.named("title.add")
    check("切文档样式会重发", bool(adds), kino.calls)
    check("新样式生效", "size=46" in (adds[0].get("set") or []),
          adds[0].get("set") if adds else None)


def test_mode_switch():
    print("切换模式")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    document.insert(0, 25, 60, "一")
    document.insert(1, 75, 110, "二")
    kino = FakeKino()
    publish.publish(kino, document, "block")
    block_clip = document.cues[0].clip

    document.mode = "clips"
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "clips")
    check("切到逐条删旧块", str(block_clip) in kino.deleted, kino.deleted)
    check("切到逐条建两条", len(kino.named("title.add")) == 2, kino.named("title.add"))
    check("逐条的块号归零", all(cue.block == 0 for cue in document.cues),
          [cue.block for cue in document.cues])

    document.mode = "block"
    document.style_override = {"clips": {"subtitle": {"copies": "per_block"}}}
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "block")
    check("切回块删旧剪辑", len(kino.deleted) == 2, kino.deleted)
    check("切回块建一块", len(kino.named("title.add")) == 1, kino.named("title.add"))


def test_p0_regressions():
    print("P0 回归")
    # 1) 模板 copies 改模式：不传 mode 也必须 force，旧块剪辑要删干净
    document = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, document, "block")
    block_clip = document.cues[0].clip
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document)
    check("copies 切逐条删旧块", str(block_clip) in kino.deleted, kino.deleted)
    check("copies 切逐条建两句", len(kino.named("title.add")) == 2,
          len(kino.named("title.add")))

    # 2) 剪辑特效变化：增量解释不了，必须整块重建
    document = make_doc("block", 1)
    document.style_override = {"clips": {"subtitle": {"effects": [
        {"type": "plugin:io.github.monstorix.keytitler/glow", "set": ["amount=1"]}]}}}
    kino = FakeKino()
    publish.publish(kino, document, "block")
    clip_id = document.cues[0].clip
    document.style_override["clips"]["subtitle"]["effects"][0]["set"] = ["amount=2"]
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "block")
    check("特效改动删旧块", str(clip_id) in kino.deleted, kino.deleted)
    check("特效改动重建一块", len(kino.named("title.add")) == 1,
          len(kino.named("title.add")))

    # 3) 原地刷新不能顺手删掉用户手加的图层
    document = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, document, "block")
    clip_id = document.cues[0].clip
    kino.layers.setdefault(clip_id, []).append({"layer": 999, "kind": "text"})
    document.style_override = {"layout": {"y": 0.2}}
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "block")
    removed = [int(args.get("layer") or 0) for args in kino.named("title.layer_remove")]
    check("刷新保留用户图层", 999 not in removed, removed)
    check("刷新不删剪辑", not kino.deleted, kino.deleted)

    # 4) 字幕在 V1 时不能腾轨把底板放到文字轨上
    style = make_style(plate={"w": 1200, "h": 120})
    style["clips"][0]["media"] = "/tmp/plate.mov"
    document = make_doc("block", 1)
    document.style_override = {"template": style}
    kino = FakeKino(tracks=("V1",))
    kino.media_frames = 200
    report = publish.publish(kino, document, "block")
    check("字幕不再落到画面轨",
          all(item.get("track") != "V1" for item in kino.named("title.add")),
          kino.named("title.add"))
    check("画面轨上面补出字幕轨", "V2" in kino.video_tracks(), kino.video_tracks())

    # 5) 逐条模式也要有模板里的底板元素
    style = make_style(plate={"w": 1200, "h": 120}, copies="per_cue")
    document = make_doc("block", 2)
    document.style_override = {"template": style}
    kino = FakeKino()
    publish.publish(kino, document)
    shapes = [item for layers in kino.layers.values() for item in layers
              if item.get("kind") == "shape"]
    check("逐条模式建两句", len(kino.named("title.add")) == 2,
          len(kino.named("title.add")))
    check("逐条模式带底板", len(shapes) >= 2, shapes)


def test_dialog():
    print("模板编辑器")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.styledlg import StyleDialog

    dialog = StyleDialog(docmod.Document(fps=25.0, style="broadcast"))
    check("没动过就不写覆盖", dialog.override() == {}, dialog.override())
    check("左栏列出输出剪辑",
          [dialog.clip_box.itemText(index) for index in range(dialog.clip_box.count())]
          == ["字幕", "人名条"],
          [dialog.clip_box.itemText(index) for index in range(dialog.clip_box.count())])
    page = dialog.sub_page
    check("右栏列出图层", page.element_ids() == ["sub", "plate"], page.element_ids())
    check("剪辑页有轨道字段",
          {"track", "plate_track"} <= set(page.clip_form.widgets),
          list(page.clip_form.widgets))

    page.clip_form.widgets["track"].setText("V3")
    track_full = dialog.override()
    check("轨道写进模板",
          isinstance(track_full.get("template"), dict)
          and track_full["template"]["clips"][0]["track"] == "V3", track_full)
    page.clip_form.widgets["track"].setText("auto")

    page._element_forms["sub"].widgets["size"].setValue(99)
    values = dialog.override()
    check("改值进覆盖", values["elements"]["sub"]["size"] == 99, values.get("elements"))
    check("只改值不写全量模板", "template" not in values, list(values))
    check("只改值不写其它元素", list(values.get("elements", {})) == ["sub"],
          list(values.get("elements", {})))

    media_dialog = StyleDialog(docmod.Document(fps=25.0, style="variety"))
    media_dialog.sub_page._set_media("/tmp/plate.mov")
    media_override = media_dialog.override()
    check("底板媒体写进剪辑覆盖",
          media_override.get("clips", {}).get("subtitle", {}).get("media") == "/tmp/plate.mov",
          media_override)

    copies_box = page.clip_form.widgets["copies"]
    copies_box.setCurrentIndex(copies_box.findData("per_cue"))
    changed = dialog.override()
    check("复制方式写进模板",
          isinstance(changed.get("template"), dict)
          and changed["template"]["clips"][0]["copies"] == "per_cue", list(changed))
    copies_box.setCurrentIndex(copies_box.findData("per_block"))

    page.add_element("shape")
    full = dialog.override()
    check("加图层会写全量模板",
          isinstance(full.get("template"), dict)
          and len(full["template"]["elements"]) == 3, list(full))
    check("新图层进了剪辑", full["template"]["clips"][0]["elements"][-1].startswith("el"),
          full["template"]["clips"][0]["elements"])

    guard = StyleDialog(docmod.Document(fps=25.0, style="broadcast"))
    guard.sub_page.list.setCurrentRow(0)
    guard.sub_page.remove_element()
    check("不能删掉最后一个文本层", guard.sub_page.element_ids() == ["sub", "plate"],
          guard.sub_page.element_ids())
    check("给了提示", "文本图层" in guard.sub_page.warning.text(),
          guard.sub_page.warning.text())
    guard.sub_page.move_element(1)
    check("图层可调顺序", guard.sub_page.element_ids() == ["plate", "sub"],
          guard.sub_page.element_ids())

    np_page = dialog.np_page
    check("人名条页也有图层列表", np_page.element_ids() == ["np-text", "np-plate"],
          np_page.element_ids())
    np_page._element_forms["np-text"].widgets["size"].setValue(44)
    check("人名条改值进覆盖",
          dialog.nameplate_override()["elements"]["np-text"]["size"] == 44,
          dialog.nameplate_override())

    dialog.np_enabled.setChecked(True)
    check("画布有当前剪辑图层", len(dialog.canvas.elements()) >= 1,
          [item["id"] for item in dialog.canvas.elements()])
    dialog.clip_box.setCurrentIndex(1)
    check("切到人名条时画布跟着换", dialog.canvas.clip_id == "nameplate",
          dialog.canvas.clip_id)
    check("右栏切到人名条", dialog.stack.currentWidget() is dialog.np_container,
          type(dialog.stack.currentWidget()).__name__)
    check("人名条页不带旧预览控件", not hasattr(dialog.np_page, "preview"))
    check("标题走统一设计器", dialog.windowTitle() == "标题设计器 · 字幕与人名条",
          dialog.windowTitle())
    dialog.clip_box.setCurrentIndex(0)
    check("右栏切回字幕", dialog.stack.currentWidget() is dialog.sub_page,
          type(dialog.stack.currentWidget()).__name__)
    check("画布回到字幕剪辑", dialog.canvas.clip_id == "subtitle", dialog.canvas.clip_id)
    dialog.clip_box.setCurrentIndex(1)

    dialog.add_static_clip()
    check("新增剪辑出现在列表", dialog.clip_box.count() == 3, dialog.clip_box.count())
    static_page = dialog.page_for.get("label1")
    if static_page is not None:
        static_page.clip_form.widgets["track"].setText("V4")
    dialog.clip_box.setCurrentIndex(0)
    dialog.sub_page.layout_form.widgets["y"].setValue(0.2)
    full = dialog.override()
    check("新增剪辑进全量模板",
          isinstance(full.get("template"), dict)
          and len(full["template"]["clips"]) == 2, list(full))
    check("非当前剪辑页的轨道也写回",
          isinstance(full.get("template"), dict)
          and any(clip.get("id") == "label1" and clip.get("track") == "V4"
                  for clip in full["template"]["clips"]), full.get("template"))
    check("别页不覆盖全局 layout",
          isinstance(full.get("template"), dict)
          and abs(full["template"]["layout"]["y"] - 0.2) < 1e-6,
          full.get("template", {}).get("layout"))
    dialog.sub_page.layout_form.widgets["y"].setValue(0.08)
    dialog.clip_box.setCurrentIndex(0)
    dialog.remove_clip()
    check("字幕剪辑不能删",
          dialog.clip_box.count() == 3 and "不可删除" in dialog.clip_warning.text(),
          (dialog.clip_box.count(), dialog.clip_warning.text()))
    dialog.clip_box.setCurrentIndex(1)
    dialog.remove_clip()
    check("删掉固定文本后回到两项", dialog.clip_box.count() == 2, dialog.clip_box.count())
    before_clip = dialog.canvas.clip_id
    dialog.np_enabled.setChecked(False)
    check("关人名条开关不换画布", dialog.canvas.clip_id == before_clip,
          dialog.canvas.clip_id)

    dialog.clip_box.setCurrentIndex(1)
    dialog.add_static_clip()
    dialog.duplicate_clip()
    check("复制剪辑出现在列表", dialog.clip_box.count() == 4, dialog.clip_box.count())
    full = dialog.override()
    clips = full["template"]["clips"]
    check("副本引用了新图层",
          len(clips) == 3 and clips[1]["elements"] != clips[2]["elements"],
          [clip["elements"] for clip in clips])

    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QLabel, QTableWidgetItem
    dialog.resize(1120, 740)
    dialog.layout().setGeometry(QRect(0, 0, 1120, 740))
    application.processEvents()
    hint = dialog.layout().itemAt(0).widget()
    check("没有占位提示行", not isinstance(hint, QLabel), type(hint).__name__)
    check("内容从顶部开始", hint.y() <= 16, hint.y())
    check("内容占住大部分高度", hint.height() > 600, hint.height())
    check("空警告不占位", not dialog.sub_page.warning.isVisible())

    dialog.clip_box.setCurrentIndex(0)
    page = dialog.sub_page
    check("图层列表在左栏", page.list_box.parent() is dialog.layer_host)
    dialog.clip_box.setCurrentIndex(dialog.clip_box.count() - 1)
    check("切换剪辑后图层列表跟随",
          dialog.np_page.list_box.parent() is dialog.layer_host)
    dialog.clip_box.setCurrentIndex(0)
    page = dialog.sub_page
    check("切回剪辑后图层列表仍跟随",
          page.list_box.parent() is dialog.layer_host)
    check("动效默认折叠", page.anim_section.body.isHidden())
    page.anim_section.toggle.click()
    check("动效可展开", not page.anim_section.body.isHidden())
    check("底板有选择按钮", page.browse_button.text().startswith("选择底板"))
    check("按钮带图标", not page.browse_button.icon().isNull())
    check("对齐菜单有七项", dialog.align_button.menu() is not None
          and len(dialog.align_button.menu().actions()) == 7,
          dialog.align_button.menu().actions() if dialog.align_button.menu() else None)
    page._set_media("/tmp/plate.mov")
    check("选底板写进剪辑", page.clip().get("media") == "/tmp/plate.mov",
          page.clip().get("media"))
    page._set_media("")
    check("清除底板", page.clip().get("media") == "", page.clip().get("media"))
    page.select_by_id("plate")
    page.apply_resize("plate", 1000, 200, 0.0, 0.0)
    check("缩放回填字段",
          page._element_forms["plate"].widgets["w"].value() == 1000,
          page._element_forms["plate"].widgets["w"].value())

    page.composition_box.setCurrentText("LowerThird")
    check("合成下拉写进剪辑", page.clip().get("composition") == "LowerThird",
          page.clip().get("composition"))
    page.select_by_id("sub")
    slot_form = page._slot_forms["sub"]
    slot_form.widgets["source"].setText("cue.speaker.name")
    slot_form.widgets["prefix"].setText("记者：")
    page._flush()
    sub_element = [item for item in dialog.draft["elements"] if item["id"] == "sub"][0]
    check("槽位写进元素",
          sub_element.get("slot") == {"source": "cue.speaker.name", "prefix": "记者："},
          sub_element.get("slot"))
    slot_form.widgets["source"].setText("")
    page._flush()
    check("清空数据后移除槽位", "slot" not in sub_element, sub_element.get("slot"))
    page.composition_box.setCurrentText("（不使用）")
    page.composition_box.setCurrentIndex(0)
    check("清掉节点合成", page.clip().get("composition") in ("", "（不使用）"),
          page.clip().get("composition"))

    form = page.generator_form
    form.type_box.setCurrentIndex(form.type_box.findData("linear_gradient"))
    generator = page.clip().get("generator") or {}
    check("生成器类型写进剪辑", generator.get("type") == "linear_gradient", generator)
    check("生成器带两个颜色",
          sum(1 for piece in generator.get("set") or [] if piece.startswith("color")) == 2,
          generator.get("set"))
    form._add_key()
    form.keys.setItem(0, 1, QTableWidgetItem("6"))
    form.keys.setItem(0, 2, QTableWidgetItem("120"))
    form._apply()
    keys = (page.clip().get("generator") or {}).get("keys") or []
    check("生成器关键帧写进剪辑",
          bool(keys) and keys[0]["at"] == 6 and keys[0]["value"] == "120", keys)
    form.type_box.setCurrentIndex(form.type_box.findData(""))
    check("关闭生成器", not page.clip().get("generator"), page.clip().get("generator"))

    effects = page.effects_form
    effects._add()
    effects.table.setItem(0, 1, QTableWidgetItem("radius=20"))
    effects.table.setItem(0, 2, QTableWidgetItem("radius@4=30"))
    effects._apply()
    stored = page.clip().get("effects") or []
    check("特效表写进剪辑",
          bool(stored) and stored[0]["type"].startswith("plugin:")
          and stored[0]["keys"][0]["at"] == 4, stored)

    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    page = dialog.sub_page
    before_rows = page.list.count()
    dialog.canvas.set_tool("rect")
    corner = dialog.canvas.frame()
    a = QPointF(corner.x() + 30, corner.y() + 30)
    b = QPointF(a.x() + 140, a.y() + 60)
    for event in (QMouseEvent(QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton,
                              Qt.NoModifier),
                  QMouseEvent(QEvent.MouseMove, b, Qt.NoButton, Qt.LeftButton, Qt.NoModifier),
                  QMouseEvent(QEvent.MouseButtonRelease, b, Qt.LeftButton, Qt.NoButton,
                              Qt.NoModifier)):
        event_type = event.type()
        if event_type == QEvent.MouseButtonPress:
            dialog.canvas.mousePressEvent(event)
        elif event_type == QEvent.MouseMove:
            dialog.canvas.mouseMoveEvent(event)
        else:
            dialog.canvas.mouseReleaseEvent(event)
    check("画布新建的形状进了图层列表",
          page.list.count() == before_rows + 1, page.list.count())
    check("新图层被选中",
          dialog.canvas.selected_id in page.element_ids(), dialog.canvas.selected_id)

    # 撤销后右栏表单必须跟着回到草稿，而不是下次 _flush 把旧值写回去
    dialog.sub_page.select_by_id("sub")
    form = dialog.sub_page._element_forms.get("sub")
    before = form.widgets["size"].value()
    dialog.canvas._snapshot()
    form.widgets["size"].setValue(before + 20)   # 只改控件、不 flush
    dialog.canvas.undo()
    form = dialog.sub_page._element_forms.get("sub")
    after = form.widgets["size"].value()
    check("撤销后右栏表单同步", after == before, (before, after))

    dialog.clip_box.setCurrentIndex(1)
    check("人名条时间条标明文字与底板", "底板" in dialog.timeline.scope,
          dialog.timeline.scope)
    dialog.clip_box.setCurrentIndex(0)
    check("字幕时间条标明基础文字层", "基础文字层" in dialog.timeline.scope,
          dialog.timeline.scope)

    dialog.timeline.apply_frames(10, 6)
    animation = dialog.sub_page.draft.get("animation")
    check("时间条写入动效",
          isinstance(animation, dict) and animation.get("in_frames") == 10
          and animation.get("out_frames") == 6, animation)
    saved = dialog.override()
    saved_anim = saved.get("animation") or (saved.get("template") or {}).get("animation")
    check("时间条动效进入覆盖",
          isinstance(saved_anim, dict) and saved_anim.get("in_frames") == 10,
          saved_anim)

    dialog.apply_button.click()
    check("应用按钮会接受", dialog.result() == int(dialog.DialogCode.Accepted), dialog.result())
    for window in (dialog, guard):
        window.close()
    application.processEvents()


def test_nameplate():
    print("人名条")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    document.insert(0, 25, 60, "一", style="variety")
    document.cues[0].kind, document.cues[0].speaker = "sync", "某村村民 李四"
    document.insert(1, 65, 90, "二", style="variety")
    document.cues[1].kind, document.cues[1].speaker = "sync", "某村村民 李四"
    document.insert(2, 200, 230, "三", style="variety")
    document.cues[2].kind, document.cues[2].speaker = "sync", "张三"
    document.nameplate = True
    kino = FakeKino()
    report = publish.publish(kino, document, "block")
    check("字幕轨被记住", document.tracks == ["V2"], document.tracks)
    adds = [item for item in kino.named("title.add") if item.get("track") == "V3"]
    check("人名条在字幕轨上面", len(adds) == 2, adds)
    check("同人连续句合并", adds[0]["at"] == 23 and adds[0]["duration"] == 71, adds[0])
    check("说话人原样上屏（不强制换行）",
          adds[0].get("text") == "某村村民 李四", adds[0].get("text"))
    check("单人只一行", adds[1].get("text") == "张三", adds[1].get("text"))
    check("报告计数", report.nameplates == 2, report.summary())
    stack = [item["kind"] for item in kino.layers.get(document.nameplate_clips[0], [])]
    check("姓名条底板在文字下", stack[:2] == ["shape", "text"], stack)
    blocks = [item for item in kino.named("title.add") if item.get("track") != "V3"]
    check("字幕块没被挪到画面轨", all(item.get("track") == "V2" for item in blocks), blocks)

    document.nameplate = False
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "block")
    check("关闭后删旧人名条", len(kino.deleted) == 2, kino.deleted)

    single = docmod.Document(fps=25.0, mode="block", style="variety")
    single.insert(0, 25, 60, "一", style="variety")
    single.cues[0].kind, single.cues[0].speaker = "sync", "张三"
    single.nameplate = True
    kino = FakeKino(tracks=("V1",))
    report = publish.publish(kino, single, "block")
    check("只有一条轨时会新建人名条轨", "V2" in kino.video_tracks(), kino.video_tracks())
    check("一条轨也能生成人名条", report.nameplates == 1, report.nameplates)

    missing = docmod.Document(fps=25.0, mode="block", style="variety")
    missing.insert(0, 25, 60, "一", style="variety")
    missing.cues[0].kind, missing.cues[0].speaker = "sync", "张三"
    missing.nameplate = True
    missing.nameplate_track = "V9"
    report = publish.publish(FakeKino(), missing, "block")
    check("指定轨不存在时给提示",
          any("轨道不存在" in note for note in report.notes), report.notes)


def test_track_selection():
    print("轨道选择")
    original_style = docmod.load_style
    original_np = docmod.nameplate_spec
    try:
        # 字幕块：指定轨优先于自动最上层
        style = make_style(size=40, y=0.1)
        style["clips"][0]["track"] = "V2"
        docmod.load_style = lambda style_id: style
        kino = FakeKino(tracks=("V1", "V2", "V3"))
        publish.publish(kino, make_doc("block", 2), "block")
        adds = kino.named("title.add")
        check("字幕块用指定轨", bool(adds) and all(item["track"] == "V2" for item in adds), adds)

        # 逐条：从指定轨起往上分车道
        per_cue = make_style(size=40, y=0.1, copies="per_cue")
        per_cue["clips"][0]["track"] = "V2"
        docmod.load_style = lambda style_id: per_cue
        overlapping = docmod.Document(fps=25.0, mode="clips", style="variety")
        overlapping.insert(0, 25, 60, "一", style="variety")
        overlapping.insert(1, 40, 70, "二", style="variety")
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, overlapping, "clips")
        lanes = [item["track"] for item in kino.named("title.add")]
        check("逐条从指定轨起分车道", set(lanes) == {"V2", "V3"}, lanes)

        # 缺轨：发布前拒绝，且不删旧剪辑
        bad = make_style(size=40, y=0.1)
        bad["clips"][0]["track"] = "V9"
        docmod.load_style = lambda style_id: bad
        kino = FakeKino(tracks=("V1", "V2"))
        try:
            publish.publish(kino, make_doc("block", 1), "block")
            check("缺轨要拒绝", False, "没有报错")
        except KinoError as error:
            check("缺轨要拒绝", error.code == "unknown_track", str(error))
        check("缺轨不删旧剪辑", not kino.deleted, kino.deleted)

        # 人名条：指定轨
        spec = template.normalize(docmod.nameplate_spec())
        spec["clips"][0]["track"] = "V4"
        docmod.nameplate_spec = lambda override=None: spec
        sub_v2 = make_style(size=40, y=0.1)
        sub_v2["clips"][0]["track"] = "V2"
        docmod.load_style = lambda style_id: sub_v2
        document = docmod.Document(fps=25.0, mode="block", style="variety")
        document.insert(0, 25, 60, "一", style="variety")
        document.cues[0].kind, document.cues[0].speaker = "sync", "张三"
        document.nameplate = True
        kino = FakeKino(tracks=("V1", "V2", "V3", "V4"))
        publish.publish(kino, document, "block")
        np_adds = [item for item in kino.named("title.add") if item["track"] == "V4"]
        check("人名条用指定轨", len(np_adds) == 1, kino.named("title.add"))

        # 底板共享：人名条文字 V3、底板 V2，字幕在 V1
        shared = template.normalize(docmod.nameplate_spec())
        shared["clips"][0].update({"track": "V3", "plate_track": "V2",
                                   "media": "/tmp/np.mov"})
        docmod.nameplate_spec = lambda override=None: shared
        sub_v1 = make_style(size=40, y=0.1)
        sub_v1["clips"][0]["track"] = "V1"
        docmod.load_style = lambda style_id: sub_v1
        document = docmod.Document(fps=25.0, mode="block", style="variety")
        document.insert(0, 25, 60, "一", style="variety")
        document.cues[0].kind, document.cues[0].speaker = "sync", "张三"
        document.nameplate = True
        kino = FakeKino(tracks=("V1", "V2", "V3"))
        kino.media_frames = 100
        publish.publish(kino, document, "block")
        check("底板共享指定轨", [item[0] for item in kino.media_clips] == ["V2"],
              kino.media_clips)
        check("底板共享不新建轨", not kino.named("track.add"), kino.named("track.add"))

        # 字幕锁轨、底板留 auto：不擅自腾轨，但要给出提示
        pool = [{"id": "c1", "name": "LowerThird", "kind": "composition",
                 "durationUs": 85 * 40000}]
        locked = make_style(size=40, y=0.1)
        locked["clips"][0].update({"track": "V3", "composition": "LowerThird"})
        docmod.load_style = lambda style_id: locked
        kino = FakeKino(tracks=("V1", "V2", "V3"), media=pool)
        report = publish.publish(kino, make_doc("block", 2), "block")
        check("锁轨不自动腾轨",
              not kino.named("track.add") and not kino.media_clips,
              (kino.named("track.add"), kino.media_clips))
        check("锁轨提示底板轨",
              any("底板轨" in note for note in report.notes), report.notes)

        # 字幕：显式底板轨（不自动腾轨）
        plate_style = make_style(size=40, y=0.1)
        plate_style["clips"][0].update({"track": "V3", "plate_track": "V2",
                                        "composition": "LowerThird"})
        docmod.load_style = lambda style_id: plate_style
        kino = FakeKino(tracks=("V1", "V2", "V3"), media=pool)
        publish.publish(kino, make_doc("block", 2), "block")
        check("字幕显式底板轨", [item[0] for item in kino.media_clips] == ["V2"],
              kino.media_clips)
        check("字幕显式底板不腾轨", not kino.named("track.add"), kino.named("track.add"))

        # Kinoklip 媒体池的真实 kind 是 compound/timeline/fusion，不是 composition。
        compound = [{"id": "c2", "name": "LowerThird", "kind": "compound",
                     "durationUs": 85 * 40000}]
        plate_style["animation"] = "fade"
        docmod.load_style = lambda style_id: plate_style
        kino = FakeKino(tracks=("V1", "V2", "V3"), media=compound)
        compound_doc = make_doc("block", 2)
        publish.publish(kino, compound_doc, "block")
        check("合成 kind=compound 也能找到",
              [item[0] for item in kino.media_clips] == ["V2"], kino.media_clips)
        check("读回 clip.add 的 clips[0] id",
              publish.added_clip_id({"clips": [{"id": 42}]}) == 42
              and publish.added_clip_id({"clip": {"id": 7}}) == 7,
              (publish.added_clip_id({"clips": [{"id": 42}]}),
               publish.added_clip_id({"clip": {"id": 7}})))
    finally:
        docmod.load_style = original_style
        docmod.nameplate_spec = original_np

    fields = docmod.load_fields()
    keys = {item["key"] for item in fields.get("clip") or []}
    check("剪辑字段有轨道/底板轨", {"track", "plate_track"} <= keys, keys)


def test_rebuild_after_delete():
    print("宿主删掉剪辑")

    def wipe(kino, clip_id):
        for track, items in kino.clips.items():
            kino.clips[track] = [item for item in items
                                 if int(item.get("id") or 0) != clip_id]

    document = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, document, "block")
    wipe(kino, document.cues[0].clip)
    kino.calls.clear()
    report = publish.publish(kino, document, "block")
    check("删掉的块会重建", len(kino.named("title.add")) == 1, kino.named("title.add"))
    check("重建不报错", not report.errors, report.errors)
    check("提示了重建", any("删除" in note for note in report.notes), report.notes)

    clip_id = document.cues[0].clip
    kino.layers[clip_id] = [item for item in kino.layers[clip_id]
                            if int(item["layer"] or 0) != 0]
    kino.calls.clear()
    publish.publish(kino, document, "block")
    check("基础层没了也重建", len(kino.named("title.add")) == 1, kino.named("title.add"))

    layer_id = document.cues[1].layer
    kino.layers[document.cues[0].clip] = [item for item in kino.layers[document.cues[0].clip]
                                          if int(item["layer"] or 0) != layer_id]
    kino.calls.clear()
    kino.deleted.clear()
    publish.publish(kino, document, "block")
    check("某句副本被删就地刷新", not kino.named("title.add") and not kino.deleted, kino.calls)
    check("副本补回来了",
          any(int(item["layer"]) != layer_id for item in
              kino.layers[document.cues[0].clip]), kino.layers[document.cues[0].clip])

    document.mode = "clips"
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    lost = document.cues[0].clip
    wipe(kino, lost)
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    check("逐条模式也会补回", len(kino.named("title.add")) == 1, kino.named("title.add"))


def test_keys_inside_clip():
    print("关键帧不越界")
    original = docmod.load_style

    def check_window(kino, label):
        windows = {int(item["id"]): (int(item.get("start") or 0),
                                     int(item.get("duration") or 0))
                   for items in kino.clips.values() for item in items}
        bad = []
        for args in kino.named("keyframe.set"):
            clip_id = int(args.get("clip") or 0)
            start, duration = windows.get(clip_id, (0, 0))
            if not (start <= int(args.get("at") or 0) < start + duration):
                bad.append((label, args, windows.get(clip_id)))
        check("%s：关键帧都在剪辑内" % label, not bad, bad)

    docmod.load_style = lambda style_id: {
        "id": style_id, "title": {"size": 40, "textPosY": 0.12},
        "plate": {"enabled": True, "shape": "rounded", "width": 1200, "height": 140,
                  "posY": 0.12, "animation": "fade"},
        "animation": "fade", "motion": {"in": "fade", "out": "fade"},
        "effects": []}
    try:
        kino = FakeKino()
        document = make_doc("block", 2)
        style = docmod.load_style("test")
        clip_spec = template.clip_by_role(template.normalize(style), "subtitle")
        disabled = copy.deepcopy(style)
        for element in disabled.get("elements") or []:
            if element.get("role") == "plate":
                element["enabled"] = False
        check("关掉底板元素后不返回底板",
              publish._Session(kino, document).clip_plate(clip_spec, style=disabled) == {})
        publish.publish(kino, document, "block")
        check_window(kino, "块模式")

        kino = FakeKino()
        document = make_doc("clips", 2)
        publish.publish(kino, document, "clips")
        check_window(kino, "逐条模式")

        kino = FakeKino()
        document = make_doc("block", 2)
        for cue in document.cues:
            cue.kind, cue.speaker = "sync", "张三"
        document.nameplate = True
        publish.publish(kino, document, "block")
        check_window(kino, "含人名条")
    finally:
        docmod.load_style = original


def test_nameplate_override():
    print("人名条覆盖")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    document.insert(0, 25, 60, "一", style="variety")
    document.cues[0].kind, document.cues[0].speaker = "sync", "某村村民 李四"
    document.nameplate = True
    document.nameplate_override = {"lead_frames": 6, "animation": "pop", "elements": {
        "np-text": {"size": 44}, "np-plate": {"fillOpacity": 90}}}
    kino = FakeKino()
    publish.publish(kino, document, "block")
    adds = [item for item in kino.named("title.add") if item.get("track") == "V3"]
    check("人名条用覆盖字号", bool(adds) and "size=44" in (adds[0].get("set") or []),
          adds[0].get("set") if adds else None)
    check("没覆盖的键仍用默认",
          bool(adds) and "textPosX=0.06" in (adds[0].get("set") or []),
          adds[0].get("set") if adds else None)
    check("提前帧也生效", bool(adds) and adds[0]["at"] == 25 - 6,
          adds[0]["at"] if adds else None)
    plate = [item for item in kino.named("title.layer_add") if item.get("kind") == "shape"]
    check("底板透明度用覆盖值",
          bool(plate) and "fillOpacity=90" in (plate[0].get("set") or []),
          plate[0].get("set") if plate else None)

    document.nameplate = False
    kino = FakeKino()
    publish.publish(kino, document, "block")
    check("关了就不生成", not [item for item in kino.named("title.add")
                               if item.get("track") == "V3"])


def test_clip_model():
    print("剪辑模型")
    style = docmod.load_style("broadcast")
    built = template.clips(style)
    check("样式有字幕剪辑", len(built) == 1 and built[0]["role"] == "subtitle", built)
    check("剪辑按顺序引用图层", built[0]["elements"] == ["sub", "plate"], built[0])
    check("剪辑带绑定与复制方式", built[0]["bind"] == "cue.text"
          and built[0]["copies"] == "per_block", built[0])

    spec = docmod.nameplate_spec()
    np_clip = template.clip_by_role(spec, "nameplate")
    check("人名条也是一个剪辑", bool(np_clip) and np_clip["bind"] == "cue.speaker", np_clip)
    check("人名条剪辑只在同期声生成",
          bool(np_clip) and "sync" in (np_clip.get("when") or {}).get("kind", []), np_clip)

    text, extras = template.clip_parts(style, built[0], only_enabled=False)
    check("剪辑里第一个文本层当基础层", text["id"] == "sub", text)
    check("底板算额外图层", [item["id"] for item in extras] == ["plate"], extras)

    manual = {"elements": [{"id": "only", "kind": "text"}]}
    check("没写 clips 也能合成",
          template.normalize(manual)["clips"][0]["elements"] == ["only"],
          template.normalize(manual)["clips"])


def test_clip_bind():
    print("剪辑绑定")
    original = docmod.load_style
    try:
        for bind, expect in (("cue.speaker", "某村村民 李四"),
                             ("fixed:直播中", "直播中"),
                             ("cue.text", "这是字幕")):
            style = make_style(size=40, y=0.1)
            style["clips"][0]["bind"] = bind
            docmod.load_style = lambda style_id, value=style: value
            document = docmod.Document(fps=25.0, mode="block", style="broadcast")
            document.insert(0, 25, 60, "这是字幕。")
            document.cues[0].kind, document.cues[0].speaker = "sync", "某村村民 李四"
            kino = FakeKino()
            publish.publish(kino, document, "block")
            copies = kino.named("title.layer_add")
            check("绑定 %s 上屏正确" % bind,
                  bool(copies) and copies[0].get("text") == expect,
                  copies[0].get("text") if copies else None)
    finally:
        docmod.load_style = original


def test_static_clip():
    print("固定文本剪辑")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["elements"].append({"id": "badge", "kind": "text", "role": "label",
                              "to": "frame", "dy": 0.3, "size": 24, "color": "#ffffff"})
    style["clips"].append({"id": "label1", "name": "固定文本", "role": "label",
                           "elements": ["badge"], "bind": "fixed:直播中",
                           "copies": "none", "track": "above"})
    docmod.load_style = lambda style_id: style
    try:
        document = docmod.Document(fps=25.0, mode="block", style="broadcast")
        document.insert(0, 25, 60, "一")
        document.insert(1, 75, 110, "二")
        kino = FakeKino()
        report = publish.publish(kino, document, "block")
        adds = [item for item in kino.named("title.add") if item.get("track") == "V3"]
        check("生成了固定文本剪辑", len(adds) == 1, adds)
        check("文本是固定值", bool(adds) and adds[0].get("text") == "直播中",
              adds[0].get("text") if adds else None)
        check("覆盖整段", bool(adds) and adds[0]["at"] == 25 and adds[0]["duration"] == 85,
              adds[0] if adds else None)
        check("报告计数", report.statics == 1, report.summary())
        kino.calls.clear()
        kino.deleted.clear()
        again = publish.publish(kino, document, "block")
        check("固定文本没变化不重建", again.statics == 0 and not kino.deleted,
              (again.summary(), kino.deleted))

        style["clips"].append({"id": "label2", "name": "固定文本 2", "role": "label",
                               "elements": ["badge"], "bind": "fixed:OnAir",
                               "copies": "none", "track": "above"})
        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        both = [item for item in kino.named("title.add")
                if item.get("track") in ("V3", "V4")]
        check("两条固定文本分轨", [item["track"] for item in both] == ["V3", "V4"], both)
        check("两条各自上屏", sorted(item["text"] for item in both) == ["OnAir", "直播中"],
              [item.get("text") for item in both])

        style["clips"] = [clip for clip in style["clips"] if clip["id"] != "label1"]
        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        left = [item for item in kino.named("title.add") if item.get("track") == "V3"]
        check("删掉剪辑后清旧剪辑", len(kino.deleted) == 2 and len(left) == 1,
              (kino.deleted, left))
    finally:
        docmod.load_style = original


def test_aux_per_cue():
    print("非字幕逐条")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["elements"].append({"id": "label", "kind": "text", "role": "label",
                              "to": "frame", "dy": 0.2, "size": 24, "color": "#ffffff"})
    style["clips"].append({"id": "label1", "name": "角标", "role": "label",
                           "elements": ["label"], "bind": "cue.text",
                           "copies": "per_cue", "track": "auto"})
    docmod.load_style = lambda style_id: style
    try:
        document = docmod.Document(fps=25.0, mode="block", style="broadcast")
        document.insert(0, 25, 60, "第一句")
        document.insert(1, 75, 110, "第二句")
        kino = FakeKino()
        report = publish.publish(kino, document, "block")
        adds = [item for item in kino.named("title.add") if item.get("track") == "V3"]
        check("辅助逐条建两条", len(adds) == 2, adds)
        check("辅助取 cue.text", sorted(item["text"] for item in adds) == ["第一句", "第二句"],
              [item["text"] for item in adds])
        check("辅助报告计数", report.auxiliaries == 2, report.summary())
        check("辅助剪辑打标记",
              len(document.aux_clips) == 2
              and all(kino.names.get(int(cid)) == "titlefx:aux" for cid in document.aux_clips),
              document.aux_clips)

        kino.calls.clear()
        kino.deleted.clear()
        again = publish.publish(kino, document, "block")
        check("辅助没变化不重建", again.auxiliaries == 0 and not kino.deleted,
              (again.summary(), kino.deleted))

        # bind=cue.speaker：取说话人，而不是句子文本
        style["clips"][-1]["bind"] = "cue.speaker"
        document.cues[0].kind, document.cues[0].speaker = "sync", "李四"
        document.cues[1].kind, document.cues[1].speaker = "sync", "王五"
        kino = FakeKino()
        publish.publish(kino, document, "block")
        adds = [item for item in kino.named("title.add") if item.get("track") == "V3"]
        check("辅助取说话人", sorted(item["text"] for item in adds) == ["李四", "王五"],
              [item["text"] for item in adds])

        # 删掉辅助剪辑后，旧剪辑被清掉
        style["clips"] = [clip for clip in style["clips"] if clip["id"] != "label1"]
        kino.calls.clear()
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        check("删掉辅助剪辑清旧剪辑", len(kino.deleted) == 2, kino.deleted)
    finally:
        docmod.load_style = original


def test_p1_incremental():
    print("人名条/固定文本幂等与占用")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    document.insert(0, 25, 60, "一", style="variety")
    document.cues[0].kind, document.cues[0].speaker = "sync", "李四"
    document.nameplate = True
    kino = FakeKino()
    first = publish.publish(kino, document, "block")
    check("首次生成人名条", first.nameplates == 1, first.summary())
    old = list(document.nameplate_clips)
    kino.calls.clear()
    kino.deleted.clear()
    second = publish.publish(kino, document, "block")
    check("没变化时不重建人名条", second.nameplates == 0, second.summary())
    check("没变化时不删旧人名条", not kino.deleted, kino.deleted)
    check("没变化时不再 title.add",
          not [item for item in kino.named("title.add") if item.get("track") == "V3"],
          kino.named("title.add"))
    check("旧人名条还在", set(old) <= {clip["id"] for clip in kino.clip_list("V3")},
          kino.clip_list("V3"))

    document.cues[0].speaker = "王五"
    kino.calls.clear()
    kino.deleted.clear()
    third = publish.publish(kino, document, "block")
    check("说话人变了重建人名条", third.nameplates == 1 and str(old[0]) in kino.deleted,
          (third.summary(), kino.deleted))

    # 轨上已经有别人的剪辑：先报错，不删旧人名条
    busy = docmod.Document(fps=25.0, mode="block", style="variety")
    busy.insert(0, 25, 60, "一", style="variety")
    busy.cues[0].kind, busy.cues[0].speaker = "sync", "李四"
    busy.nameplate = True
    kino = FakeKino()
    publish.publish(kino, busy, "block")
    kept = list(busy.nameplate_clips)
    kino.deleted.clear()
    kino.call("title.add", track="V3", at=24, duration=10)
    busy.insert(1, 300, 330, "二", style="variety")
    busy.cues[1].kind, busy.cues[1].speaker = "sync", "张三"
    busy.cues[1].start = 24
    busy.cues[1].end = 40
    try:
        publish.publish(kino, busy, "block")
        raised = False
    except publish.KinoError as error:
        raised = error.code == "track_busy"
    check("占用时拒绝并保留旧人名条", raised and not kino.deleted and set(kept) <=
          {clip["id"] for clip in kino.clip_list("V3")}, (raised, kino.deleted))


def test_track_replan():
    print("轨道增删")
    document = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, document, "block")
    check("首次记住字幕轨", document.tracks == ["V2"], document.tracks)

    # 删掉 V2（连带其中的字幕），再建一条新的 V2，上面已经有别的剪辑。
    kino.tracks.remove("V2")
    kino.clips.pop("V2", None)
    kino.call("track.add", type="video")
    kino.clips["V2"] = [{"id": 900, "start": 0, "duration": 200}]
    kino.calls.clear()
    report = publish.publish(kino, document, "block")
    check("轨被删改号时不再报占用", any("重新选择字幕轨" in note for note in report.notes),
          report.notes)
    check("轨被删改号时换新轨发布",
          [item["track"] for item in kino.named("title.add")] == ["V3"],
          kino.named("title.add"))

    # 删掉下面的轨会让上面的轨改号，旧剪辑还活着：要整批删掉重建，不能留在旧位置。
    shifted = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, shifted, "block")
    old = list(shifted.cues[0].clip for cue in shifted.cues if cue.clip)
    kino.tracks = ["V1"]
    kino.clips = {"V1": kino.clips.pop("V2", [])}
    kino.deleted.clear()
    kino.calls.clear()
    publish.publish(kino, shifted, "block")
    check("改号后旧剪辑被删掉重建",
          old and all(str(clip_id) in kino.deleted for clip_id in old), (old, kino.deleted))
    check("改号后发布到新字幕轨",
          [item["track"] for item in kino.named("title.add")] == ["V2"],
          kino.named("title.add"))

    # 删掉下面的轨、再补一条空的新轨：记录名还在，但自己的剪辑已经跟着改号到
    # 别的轨上了，也必须重建到新轨，不能继续 title.set 旧位置。
    shifted2 = make_doc("block", 2)
    kino = FakeKino()
    publish.publish(kino, shifted2, "block")
    old = [cue.clip for cue in shifted2.cues if cue.clip]
    kino.tracks = ["V1"]
    kino.clips = {"V1": kino.clips.pop("V2", [])}
    kino.call("track.add", type="video")
    kino.deleted.clear()
    kino.calls.clear()
    publish.publish(kino, shifted2, "block")
    check("补了新轨也不留在旧位置",
          old and all(str(clip_id) in kino.deleted for clip_id in old), (old, kino.deleted))
    check("补了新轨后发布到记录轨",
          [item["track"] for item in kino.named("title.add")] == ["V2"],
          kino.named("title.add"))

    # 记录轨直接消失：也要恢复，而不是 unknown_track；且不能退到 V1 画面轨。
    second = make_doc("block", 1)
    kino = FakeKino()
    publish.publish(kino, second, "block")
    kino.tracks.remove("V2")
    kino.clips.pop("V2", None)
    kino.calls.clear()
    report = publish.publish(kino, second, "block")
    check("轨消失时自动补轨", [item["track"] for item in kino.named("title.add")] == ["V2"],
          kino.named("title.add"))
    check("轨消失时说明原因", any("重新选择字幕轨" in note for note in report.notes),
          report.notes)

    # 没有记录轨、顶上又有别人的剪辑：自动模式要往上加轨，不报 track_busy。
    fresh = make_doc("block", 1)
    kino = FakeKino(clips={"V2": [{"id": 77, "start": 0, "duration": 30}]})
    report = publish.publish(kino, fresh, "block")
    check("没记录轨时自动避开占用轨",
          [item["track"] for item in kino.named("title.add")] == ["V3"],
          kino.named("title.add"))
    check("避开后记住新轨", fresh.tracks == ["V3"], fresh.tracks)

    # 记录丢了但剪辑还在：认领旧轨，别在别处再叠一层字幕。
    adopted = make_doc("block", 1)
    kino = FakeKino()
    publish.publish(kino, adopted, "block")
    kino.calls.clear()
    kino.deleted.clear()
    adopted.tracks = []
    report = publish.publish(kino, adopted, "block")
    check("记录丢失时认领旧轨",
          not kino.named("title.add") and not kino.deleted,
          (kino.named("title.add"), kino.deleted))
    check("认领后重新记住轨", adopted.tracks == ["V2"], adopted.tracks)

    # 旧文档把画面轨 V1 记成字幕轨：加载时丢掉这条记录并放弃旧剪辑引用，
    # 发布时自动选到画面轨上面，绝不删画面轨上的剪辑。
    import tempfile
    legacy = docmod.Document(fps=25.0, mode="block", tracks=["V1"])
    legacy.insert(0, 25, 50, "旧文档")
    legacy.cues[0].clip, legacy.cues[0].layer, legacy.cues[0].block = 7, 2, 1
    legacy.cues[0].pub = {"shown": "旧文档"}
    path = tempfile.mktemp(suffix=".titlefx.json")
    legacy.save(path)
    loaded = docmod.Document.load(path)
    os.unlink(path)
    check("旧文档不再把画面轨当字幕轨", loaded.tracks == [], loaded.tracks)
    check("旧文档的旧剪辑引用被清掉",
          loaded.cues[0].clip == 0 and loaded.cues[0].pub is None,
          (loaded.cues[0].clip, loaded.cues[0].pub))
    kino = FakeKino(clips={"V2": [{"id": 9, "start": 0, "duration": 20}]})
    report = publish.publish(kino, loaded, "block")
    check("旧文档自动选到画面轨上面",
          [item["track"] for item in kino.named("title.add")] == ["V3"],
          kino.named("title.add"))
    check("旧文档不删画面轨上的剪辑", "7" not in kino.deleted, kino.deleted)


def test_clip_copies():
    print("剪辑复制方式")
    original = docmod.load_style
    try:
        for copies, expect in (("per_block", 1), ("per_cue", 2)):
            style = make_style(size=40, y=0.1)
            style["clips"][0]["copies"] = copies
            docmod.load_style = lambda style_id, value=style: value
            document = docmod.Document(fps=25.0, mode="block", style="broadcast")
            document.insert(0, 25, 60, "一")
            document.insert(1, 75, 110, "二")
            kino = FakeKino()
            publish.publish(kino, document, "block")
            check("%s 生成 %d 个剪辑" % (copies, expect),
                  len(kino.named("title.add")) == expect, len(kino.named("title.add")))
            check("%s 同步顶部模式" % copies,
                  document.mode == ("clips" if copies == "per_cue" else "block"),
                  document.mode)
    finally:
        docmod.load_style = original


def test_plate_media():
    print("动画底板")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["clips"][0]["media"] = "/tmp/plate.mov"
    docmod.load_style = lambda style_id: style
    try:
        document = make_doc("block", 2)
        kino = FakeKino(tracks=("V1", "V2"))
        kino.media_frames = 200
        report = publish.publish(kino, document, "block")
        check("字幕整体上移一条",
              "V3" in kino.video_tracks() and document.tracks == ["V3"],
              (kino.video_tracks(), document.tracks))
        check("字幕发到新轨",
              any(item.get("track") == "V3" for item in kino.named("title.add")),
              kino.named("title.add"))
        check("底板放在腾出的轨", [item[0] for item in kino.media_clips] == ["V2"],
              kino.media_clips)
        check("底板按块对齐",
              kino.media_clips and kino.media_clips[0][1:3] == (25, 85), kino.media_clips)
        check("报告写了腾轨与计数",
              report.plates == 1 and any("释放为底板轨" in note for note in report.notes),
              (report.summary(), report.notes))

        style["clips"][0]["media"] = "/tmp/short.mov"
        short = make_doc("block", 2)
        short.plate_track = ""
        kino = FakeKino(tracks=("V1", "V2"))
        kino.media_frames = 40
        report = publish.publish(kino, short, "block")
        check("素材比块短会截断",
              kino.media_clips and kino.media_clips[0][2] == 40
              and any("截断" in note for note in report.notes),
              (kino.media_clips, report.notes))

        style["clips"][0]["media"] = ""
        stale = list(document.plate_clips)
        kino = FakeKino(tracks=("V1", "V2", "V3"))
        publish.publish(kino, document, "block")
        check("关掉底板会清旧剪辑",
              bool(stale) and all(str(clip_id) in kino.deleted for clip_id in stale)
              and not kino.media_clips, (stale, kino.deleted, kino.media_clips))
    finally:
        docmod.load_style = original



def test_plate_ownership():
    print("底板属主与腾轨")
    original = docmod.load_style
    style = make_style(plate={"fill": "#10131a", "w": 0.8, "h": 0.2})
    style["clips"][0]["media"] = "/tmp/sub-plate.mov"
    docmod.load_style = lambda style_id: style
    try:
        document = make_doc("block", 2)
        document.nameplate = True
        document.cues[0].kind, document.cues[0].speaker = "sync", "李四"
        document.nameplate_override = {"clips": {"nameplate": {"media": "/tmp/np-plate.mov"}}}
        kino = FakeKino(tracks=("V1", "V2"))
        kino.media_frames = 200
        first = publish.publish(kino, document, "block")
        owners = dict(document.plate_owners)
        np_plates = [int(key) for key, owner in owners.items() if owner == "nameplate"]
        sub_plates = [int(key) for key, owner in owners.items() if owner == "subtitle"]
        check("底板按属主分账", bool(np_plates) and bool(sub_plates),
              (np_plates, sub_plates, document.plate_owners))
        check("底板发布成功", not first.errors, first.errors)
        kino.deleted.clear()
        publish.publish(kino, document, "block")
        alive = {clip["id"] for track in kino.tracks for clip in kino.clip_list(track)}
        check("重发不删人名条底板",
              all(clip_id in alive for clip_id in np_plates)
              and not (set(np_plates) & {int(value) for value in kino.deleted}),
              (np_plates, kino.deleted, alive))

        # 轨道上已有 V3/V4：腾轨必须用宿主新建的 V5，不能算术猜成 V3
        kino = FakeKino(tracks=("V1", "V2", "V3", "V4"),
                        clips={"V3": [{"id": 900, "start": 0, "duration": 50}]})
        kino.media_frames = 200
        fresh = make_doc("block", 2)
        fresh.tracks = ["V2"]
        report = publish.publish(kino, fresh, "block")
        check("腾轨用宿主新建的轨", fresh.tracks == ["V5"], fresh.tracks)
        check("不把字幕挪到已有轨",
              not [item for item in kino.named("clip.move")
                   if item.get("track") == "V3"], kino.named("clip.move"))
        check("原有剪辑还在", [clip["id"] for clip in kino.clip_list("V3")] == [900],
              kino.clip_list("V3"))
        check("腾轨成功并有提示", fresh.plate_track == "V2"
              and any("释放为底板轨" in note for note in report.notes), report.notes)

        # 底板轨有别人的剪辑：先报错，不覆盖
        busy = make_doc("block", 2)
        busy.tracks = ["V3"]
        busy.plate_track = "V2"
        kino = FakeKino(tracks=("V1", "V2", "V3"),
                        clips={"V2": [{"id": 901, "start": 0, "duration": 80}]})
        kino.media_frames = 200
        try:
            publish.publish(kino, busy, "block")
            raised = False
        except publish.KinoError as error:
            raised = error.code == "track_busy"
        check("底板轨占用时拒绝", raised and [clip["id"] for clip in kino.clip_list("V2")] == [901],
              (raised, kino.clip_list("V2")))
    finally:
        docmod.load_style = original


def test_trailing_visible_span():
    print("接管末尾句子")
    kino = FakeKino()
    kino.layers[7] = [{"layer": 0, "kind": "text", "text": "末句", "visible": True}]
    kino.keyframes[(7, 0)] = [(25, 100)]
    specs = publish.title_cue_specs(kino, {"id": 7, "start": 0, "duration": 50})
    check("没有淡出键的末句也要收段", specs == [{"start": 25, "end": 50,
                                                 "text": "末句", "layer": 0}], specs)

def test_line_start_rules():
    print("行首禁则")
    texts = ["今天我们要学习的是关于河道治理的办法与措施",
             "这是一条非常重要的规定我们需要认真执行并且长期坚持",
             "他们讨论的问题是如何把新的技术用到实际生产里面去",
             "村里的道路修好以后大家的出行变得非常方便了很多人都很高兴"]
    forbidden = set(segmentation.NO_LINE_START)
    check("行首禁则表非空", bool(forbidden), sorted(forbidden)[:5])
    for text in texts:
        for limit in (8, 10, 12):
            pieces = segmentation.split_cue(text, limit)
            bad = [piece for piece in pieces if piece and piece[0] in forbidden]
            check("句首不是虚词（%s…，%d 字）" % (text[:6], limit), not bad, pieces)
    check("禁则只影响断点，不丢字",
          "".join(segmentation.split_cue(texts[0], 10)).replace(" ", "")
          == texts[0].replace(" ", ""), segmentation.split_cue(texts[0], 10))


def test_clip_media_bind():
    print("剪辑底板与元素绑定")
    original = docmod.nameplate_spec
    spec = template.normalize(docmod.nameplate_spec())
    spec["elements"].append({"id": "np-title", "kind": "text", "role": "title",
                             "to": "np-text", "dy": -0.06, "size": 24,
                             "color": "#ffffff", "bind": "cue.speaker.title",
                             "align": "left", "anchor": "left"})
    spec["clips"][0]["elements"] = ["np-text", "np-plate", "np-title"]
    spec["clips"][0]["bind"] = "cue.speaker.name"
    spec["clips"][0]["media"] = "/tmp/np.mov"
    docmod.nameplate_spec = lambda override=None: spec
    try:
        document = docmod.Document(fps=25.0, mode="block", style="variety")
        document.insert(0, 25, 60, "一")
        document.cues[0].kind, document.cues[0].speaker = "sync", "某村村民 李四"
        document.nameplate = True
        kino = FakeKino(tracks=("V1", "V2"))
        kino.media_frames = 100
        publish.publish(kino, document, "block")
        adds = [item for item in kino.named("title.add") if item.get("track") == "V4"]
        check("人名条按姓名绑定上屏", bool(adds) and adds[0].get("text") == "李四", adds)
        extra = [item for item in kino.named("title.layer_add")
                 if item.get("text") == "某村村民"]
        check("职务作为单独一层（不强制换行）", bool(extra), kino.named("title.layer_add"))
        check("人名条底板占下一条轨", [item[0] for item in kino.media_clips] == ["V3"],
              kino.media_clips)
    finally:
        docmod.nameplate_spec = original


def test_canvas():
    print("画布编辑")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.canvas import (CanvasEditor, drag_offset, frame_rect, new_shape,
                                       snap_value, to_fraction)

    rect = frame_rect(800, 450, 0)
    check("画布保持 16:9", abs(rect.width() / rect.height() - 16 / 9) < 0.01, rect)
    centre = to_fraction(rect.center(), rect)
    check("中心点是 0.5/0.5", abs(centre.x() - 0.5) < 0.01 and abs(centre.y() - 0.5) < 0.01,
          centre)
    top = to_fraction(QPointF(rect.center().x(), rect.top()), rect)
    check("y 从画面底部量", abs(top.y() - 1.0) < 0.01, top)
    dx, dy = drag_offset(QPointF(0, 0),
                         QPointF(rect.width() * 0.1, -rect.height() * 0.05), rect)
    check("拖动换算成比例", abs(dx - 0.1) < 0.01 and abs(dy - 0.05) < 0.01, (dx, dy))
    check("吸附到已有目标", snap_value(0.502, [0.5]) == 0.5 and snap_value(0.6, [0.5]) == 0.6)
    shape = new_shape("rect", QPointF(0, 0),
                      QPointF(rect.width() * 0.5, rect.height() * 0.25), rect, "el9")
    check("拉框生成形状", shape["w"] == 960 and shape["h"] == 270, (shape["w"], shape["h"]))

    application = QApplication.instance() or QApplication([])
    draft = template.normalize(make_style(size=40, y=0.1, plate={"enabled": True}))
    canvas = CanvasEditor()
    canvas.resize(800, 470)
    canvas.set_template(draft, "subtitle")
    elements = canvas.elements()
    check("画布列出剪辑图层", [item["id"] for item in elements] == ["sub", "plate"],
          [item["id"] for item in elements])
    sub_rect = canvas.element_rect(elements[0])
    check("命中测试选中文字", canvas.element_at(sub_rect.center()) == "sub",
          canvas.element_at(sub_rect.center()))

    moved = []
    canvas.moveRequested.connect(
        lambda element_id, mx, my: moved.append((element_id, round(mx, 3), round(my, 3))))
    start = sub_rect.center()
    canvas.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, start, Qt.LeftButton,
                                       Qt.LeftButton, Qt.NoModifier))
    target = QPointF(start.x() + canvas.frame().width() * 0.05, start.y())
    canvas.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, target, Qt.NoButton,
                                      Qt.LeftButton, Qt.NoModifier))
    check("拖动写回 dx", bool(moved) and moved[0][0] == "sub"
          and abs(moved[0][1] - 0.05) < 0.006, moved)
    canvas.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, target, Qt.LeftButton,
                                         Qt.NoButton, Qt.NoModifier))

    before = float(draft["layout"]["y"])
    canvas._snapshot()
    draft["layout"]["y"] = 0.3
    canvas.undo()
    check("画布内可撤销", abs(draft["layout"]["y"] - before) < 1e-6, draft["layout"])
    created = []
    canvas.createRequested.connect(created.append)
    canvas.set_tool("rect")
    a = QPointF(canvas.frame().x() + 40, canvas.frame().y() + 40)
    b = QPointF(a.x() + 120, a.y() + 60)
    canvas.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, a, Qt.LeftButton,
                                       Qt.LeftButton, Qt.NoModifier))
    canvas.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, b, Qt.NoButton,
                                      Qt.LeftButton, Qt.NoModifier))
    canvas.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, b, Qt.LeftButton,
                                         Qt.NoButton, Qt.NoModifier))
    check("拉框建出形状元素",
          bool(created) and created[0]["kind"] == "shape" and created[0]["w"] > 0,
          created)

    canvas.set_selected("plate")
    plate = canvas.element("plate")
    plate_rect = canvas.element_rect(plate)
    resized = []
    canvas.resizeRequested.connect(
        lambda element_id, w, h, mx, my: resized.append((element_id, w, h)))
    corner = QPointF(plate_rect.right(), plate_rect.bottom())
    canvas.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, corner, Qt.LeftButton,
                                       Qt.LeftButton, Qt.NoModifier))
    canvas.mouseMoveEvent(QMouseEvent(QEvent.MouseMove,
                                      QPointF(corner.x() + 30, corner.y() + 20), Qt.NoButton,
                                      Qt.LeftButton, Qt.NoModifier))
    check("拖控制点改宽高",
          bool(resized) and resized[0][0] == "plate" and resized[0][1] > 1200
          and resized[0][2] > 170, resized)
    canvas.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease,
                                         QPointF(corner.x() + 30, corner.y() + 20),
                                         Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    texts = []
    canvas.textRequested.connect(lambda element_id, value: texts.append((element_id, value)))
    canvas.mouseDoubleClickEvent(QMouseEvent(QEvent.MouseButtonDblClick, sub_rect.center(),
                                             Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    check("双击文字出现就地编辑框", canvas._text_edit is not None)
    canvas._text_edit.setText("改好的字")
    canvas._text_edit.editingFinished.emit()
    check("就地编辑写回文字", texts == [("sub", "改好的字")], texts)
    canvas.set_guides(False)
    check("参考线可关", canvas.guides is False)

    moved.clear()
    canvas.set_selected("sub")
    canvas.align_selected("left")
    layout_x = float(draft["layout"]["x"])
    width = canvas.element_rect(canvas.element("sub")).width() / canvas.frame().width()
    check("左对齐到安全区", abs(layout_x + moved[-1][1] - (0.05 + width / 2)) < 0.01,
          (layout_x + moved[-1][1], width))
    moved.clear()
    canvas.align_selected("center")
    check("画面居中", abs(layout_x + moved[-1][1] - 0.5) < 1e-6, moved[-1])
    canvas.close()
    application.processEvents()


def test_main_menu():
    print("主界面模板入口")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    application.processEvents()
    index = window.style_box.currentIndex()
    check("工具栏下拉显示模板名",
          window.style_box.itemData(index) == window.document.style,
          window.style_box.itemText(index))
    check("菜单显示当前模板",
          window.act_current_template.text().startswith("当前模板："),
          window.act_current_template.text())
    check("工具栏有模板库入口", window.style_library.toolTip().startswith("模板库"))
    check("工具栏有拉取稿件入口",
          window.act_fetch_doc.text().startswith("拉取稿件"),
          window.act_fetch_doc.text())
    check("声音入口已标准化",
          window.act_timeline.text().startswith("获取时间轴声音"),
          window.act_timeline.text())
    check("类型下拉含导语", window.kind_box.findData("lead") >= 0,
          [window.kind_box.itemText(i) for i in range(window.kind_box.count())])
    window.document.cues = [docmod.Cue(text="导语一句", start=0, end=10, kind="vo",
                                       content="lead"),
                            docmod.Cue(text="正文一句", start=10, end=20, kind="vo",
                                       content="vo")]
    window._refresh_all()
    check("类型列区分导语",
          table_text(window, 0, 1) == "导语"
          and table_text(window, 1, 1) == "正文",
          (table_text(window, 0, 1), table_text(window, 1, 1)))
    window.select_row(0) if hasattr(window, "select_row") else None
    check("菜单有语言入口",
          {"zh-Hans", "en"} <= set(window._language_actions), list(window._language_actions))
    window.set_language("en")
    check("切换语言写进文档", window.document.language == "en", window.document.language)
    check("英文规则已生效", segmentation.MODE == "words", segmentation.MODE)
    window.set_language("zh-Hans")
    window.style_box.setCurrentIndex(1 if window.style_box.count() > 1 else 0)
    application.processEvents()
    check("下拉切换会改文档样式",
          window.document.style == window.style_box.currentData(), window.document.style)
    window.show_shortcuts()
    application.processEvents()
    check("帮助菜单有快捷键表",
          window.act_shortcuts.shortcut().toString() == "Ctrl+/"
          and window.shortcut_tree.topLevelItemCount() >= 12,
          (window.act_shortcuts.shortcut().toString(),
           window.shortcut_tree.topLevelItemCount()))
    from PySide6.QtWidgets import QDialogButtonBox
    shortcut_box = window._shortcut_dialog.findChild(QDialogButtonBox)
    window.open_document_settings()
    application.processEvents()
    settings_box = window._document_settings_dialog.findChild(QDialogButtonBox)
    check("非模态对话框统一用标准关闭按钮",
          shortcut_box is not None and settings_box is not None
          and shortcut_box.button(QDialogButtonBox.Close).text() == "关闭"
          and settings_box.button(QDialogButtonBox.Close).text() == "关闭",
          (shortcut_box, settings_box))
    shortcut_box.button(QDialogButtonBox.Close).click()
    settings_box.button(QDialogButtonBox.Close).click()
    application.processEvents()
    check("非模态对话框关闭按钮生效",
          window._shortcut_dialog.isHidden()
          and window._document_settings_dialog.isHidden(),
          (window._shortcut_dialog.isHidden(),
           window._document_settings_dialog.isHidden()))
    window.dirty = False
    window.close()
    application.processEvents()


def test_toolbar_balance():
    print("工具栏 / 菜单平衡：发布下拉、新建中枢、模板库/体检图标")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QToolButton
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    application.processEvents()
    publish_actions = [action for action in window.publish_menu.actions()
                       if not action.isSeparator()]
    check("发布按钮是带下拉的默认动作",
          window.publish_button.defaultAction() is window.act_publish
          and window.publish_button.popupMode() == QToolButton.MenuButtonPopup,
          (window.publish_button.defaultAction(), window.publish_button.popupMode()))
    check("发布下拉含全部发布/导出/检查宿主",
          publish_actions == [window.act_publish_all, window.act_export,
                              window.act_check_host],
          [action.text() for action in publish_actions])
    window.act_publish.setText("发布字幕（3）")
    check("发布按钮文字跟随动作", "3" in window.publish_button.text(),
          window.publish_button.text())
    window._update_publish_action()
    more_actions = [action for action in window.more_menu.actions()
                    if not action.isSeparator()]
    check("更多菜单移除导出与体检并分组",
          window.act_export not in more_actions and window.act_check not in more_actions
          and more_actions == [window.act_snap_one, window.act_snap_all,
                               window.act_resegment, window.act_resegment_all,
                               window.act_tidy, window.act_rebuild]
          and sum(1 for action in window.more_menu.actions() if action.isSeparator()) == 2,
          [action.text() for action in more_actions])
    insert_actions = window.insert_type_menu.actions()
    insert_texts = [action.text() for action in insert_actions if not action.isSeparator()]
    check("新建菜单含当前帧新建/粘贴文本/插入片段",
          "在当前帧新建字幕句" in insert_texts
          and any(text.startswith("粘贴文本") for text in insert_texts)
          and any(action is window.act_insert_snippet for action in insert_actions)
          and "卡片模板" in insert_texts,
          insert_texts[-6:])
    check("模板库图标入口可见且仅打轴镜头显示",
          window.library_button.toolTip().startswith("模板库")
          and window.library_button.accessibleName() == "模板库"
          and not window.library_button.icon().isNull()
          and not window.library_button.isHidden(),
          (window.library_button.toolTip(), window.library_button.isHidden()))
    check("体检为图标按钮并带提示",
          window.check_button.defaultAction() is window.act_check
          and window.check_button.toolButtonStyle() == Qt.ToolButtonIconOnly
          and "对帧体检" in window.check_button.toolTip()
          and "Ctrl+K" in window.check_button.toolTip()
          and not window.check_button.icon().isNull()
          and not window.check_button.isHidden(),
          (window.check_button.toolTip(), window.check_button.toolButtonStyle()))
    window.set_workspace_mode("graphics")
    application.processEvents()
    check("图文镜头隐藏模板库/更多/体检",
          window.library_button.isHidden() and window.more_button.isHidden()
          and window.check_button.isHidden()
          and "卡片" in window.act_publish.text()
          and "卡片" in window.publish_button.text(),
          (window.library_button.isHidden(), window.more_button.isHidden(),
           window.check_button.isHidden(), window.publish_button.text()))
    window.set_workspace_mode("arrange")
    application.processEvents()
    check("发布镜头恢复更多与体检并隐藏模板库",
          not window.check_button.isHidden() and not window.more_button.isHidden()
          and window.library_button.isHidden()
          and window.act_publish.text().endswith("发布全部"),
          (window.check_button.isHidden(), window.more_button.isHidden(),
           window.library_button.isHidden(), window.act_publish.text()))
    edit_actions = window.menuBar().actions()[1].menu().actions()
    groups = []
    current = []
    for action in edit_actions:
        if action.isSeparator():
            groups.append(current)
            current = []
        else:
            current.append(action.text())
    groups.append(current)
    check("编辑菜单分成撤销/输入/整理三组",
          [len(group) for group in groups] == [2, 3, 4],
          [len(group) for group in groups])
    window.dirty = False
    window.close()
    application.processEvents()


def test_segment_bar():
    print("主界面当前段落")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.objecttable import COL_SEGMENT
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.fps = 25.0
    window.document.segments = [
        docmod.Segment(id=1, name="导语", start=0, end=100),
        docmod.Segment(id=2, name="正文", start=100, end=200)]
    window.document.cues = [
        docmod.Cue(uid=1, start=10, end=20, text="第一句"),
        docmod.Cue(uid=2, start=120, end=140, text="第二句")]
    window.player.position = lambda: 5.0  # 25fps → 第 125 帧，属于“正文”
    window._refresh_all()
    check("当前段落跟随播放头",
          "正文" in window.segment_label.text() and window._current_segment_id == 2,
          (window.segment_label.text(), window._current_segment_id))
    check("对象表有段落列",
          window.model.data(window.model.index(0, COL_SEGMENT)) == "导语"
          and window.model.data(window.model.index(1, COL_SEGMENT)) == "正文",
          [window.model.data(window.model.index(row, COL_SEGMENT))
           for row in range(window.model.rowCount())])
    calls = []
    window.do_publish = lambda **kwargs: calls.append(kwargs)
    window.publish_current_segment()
    check("主界面发布本段", calls == [{"scope": "all", "segment": 2}], calls)
    window.dirty = False
    window.close()
    application.processEvents()


def test_rundown_tab():
    print("主界面底部节目单页签")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.objecttable import COL_SEGMENT
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.fps = 25.0
    window.document.segments = [docmod.Segment(id=1, name="导语", start=100, end=200),
                                docmod.Segment(id=2, name="正文", start=200, end=300)]
    window.document.cues = [docmod.Cue(uid=1, start=210, end=220, text="正文一"),
                            docmod.Cue(uid=2, start=120, end=130, text="导语一"),
                            docmod.Cue(uid=3, start=5, end=6, text="段外"),
                            docmod.Cue(uid=4, start=230, end=240, text="正文二")]
    window.show()
    application.processEvents()
    window._refresh_all()
    application.processEvents()
    check("底部面板默认收起", window.bottom_tabs.isHidden(),
          window.bottom_tabs.isHidden())
    window.act_bottom_panel.setChecked(True)
    application.processEvents()
    check("底部面板可展开列表",
          window.bottom_tabs.isVisible()
          and window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.list_page,
          (window.bottom_tabs.isVisible(), window.bottom_tabs.currentWidget(),
           window.program_stack.currentWidget()))
    window._show_bottom_tab("rundown")
    application.processEvents()
    check("节目单在底部页签可展开",
          window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.rundown_panel
          and window.rundown_panel.isVisible(),
          (window.bottom_tabs.currentWidget(), window.program_stack.currentWidget()))
    titles = [window.rundown_panel.tree.topLevelItem(index).text(0)
              for index in range(window.rundown_panel.tree.topLevelItemCount())]
    check("停靠节目单按段落分组", len(titles) == 3
          and "导语" in titles[0] and "正文" in titles[1] and "未归属" in titles[2],
          titles)
    window._show_bottom_tab("list")
    labels = [window.model.data(window.model.index(row, COL_SEGMENT))
              for row in range(window.model.rowCount())]
    check("对象表按段落排序", labels == ["导语", "正文", "正文", "未归属"], labels)
    check("对象表段落列合并",
          window.table.rowSpan(1, COL_SEGMENT) == 2
          and window.table.rowSpan(0, COL_SEGMENT) == 1,
          [window.table.rowSpan(row, COL_SEGMENT)
           for row in range(window.model.rowCount())])
    check("视图菜单可切换底部面板",
          window.act_bottom_panel in window.view_menu.actions()
          and window.act_bottom_panel.isChecked())
    window._set_bottom_visible(False)
    check("底部面板可收起",
          not window.bottom_tabs.isVisible()
          and not window.act_bottom_panel.isChecked(),
          (window.bottom_tabs.isVisible(), window.act_bottom_panel.isChecked()))
    window._set_bottom_visible(True)
    window.dirty = False
    window.close()
    application.processEvents()


def test_insert_types():
    print("按类型新建")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    types = docmod.insert_types()
    check("类型目录含字幕与图文",
          any(item.get("family") == "cue" for item in types)
          and any(item.get("family") == "card" for item in types),
          [item.get("id") for item in types])
    check("图文类型模板都存在",
          all(docmod.load_card_template(str(item.get("template") or ""))
              for item in types if item.get("family") == "card"),
          [item.get("template") for item in types if item.get("family") == "card"])
    window.insert_type("cue_vo")
    cue = next((item for item in window.document.cues if item.kind == "vo"), None)
    check("字幕类型新建为 0 帧待打轴",
          cue is not None and cue.content == "vo" and cue.start == cue.end
          and not cue.text,
          None if cue is None else (cue.start, cue.end, cue.kind, cue.content))
    calls = []
    window.card_panel.add_card = (
        lambda template, lane, duration, before_add=None, start_frame=None:
        (calls.append((template, lane, duration)) or 1))
    window.insert_type("card_nameplate")
    check("卡片类型用默认模板/车道/时长",
          bool(calls) and calls[0][0] == "lower_third" and calls[0][1] == "overlay"
          and calls[0][2] == int(round(window.document.fps * 3)), calls)
    window.dirty = False
    window.close()
    application.processEvents()


def test_template_library():
    print("模板库")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.templatelib import (NameplatePreviewDialog, TemplateLibrary,
                                            render_card, render_style)

    application = QApplication.instance() or QApplication([])
    ids = docmod.style_ids()
    check("内置模板可列出", {"broadcast", "variety", "film"} <= set(ids), ids)
    entries = docmod.template_entries()
    check("统一清单含字幕、图文卡与人名条",
          {entry["usage"] for entry in entries} == {"subtitle", "card", "nameplate"}
          and {"lower_third", "broadcast", "default"} <= {entry["id"] for entry in entries},
          entries)
    image = render_style("broadcast")
    check("缩略图能渲染", not image.isNull() and image.width() == 176,
          (image.width(), image.height()))
    card_image = render_card("lower_third")
    check("图文卡缩略图能渲染", not card_image.isNull() and card_image.width() == 176,
          (card_image.width(), card_image.height()))
    dialog = TemplateLibrary(None, "broadcast")
    check("模板库列出全部模板", dialog.grid.count() == len(entries),
          dialog.grid.count())
    dialog.usage_box.setCurrentIndex(dialog.usage_box.findData("card"))
    check("模板库能只看图文卡", dialog.grid.count() == len(docmod.card_template_ids()),
          dialog.grid.count())
    dialog.usage_box.setCurrentIndex(0)

    np_entry = None
    dialog.usage_box.setCurrentIndex(dialog.usage_box.findData("nameplate"))
    for row in range(dialog.grid.count()):
        dialog.grid.setCurrentRow(row)
        candidate = dialog._entry()
        if candidate and candidate["usage"] == "nameplate":
            np_entry = candidate
            break
    check("人名条模板可选中", np_entry is not None, np_entry)
    preview = NameplatePreviewDialog(docmod.load_nameplate_template(np_entry["id"]),
                                     np_entry["id"])
    texts = [element.get("text") for element in preview.canvas.draft["elements"]
             if element.get("kind") == "text"]
    check("人名条独立预览填示例文字", "张三" in texts, texts)
    preview.close()

    library = TemplateLibrary(None, "", None)
    library.usage_box.setCurrentIndex(library.usage_box.findData("nameplate"))
    library.grid.setCurrentRow(0)
    entry = library._entry()
    check("人名条可套用", entry is not None and entry["usage"] == "nameplate", entry)
    check("人名条预览按钮只对人名条启用", library.preview_button.isEnabled(),
          library.preview_button.isEnabled())
    library._apply()
    check("套用后记录人名条选择",
          library.chosen_nameplate == entry["id"] and not library.chosen,
          (library.chosen_nameplate, library.chosen))
    library.close()
    dialog.usage_box.setCurrentIndex(0)
    dialog.driver_box.setCurrentIndex(dialog.driver_box.findData("single"))
    check("模板库能按单条驱动筛选", dialog.grid.count() == len(
        [entry for entry in entries if "single" in entry["driver"]]),
        dialog.grid.count())
    dialog.driver_box.setCurrentIndex(dialog.driver_box.findData("merged"))
    check("模板库能按合并驱动筛选", dialog.grid.count() == len(
        [entry for entry in entries if "merged" in entry["driver"]]),
        dialog.grid.count())
    dialog.driver_box.setCurrentIndex(0)
    dialog.usage_box.setCurrentIndex(dialog.usage_box.findData("card"))
    dialog.grid.setCurrentRow(0)
    entry = dialog._entry()
    check("图文卡条目按用途识别", entry is not None and entry["usage"] == "card", entry)
    dialog._apply()
    check("图文卡条目选择后走新建卡", dialog.chosen_card == entry["id"]
          and dialog.chosen == "", (dialog.chosen, dialog.chosen_card))
    dialog.usage_box.setCurrentIndex(0)

    style_id = docmod.unique_template_id("测试模板")
    card_id = docmod.unique_card_template_id("测试派生卡")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_export_test.json")
    try:
        docmod.save_template(docmod.load_style("broadcast"), style_id, "测试模板")
        check("另存为生成用户模板", docmod.is_user_template(style_id)
              and style_id in docmod.style_ids(), style_id)
        dialog.reload(select=style_id)
        check("用户模板排在库里", dialog.grid.count() == len(docmod.template_entries()),
              dialog.grid.count())
        docmod.rename_template(style_id, "改名后")
        check("重命名生效", docmod.load_style(style_id).get("name") == "改名后",
              docmod.load_style(style_id).get("name"))
        docmod.export_template(style_id, path)
        imported = docmod.import_template(path)
        check("导出再导入得到新模板",
              bool(imported) and imported != style_id and docmod.is_user_template(imported),
              imported)
        docmod.delete_template(imported)
        docmod.derive_card_template("broadcast", card_id, "测试派生卡")
        derived = docmod.load_card_template(card_id)
        check("从字幕派生图文卡",
              derived.get("usage") == "card"
              and (derived.get("card") or {}).get("mode") == "static"
              and any(element.get("id") == "title" for element in derived.get("elements") or []),
              (derived.get("usage"), (derived.get("card") or {}).get("mode")))
        check("派生卡继承底板",
              any(element.get("role") == "plate" for element in derived.get("elements") or []),
              [element.get("role") for element in derived.get("elements") or []])
        copy_id = dialog._save_as("card", derived, "测试另存卡")
        check("模板库统一另存入口写卡", docmod.is_user_card_template(copy_id)
              and copy_id in docmod.card_template_ids(), copy_id)
        docmod.delete_card_template(copy_id)
        check("模板库默认卡可用",
              bool((dialog._default_template("card").get("elements") or [])),
              dialog._default_template("card").get("name"))
        docmod.delete_template(style_id)
        docmod.delete_card_template(card_id)
        check("删除用户模板", not docmod.is_user_template(style_id), style_id)
        check("删除用户图文卡模板", not docmod.is_user_card_template(card_id), card_id)
        check("内置模板不能删", not docmod.delete_template("broadcast"))
    finally:
        for stale in (style_id,):
            docmod.delete_template(stale)
        docmod.delete_card_template(card_id)
        if os.path.isfile(path):
            os.unlink(path)
        dialog.close()
        application.processEvents()


def test_template_edit():
    print("模板直接编辑")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.styledlg import StyleDialog
    from titlefx_timing.templatelib import TemplateLibrary

    document = docmod.Document(fps=25.0)
    template = docmod.load_style("broadcast")
    dialog = StyleDialog(document, None, None, template=template, template_mode=True)
    check("模板模式不出现人名条", dialog.np_page is None
          and [dialog.clip_box.itemText(index) for index in range(dialog.clip_box.count())]
          == ["字幕"],
          (dialog.np_page, [dialog.clip_box.itemText(index)
                            for index in range(dialog.clip_box.count())]))
    check("模板模式不写回文档", dialog.override() == {} and not document.style_override,
          (dialog.override(), document.style_override))
    card = docmod.load_card_template("lower_third")
    card_dialog = StyleDialog(docmod.Document(fps=25.0), None, None,
                              template=card, template_mode=True)
    check("卡片时间条标明全部图层", "全部图层" in card_dialog.timeline.scope,
          card_dialog.timeline.scope)
    pages = docmod.load_card_template("announcement")
    pages_dialog = StyleDialog(docmod.Document(fps=25.0), None, None,
                               template=pages, template_mode=True)
    check("翻页卡时间条标转折场且禁用",
          "转场" in pages_dialog.timeline.scope and not pages_dialog.timeline.isEnabled(),
          (pages_dialog.timeline.scope, pages_dialog.timeline.isEnabled()))
    form = dialog.sub_page._element_forms["sub"]
    before = form.widgets["size"].value()
    form.widgets["size"].setValue(before + 7)
    full = dialog.full_template()
    sizes = [element.get("size") for element in full.get("elements") or []
             if element.get("id") == "sub"]
    check("保存模板能带回改动", sizes == [before + 7], (sizes, full.get("elements")))
    check("模板模式保存按钮是保存模板",
          "保存模板" in dialog.apply_button.text(),
          dialog.apply_button.text())

    calls = []
    library = TemplateLibrary(None, "broadcast", document, editor=lambda entry: calls.append(entry["id"]) or "saved")
    library.grid.setCurrentRow(0)
    library._edit()
    check("模板库能调起编辑回调", calls and "saved" in library.note, (calls, library.note))
    library.close()
    dialog.close()
    application.processEvents()


def test_w3_designer():
    print("统一标题设计器")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.styledlg import StyleDialog, TitleDesigner
    from titlefx_timing.templatelib import TemplateLibrary

    check("TitleDesigner 是统一入口", TitleDesigner is StyleDialog)
    document = docmod.Document(fps=25.0)
    card = docmod.load_card_template("lower_third")
    dialog = StyleDialog(document, None, None, template=card,
                         template_mode=True, usage="card")
    check("图文卡模板进统一设计器",
          dialog.windowTitle() == "标题设计器 · 图文卡模板", dialog.windowTitle())
    check("有卡片元数据表单",
          dialog.card_form is not None and "mode" in dialog.card_form.widgets,
          dialog.card_form)
    check("卡片剪辑不显示复制方式",
          "copies" not in dialog.sub_page.clip_form.widgets,
          list(dialog.sub_page.clip_form.widgets))
    mode_box = dialog.card_form.widgets["mode"]
    mode_box.setCurrentIndex(mode_box.findData("pages"))
    full = dialog.full_template()
    check("卡片模式写回模板",
          full.get("usage") == "card" and (full.get("card") or {}).get("mode") == "pages",
          (full.get("usage"), full.get("card")))
    check("设计器标出资产类型", "程序化模板" in dialog.designer_hint.text(),
          dialog.designer_hint.text())
    dialog.close()

    comp = copy.deepcopy(card)
    comp["clips"][0]["composition"] = "Node A"
    check("合成引用识别", template.template_asset(comp) == "composition",
          template.template_asset(comp))
    comp_dialog = StyleDialog(document, None, None, template=comp,
                              template_mode=True, usage="card")
    check("设计器标出合成引用", "合成引用" in comp_dialog.designer_hint.text(),
          comp_dialog.designer_hint.text())
    comp_dialog.close()

    card_dialog = cardui.CardDialog(document, template_id="lower_third")
    check("卡片对话框有编辑模板入口",
          card_dialog.edit_template_button.text() == "编辑模板…",
          card_dialog.edit_template_button.text())

    from titlefx_timing import styledlg
    original_designer = styledlg.TitleDesigner

    class _FakeDesignerBuiltin:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 1

        def full_template(self):
            changed = copy.deepcopy(docmod.load_card_template("lower_third"))
            changed["card"] = dict(changed.get("card") or {}, mode="pages")
            return changed

    saved_as_user = False
    try:
        styledlg.TitleDesigner = _FakeDesignerBuiltin
        card_dialog._edit_template()
        saved_as_user = docmod.is_user_card_template("lower_third")
    finally:
        styledlg.TitleDesigner = original_designer
        docmod.delete_card_template("lower_third")
    check("内置模板可直接改并保存为用户覆盖版", saved_as_user,
          docmod.card_template_ids())
    card_dialog.close()

    user_id = docmod.unique_card_template_id("_w3_user")
    from titlefx_timing import styledlg
    original_designer = styledlg.TitleDesigner

    class _FakeDesigner:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 1

        def full_template(self):
            changed = copy.deepcopy(card)
            changed["card"] = dict(changed.get("card") or {}, mode="pages")
            return changed

    try:
        docmod.save_card_template(user_id, card, "W3 用户卡")
        user_dialog = cardui.CardDialog(document, template_id=user_id)
        styledlg.TitleDesigner = _FakeDesigner
        user_dialog._edit_template()
        styledlg.TitleDesigner = original_designer
        check("卡片对话框保存模板后切换",
              user_dialog.template_box.currentData() == user_id
              and (docmod.load_card_template(user_id).get("card") or {}).get("mode")
              == "pages",
              (user_dialog.template_box.currentData(),
               (docmod.load_card_template(user_id).get("card") or {}).get("mode")))
        user_dialog.close()
    finally:
        styledlg.TitleDesigner = original_designer
        docmod.delete_card_template(user_id)

    comp_id = docmod.unique_card_template_id("_w3_comp")
    library = None
    try:
        docmod.save_card_template(comp_id, comp, "W3 合成")
        library = TemplateLibrary(None)
        library.asset_box.setCurrentIndex(
            library.asset_box.findData("composition"))
        ids = [library.grid.item(index).data(Qt.UserRole)
               for index in range(library.grid.count())]
        check("模板库按合成资产筛选", comp_id in ids, ids)
        labels = [library.grid.item(index).text()
                  for index in range(library.grid.count())]
        check("合成资产带徽标", any("合成" in text for text in labels), labels)
    finally:
        if library is not None:
            library.close()
        docmod.delete_card_template(comp_id)
    application.processEvents()


def test_template_new():
    print("新建模板")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication, QInputDialog
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.templatelib import TemplateLibrary, USAGE_CHOICES

    library = TemplateLibrary(None)
    check("模板库有新建入口", library.new_button.text() == "新建…",
          library.new_button.text())
    edited = []
    library.editor = lambda entry: edited.append(entry)
    original_item = QInputDialog.getItem
    original_text = QInputDialog.getText
    QInputDialog.getItem = lambda _parent, _title, _label, items, *args, **kwargs: (items[0], True)
    QInputDialog.getText = lambda *args, **kwargs: ("测试新建模板", True)
    new_id = ""
    saved_ok = False
    try:
        library._new()
        new_id = edited[0]["id"] if edited else ""
        saved_ok = bool(new_id) and docmod.is_user_template(new_id)
    finally:
        QInputDialog.getItem = original_item
        QInputDialog.getText = original_text
        if new_id:
            docmod.delete_template(new_id)
        library.close()
    check("新建字幕模板成功",
          saved_ok and edited and edited[0]["usage"] == "subtitle", edited)
    application.processEvents()


def test_nameplate_template():
    print("人名条模板")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.styledlg import StyleDialog
    from titlefx_timing.templatelib import TemplateLibrary

    default = docmod.load_nameplate_template("default")
    check("内置人名条模板可读",
          default.get("usage") == "nameplate"
          and default.get("name") == "内置人名条"
          and template.template_asset(default) == "procedural",
          (default.get("usage"), default.get("name")))
    check("默认人名条 spec 可读", docmod.nameplate_spec_for(docmod.Document())
          .get("clips", [{}])[0].get("copies") == "merged")

    np_id = docmod.unique_nameplate_template_id("_w3_np")
    np_template = copy.deepcopy(default)
    np_template["lead_frames"] = 7
    np_template["elements"][0]["size"] = 44
    try:
        docmod.save_nameplate_template(np_id, np_template, "W3 人名条")
        loaded = docmod.load_nameplate_template(np_id)
        check("人名条模板另存可读",
              loaded.get("lead_frames") == 7
              and loaded.get("elements")[0].get("size") == 44,
              (loaded.get("lead_frames"), loaded.get("elements")[0].get("size")))
        document = docmod.Document(fps=25.0)
        document.nameplate_template = np_id
        spec = docmod.nameplate_spec_for(document)
        check("文档选中人名条模板后生效",
              spec.get("lead_frames") == 7
              and spec["elements"][0].get("size") == 44,
              (spec.get("lead_frames"), spec["elements"][0].get("size")))
        document.nameplate_template = "_missing_nameplate"
        fallback = docmod.nameplate_spec_for(document)
        check("缺失人名条模板回落内置",
              fallback.get("usage") == "nameplate" and fallback.get("clips"),
              (fallback.get("usage"), fallback.get("clips")))
        document.nameplate_template = np_id

        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "_nameplate_test.json")
        try:
            document.save(path)
            restored = docmod.Document.load(path)
            check("人名条模板随文档保存",
                  restored.nameplate_template == np_id, restored.nameplate_template)
        finally:
            if os.path.isfile(path):
                os.unlink(path)

        dialog = StyleDialog(document, None, None, template=loaded,
                             template_mode=True, usage="nameplate")
        check("人名条模板进统一设计器",
              dialog.windowTitle() == "标题设计器 · 人名条模板",
              dialog.windowTitle())
        check("人名条规则可编辑",
              dialog.nameplate_form is not None
              and "lead_frames" in dialog.nameplate_form.widgets,
              dialog.nameplate_form)
        check("人名条模板剪辑不显示复制方式",
              "copies" not in dialog.sub_page.clip_form.widgets,
              list(dialog.sub_page.clip_form.widgets))
        dialog.nameplate_form.widgets["lead_frames"].setValue(9)
        full = dialog.full_template()
        check("人名条规则写回模板",
              full.get("usage") == "nameplate" and full.get("lead_frames") == 9,
              (full.get("usage"), full.get("lead_frames")))
        dialog.close()

        library = TemplateLibrary(None)
        library.usage_box.setCurrentIndex(library.usage_box.findData("nameplate"))
        ids = [library.grid.item(index).data(0x0100)
               for index in range(library.grid.count())]
        check("模板库列出人名条模板", np_id in ids and "default" in ids, ids)
        library.grid.setCurrentRow(0)
        library._apply()
        check("人名条模板选择走套用", library.chosen_nameplate
              and not library.chosen and not library.chosen_card,
              (library.chosen, library.chosen_card, library.chosen_nameplate))
        library.close()
    finally:
        docmod.delete_nameplate_template(np_id)

    converted = docmod.convert_template_usage(docmod.load_style("broadcast"),
                                              "nameplate")
    check("字幕模板可转为usage=nameplate",
          converted.get("usage") == "nameplate"
          and converted["clips"][0].get("copies") == "merged"
          and converted["clips"][0].get("bind") == "cue.speaker"
          and converted.get("lead_frames") == 2,
          (converted.get("usage"), converted["clips"][0]))
    back = docmod.convert_template_usage(docmod.load_card_template("lower_third"),
                                         "subtitle")
    check("图文卡模板可转为usage=subtitle",
          back.get("usage") == "subtitle" and "card" not in back,
          (back.get("usage"), back.get("card")))
    application.processEvents()


def test_clip_effects():
    print("剪辑特效链")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["clips"][0]["effects"] = [{
        "type": "ofx:com.example.glow", "set": ["radius=20"],
        "keys": [{"param": "radius", "at": 5, "value": "40", "interp": "easeIn"}]}]
    docmod.load_style = lambda style_id: style
    try:
        document = make_doc("block", 2)
        kino = FakeKino()
        publish.publish(kino, document, "block")
        adds = kino.named("effect.add")
        check("剪辑特效已发",
              any(item.get("type") == "ofx:com.example.glow" for item in adds), adds)
        keys = kino.named("keyframe.set")
        check("特效参数打了关键帧",
              any(item.get("param") == "radius" and item.get("at") == 30
                  and item.get("effect") == 1 for item in keys), keys)
    finally:
        docmod.load_style = original


def test_generator_plate():
    print("程序化底板")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["clips"][0]["generator"] = {
        "type": "linear_gradient",
        "set": ["color1=#102a43", "color2=#000000", "angle=90"],
        "keys": [{"param": "angle", "at": 3, "value": "120", "interp": "linear"}]}
    docmod.load_style = lambda style_id: style
    try:
        document = make_doc("block", 2)
        kino = FakeKino(tracks=("V1", "V2"))
        report = publish.publish(kino, document, "block")
        check("字幕上移腾轨", document.tracks == ["V3"], document.tracks)
        generators = kino.generators
        check("生成器底板已建",
              bool(generators) and generators[0][0] == "V2"
              and generators[0][3] == "linear_gradient", generators)
        check("底板区间对齐块", bool(generators) and generators[0][1:3] == (25, 85),
              generators)
        check("生成器参数已传", bool(generators) and "angle=90" in generators[0][4],
              generators)
        keys = [item for item in kino.named("keyframe.set")
                if item.get("param") == "angle"]
        check("生成器参数关键帧", bool(keys) and keys[0]["at"] == 28, keys)
        check("报告计数", report.plates == 1, report.summary())
        check("没有导入素材", not kino.named("media.import"))
    finally:
        docmod.load_style = original


def test_composition_plate():
    print("节点合成底板")
    original = docmod.load_style
    style = make_style(size=40, y=0.1)
    style["clips"][0]["composition"] = "LowerThird"
    docmod.load_style = lambda style_id: style
    pool = [{"id": "c1", "name": "LowerThird", "kind": "composition",
             "durationUs": 85 * 40000}]
    try:
        document = make_doc("block", 2)
        kino = FakeKino(tracks=("V1", "V2"), media=pool)
        publish.publish(kino, document, "block")
        check("合成底板放到腾出的轨", [item[0] for item in kino.media_clips] == ["V2"],
              kino.media_clips)
        check("合成按块对齐", bool(kino.media_clips) and kino.media_clips[0][1:3] == (25, 85),
              kino.media_clips)
        check("用的是合成 id", bool(kino.media_clips) and kino.media_clips[0][3] == "c1",
              kino.media_clips)

        style["clips"][0]["composition"] = "没有这个"
        missing = make_doc("block", 2)
        missing.plate_track = "V2"
        kino = FakeKino(tracks=("V1", "V2", "V3"), media=pool)
        report = publish.publish(kino, missing, "block")
        check("找不到合成只提示不报错",
              any("节点合成" in note for note in report.notes) and not kino.media_clips,
              (report.notes, kino.media_clips))
    finally:
        docmod.load_style = original


def test_publish_options():
    print("发布选项")
    kino = FakeKino()
    document = make_doc("block", 3)
    document.save_after = True
    publish.publish(kino, document, "block")
    check("块首标记", len(kino.named("marker.add")) == 1, kino.named("marker.add"))
    check("发布后存盘", len(kino.named("project.save")) == 1, kino.calls)

    kino = FakeKino()
    document = make_doc("block", 3)
    document.markers = False
    publish.publish(kino, document, "block")
    check("关掉块首标记", not kino.named("marker.add"), kino.calls)
    check("没开存盘就不存", not kino.named("project.save"), kino.calls)

    kino = FakeKino(markers=[{"frame": 1, "name": "字幕块 1"},
                             {"frame": 900, "name": "别人的标记"}])
    publish.publish(kino, make_doc("block", 3), "block")
    check("旧块标记先删", kino.deleted_markers == [1], kino.deleted_markers)
    check("别人的标记不碰", 900 not in kino.deleted_markers, kino.deleted_markers)
    check("新标记补回来", len(kino.named("marker.add")) == 1, kino.named("marker.add"))

    many = make_doc("block", 45)
    kino = FakeKino()
    report = publish.publish(kino, many, "block")
    check("45 句自动分三块", len(kino.named("title.add")) == 3,
          len(kino.named("title.add")))
    check("报告说明分块", any("分 3 块" in note for note in report.notes), report.notes)
    check("块标记按块数", len(kino.named("marker.add")) == 3, kino.named("marker.add"))


def test_clean_publish():
    print("去标点发布")
    kino = FakeKino()
    document = make_doc("clips", 2)
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    document.clean_punctuation = True
    document.cues[0].text = "他说，我们走吧。"
    publish.publish(kino, document, "clips")
    texts = [args.get("text") for args in kino.named("title.add")]
    check("上屏文本去标点", "他说我们走吧" in texts, texts)

    document.cues[0].text = "他说，我们走吧！"   # 只改标点
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    check("只改标点不重发", not kino.named("title.set") and not kino.named("title.add"),
          kino.calls)

    document.cues[0].text = "他说，我们走。"      # 内容真的变了
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    check("内容变了才重发", len(kino.named("title.set")) == 1, kino.calls)

    kino = FakeKino()
    document = make_doc("clips", 1)
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    document.clean_punctuation = False
    document.cues[0].text = "他说，我们走吧。"
    publish.publish(kino, document, "clips")
    check("关掉去标点就原样上屏",
          "他说，我们走吧。" in [args.get("text") for args in kino.named("title.add")],
          kino.named("title.add"))


def test_lanes():
    print("车道")
    document = docmod.Document(fps=25.0, mode="clips", style="broadcast", lanes=2)
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    document.insert(0, 0, 50, "甲")
    document.insert(1, 10, 60, "乙")
    document.insert(2, 70, 90, "丙")
    kino = FakeKino(tracks=("V1", "V2"))
    publish.publish(kino, document, "clips")
    tracks = [a["track"] for a in kino.named("title.add")]
    check("重叠句换轨", tracks[0] != tracks[1], tracks)
    check("后面的回到第一轨", tracks[2] == tracks[0], tracks)


def test_occupancy():
    print("占用保护")
    kino = FakeKino(tracks=("V1", "V2"),
                    clips={"V2": [{"id": 9, "start": 30, "duration": 20}]})
    document = docmod.Document(fps=25.0, mode="clips", style="broadcast", tracks=["V2"])
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    document.insert(0, 40, 60, "会压在别人身上")
    try:
        publish.publish(kino, document, "clips")
        check("压到素材要拒绝", False, "没有报错")
    except KinoError as error:
        check("压到素材要拒绝", error.code == "track_busy", error.code)
    check("拒绝后什么都没建", not kino.named("title.add"), kino.named("title.add"))


def test_m53_external():
    """M5.3：标记、扫描、读回句子/卡片字段。"""
    kino = FakeKino(tracks=("V1", "V2"))
    kino.clips["V2"] = [{"id": 900, "start": 100, "duration": 80,
                         "name": "titlefx:cues"}]
    kino.layers[900] = [
        {"layer": 0, "kind": "text", "text": "第一句", "visible": True},
        {"layer": 1, "kind": "text", "text": "第二句", "visible": True},
        {"layer": 2, "kind": "text", "text": "空层", "visible": True},
        {"layer": 3, "kind": "text", "text": "隐藏", "visible": False},
    ]
    kino.keyframes[(900, 0)] = [(100, 100), (130, 0)]
    kino.keyframes[(900, 1)] = [(100, 0), (130, 100), (150, 0)]
    kino.keyframes[(900, 2)] = []
    document = docmod.Document()
    found = publish.scan_tool_titles(kino, document)
    check("扫描到带标记的外部标题", len(found) == 1 and found[0]["id"] == 900)
    specs = publish.title_cue_specs(kino, found[0])
    check("按关键帧拆出两句", [row["text"] for row in specs] == ["第一句", "第二句"])
    check("句子时间还原", [(row["start"], row["end"]) for row in specs]
          == [(100, 130), (130, 150)])
    document.cues.append(docmod.Cue(start=0, end=10, text="x", clip=900, layer=1))
    check("文档记录过的剪辑不再当外部", publish.scan_tool_titles(kino, document) == [])
    template = docmod.load_card_template("lower_third")
    fields = publish.title_card_fields(kino, found[0], template)
    check("文本层按模板填字段", fields.get("name") == "第一句"
          and fields.get("title") == "第二句")
    kino.call("clip.set", clip=900, name="titlefx:card:3")
    check("clip.set 写标记", kino.names.get(900) == "titlefx:card:3")

    zero = FakeKino(tracks=("V1", "V2"))
    zero.clips["V2"] = [{"id": 902, "start": 0, "duration": 20}]
    zero.layers[902] = [{"layer": 0, "kind": "text", "text": "从零开始", "visible": True}]
    zero.keyframes[(902, 0)] = [(0, 100), (20, 0)]
    zero_specs = publish.title_cue_specs(zero, zero.clips["V2"][0])
    check("从第 0 帧开始的句子也能读回",
          [(row["start"], row["end"]) for row in zero_specs] == [(0, 20)])

    marked = FakeKino(tracks=("V1", "V2"))
    doc2 = docmod.Document()
    doc2.style = "broadcast"
    doc2.cues = [docmod.Cue(start=0, end=40, text="第一句")]
    publish.publish(marked, doc2, mode="block")
    check("发布给字幕剪辑打标记",
          any(str(name).startswith("titlefx:") for name in marked.names.values()))


def test_view_filter_and_card_band():
    print("主界面视图筛选与波形卡片带")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.ui import MainWindow

    window = MainWindow()
    check("发布页签空状态",
          "当前无内容" in tree_text(window.review_tree),
          tree_text(window.review_tree))
    check("空文档显示列表空状态",
          not window.empty_hint.isHidden()
          and "当前无内容" in window.empty_hint.text(),
          (window.empty_hint.isHidden(), window.empty_hint.text()))
    window.document.cues = [docmod.Cue(start=0, end=25, text="第一句"),
                            docmod.Cue(start=30, end=55, text="第二句")]
    window.document.cards = [docmod.Card(id=1, kind="static", start=10, end=100,
                                         template="lower_third",
                                         fields={"name": "李四", "title": "记者"},
                                         lane_class="overlay")]
    window._refresh_all()
    check("有内容后隐藏列表空状态", window.empty_hint.isHidden())
    check("统一表用 model/view 渲染",
          window.table.model() is window.model and window.model.rowCount() == 2,
          (window.table.model(), window.model))
    check("打轴模式默认只看字幕", window.model.rowCount() == 2
          and window.view_filter == "cue", (window.model.rowCount(), window.view_filter))
    check("视图计数含字幕与卡片",
          "字幕 2" in window.view_count.text() and "卡片 1" in window.view_count.text(),
          window.view_count.text())
    window.view_box.setCurrentIndex(window.view_box.findData("all"))
    check("全部视图显示字幕与卡片同表", window.model.rowCount() == 3,
          (window.model.rowCount(), window.view_filter))
    window.view_box.setCurrentIndex(window.view_box.findData("cue"))
    check("字幕视图隐藏卡片", window.model.rowCount() == 2
          and all(window._rows[row][0] == "cue" for row in range(window.model.rowCount())),
          window._rows)
    window.view_box.setCurrentIndex(window.view_box.findData("card"))
    check("卡片视图只留卡片", window.model.rowCount() == 1
          and window._rows[0][0] == "card", window._rows)
    window.select_cue(1)
    check("选中字幕自动切回字幕视图",
          window.view_filter == "cue" and window.current == 1,
          (window.view_filter, window.current))
    window._select_card(0)
    check("选中卡片自动切到卡片视图",
          window.view_filter == "card" and window.current_card == 0,
          (window.view_filter, window.current_card))

    window.wave.resize(400, 200)
    window.wave.set_document(window.document)
    window.wave.duration_s = 100.0
    wave_height = max(1, window.wave.height())
    band_y = int(wave_height * 0.85)
    empty_y = int(wave_height * 0.4)
    check("波形卡片带可命中",
          window.wave._card_at(10, band_y) == 0
          and window.wave._card_at(10, empty_y) is None,
          (window.wave._card_at(10, band_y), window.wave._card_at(10, empty_y)))
    window.wave.cardClicked.emit(0)
    check("点波形卡片带选中卡片",
          window.current_card == 0 and window.view_filter == "card",
          (window.current_card, window.view_filter))
    check("卡片选中显示统一 inspector",
          not window.card_inspector.isHidden() and window.cue_inspector.isHidden(),
          (window.card_inspector.isHidden(), window.cue_inspector.isHidden()))
    check("卡片 inspector 生成字段",
          {"name", "title"} <= set(window.card_field_widgets),
          window.card_field_widgets)
    window.card_start_spin.setValue(20)
    check("inspector 改开始帧落到卡片", window.document.cards[0].start == 20,
          window.document.cards[0].start)
    field = window.card_field_widgets["name"]
    field.setText("王五")
    field.editingFinished.emit()
    check("inspector 改字段落到卡片",
          window.document.cards[0].fields.get("name") == "王五",
          window.document.cards[0].fields)
    check("字幕模板/排布收进菜单，不占工具栏",
          window.style_box.parent() is window.timing_context
          and window.mode_box.parent() is window.timing_context
          and window.timing_context.isHidden()
          and window.template_button.text() == "字幕模板",
          (window.timing_context.isHidden(), window.template_button.text()))
    check("接管时间线入口在工具栏",
          window.act_takeover.text().startswith("从时间线接管"),
          window.act_takeover.text())
    check("工具栏主入口是时间线同步",
          window.sync_button.text() == "从时间线同步"
          and window.act_sync in window.sync_menu.actions(),
          (window.sync_button.text(), window.sync_menu.actions()))
    check("任务轨收敛为打轴/卡片/发布",
          list(window.task_buttons) == ["timing", "cards", "publish"]
          and window.task_buttons["cards"].menu() is not None
          and any(action is window.lens_actions["graphics"]
                  for action in window.task_buttons["cards"].menu().actions())
          and any(action is window.lens_actions["bars"]
                  for action in window.task_buttons["cards"].menu().actions()),
          list(window.task_buttons))
    file_actions = [action.text() for action in window.menuBar().actions()[0].menu().actions()]
    check("文件菜单只留一个同步入口",
          "从时间线同步…" in file_actions and "获取时间轴声音…" not in file_actions,
          file_actions)
    window._external = [{"start": 0, "duration": 10, "name": "宿主标题", "track": "V2"}]
    window._update_timeline_actions()
    check("接管入口联动候选数", "（1）" in window.act_takeover.text(),
          window.act_takeover.text())
    window._external = []
    window._update_timeline_actions()
    window._rebuild_template_menu()
    template_texts = [action.text() for action in window.template_menu.actions()]
    check("字幕模板菜单含模板/排布/库",
          any("模板库" in text for text in template_texts)
          and any("块" in text for text in template_texts)
          and any("编辑当前模板" in text for text in template_texts),
          template_texts)
    window.set_workspace_mode("graphics")
    palette_texts = [window.insert_palette.item(index).text()
                     for index in range(window.insert_palette.count())]
    check("图文镜头切卡片视图与发布文案",
          window.lens == "graphics" and window.view_filter == "card"
          and "卡片" in window.act_publish.text(),
          (window.lens, window.view_filter, window.act_publish.text()))
    check("图文镜头只留统一新建入口、隐藏字幕模板",
          window.template_button.isHidden() and window.card_new_button.isHidden()
          and window.more_button.isHidden()
          and window.card_preset_box.count() >= 1
          and any(action.text() == "卡片模板"
                  for action in window.insert_type_menu.actions()),
          (window.template_button.isHidden(), window.card_new_button.isHidden(),
           window.more_button.isHidden(), window.card_preset_box.count(),
           [action.text() for action in window.insert_type_menu.actions()]))
    check("图文镜头插入面板只留全屏图文",
          window.insert_palette.groups == ("graphic",)
          and any("公告" in text for text in palette_texts)
          and not any("对白" in text for text in palette_texts),
          palette_texts)
    window.set_workspace_mode("timing")
    palette_texts = [window.insert_palette.item(index).text()
                     for index in range(window.insert_palette.count())]
    check("打轴镜头切字幕视图与发布文案",
          window.lens == "timing" and window.view_filter == "cue"
          and "字幕" in window.act_publish.text(),
          (window.lens, window.view_filter, window.act_publish.text()))
    check("打轴镜头恢复字幕模板入口",
          not window.template_button.isHidden() and window.card_new_button.isHidden()
          and not window.more_button.isHidden(),
          (window.template_button.isHidden(), window.card_new_button.isHidden(),
           window.more_button.isHidden()))
    check("打轴镜头插入面板只留字幕",
          window.insert_palette.groups == ("cue",)
          and any("对白" in text for text in palette_texts)
          and not any("公告" in text for text in palette_texts),
          palette_texts)
    window.set_workspace_mode("arrange")
    check("发布镜头排定发布页且不静默改隐藏页签",
          window.lens == "publish" and window.view_filter == "all"
          and window._pending_bottom == "conflict"
          and "发布全部" in window.act_publish.text(),
          (window.lens, window.view_filter, window._pending_bottom,
           window.act_publish.text()))
    window.act_bottom_panel.setChecked(True)
    application.processEvents()
    check("展开抽屉后落到发布页",
          window.bottom_tabs.currentWidget() is window.conflict_page,
          window.bottom_tabs.currentWidget())
    report = tree_text(window.review_tree)
    check("发布页签汇总段落、容量与冲突",
          "概览" in report and "段落" in report
          and "轨道容量" in report and "冲突明细" in report,
          report[:240])
    data = tree_data(window.review_tree)
    check("发布审阅段落行带定位数据",
          any(kind == "segment" for kind, _value in data),
          data)
    check("发布页签标题带计数",
          window.bottom_tabs.tabText(
              window.bottom_tabs.indexOf(window.conflict_page)).startswith("发布"),
          window.bottom_tabs.tabText(window.bottom_tabs.indexOf(window.conflict_page)))
    check("镜头与底部页签有快捷键",
          window.lens_actions["publish"].shortcut().toString() == "Alt+4"
          and window.tab_actions["conflict"].shortcut().toString() == "Ctrl+3",
          (window.lens_actions["publish"].shortcut().toString(),
           window.tab_actions["conflict"].shortcut().toString()))
    check("对象表只有一份且与模型同源",
          window.table.model() is window.model
          and window.model.rowCount() == 3,
          (window.table.model(), window.model.rowCount()))
    window.publish_scope_box.setCurrentIndex(
        window.publish_scope_box.findData("card"))
    check("发布范围显式联动发布文案",
          window.view_filter == "all" and window.model.rowCount() == 3
          and "卡片" in window.act_publish.text(),
          (window.view_filter, window.model.rowCount(), window.act_publish.text()))
    check("上下文条显示任务与发布范围",
          "任务 发布" in window.context_label.text()
          and "发布 卡片" in window.context_label.text(),
          window.context_label.text())
    window.set_workspace_mode("timing")
    check("打轴镜头回到字幕筛选与节目单对象页",
          window.lens == "timing" and window.view_filter == "cue"
          and window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.list_page,
          (window.lens, window.view_filter,
           window.bottom_tabs.currentWidget(), window.program_stack.currentWidget()))
    window.document.cards.append(docmod.Card(
        id=2, kind="static", start=20, end=80, template="lower_third",
        fields={"name": "王"}, lane_class="overlay"))
    window._set_publish_scope("all")
    window._refresh_all()
    data = tree_data(window.review_tree)
    check("发布审阅冲突行带定位数据",
          any(kind == "issue" for kind, _value in data),
          data)
    window._select_card(0)
    check("卡片检查器只放常用项、高级编辑有明确入口",
          "高级编辑" in window.card_fields_button.text()
          and "卡片高级编辑器" in window.card_fields_button.toolTip(),
          (window.card_fields_button.text(), window.card_fields_button.toolTip()))
    window.dirty = False
    window.close()
    application.processEvents()


def test_arrange_timeline():
    print("编排时间线")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.fps = 25.0
    window.document.segments = [docmod.Segment(id=1, name="导语", start=0, end=50),
                                docmod.Segment(id=2, name="正文", start=50, end=100)]
    window.document.cues = [docmod.Cue(uid=11, start=0, end=20, text="一"),
                            docmod.Cue(uid=12, start=60, end=80, text="二")]
    window.document.cards = [docmod.Card(id=7, kind="static", start=20, end=40,
                                         template="lower_third",
                                         fields={"name": "张"}, lane_class="overlay")]
    window._refresh_all()
    window.set_workspace_mode("arrange")
    timeline = window.lane_timeline
    timeline.resize(600, 220)
    check("时间线载入段落与条目",
          len(timeline.segments) == 2 and len(timeline.items) == 3,
          (len(timeline.segments), len(timeline.items)))
    check("时间线总长覆盖文档", timeline.total == 100, timeline.total)
    check("时间线可绘制", not timeline.grab().isNull())
    timeline.set_selected("cue", 1)
    check("时间线选中映射到字幕",
          timeline.selected_key == ("cue_run", (12,)), timeline.selected_key)
    timeline.selected.emit("card", 0)
    check("时间线点击同步卡片选中", window.current_card == 0, window.current_card)
    timeline.set_view(10, 40)
    timeline.set_playhead(30)
    before = (timeline.view_start, timeline.view_span,
              timeline.playhead, timeline.selected_key)
    window.set_lens("graphics")
    after = (timeline.view_start, timeline.view_span,
             timeline.playhead, timeline.selected_key)
    check("切镜头保留选中/播放头/缩放", after == before, (before, after))
    window.set_lens("publish")
    timeline.activated.emit("cue", 0)
    check("时间线双击回到列表编辑",
          window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.list_page
          and window.current == 0,
          (window.bottom_tabs.currentWidget(), window.program_stack.currentWidget(),
           window.current))
    window.set_lens("timing")
    window._show_bottom_tab("rundown")
    window.set_lens("graphics")
    window.set_lens("timing")
    check("镜头记住上次底部页签",
          window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.rundown_panel,
          (window.bottom_tabs.currentWidget(), window.program_stack.currentWidget()))
    window._show_bottom_tab("list")
    window.show()
    application.processEvents()
    window.act_focus_mode.setChecked(True)
    check("专注模式收起检查器与底部",
          window.inspector_panel.isHidden() and window.bottom_tabs.isHidden(),
          (window.inspector_panel.isHidden(), window.bottom_tabs.isHidden()))
    window.act_focus_mode.setChecked(False)
    check("退出专注恢复检查器与底部",
          not window.inspector_panel.isHidden() and not window.bottom_tabs.isHidden(),
          (window.inspector_panel.isHidden(), window.bottom_tabs.isHidden()))
    window.lane_timeline.set_media_duration(1000)
    window.wave.duration_s = 1000.0
    window.wave.set_view(100, 200)
    check("波形缩放同步时间线",
          abs(window.lane_timeline.view_start - 2500) < 1e-6
          and abs(window.lane_timeline.view_span - 5000) < 1e-6,
          (window.lane_timeline.view_start, window.lane_timeline.view_span))
    window.lane_timeline.set_view(500, 600)
    check("时间线平移同步波形",
          abs(window.wave.view_start - 20) < 1e-6
          and abs(window.wave.view_span - 24) < 1e-6,
          (window.wave.view_start, window.wave.view_span))
    window.wave.reset_view()
    window.lane_timeline.set_media_duration(0)
    window.dirty = False
    window.close()
    application.processEvents()


def test_timeline_edit():
    print("编排时间线编辑")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    document = window.document
    document.fps = 25.0
    document.segments = [docmod.Segment(id=1, name="导语", start=0, end=100),
                         docmod.Segment(id=2, name="正文", start=100, end=200)]
    document.cues = [docmod.Cue(uid=11, start=0, end=10, text="一"),
                     docmod.Cue(uid=12, start=40, end=50, text="二"),
                     docmod.Cue(uid=13, start=120, end=130, text="三")]
    document.cards = [docmod.Card(id=7, kind="static", start=20, end=30,
                                  template="lower_third", fields={"name": "张"},
                                  lane_class="overlay")]
    window._refresh_all()
    window.set_workspace_mode("arrange")
    timeline = window.lane_timeline
    cue_item = next(item for item in timeline.items
                    if item.kind == "cue_run" and 11 in item.refs)
    window._timeline_edited(cue_item, 5, 15, "", True)
    card = document.card_by_id(7)
    check("时间线顺延移动字幕",
          (document.cues[0].start, document.cues[0].end,
           document.cues[1].start, document.cues[1].end,
           card.start, card.end) == (5, 15, 45, 55, 25, 35),
          ([(cue.start, cue.end) for cue in document.cues], card.start, card.end))
    card_item = next(item for item in timeline.items if item.kind == "card")
    window._timeline_edited(card_item, card.start + 10, card.end + 10,
                            "fullscreen", False)
    check("时间线拖卡片改时间与车道",
          (card.start, card.end, card.lane_class) == (35, 45, "fullscreen"),
          (card.start, card.end, card.lane_class))
    cue_item = next(item for item in timeline.items
                    if item.kind == "cue_run" and 11 in item.refs)
    window._timeline_edited(cue_item, 0, 10, "", False)
    check("时间线移动字幕不带动后续",
          (document.cues[0].start, document.cues[0].end,
           document.cues[1].start, document.cues[1].end) == (0, 10, 45, 55),
          [(cue.start, cue.end) for cue in document.cues])
    before_filter = window.view_filter
    window.insert_type("cue_dialogue", frame=60)
    created = next((cue for cue in document.cues
                    if cue.start == 60 and cue.end == 60), None)
    check("时间线落点新建待打轴锚点",
          created is not None and window.workspace_mode == "arrange"
          and window.view_filter == before_filter,
          (created, window.workspace_mode, window.view_filter))
    mime = window.insert_palette.mimeData([window.insert_palette.item(0)])
    check("插入面板可拖出类型",
          window.insert_palette.count() >= 10
          and mime.hasFormat("application/x-titlefx-insert"))
    calls = []
    window.card_panel.add_card = (
        lambda template, lane, duration, before_add=None, start_frame=None:
        (calls.append((template, lane, duration, start_frame)) or None))
    window.insert_type("card_nameplate", frame=70, lane="fullscreen")
    check("图文落点新建用落点与车道",
          bool(calls) and calls[0][1] == "fullscreen" and calls[0][3] == 70, calls)
    timeline.resize(600, 220)
    check("时间线吸附句子与段落边界",
          timeline._snap_frame(34) == 35 and timeline._snap_frame(101) == 100
          and timeline._snap_frame(29) == 29,
          (timeline._snap_frame(34), timeline._snap_frame(101),
           timeline._snap_frame(29)))
    timeline.set_snap_points([2.4])
    check("时间线吸附语音起点", timeline._snap_frame(58) == 60,
          timeline._snap_frame(58))
    cue_item = next(item for item in timeline.items
                    if item.kind == "cue_run" and 11 in item.refs)
    window._timeline_edited(cue_item, 2, 8, "", False)
    check("时间线拖边缘改单句时长",
          (document.cues[0].start, document.cues[0].end) == (2, 8),
          (document.cues[0].start, document.cues[0].end))
    window.dirty = False
    window.close()
    application.processEvents()


def test_timeline_canvas_shell():
    print("时间线画布外壳")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.resize(1440, 900)
    window.show()
    application.processEvents()
    check("左侧工具轨保持窄栏", window.rail.width() == 56, window.rail.width())
    check("参数页默认隐藏，不覆盖菜单栏", window.params_page.isHidden(),
          window.params_page.isVisible())
    window.open_document_settings()
    application.processEvents()
    from PySide6.QtWidgets import QDialogButtonBox
    settings_box = window._document_settings_dialog.findChild(QDialogButtonBox)
    check("文档设置打开后参数页在对话框内",
          window.params_page.isVisible()
          and window.params_page.window() is window._document_settings_dialog,
          (window.params_page.isVisible(), window.params_page.window()))
    settings_box.button(QDialogButtonBox.Close).click()
    application.processEvents()
    check("文档设置关闭后参数页随窗隐藏", not window.params_page.isVisible(),
          window.params_page.isVisible())
    check("检查器默认收起", window.inspector_panel.isHidden(),
          window.inspector_panel.isHidden())
    check("类型面板默认收起", window.insert_palette.isHidden(),
          window.insert_palette.isHidden())
    check("悬浮预览默认显示", not window.preview_pip.isHidden(),
          window.preview_pip.isHidden())
    check("底部页签为节目单与发布",
          window.bottom_tabs.count() == 2
          and window.bottom_tabs.indexOf(window.program_page) == 0
          and window.bottom_tabs.indexOf(window.conflict_page) == 1
          and window.bottom_tabs.indexOf(window.params_page) == -1
          and window.act_document_settings.shortcut().toString() == "Ctrl+4",
          (window.bottom_tabs.count(), window.bottom_tabs.indexOf(window.program_page),
           window.bottom_tabs.indexOf(window.conflict_page),
           window.bottom_tabs.indexOf(window.params_page),
           window.act_document_settings.shortcut().toString()))
    timeline_width = window.timeline_page.width()
    canvas_width = max(1, window.canvas_row.width())
    check("时间线占画布主要宽度", timeline_width >= canvas_width * 0.8,
          (timeline_width, canvas_width))
    window.set_lens("publish")
    application.processEvents()
    check("切镜头不展开底部面板", window.bottom_tabs.isHidden(),
          window.bottom_tabs.isHidden())
    window.set_lens("timing")
    application.processEvents()
    height_before = window.timeline_page.height()
    window.act_bottom_panel.setChecked(True)
    application.processEvents()
    check("底部面板浮层不挤压时间线",
          window.bottom_tabs.isVisible()
          and window.timeline_page.height() == height_before,
          (window.bottom_tabs.isVisible(), window.timeline_page.height(),
           height_before))
    page_height = window.timeline_page.height()
    check("显式打开默认半屏抽屉",
          0.4 <= window.bottom_drawer.height() / page_height <= 0.6,
          (window.bottom_drawer.height(), page_height))
    window._bottom_drag_to(page_height - 8 - int(page_height * 0.42))
    window._bottom_drag_finished()
    application.processEvents()
    check("拖拽可调整抽屉高度",
          abs(window.bottom_drawer.height() - page_height * 0.42) <= 32,
          (window.bottom_drawer.height(), page_height))
    window._toggle_bottom_height()
    application.processEvents()
    check("抽屉可展开到大屏",
          window.bottom_drawer.height() / page_height >= 0.65,
          (window.bottom_drawer.height(), page_height))
    check("大屏抽屉为预览让位", window.preview_pip.isHidden(),
          window.preview_pip.isHidden())
    window._toggle_bottom_height()
    application.processEvents()
    check("抽屉可回到紧凑档",
          window.bottom_drawer.height() / page_height <= 0.4,
          (window.bottom_drawer.height(), page_height))
    window.act_bottom_panel.setChecked(False)
    application.processEvents()
    check("收起抽屉后预览恢复", not window.preview_pip.isHidden(),
          window.preview_pip.isHidden())
    window._show_bottom_tab("list")
    application.processEvents()
    check("显式重新打开至少半屏",
          window.bottom_drawer.height() / page_height >= 0.4,
          (window.bottom_drawer.height(), page_height))
    window.act_bottom_panel.setChecked(False)

    window.document.cues = [docmod.Cue(uid=1, start=0, end=25, text="第一句")]
    window._refresh_all()
    window.select_cue(0)
    application.processEvents()
    check("选中字幕自动打开检查器", not window.inspector_panel.isHidden(),
          window.inspector_panel.isHidden())
    window.act_inspector_pin.setChecked(True)
    window._apply_selection(-1)
    check("固定检查器清空选中仍保留", not window.inspector_panel.isHidden(),
          window.inspector_panel.isHidden())
    window.act_inspector_pin.setChecked(False)
    window._apply_selection(-1)
    application.processEvents()
    check("未固定时清空选中关闭检查器", window.inspector_panel.isHidden(),
          window.inspector_panel.isHidden())
    before_width = window.timeline_page.width()
    window.act_palette_visible.setChecked(True)
    application.processEvents()
    check("类型面板浮层不挤压时间线",
          not window.insert_palette.isHidden()
          and window.timeline_page.width() == before_width,
          (window.insert_palette.isHidden(), window.timeline_page.width(),
           before_width))
    window.act_palette_visible.setChecked(False)
    window.act_preview_pip.setChecked(False)
    check("预览可隐藏", window.preview_pip.isHidden(), window.preview_pip.isHidden())
    window.act_preview_pip.setChecked(True)
    check("预览可恢复", not window.preview_pip.isHidden(), window.preview_pip.isHidden())
    window._pip_moved = True
    window.preview_pip.resize(420, 260)
    window._place_preview_pip()
    pip_parent = window.preview_pip.parentWidget()
    check("预览可缩放并夹在时间线内",
          (window.preview_pip.width(), window.preview_pip.height()) == (420, 260)
          and window.preview_pip.x() + window.preview_pip.width()
          <= pip_parent.width(),
          (window.preview_pip.geometry(), pip_parent.size()))
    window._reset_preview_pip()
    check("预览可重置大小与位置",
          (window.preview_pip.width(), window.preview_pip.height()) == (320, 200)
          and not window._pip_moved,
          (window.preview_pip.size(), window._pip_moved))
    check("参数页控件在位", window.anchor_spin.value() == window.document.anchor)
    window.dirty = False
    window.close()
    application.processEvents()


def test_inline_cue_edit():
    print("时间线内联改字")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.fps = 25.0
    window.document.cues = [docmod.Cue(uid=1, start=0, end=25, text="原句")]
    window._refresh_all()
    window.set_lens("timing")
    window.show()
    application.processEvents()
    from PySide6.QtWidgets import QAbstractItemView
    check("对象表双击不再直接改单元格",
          not (window.table.editTriggers() & QAbstractItemView.DoubleClicked),
          window.table.editTriggers())
    item = next(item for item in window.lane_timeline.items if item.kind == "cue_run")
    center = window.lane_timeline._item_rect(item).center()
    event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(center),
                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    window.lane_timeline.mouseDoubleClickEvent(event)
    check("双击单句块进入连续打轴",
          window._inline_edit is None and window.current == 0
          and not window.bottom_tabs.isHidden()
          and window.bottom_tabs.currentWidget() is window.program_page
          and window.program_stack.currentWidget() is window.list_page,
          (window._inline_edit, window.current, window.bottom_tabs.isHidden(),
           window.bottom_tabs.currentWidget(), window.program_stack.currentWidget()))
    check("连续打轴给出键盘提示",
          "连续打轴" in window.statusBar().currentMessage(),
          window.statusBar().currentMessage())
    expected = window._cue_list_height()
    check("连续打轴列表默认高度够用",
          window.bottom_drawer.height() >= expected - 1,
          (window.bottom_drawer.height(), expected))
    window._set_bottom_visible(False)
    window.select_cue(0)
    window.edit_current_text()
    check("F2 在时间线内联改字", window._inline_edit is not None,
          window._inline_edit)
    window._close_inline_edit()
    window._timeline_inline_edit("cue", 0, QRectF(100, 60, 200, 30))
    editor = window._inline_edit
    check("F2 改字浮出内联编辑框",
          editor is not None and editor.text() == "原句",
          None if editor is None else editor.text())
    check("内联编辑不展开底部面板", window.bottom_tabs.isHidden(),
          window.bottom_tabs.isHidden())
    editor.setText("新句")
    editor._finish(False)
    application.processEvents()
    check("回车提交内联字幕",
          window.document.cues[0].text == "新句" and window.dirty
          and window._inline_edit is None,
          (window.document.cues[0].text, window.dirty))
    check("内联提交可撤销", bool(window._undo), len(window._undo))
    window.document.cues[0].text = "原句"
    window.dirty = False
    window._timeline_inline_edit("cue", 0, QRectF(100, 60, 200, 30))
    editor = window._inline_edit
    editor.setText("不要")
    editor._finish(True)
    application.processEvents()
    check("Esc 取消内联编辑",
          window.document.cues[0].text == "原句" and window._inline_edit is None,
          window.document.cues[0].text)
    window._set_bottom_visible(False)
    window._table_double_clicked(window.model.index(0, 0))
    check("双击对象表字幕行进入连续打轴",
          not window.bottom_tabs.isHidden() and window.current == 0
          and window.program_stack.currentWidget() is window.list_page,
          (window.bottom_tabs.isHidden(), window.current,
           window.program_stack.currentWidget()))
    window.dirty = False
    window.close()
    application.processEvents()


def test_cue_default_length():
    print("新句默认时长与时间线拖动")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.lanetimeline import LaneTimeline
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    document = docmod.Document(fps=25)
    check("文档默认新句 3 秒", document.cue_default_seconds == 3.0,
          document.cue_default_seconds)

    window = MainWindow()
    window.document.fps = 25.0
    window.document.cues = []
    window._refresh_all()
    check("25fps 下默认新句 75 帧", window.default_len == 75, window.default_len)
    check("文档设置回填新句时长", abs(window.cue_len_spin.value() - 3.0) < 1e-6,
          window.cue_len_spin.value())
    window.cue_len_spin.setValue(2.0)
    check("改新句时长落文档并按 fps 换算",
          window.document.cue_default_seconds == 2.0 and window.default_len == 50,
          (window.document.cue_default_seconds, window.default_len))
    window.add_cue(0)
    check("新建句沿用默认时长", window.document.cues[0].duration() == 50,
          window.document.cues[0].duration())
    window.select_cue(0)
    window.cue_start_spin.setValue(10)
    window.cue_end_spin.setValue(60)
    check("检查器起止帧直接改时值",
          (window.document.cues[0].start, window.document.cues[0].end) == (10, 60),
          (window.document.cues[0].start, window.document.cues[0].end))
    window.zoom_to_selection()
    check("F 缩放到当前句", window.lane_timeline.view_span > 0,
          window.lane_timeline.view_span)
    window.dirty = False
    window.close()
    application.processEvents()

    path = "/tmp/titlefx_timing_selftest_len.titlefx.json"
    document.cue_default_seconds = 4.5
    document.save(path)
    restored = docmod.Document.load(path)
    os.unlink(path)
    check("新句时长往返", restored.cue_default_seconds == 4.5,
          restored.cue_default_seconds)

    # 长视频（1 小时）里 1 秒字幕只有一像素宽：命中区、窄块半区与 Alt 移动
    lane_doc = docmod.Document(fps=25)
    lane_doc.cues = [docmod.Cue(uid=1, start=0, end=25, text="一句")]
    timeline = LaneTimeline()
    timeline.resize(1200, 220)
    timeline.set_document(lane_doc)
    timeline.set_media_duration(3600.0)
    rect = timeline.item_rect("cue", 0)
    check("长视频里 1 秒块按最小宽度绘制", rect is not None and rect.width() <= 4.0,
          rect)
    y = rect.center().y()
    check("窄块命中区外扩",
          timeline._item_at(QPointF(rect.left() - 4, y)) is not None
          and timeline._item_at(QPointF(rect.left() - 60, y)) is None,
          rect)
    item = next(item for item in timeline.items if item.kind == "cue_run")
    check("窄块左半区改入点",
          timeline._drag_mode(item, QPointF(rect.left() + 1, y)) == "trim_start")
    check("窄块右半区改出点",
          timeline._drag_mode(item, QPointF(rect.right() - 1, y)) == "trim_end")
    check("Alt+拖动整体移动",
          timeline._drag_mode(item, QPointF(rect.left() + 1, y),
                              Qt.AltModifier) == "move")

    edited = []
    timeline.edited.connect(lambda *args: edited.append(args))
    x = rect.left() + 1
    timeline.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(x, y),
                                         Qt.LeftButton, Qt.LeftButton,
                                         Qt.NoModifier))
    timeline.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(x + 60, y),
                                        Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    timeline.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease,
                                           QPointF(x + 60, y), Qt.LeftButton,
                                           Qt.NoButton, Qt.NoModifier))
    check("拖窄块左半区改入点生效",
          bool(edited) and edited[0][1] == 24 and edited[0][2] == 25, edited)
    timeline.zoom_to(0, 25)
    zoomed = timeline.item_rect("cue", 0)
    check("缩放到窄块后宽度足够拖边缘",
          abs(timeline._span() - 200.0) < 1e-6 and zoomed is not None
          and zoomed.width() > 100,
          (timeline._span(), zoomed))


def test_object_table_model():
    print("统一对象表模型（D2）")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.objecttable import (COL_CPS, COL_TEXT, ObjectTableModel)

    application = QApplication.instance() or QApplication([])
    document = docmod.Document(fps=25)
    document.cues = [docmod.Cue(start=10, end=40, text="第一句"),
                     docmod.Cue(start=50, end=80, text="第二句")]
    document.cards = [docmod.Card(id=7, kind="static", start=30, end=60,
                                  template="lower_third", fields={"name": "张三"})]
    before = []
    model = ObjectTableModel(document, [], "all", before_edit=lambda: before.append(1))
    model.rebuild()
    check("模型按时间混排三类对象", model.rowCount() == 3
          and [row.kind for row in model.rows] == ["cue", "card", "cue"],
          [(row.kind, row.start) for row in model.rows])
    check("模型显示字幕文本",
          model.data(model.index(0, COL_TEXT)) == "第一句",
          model.data(model.index(0, COL_TEXT)))
    check("模型显示卡片标记",
          model.data(model.index(1, 1)) == "图文卡",
          model.data(model.index(1, 1)))
    check("卡片 UserRole 是文档 id",
          model.data(model.index(1, 0), Qt.UserRole) == 7,
          model.data(model.index(1, 0), Qt.UserRole))
    check("字幕文本列可编辑",
          bool(model.flags(model.index(0, COL_TEXT)) & Qt.ItemIsEditable)
          and not bool(model.flags(model.index(0, 1)) & Qt.ItemIsEditable),
          model.flags(model.index(0, COL_TEXT)))
    edited = []
    model.edited.connect(lambda kind, index, column: edited.append((kind, index, column)))
    ok = model.setData(model.index(0, COL_TEXT), "改后的句子")
    check("模型 setData 改字幕并回调",
          ok and document.cues[0].text == "改后的句子"
          and before and edited == [("cue", 0, COL_TEXT)],
          (document.cues[0].text, before, edited))
    ok = model.setData(model.index(0, 2), "00:00:01:00")
    check("模型 setData 改入点", ok and document.cues[0].start == 25,
          document.cues[0].start)
    model.view_filter = "card"
    model.rebuild()
    check("模型视图过滤只留卡片",
          model.rowCount() == 1 and model.rows[0].kind == "card",
          [(row.kind, row.index) for row in model.rows])
    check("模型 CPS 列有背景角色",
          model.data(model.index(0, COL_CPS), Qt.BackgroundRole) is not None,
          model.data(model.index(0, COL_CPS), Qt.BackgroundRole))
    application.processEvents()


def test_w2_current_frame():
    print("当前帧半联动")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    document = docmod.Document(fps=25)
    dialog = cardui.CardDialog(document, template_id="lower_third", start_frame=125)
    check("卡片默认从当前帧开始", dialog.start_spin.value() == 125,
          dialog.start_spin.value())
    check("默认时长 3 秒", dialog.end_spin.value() == 125 + 75,
          dialog.end_spin.value())
    check("有看开始帧按钮", dialog.look_button.text() == "看开始帧",
          dialog.look_button.text())
    dialog.start_spin.setValue(100)
    dialog.end_spin.setValue(150)
    dialog._start_frame = 300
    dialog._use_current_frame()
    check("用当前播放头保留时长",
          (dialog.start_spin.value(), dialog.end_spin.value()) == (300, 350),
          (dialog.start_spin.value(), dialog.end_spin.value()))
    dialog.close()

    from titlefx_timing.ui import MainWindow
    window = MainWindow()
    window.player.position = lambda: 5.0
    window.new_cue_at_current()
    check("当前帧新建字幕句",
          any(cue.start == 125 for cue in window.document.cues),
          [(cue.start, cue.end) for cue in window.document.cues])
    seen = {}
    original = cardui.CardDialog

    class _FakeCardDialog:
        def __init__(self, document, card=None, template_id="", parent=None,
                     start_frame=None, kino=None, compositions=None):
            seen["start"] = start_frame

        def exec(self):
            return 0

    cardui.CardDialog = _FakeCardDialog
    try:
        window.new_card_at_current()
    finally:
        cardui.CardDialog = original
    check("当前帧新建卡片回填起点", seen.get("start") == 125, seen)
    window.dirty = False
    window.close()
    application.processEvents()


def test_w1_takeover():
    """W1：扫描未标记标题、无关键帧整条一句、批量接管为字幕/卡片。"""
    print("从时间线接管")
    kino = FakeKino(tracks=("V1", "V2", "V3"))
    kino.clips["V1"] = [{"id": 1, "kind": "title", "start": 0, "duration": 10,
                         "name": "画面标题"}]
    kino.clips["V2"] = [
        {"id": 900, "kind": "title", "start": 100, "duration": 80, "name": "titlefx:cues"},
        {"id": 901, "kind": "title", "start": 300, "duration": 50, "name": "Basic Title"},
        {"id": 902, "kind": "media", "start": 400, "duration": 50, "name": "素材"},
    ]
    kino.layers[900] = [
        {"layer": 0, "kind": "text", "text": "第一句", "visible": True},
        {"layer": 1, "kind": "text", "text": "第二句", "visible": True},
    ]
    kino.keyframes[(900, 0)] = [(100, 100), (130, 0)]
    kino.keyframes[(900, 1)] = [(130, 100), (150, 0)]
    kino.layers[901] = [{"layer": 0, "kind": "text", "text": "刚建的一条", "visible": True}]
    document = docmod.Document()
    found = publish.scan_titles(kino, document)
    check("扫描包含未标记标题", {row["id"] for row in found} == {900, 901}, found)
    check("V1 不扫描", all(row["id"] != 1 for row in found), found)
    check("媒体剪辑不算标题", all(row["id"] != 902 for row in found), found)
    unkeyed = next(row for row in found if row["id"] == 901)
    check("默认不把无关键帧当句子", publish.title_cue_specs(kino, unkeyed) == [])
    check("无关键帧按整条一句",
          [(row["start"], row["end"], row["text"]) for row in
           publish.title_cue_specs(kino, unkeyed, include_unkeyed=True)]
          == [(300, 350, "刚建的一条")])

    result = publish.adopt_titles(kino, document, found, as_card=False)
    check("字幕接管三句", result["cues"] == 3, result)
    check("接管后删宿主剪辑", sorted(kino.deleted) == ["900", "901"], kino.deleted)
    check("接管文本与时间",
          [(cue.start, cue.end, cue.text) for cue in document.cues]
          == [(100, 130, "第一句"), (130, 150, "第二句"), (300, 350, "刚建的一条")],
          [(cue.start, cue.end, cue.text) for cue in document.cues])

    kino2 = FakeKino(tracks=("V1", "V2"))
    kino2.clips["V2"] = [{"id": 910, "kind": "title", "start": 0, "duration": 60,
                          "name": "姓名条"}]
    kino2.layers[910] = [
        {"layer": 0, "kind": "text", "text": "张三", "visible": True},
        {"layer": 1, "kind": "text", "text": "经理", "visible": True},
    ]
    doc2 = docmod.Document()
    found2 = publish.scan_titles(kino2, doc2)
    result2 = publish.adopt_titles(kino2, doc2, found2, as_card=True,
                                   template_id="lower_third")
    check("卡片接管一张", result2["cards"] == 1, result2)
    check("卡片字段按模板顺序",
          doc2.cards[0].fields.get("name") == "张三"
          and doc2.cards[0].fields.get("title") == "经理", doc2.cards[0].fields)
    check("卡片时间回填", doc2.cards[0].start == 0 and doc2.cards[0].end == 60,
          (doc2.cards[0].start, doc2.cards[0].end))


def test_takeover_dialog():
    print("接管对话框")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.takeoverdlg import TakeoverDialog

    kino = FakeKino(tracks=("V1", "V2", "V3"))
    kino.clips["V2"] = [
        {"id": 900, "kind": "title", "start": 100, "duration": 80, "name": "titlefx:cues"},
        {"id": 901, "kind": "title", "start": 300, "duration": 50, "name": "Basic Title"},
    ]
    kino.layers[900] = [{"layer": 0, "kind": "text", "text": "第一句", "visible": True}]
    kino.keyframes[(900, 0)] = [(100, 100), (130, 0)]
    kino.layers[901] = [{"layer": 0, "kind": "text", "text": "刚建的一条", "visible": True}]
    dialog = TakeoverDialog(kino, docmod.Document())
    check("对话框列出候选", dialog.table.rowCount() == 2, dialog.table.rowCount())
    check("标记默认勾选", dialog.table.item(0, 0).checkState() == Qt.Checked,
          dialog.table.item(0, 0).checkState())
    check("未标记默认不勾", dialog.table.item(1, 0).checkState() == Qt.Unchecked,
          dialog.table.item(1, 0).checkState())
    check("默认接管字幕", not dialog.wants_card())
    dialog._set_all(True)
    check("全选后两条", len(dialog.selected_clips()) == 2, dialog.selected_clips())
    dialog.as_card.setChecked(True)
    check("卡片模板可选", dialog.template_id() == "lower_third", dialog.template_id())
    dialog.close()
    application.processEvents()


def test_timeline_sync_dialog():
    print("从时间线同步对话框")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.timeline_sync import TimelineSyncDialog

    application = QApplication.instance() or QApplication([])
    kino = FakeKino(tracks=("V1", "V2", "V3"))
    kino.clips["V2"] = [
        {"id": 900, "kind": "title", "start": 100, "duration": 80, "name": "titlefx:cues"},
        {"id": 901, "kind": "title", "start": 300, "duration": 50, "name": "Basic Title"},
    ]
    kino.layers[900] = [{"layer": 0, "kind": "text", "text": "第一句", "visible": True}]
    kino.keyframes[(900, 0)] = [(100, 100), (130, 0)]
    kino.layers[901] = [{"layer": 0, "kind": "text", "text": "刚建的一条", "visible": True}]
    dialog = TimelineSyncDialog(kino, docmod.Document())
    check("同步对话框预读标题候选", dialog.cut is not None
          and len(dialog.cut.title_clips) == 2, dialog.cut)
    check("没有音频时默认接管标题",
          not dialog.wants_audio() and dialog.wants_titles(),
          (dialog.wants_audio(), dialog.wants_titles()))
    check("同步对话框列出候选", dialog.table.rowCount() == 2,
          dialog.table.rowCount())
    check("同步对话框默认只勾标记项",
          len(dialog.selected_clips()) == 1
          and dialog.selected_clips()[0]["id"] == 900,
          dialog.selected_clips())
    dialog._set_all(True)
    check("同步对话框可全选", len(dialog.selected_clips()) == 2,
          dialog.selected_clips())
    dialog.as_card.setChecked(True)
    check("同步对话框可接管为卡片", dialog.wants_card()
          and dialog.template_id() == "lower_third",
          (dialog.wants_card(), dialog.template_id()))
    dialog.close()
    application.processEvents()


def test_m54_reconcile():
    """M5.4：轻对账只比可读字段，应用时不动块模式文本。"""
    kino = FakeKino(tracks=("V1", "V2"))
    document = make_doc("clips", 2)
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    publish.publish(kino, document, "clips")
    check("剪辑标记参数是整数",
          all(isinstance(arguments.get("clip"), int)
              for command, arguments in kino.calls if command == "clip.set"),
          [arguments for command, arguments in kino.calls if command == "clip.set"])
    clip_id = document.cues[0].clip
    host = next(item for items in kino.clips.values() for item in items
                if int(item.get("id") or 0) == clip_id)
    host["start"] += 5
    host["duration"] = 45
    kino.names[clip_id] = "外部改名"
    host["name"] = "外部改名"
    kino.layers[clip_id][0]["text"] = "宿主改字"
    diffs = publish.inspect_host(kino, document)
    fields = {item["field"] for item in diffs if item["key"] == 0}
    check("对账发现改名/时间/文本", fields == {"剪辑名", "时间", "文本"}, fields)

    applied = publish.apply_host(document, diffs)
    check("按宿主应用差异", applied == 2, applied)
    check("时间按宿主改写",
          (document.cues[0].start, document.cues[0].end) == (30, 75),
          (document.cues[0].start, document.cues[0].end))
    check("文本按宿主改写", document.cues[0].text == "宿主改字",
          document.cues[0].text)
    publish.remark_titles(kino, document)
    check("以文档为准则补回剪辑标记",
          kino.names.get(clip_id) == "titlefx:cues", kino.names.get(clip_id))

    for track, items in kino.clips.items():
        kino.clips[track] = [item for item in items
                             if int(item.get("id") or 0) != clip_id]
    diffs = publish.inspect_host(kino, document)
    check("宿主剪辑缺失也报告",
          any(item["field"] == "剪辑" and item["host"] == "缺失" for item in diffs),
          diffs)
    publish.apply_host(document, diffs)
    check("缺失的剪辑记录被清掉", document.cues[0].clip == 0)
    kino.calls.clear()
    publish.publish(kino, document, "clips")
    check("清掉后按文档重建", len(kino.named("title.add")) >= 1,
          kino.named("title.add"))

    block = FakeKino(tracks=("V1", "V2"))
    text_doc = make_doc("block", 1)
    publish.publish(block, text_doc, "block")
    block_cid = text_doc.cues[0].clip
    for layer in block.layers[block_cid]:
        if layer.get("kind") == "text" and layer.get("visible"):
            layer["text"] = "宿主块内改字"
            break
    block_diffs = publish.inspect_host(block, text_doc)
    publish.apply_host(text_doc, block_diffs)
    check("块模式文本差异不套用", text_doc.cues[0].text == "第1句",
          text_doc.cues[0].text)

    cards = FakeKino(tracks=("V1", "V2"))
    card_doc = docmod.Document(fps=25.0, style="broadcast")
    card = docmod.Card(kind="static", start=0, end=40, template="cards/lower_third",
                       fields={"name": "张三", "title": "记者"})
    card_doc.cards.append(card)
    publish.publish(cards, card_doc, "block")
    check("卡片发布成功", bool(card.clip_ids), card.clip_ids)
    card_clip = int(card.clip_ids[0])
    for layer in cards.layers[card_clip]:
        if layer.get("kind") == "text" and layer.get("text") == "记者":
            layer["text"] = "编辑"
    card_diffs = publish.inspect_host(cards, card_doc)
    check("卡片字段差异可读",
          any(item["field"] == "字段 title" for item in card_diffs), card_diffs)
    publish.apply_host(card_doc, card_diffs)
    check("卡片字段按宿主改写", card.fields.get("title") == "编辑", card.fields)
    check("改字段清签名", card.sig == "", card.sig)


def test_host_context_and_style():
    print("宿主上下文与样式读回")
    context = hostctx.parse({
        "mode": "live", "name": "工程", "activeTimelineName": "主时间线",
        "fps": 25.0, "unsaved": True,
        "playhead": {"frame": 125, "timecode": "00:00:05:00"},
        "selection": {"clips": [{"id": 7, "name": "titlefx:cues", "track": "V2",
                                 "start": 100, "end": 150}],
                      "currentClip": 7, "tracks": ["V2"]},
        "undo": {"index": 3, "count": 5, "undoText": "Batch run"}})
    check("上下文读取播放头", context["frame"] == 125 and context["timecode"] == "00:00:05:00",
          context)
    check("上下文读取选择", hostctx.selected_ids(context) == [7], context)
    check("上下文读取撤销位置", context["undo_index"] == 3 and context["undo_count"] == 5, context)
    check("上下文读取未保存", context["unsaved"] is True, context)
    check("文件模式不冒充 live", not hostctx.is_live(hostctx.parse({"mode": "file"})))

    kino = FakeKino(tracks=("V1", "V2"))
    document = make_doc("clips", 1)
    document.style_override = {"clips": {"subtitle": {"copies": "per_cue"}}}
    publish.publish(kino, document, "clips")
    cue = document.cues[0]
    layer = next(item for item in kino.layers[cue.clip]
                 if item.get("kind") == "text" and item.get("visible"))
    element = publish._cue_style_element(document, cue)
    params = publish._style_expected(element)
    layer["params"] = dict(params)
    diffs = publish.inspect_host(kino, document)
    check("样式一致不报差异", not any(item.get("readonly") for item in diffs), diffs)
    layer["params"]["size"] = float(params["size"]) + 4
    diffs = publish.inspect_host(kino, document)
    style = [item for item in diffs if item.get("readonly")]
    check("样式不一致可读", any(item["field"] == "样式 · size" for item in style), style)
    kino.calls.clear()
    fixed = publish.apply_style_to_host(kino, style)
    check("按文档修样式写回宿主", fixed == 1, fixed)
    sets = kino.named("title.layer_set")
    check("写回值来自文档", bool(sets) and any(
        "size=%s" % publish.docmod.value_text(params["size"]) in (item.get("set") or [])
        for item in sets), sets)
    kino.calls.clear()
    kino.batch_error = True
    fixed = publish.apply_style_to_host(kino, style)
    check("批量不可用时样式逐条回退", fixed == 1 and bool(kino.named("title.layer_set")),
          kino.calls)
    kino.batch_error = False


def test_timeline_read():
    print("粗剪读取")
    kino = FakeKino(
        tracks=("V1", "V2"),
        info={"fps": 25.0, "name": "粗剪", "timelines": [
            {"active": False, "durationFrames": 100},
            {"active": True, "durationFrames": 250}]},
        media=[{"id": "m1", "kind": "file", "path": "/tmp/采访.mp4"}],
        track_list=[{"track": "V1", "type": "video"},
                    {"track": "V2", "type": "video"},
                    {"track": "A1", "type": "audio", "muted": False, "solo": False}],
        clips={"A1": [{"id": 7, "track": "A1", "start": 25, "duration": 50,
                       "sourceInUs": 1000000, "speed": 1.0, "volumeDb": -3.0,
                       "fadeIn": 5, "fadeOut": 5, "mediaId": "m1", "enabled": True}]})
    cut = timeline.read(kino)
    check("读到 fps", cut.fps == 25.0, cut.fps)
    check("读到长度", cut.frames == 250, cut.frames)
    check("数到多条时间线", cut.timelines == 2, cut.timelines)
    check("一段音频", len(cut.spans) == 1, cut.spans)
    span = cut.spans[0]
    check("字段完整", span.source_us == 1000000 and span.volume_db == -3.0
          and span.fade_in == 5 and span.media == "/tmp/采访.mp4", span)
    check("可用", len(cut.usable()) == 1)
    cut.muted.add("A1")
    check("静音轨不要", not cut.usable())
    cut.muted.clear()
    cut.solo.add("A1")
    check("独奏轨要", len(cut.usable()) == 1)
    cut.solo.clear()
    span.enabled = False
    check("关掉的片段不要", not cut.usable())

    with tempfile.NamedTemporaryFile(suffix=".mp4") as handle:
        ready = FakeKino(
            tracks=("V1",),
            info={"fps": 25.0, "name": "本地", "path": "/tmp/工程.kkproj",
                  "timelines": [{"active": True, "durationFrames": 100}]},
            media=[{"id": "m1", "kind": "file", "path": handle.name}],
            clips={"A1": [{"id": 8, "track": "A1", "start": 0, "duration": 25,
                           "mediaId": "m1", "enabled": True}]})
        local = timeline.read(ready)
        check("本地工程可打轴", not timeline.compat_problem(local),
              timeline.compat_problem(local))

    embedded = FakeKino(
        tracks=("V1",),
        info={"fps": 25.0, "name": "单文件", "path": "/tmp/工程.kinoklip",
              "timelines": [{"active": True, "durationFrames": 100}]},
        media=[{"id": "m1", "kind": "file",
                "path": "/tmp/工程.kinoklip/media/采访.mp4"}],
        clips={"A1": [{"id": 9, "track": "A1", "start": 0, "duration": 25,
                       "mediaId": "m1", "enabled": True}]})
    single = timeline.read(embedded)
    check("识别单文件工程", single.single_file, single.single_file)
    check("单文件工程阻断打轴", bool(timeline.compat_problem(single)),
          timeline.compat_problem(single))

    offline = FakeKino(
        tracks=("V1",),
        info={"fps": 25.0, "name": "离线", "path": "/tmp/工程.kkproj",
              "timelines": [{"active": True, "durationFrames": 100}]},
        media=[{"id": "m1", "kind": "file", "path": "/tmp/找不到的采访.mp4",
                "offline": True}],
        clips={"A1": [{"id": 10, "track": "A1", "start": 0, "duration": 25,
                       "mediaId": "m1", "enabled": True}]})
    missing = timeline.read(offline)
    check("记录离线音频", missing.offline == ["/tmp/找不到的采访.mp4"], missing.offline)
    check("离线媒体阻断打轴", bool(timeline.compat_problem(missing)),
          timeline.compat_problem(missing))


def test_timeline_mix():
    print("粗剪拼声")
    if np is None:
        check("要有 numpy", False)
        return
    rate = 8000
    span = timeline.Span(track="A1", start=25, duration=25, volume_db=0.0, media="x")
    cut = timeline.Timeline(fps=25.0, frames=100, audio_tracks=["A1"], spans=[span])
    samples = timeline.mix(cut, rate, decode=lambda item: np.full(rate, 0.5, dtype="float32"))
    check("长度含尾部", len(samples) == 4 * rate + rate, len(samples))
    check("句前静音", abs(float(samples[rate - 1])) < 1e-6, samples[rate - 1])
    check("落在正确位置", abs(float(samples[rate]) - 0.5) < 1e-6, samples[rate])
    check("之后回到静音", abs(float(samples[2 * rate + 1])) < 1e-6, samples[2 * rate + 1])

    span.volume_db = -6.0
    samples = timeline.mix(cut, rate, decode=lambda item: np.full(rate, 0.5, dtype="float32"))
    check("音量 -6dB", abs(float(samples[rate]) - 0.5 * 10 ** (-6 / 20)) < 1e-4, samples[rate])

    span.volume_db = 0.0
    span.fade_in = 25
    samples = timeline.mix(cut, rate, decode=lambda item: np.full(rate, 0.5, dtype="float32"))
    check("淡入从 0 起", abs(float(samples[rate])) < 1e-6, samples[rate])
    check("淡入到满", abs(float(samples[2 * rate - 1]) - 0.5) < 1e-3, samples[2 * rate - 1])

    with tempfile.TemporaryDirectory() as folder:
        path = timeline.write_wav(samples, rate, os.path.join(folder, "cut.wav"))
        with wave.open(path, "rb") as handle:
            check("分块写出的 WAV 帧数完整",
                  handle.getnframes() == len(samples) and handle.getframerate() == rate,
                  (handle.getnframes(), len(samples), handle.getframerate()))


def _speech(rate=16000, total=8.0):
    """造一条“语音”：底噪 + 三段有渐强起头的句子。"""
    timeline = np.arange(int(total * rate), dtype="float32") / rate
    signal = (np.random.default_rng(1).standard_normal(len(timeline)).astype("float32") * 0.001)

    def say(start, length, amp=0.7, rise=0.15):
        begin = int(start * rate)
        count = int(length * rate)
        step = int(rise * rate)
        shape = np.ones(count, dtype="float32")
        shape[:step] = np.linspace(0.0, 1.0, step)
        signal[begin:begin + count] += (np.sin(2 * np.pi * 180 * timeline[:count])
                                        * shape * amp).astype("float32")

    say(1.0, 0.6)
    say(2.4, 0.6)
    say(4.0, 0.5)
    return signal


def test_checkup():
    print("对帧体检")
    if np is None:
        check("要有 numpy", False)
        return
    rate = 16000
    samples = _speech(rate)
    starts = checkup.speech_starts(samples, rate)
    check("找到三段语音", len(starts) == 3, starts)
    check("段起点不晚（渐强也不误判）",
          len(starts) == 3 and all(abs(a - b) < 0.05 for a, b in zip(starts, (1.0, 2.4, 4.0))),
          starts)

    fps = 50.0
    aligned = [docmod.Cue(start=int(round(t * fps)), end=int(round((t + 0.5) * fps)), text="句")
               for t in (1.0, 2.4, 4.0)]
    report = checkup.check(aligned, fps, samples, rate)
    check("三句都匹配上", report.matched_start == 3, report.matched_start)
    check("基本重合", abs(report.median_ms) <= 20.0, report.median_ms)
    check("结果可信", not report.unreliable and report.coverage >= 0.99, report.coverage)
    check("没有相对偏出", not report.outliers, report.outliers)
    check("报告不提改设置", "体检不修改任何设置" in report.text(fps), report.text(fps))

    early = [docmod.Cue(start=int(round(t * fps)) - 4, end=int(round((t + 0.5) * fps)), text="句")
             for t in (1.0, 2.4, 4.0)]
    report = checkup.check(early, fps, samples, rate)
    check("量出整批提前", report.median_ms > 60, report.median_ms)
    check("报告说“早”", "比语音起点早" in report.text(fps), report.text(fps).splitlines()[1])

    skewed = [docmod.Cue(start=int(round(t * fps)), end=int(round((t + 0.5) * fps)), text="句")
              for t in (1.0, 2.4, 4.0)]
    skewed[1].start += 10   # 第 2 句故意晚 10 帧
    report = checkup.check(skewed, fps, samples, rate)
    check("找出相对偏出的那一句", [n for n, _r in report.outliers] == [2], report.outliers)

    long_line = _speech(rate)
    long_line[:] = 0.0
    long_line[int(1.0 * rate):int(5.0 * rate)] = (
        np.sin(2 * np.pi * 180 * np.arange(int(4.0 * rate)) / rate) * 0.7).astype("float32")
    crowded = [docmod.Cue(start=int(round(t * fps)), end=int(round((t + 0.5) * fps)), text="句")
               for t in (1.0, 2.0, 3.0)]
    report = checkup.check(crowded, fps, long_line, rate)
    check("没有停顿就说不可靠", report.unreliable, report.coverage)
    check("报告说不可靠", "不适合自动体检" in report.text(fps), report.text(fps)[:60])


def test_snap():
    print("吸附")
    if np is None:
        check("要有 numpy", False)
        return
    rate = 16000
    samples = _speech(rate)
    fps = 50.0
    cues = [docmod.Cue(start=int(t * fps) + 3, end=int(t * fps) + 28, text="句")
            for t in (1.0, 2.4, 4.0)]
    report = checkup.snap(cues, fps, samples, rate, lead_frames=2, window_s=0.2)
    check("三句都吸上", report.moved == 3, report.text(fps))
    check("落点是段起点+前置", all(abs(c.start - e) <= 2 for c, e in
                                zip(cues, (52, 122, 202))), [c.start for c in cues])
    check("时长不变", all(c.duration() == 25 for c in cues), [c.duration() for c in cues])

    far = [docmod.Cue(start=int(1.0 * fps) + 20, end=int(1.0 * fps) + 45, text="句")]
    report = checkup.snap(far, fps, samples, rate, lead_frames=2, window_s=0.2)
    check("超出窗口不吸", report.moved == 0 and report.skipped == 1, report.text(fps))

    published = [docmod.Cue(start=53, end=78, text="句", clip=9,
                            pub={"start": 53, "end": 78, "text": "句",
                                 "style": "", "motion": ""})]
    report = checkup.snap(published, fps, samples, rate, lead_frames=2, window_s=0.2)
    check("动已上屏的会报出来", report.moved == 1 and report.published == 1,
          report.text(fps))


def test_segmentation():
    print("断句")
    long = ("我们公司从2019年开始做这个产业，当时规模很小只有十几个人，"
            "经过这几年发展现在有三百多个员工，产值翻了好几倍，下一步打算把深加工做起来，"
            "这样可以提高附加值")
    pieces = segmentation.split_cue(long)
    check("长句被切开", len(pieces) >= 4, [len(p) for p in pieces])
    check("每片不超上限", all(len(p) <= segmentation.MAX_CHARS + 2 for p in pieces),
          [len(p) for p in pieces])
    check("不丢字", "".join(pieces) == long, "".join(pieces))
    check("行首不是标点", all(p[0] not in "，。、；：）」" for p in pieces), [p[0] for p in pieces])
    check("短句不动", segmentation.split_cue("很短的一句。") == ["很短的一句。"])

    digits = "2024年实现产值123456万元同比增长百分之十八"
    cut = segmentation.split_cue(digits, max_chars=10)
    check("不拆数字串", any("123456" in piece for piece in cut), cut)

    sentences = segmentation.split_sentences("第一句。第二句！第三句？")
    check("按句末标点切", sentences == ["第一句。", "第二句！", "第三句？"], sentences)

    tricky = "一二三四五六七八九十一二三四五六，七八。"
    parts = segmentation.split_cue(tricky)
    check("尾字不独立成句", all(len(p) >= segmentation.MIN_TAIL for p in parts), parts)

    flat = "一" * 40
    even = segmentation.split_cue(flat)
    check("无标点时均分", max(map(len, even)) - min(map(len, even)) <= 6,
          [len(p) for p in even])
    check("均分不丢字", "".join(even) == flat, even)

    check("去标点", segmentation.strip_punctuation("他说，我们走吧。") == "他说我们走吧")
    check("保留小数与区间",
          segmentation.strip_punctuation("增长3.5倍，2019-2024年") == "增长3.5倍2019-2024年",
          segmentation.strip_punctuation("增长3.5倍，2019-2024年"))
    check("保留换行", segmentation.strip_punctuation("第一行。\n第二行！") == "第一行\n第二行")

    saved = (segmentation._jieba, segmentation._jieba_tried)
    segmentation._jieba, segmentation._jieba_tried = None, True
    try:
        plain = segmentation.split_cue(long)
        check("没装 jieba 也能切", len(plain) >= 4 and "".join(plain) == long,
              [len(p) for p in plain])
        check("没装 jieba 也不留孤尾",
              all(len(p) >= segmentation.MIN_TAIL for p in plain), [len(p) for p in plain])
    finally:
        segmentation._jieba, segmentation._jieba_tried = saved


def test_manuscript():
    print("稿件解析")
    text = ("【正文】今天，领导召开了XX会议……，XXX参加了会议。\n"
            "【同期声 某公司经理：我们打算扩建，这样就可以增收。将来还会扩大。】")
    pieces = manuscript.parse(text)
    check("正文长句被切成两句", len(pieces) == 4, [(p.kind, p.text) for p in pieces])
    check("第一句是正文", pieces and pieces[0].kind == "vo" and "XX会议" in pieces[0].text,
          pieces[0] if pieces else None)
    check("正文共两句", [p.kind for p in pieces[:2]] == ["vo", "vo"], pieces[:2])
    check("同期声两句", [p.kind for p in pieces[2:]] == ["sync", "sync"], pieces[2:])
    check("说话人取到", pieces[2].speaker == "某公司经理", pieces[2].speaker)
    check("说话人不进字幕文本", "经理" not in pieces[2].text, pieces[2].text)
    check("汇总文字", "正文 2 句 / 同期声 2 句" in manuscript.summary(pieces),
          manuscript.summary(pieces))

    inline = manuscript.parse("【同期声】没署名的说法。")
    check("【同期声】单独标签",
          inline and inline[0].kind == "sync" and inline[0].speaker == "", inline)

    other = manuscript.parse("【导语】开头两句。第二句。\n【采访 张记者：我说一句。】")
    check("其他标签当正文", other[0].kind == "vo" and other[0].text == "开头两句。", other[0])
    check("【采访】也算同期声", len(other) == 3 and other[2].kind == "sync"
          and other[2].speaker == "张记者", other)

    plain = manuscript.parse("没有标签的一整段话。")
    check("无标签当正文", len(plain) == 1 and plain[0].kind == "vo", plain)

    cue = docmod.Cue(start=1, end=2, text="句", kind="sync", speaker="张三")
    back = docmod.Cue.from_json(cue.to_json())
    check("kind/speaker 存得下来", back.kind == "sync" and back.speaker == "张三", back)

    long_sync = manuscript.parse(
        "【同期声 某公司经理：我们公司从2019年开始做这个产业，当时规模很小只有十几个人，"
        "经过这几年发展现在有三百多个员工，产值翻了好几倍，下一步打算把深加工做起来，"
        "这样可以提高附加值】")
    check("长同期声切成多句", len(long_sync) >= 4 and all(p.kind == "sync" for p in long_sync),
          len(long_sync))
    check("说话人跟着每一句", {p.speaker for p in long_sync} == {"某公司经理"},
          {p.speaker for p in long_sync})
    check("每句不超上限", all(len(p.text) <= 20 for p in long_sync),
          [len(p.text) for p in long_sync])

    huge = manuscript.parse("【同期声 " + "我们打算扩大生产，" * 30 + "】")
    check("超长同期声不被吞成正文", bool(huge) and all(p.kind == "sync" for p in huge),
          huge[0].kind if huge else None)

    check("现场声归到 live", manuscript.kind_of_tag("现场声") == "live")
    check("同期声归到 sync", manuscript.kind_of_tag("同期声") == "sync")

    live = manuscript.parse(
        "【现场声 张三：饭要吃多点，盐要少吃，吃清淡点，你血压太高了，要起来多走动，"
        "不要一直躺着睡。某村村民 李四：好的，也没有一直睡。】")
    speakers = []
    for piece in live:
        if piece.speaker not in speakers:
            speakers.append(piece.speaker)
    check("现场声算 live", bool(live) and all(p.kind == "live" for p in live), live[:1])
    check("多人对白拆开", speakers == ["张三", "某村村民 李四"], speakers)
    check("每人至少一句", len(live) >= 4, [(p.speaker, len(p.text)) for p in live])
    check("每句不超上限", all(len(p.text) <= 20 for p in live), [len(p.text) for p in live])
    check("汇总含现场声", "现场声" in manuscript.summary(live), manuscript.summary(live))

    single = manuscript.parse("【现场声 县长甲：我宣布，项目开工！】")
    check("单人现场声", bool(single) and all(p.kind == "live" for p in single),
          [p.kind for p in single])
    check("单人说话人", {p.speaker for p in single} == {"县长甲"}, {p.speaker for p in single})

    ambience = manuscript.parse("【现场声 鞭炮声响起，人群欢呼。】")
    check("没人名的现场声不硬安说话人",
          bool(ambience) and ambience[0].speaker == "" and ambience[0].kind == "live", ambience)

    followup = manuscript.parse(
        "【现场声 张三：吃清淡点。某村村民 李四：好的。】\n"
        "【同期声 某村 李四：我同意。】")
    syncs = [piece for piece in followup if piece.kind == "sync"]
    check("后续同期声认得出人名", bool(syncs) and syncs[0].text == "我同意。", syncs)
    check("后续同期声归一说话人",
          bool(syncs) and syncs[0].speaker == "某村村民 李四",
          syncs[0].speaker if syncs else "")

    reversed_order = manuscript.parse(
        "【现场声 某村村民 李四：好的。】\n【同期声 李四 某村村民：我同意。】")
    syncs = [piece for piece in reversed_order if piece.kind == "sync"]
    check("姓名/职务顺序反了也能认", bool(syncs) and syncs[0].text == "我同意。", syncs)
    check("反序也归到同一人",
          bool(syncs) and syncs[0].speaker == "某村村民 李四",
          syncs[0].speaker if syncs else "")

    leftover = manuscript.parse("【同期声 县长甲：我宣布开工。县长甲：散会。】")
    check("同一人重复出现不留在文本里",
          all("县长甲" not in piece.text for piece in leftover), leftover)


def test_resplit():
    print("重新断句")
    text = ("我们公司从2019年开始做这个产业，当时规模很小只有十几个人，"
            "经过这几年发展现在有三百多个员工，产值翻了好几倍，"
            "下一步打算把深加工做起来，这样可以提高附加值")
    parts = segmentation.split_cue_times(text, 100, 1300)
    check("拆成多句", len(parts) >= 4, len(parts))
    check("时间首尾不变", parts[0][1] == 100 and parts[-1][2] == 1300,
          (parts[0][1], parts[-1][2]))
    check("时间连续", all(parts[i][2] == parts[i + 1][1] for i in range(len(parts) - 1)),
          parts)
    check("每段至少一帧", all(end - start >= 1 for _t, start, end in parts), parts)
    check("文本拼回原文", "".join(item[0] for item in parts) == text, [item[0] for item in parts])
    expected = (1200 * len(parts[0][0]) / len(text))
    check("按字数比例分配", abs((parts[0][2] - parts[0][1]) - expected) <= 3,
          (parts[0][2] - parts[0][1], expected))

    untimed = segmentation.split_cue_times(text, 0, 0)
    check("没时间就留空", all(start == 0 and end == 0 for _t, start, end in untimed), untimed)
    check("短句不动", segmentation.split_cue_times("很短。", 10, 20) == [("很短。", 10, 20)])
    tiny = segmentation.split_cue_times(text, 0, 3)
    check("帧数不够就不硬拆", tiny == [(text, 0, 3)], tiny)


def test_tidy():
    print("整理短句")
    items = [("我们打算明年扩大到三条生产线，", 0, 100), ("好。", 100, 120)]
    tidied, groups = segmentation.tidy(items, max_chars=18)
    check("短句并回上一句", len(tidied) == 1, tidied)
    check("并句保留句号前的文字", tidied[0][0] == "我们打算明年扩大到三条生产线，好。",
          tidied[0][0])
    check("时间合并", tidied[0][1] == 0 and tidied[0][2] == 120, tidied[0])
    check("来源分组", groups == [[0, 1]], groups)

    long_items = [("一" * 18, 0, 90), ("好呀。", 90, 100)]
    tidied, _groups = segmentation.tidy(long_items, max_chars=18)
    check("合不下就均分", len(tidied) == 2 and all(len(item[0]) >= 6 for item in tidied),
          tidied)
    check("均分后时间仍连续", tidied[0][2] == tidied[1][1] and tidied[-1][2] == 100, tidied)
    check("总字数不变", sum(len(item[0]) for item in tidied) == 21,
          [len(item[0]) for item in tidied])

    clean = [("一二三四五六七八。", 0, 50), ("九十十一十二。", 50, 100)]
    tidied, groups = segmentation.tidy(clean, max_chars=18)
    check("没有短句就不动", tidied == clean and groups == [[0], [1]], (tidied, groups))


def test_retired():
    print("孤儿剪辑")
    kino = FakeKino()
    document = make_doc("clips", 1)
    document.retired = [77]
    publish.publish(kino, document, "clips")
    check("发布先删整理掉的剪辑", "77" in kino.deleted, kino.deleted)
    check("清单清空", document.retired == [], document.retired)


def test_rules():
    print("规则数据")
    from titlefx_timing import rules

    profile = rules.load_language("zh-Hans")
    segmentation_rules = profile["segmentation"]
    check("断句规则有字数上限", int(segmentation_rules["cue"]["max_chars"]) > 0,
          segmentation_rules.get("cue"))
    check("断句规则有连词", len(segmentation_rules["connectives"]) > 3,
          len(segmentation_rules["connectives"]))
    check("标点集非空", bool(segmentation_rules["punctuation"]))
    check("行首禁则在数据里", bool(segmentation_rules.get("no_line_start")))
    check("标签归类有同期声/现场声",
          bool(profile["manuscript"]["tags"]["sync"])
          and bool(profile["manuscript"]["tags"]["live"]),
          profile["manuscript"].get("tags"))
    check("职务词表非空", len(profile["manuscript"]["titles"]) > 5,
          profile["manuscript"].get("titles"))
    check("代码用的是同一份数据",
          segmentation.MAX_CHARS == int(segmentation_rules["cue"]["max_chars"]),
          (segmentation.MAX_CHARS, segmentation_rules["cue"]["max_chars"]))
    check("按语言取每句上限",
          docmod.cue_max_for_language("zh-Hans") == 18
          and docmod.cue_max_for_language("en") == 6,
          (docmod.cue_max_for_language("zh-Hans"), docmod.cue_max_for_language("en")))

    import json
    import shutil
    import tempfile
    folder = tempfile.mkdtemp(prefix="titlefx-rules-")
    try:
        with open(os.path.join(folder, "zh-Hans.json"), "w", encoding="utf-8") as handle:
            json.dump({"segmentation": {"cue": {"max_chars": 12}}}, handle)
        rules.refresh()
        overridden = rules.load_language("zh-Hans", extra_dirs=(folder,))
        check("用户覆盖生效", int(overridden["segmentation"]["cue"]["max_chars"]) == 12,
              overridden["segmentation"]["cue"])
        check("未覆盖的键保留",
              int(overridden["segmentation"]["cue"]["min_tail"]) == 6,
              overridden["segmentation"]["cue"])
    finally:
        rules.refresh()
        shutil.rmtree(folder, ignore_errors=True)

    english = rules.load_language("en")
    check("英文配置按词断", english.get("mode") == "words", english.get("mode"))
    segmentation.apply_profile(english)
    pieces = segmentation.split_cue(
        "This is a rather long sentence that must be split into parts", 6, 2)
    check("英文每片不超词数",
          all(len(piece.split()) <= 6 for piece in pieces) and len(pieces) == 2, pieces)
    check("英文不拆单词", all(" " not in piece.split()[0] for piece in pieces), pieces)
    manuscript.apply_profile(english)
    check("英文标签规则生效", "SYNC" in manuscript.SYNC_WORDS, manuscript.SYNC_WORDS)

    docmod.apply_language("zh-Hans")
    check("切回中文生效", segmentation.MODE == "chars" and "同期声" in manuscript.SYNC_WORDS,
          (segmentation.MODE, manuscript.SYNC_WORDS[:2]))
    check("构建标签含版本", "0.2.0" in build_label(), build_label())


def test_api():
    print("稿件 API")
    import json
    import tempfile
    from titlefx_timing import api as api_mod

    folder = tempfile.mkdtemp(prefix="titlefx-api-")
    try:
        keyed = os.path.join(folder, "keyed.env")
        with open(keyed, "w", encoding="utf-8") as handle:
            handle.write("TITLEFX_API_TOKEN=oa_demo_token\nTITLEFX_API_BASE=http://example/api\n")
        bare = os.path.join(folder, "bare.env")
        with open(bare, "w", encoding="utf-8") as handle:
            handle.write("oa_bare_token\n")
        os.environ.pop("TITLEFX_API_TOKEN", None)
        os.environ.pop("TITLEFX_API_BASE", None)
        config = api_mod.load_config(env_path=keyed,
                                     user_path=os.path.join(folder, "none.json"))
        check("读 key=value 的 .env",
              config["token"] == "oa_demo_token" and config["base"] == "http://example/api",
              {k: api_mod.mask(v) if k == "token" else v for k, v in config.items()})
        single = api_mod.load_config(env_path=bare,
                                     user_path=os.path.join(folder, "none.json"))
        check("裸 token 也认", single["token"] == "oa_bare_token",
              api_mod.mask(single["token"]))
        check("token 脱敏", "demo" not in api_mod.mask("oa_demo_token"),
              api_mod.mask("oa_demo_token"))

        calls = []
        item = {"id": 10231, "title": "测试稿件", "ver": 3, "status": 1,
                "gjdata": "2026-12-02", "review_stage": "终审", "review_stage_order": 1,
                "review_round": 2, "review_outdated": True,
                "updated_at": "2026-12-02 09:12:00",
                "platform": {"code": "standard", "name": "标准", "doctype_label": "标准稿件"},
                "reporter": {"id": 12, "name": "张三"},
                "tags": [{"id": 2, "name": "民生", "kind": 2}],
                "content_url": "/api/v1/docs/10231/content",
                "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs"}

        def envelope(data, meta=None):
            payload = {"ok": True, "data": data}
            if meta is not None:
                payload["meta"] = meta
            return 200, json.dumps(payload)

        def transport(url, headers, timeout):
            calls.append((url, headers))
            if "/v1/rundowns/88" in url:
                return envelope({"id": 88, "rdate": "2026-12-02", "title": "晚间新闻",
                                 "status": 1, "colname": "时政", "items": [
                                     {"sortno": 1, "item_type": 0, "doc_id": 10231,
                                      "colname": "本台消息", "title": "测试稿件",
                                      "reporter": "张三", "duration": "02:30", "source": ""}]})
            if "/v1/rundowns" in url:
                return envelope({"items": [{"id": 88, "rdate": "2026-12-02",
                                            "title": "晚间新闻", "status": 1,
                                            "colname": "时政", "item_count": 1}]},
                                {"page": 1, "page_size": 100, "total": 1, "pages": 1})
            if "/v1/rundown-cols" in url:
                return envelope({"items": [{"id": 3, "name": "时政", "sortno": 10}]})
            if "/v1/tags" in url:
                return envelope({"items": [{"id": 7, "name": "专栏A", "kind": 3}]})
            if "/v1/docs/10231/content" in url:
                return envelope({"id": 10231, "title": "测试稿件", "ver": 3,
                                 "etag": "abc", "format": "paragraphs",
                                 "platform": item["platform"], "paragraphs": [
                    {"index": 1, "text": "【导语】今天上午县里召开冬季安全生产工作会议",
                     "kind": "normal", "role": "lead", "marker": "【导语】"},
                    {"index": 2, "text": "【同期声】某村村民 李四：我们村的道路修好以后出行方便多了",
                     "kind": "sync", "role": "sync", "marker": "【同期声】"},
                    {"index": 3, "text": "【现场声】机器轰鸣声不断工人们正在施工",
                     "kind": "scene", "role": "scene", "marker": "【现场声】"},
                    {"index": 4, "text": "记者/张三", "kind": "normal",
                     "role": "signature", "marker": ""},
                    {"index": 5, "text": "县里还部署了其他冬季重点工作",
                     "kind": "normal", "role": "body", "marker": ""},
                ]})
            if "/v1/docs/10231" in url:
                return envelope(dict(item, etag="abc"))
            if "page=2" in url:
                return envelope({"items": [dict(item, id=10232)]},
                                {"page": 2, "page_size": 100, "total": 2, "pages": 2})
            return envelope({"items": [item]},
                            {"page": 1, "page_size": 100, "total": 2, "pages": 2})

        client = api_mod.Client(base="http://x/api", token="oa_test", transport=transport)
        items, meta = client.docs_page("2026-12-02")
        check("列表自动翻页（顶层 meta）",
              [row["id"] for row in items] == [10231, 10232]
              and meta.get("total") == 2, (items, meta))
        check("请求带 Bearer",
              calls and calls[0][1].get("Authorization") == "Bearer oa_test", calls[:1])
        check("翻页请求带 page_size", "page=2" in calls[-1][0], calls[-1][0])
        content = client.content(10231)
        cues = api_mod.to_cues(content.get("paragraphs"), max_chars=12)
        check("生成 cue 带内容类型",
              {cue.get("content") for cue in cues} == {"lead", "sync", "live", "vo"},
              [cue.get("content") for cue in cues[:4]])
        only_sync = api_mod.to_cues(content.get("paragraphs"), 12, "", ["sync"])
        check("按类型只拉同期声",
              bool(only_sync) and all(cue["kind"] == "sync" for cue in only_sync)
              and len(only_sync) < len(cues), (len(only_sync), len(cues)))
        only_vo = api_mod.to_cues(content.get("paragraphs"), 12, "", ["vo"])
        check("按类型只拉正文",
              bool(only_vo) and all(cue["kind"] == "vo" for cue in only_vo)
              and {cue["index"] for cue in only_vo} == {5}, only_vo)
        lead = api_mod.to_cues(content.get("paragraphs"), 12, "", ["lead"])
        check("仅导语只取 lead 段",
              bool(lead) and {cue["index"] for cue in lead} == {1}, lead)
        check("不匹配的内容类型回退正文",
              manuscript.content_type("unknown-role", "unknown-kind")["id"] == "vo",
              manuscript.content_type("unknown-role", "unknown-kind"))
        check("内容类型来自规则",
              [item["id"] for item in manuscript.content_types()]
              == ["lead", "vo", "sync", "live"],
              manuscript.content_types())
        kinds = sorted({cue["kind"] for cue in cues})
        check("三种段落都认", kinds == ["live", "sync", "vo"], kinds)
        check("署名不上屏", all("张三" not in cue["text"] for cue in cues),
              [cue["text"] for cue in cues])
        check("标签已剥掉",
              all(not cue["text"].startswith("【") for cue in cues), cues[:2])
        synced = [cue for cue in cues if cue["kind"] == "sync"]
        check("同期声拆出说话人",
              bool(synced) and "李四" in synced[0]["speaker"], synced)
        check("每句不超上限", all(len(cue["text"]) <= 12 for cue in cues),
              [len(cue["text"]) for cue in cues])
        forbidden = set(segmentation.NO_LINE_START)
        check("行首不禁则",
              all(not cue["text"] or cue["text"][0] not in forbidden for cue in cues),
              [cue["text"] for cue in cues])
        summary = api_mod.DocSummary.from_item(item)
        check("列表项能摘要", summary.id == 10231 and summary.reporter == "张三",
              summary)
        check("同篇同 etag 视为最新",
              api_mod.same_version({"id": 1, "ver": 2, "etag": "a"},
                                   {"id": 1, "ver": 3, "etag": "a"}))
        check("ver 变了就不是最新",
              not api_mod.same_version({"id": 1, "ver": 2}, {"id": 1, "ver": 3}))
        check("不同稿件不算最新",
              not api_mod.same_version({"id": 1, "ver": 2}, {"id": 2, "ver": 2}))
        check("段落 diff",
              api_mod.diff_paragraphs({"1": "a", "2": "b"},
                                      {"1": "a", "2": "c", "3": "d"})
              == (["3"], ["2"], []),
              api_mod.diff_paragraphs({"1": "a", "2": "b"},
                                      {"1": "a", "2": "c", "3": "d"}))

        calls.clear()
        client.docs("2026-12-02", status="", platform="standard", reporter=12, tag=7,
                    updated_since="2026-12-02 00:00:00", include_deleted=True)
        first = calls[0][0]
        check("列表支持 v1.5 过滤参数",
              "platform=standard" in first and "reporter=12" in first
              and "tag=7" in first and "include_deleted=1" in first
              and "updated_since=" in first, first)
        check("“全部”不传 status", "status=" not in first, first)

        calls.clear()
        rundowns = client.rundowns("2026-12-02", date_to="2026-12-03", col="时政",
                                   status=1, kw="新闻")
        check("串联单列表可读",
              len(rundowns) == 1 and rundowns[0].get("id") == 88, rundowns)
        check("串联单列表参数",
              "rdate_from=2026-12-02" in calls[0][0]
              and "rdate_to=2026-12-03" in calls[0][0]
              and "col=" in calls[0][0] and "kw=" in calls[0][0], calls[0][0])
        rundown = client.rundown(88)
        check("串联单详情带 doc_id",
              rundown.get("id") == 88
              and (rundown.get("items") or [{}])[0].get("doc_id") == 10231, rundown)
        check("栏目字典",
              client.rundown_cols() == [{"id": 3, "name": "时政", "sortno": 10}],
              client.rundown_cols())
        calls.clear()
        tags = client.tags(3)
        check("标签字典可按 kind 过滤",
              tags == [{"id": 7, "name": "专栏A", "kind": 3}]
              and "kind=3" in calls[-1][0], (tags, calls[-1][0]))

        summary = api_mod.DocSummary.from_item(item)
        check("摘要带 v1.5 字段",
              summary.platform == "标准" and summary.platform_code == "standard"
              and summary.tags == ("民生",) and summary.review_stage == "终审"
              and summary.review_outdated, summary)
        check("平台/标签/审核文本",
              api_mod.platform_label(item) == "标准"
              and api_mod.tag_label(item) == "民生"
              and "待复审" in api_mod.review_note(item),
              (api_mod.platform_label(item), api_mod.tag_label(item),
               api_mod.review_note(item)))

        def failing(url, headers, timeout):
            return 401, json.dumps({"ok": False, "error": {"code": "unauthorized",
                                                           "message": "bad token"}})

        try:
            api_mod.Client(base="http://x/api", token="oa_bad", transport=failing).docs("2026-12-02")
            check("401 会报错", False)
        except api_mod.ApiError as error:
            check("401 会报错", error.code == "unauthorized" and error.status == 401,
                  (error.code, error.status))

        attempts = []

        def flaky(url, headers, timeout):
            attempts.append(url)
            return 500, "{}"

        try:
            api_mod.Client(base="http://x/api", token="oa_x", transport=flaky).docs("2026-12-02")
        except api_mod.ApiError:
            pass
        check("5xx 只重试一次", len(attempts) == 2, len(attempts))

        def forbidden(url, headers, timeout):
            return 403, json.dumps({"ok": False, "error": {
                "code": "forbidden", "message": "token 缺少所需 scope：rundowns.read"}})

        try:
            api_mod.Client(base="http://x/api", token="oa_x",
                           transport=forbidden).rundowns()
            check("403 会报错", False)
        except api_mod.ApiError as error:
            check("403 带 scope 提示",
                  error.code == "forbidden" and error.status == 403
                  and "rundowns.read" in error.message, (error.code, error.message))

        def gone(url, headers, timeout):
            return 404, json.dumps({"ok": False, "error": {
                "code": "not_found", "message": "资源不存在或不可见"}})

        try:
            api_mod.Client(base="http://x/api", token="oa_x", transport=gone).content(1)
            check("404 会报错", False)
        except api_mod.ApiError as error:
            check("404 提示不可见或回收站",
                  error.code == "not_found" and "不可见" in error.message
                  and "回收站" in error.message, error.message)
    finally:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)


def test_settings():
    print("本机配置")
    import tempfile
    from titlefx_timing import settings

    folder = tempfile.mkdtemp(prefix="titlefx-ui-")
    path = os.path.join(folder, "ui.json")
    settings.save({"kinds": ["vo"], "lead_only": True}, path)
    loaded = settings.load(path)
    check("配置可读回",
          loaded.get("kinds") == ["vo"] and loaded.get("lead_only") is True, loaded)
    settings.save({"kinds": ["vo", "sync"]}, path)
    merged = settings.load(path)
    check("配置是合并写",
          merged.get("kinds") == ["vo", "sync"] and merged.get("lead_only") is True,
          merged)
    import shutil
    shutil.rmtree(folder, ignore_errors=True)


def test_manuscript_dialog():
    print("拉取对话框")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.manuscriptdlg import ManuscriptDialog

    application = QApplication.instance() or QApplication([])

    seen_status: list = []

    class FakeClient:
        def docs(self, day, status=1, page_size=100):
            seen_status.append(status)
            return [{"id": 7, "title": "【新媒用稿】测试稿件", "ver": 3, "status": 1,
                     "updated_at": "2026-12-03 09:00:00",
                     "platform": {"code": "standard", "name": "标准",
                                  "doctype_label": "标准稿件"},
                     "tags": [{"id": 2, "name": "民生", "kind": 2}],
                     "review_stage": "终审", "review_outdated": True,
                     "reporter": {"name": "张三"}}]

        def content(self, doc_id):
            return {"id": 7, "title": "【新媒用稿】测试稿件", "ver": 3,
                    "etag": "abc",
                    "platform": {"code": "standard", "name": "标准",
                                 "doctype_label": "标准稿件"},
                    "paragraphs": [
                        {"index": 1, "text": "【新媒用稿】", "kind": "normal",
                         "role": "body", "marker": ""},
                        {"index": 2, "text": "测试稿件", "kind": "normal",
                         "role": "body", "marker": ""},
                        {"index": 3, "text": "今天上午县里召开冬季安全生产工作会议",
                         "kind": "normal", "role": "lead", "marker": "【导语】"},
                        {"index": 4, "text": "【同期声】某村村民 李四：道路修好以后出行方便多了",
                         "kind": "sync", "role": "sync", "marker": "【同期声】"},
                        {"index": 5, "text": "记者/张三", "kind": "normal",
                         "role": "signature", "marker": ""},
                    ]}

    dialog = ManuscriptDialog(None, FakeClient(), None, 12, False, False)
    dialog.show()
    application.processEvents()
    check("对话框列出稿件", dialog._top.rowCount() == 1, dialog._top.rowCount())
    check("自动选中并预览", "生成" in dialog.preview.toPlainText(),
          dialog.preview.toPlainText()[:40])
    check("纯标签与标题不生成",
          all(cue["text"] not in ("【新媒用稿】", "测试稿件") for cue in dialog.cues),
          [cue["text"] for cue in dialog.cues])
    check("同期声拆出说话人",
          any("李四" in (cue.get("speaker") or "") for cue in dialog.cues), dialog.cues)
    check("元数据记下 ver/etag",
          dialog.meta.get("ver") == 3 and dialog.meta.get("etag") == "abc", dialog.meta)
    preview = dialog.preview.toPlainText()
    check("预览带平台与标签", "平台：标准" in preview and "标签：民生" in preview, preview[:200])
    check("预览提示改稿待复审", "通过后改稿，待复审" in preview, preview[:200])
    check("列表标注改稿待复审", "待复审" in dialog._top.item(0, 3).text(),
          dialog._top.item(0, 3).text())
    check("列表提示带标签信息",
          "标签：民生" in dialog._top.item(0, 0).toolTip(),
          dialog._top.item(0, 0).toolTip())
    dialog.status_box.setCurrentIndex(dialog.status_box.findData(""))
    dialog.refresh()
    check("“全部”不把 status 固定成 1", seen_status[-1] == "", seen_status[-1])
    dialog._accept()
    check("导入返回 cue", bool(dialog.cues) and dialog.mode == "append",
          (len(dialog.cues), dialog.mode))
    dialog.close()
    locked = ManuscriptDialog(None, FakeClient(), None, 12, True, True)
    check("已发布时禁用替换",
          not locked.mode_box.model().item(1).isEnabled(), "replace")
    check("已发布时禁用增量",
          not locked.mode_box.model().item(2).isEnabled(), "update")
    locked.close()

    same = ManuscriptDialog(None, FakeClient(), None, 12, True, False,
                            {"id": 7, "ver": 3, "etag": "abc"})
    check("同一版本标记已是最新", same.same_as_current, same.meta)
    check("列表标注已是最新", "已是最新" in same._top.item(0, 3).text(),
          same._top.item(0, 3).text())
    check("同篇默认选增量更新",
          same.mode_box.currentData() == "update", same.mode_box.currentData())
    same.content_boxes[1][1].setChecked(False)
    check("过滤类型后不能增量",
          not same.mode_box.model().item(2).isEnabled(), "update")
    for index in (0, 1, 3):
        same.content_boxes[index][1].setChecked(False)
    check("只留同期声",
          bool(same.cues) and all(cue["kind"] == "sync" for cue in same.cues),
          [cue["kind"] for cue in same.cues])
    for _kind, box in same.content_boxes:
        box.setChecked(True)
    check("恢复全部类型后可增量",
          same.mode_box.model().item(2).isEnabled(), "update")

    from titlefx_timing import settings
    original_config = settings.CONFIG
    settings.CONFIG = os.path.join(os.path.dirname(original_config), "_test_ui.json")
    try:
        remember = ManuscriptDialog(None, FakeClient(), None, 12)
        remember.content_boxes[1][1].setChecked(False)
        saved = settings.load()
        check("勾选被记住",
              saved.get("contents") == ["lead", "sync", "live"], saved)
        remember.close()
    finally:
        settings.CONFIG = original_config
        try:
            os.unlink(os.path.join(os.path.dirname(original_config), "_test_ui.json"))
        except OSError:
            pass
    same.close()
    application.processEvents()


def test_incremental_update():
    print("增量更新")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    import types
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.cues = [
        docmod.Cue(start=10, end=15, text="A1"),
        docmod.Cue(start=16, end=25, text="A2"),
        docmod.Cue(start=30, end=40, text="B"),
    ]
    window.document.api = {
        "id": 7, "ver": 3, "etag": "e1",
        "paragraphs": {"1": "A", "2": "B"},
        "index_map": {"1": [0, 1], "2": [2]},
    }
    fake = types.SimpleNamespace(
        paragraph_texts={"1": "A", "2": "B 改", "3": "C"},
        cues=[{"index": 1, "kind": "vo", "speaker": "", "text": "A1"},
              {"index": 1, "kind": "vo", "speaker": "", "text": "A2"},
              {"index": 2, "kind": "vo", "speaker": "", "text": "B 改"},
              {"index": 3, "kind": "vo", "speaker": "", "text": "C"}],
        meta={"id": 7, "ver": 4, "etag": "e2"})
    window._apply_incremental(fake)
    cues = window.document.cues
    check("段落变化后 cue 数跟着变", len(cues) == 4, len(cues))
    check("未变段落保留时间",
          cues[0].start == 10 and cues[1].start == 16 and cues[1].end == 25,
          [(cue.start, cue.end) for cue in cues])
    check("改动但长度相同保留时间", cues[2].start == 30 and cues[2].end == 40,
          (cues[2].start, cues[2].end))
    check("新增段落时间为 0", cues[3].start == 0 and cues[3].end == 0,
          (cues[3].start, cues[3].end))
    check("段落映射重建",
          window.document.api.get("index_map") == {"1": [0, 1], "2": [2], "3": [3]},
          window.document.api.get("index_map"))
    check("元数据升版", window.document.api.get("ver") == 4, window.document.api)
    check("cue 内容类型可存",
          docmod.Cue(text="x", content="lead").to_json().get("content") == "lead"
          and docmod.Cue.from_json(
              docmod.Cue(text="x", content="lead").to_json()).content == "lead",
          docmod.Cue(text="x", content="lead").to_json())
    check("cue 段落号可存",
          docmod.Cue(text="x", paragraph=5).to_json().get("paragraph") == 5
          and docmod.Cue.from_json(
              docmod.Cue(text="x", paragraph=5).to_json()).paragraph == 5,
          docmod.Cue(text="x", paragraph=5).to_json())

    # 重断/整理会打乱 index_map；段落号还在就不能贴错句
    window.document.cues = [
        docmod.Cue(start=10, end=15, text="A1", paragraph=1),
        docmod.Cue(start=16, end=25, text="A2", paragraph=1),
        docmod.Cue(start=30, end=40, text="B", paragraph=2),
    ]
    window.document.api = {
        "id": 7, "ver": 5, "etag": "e2",
        "paragraphs": {"1": "A", "2": "B"},
        "index_map": {"1": [2], "2": [0, 1]},   # 故意错位
    }
    fake2 = types.SimpleNamespace(
        paragraph_texts={"1": "A", "2": "B 改", "3": "C"},
        cues=[{"index": 1, "kind": "vo", "speaker": "", "text": "A1"},
              {"index": 1, "kind": "vo", "speaker": "", "text": "A2"},
              {"index": 2, "kind": "vo", "speaker": "", "text": "B 改"},
              {"index": 3, "kind": "vo", "speaker": "", "text": "C"}],
        meta={"id": 7, "ver": 6, "etag": "e3"})
    window._apply_incremental(fake2)
    cues = window.document.cues
    check("段落号优先于错位的 index_map",
          [cue.text for cue in cues] == ["A1", "A2", "B 改", "C"], [cue.text for cue in cues])
    check("段落号分组保留时间",
          cues[0].start == 10 and cues[1].start == 16 and cues[2].start == 30,
          [(cue.start, cue.end) for cue in cues])
    window.dirty = False
    window.close()
    application.processEvents()


def test_tidy_runs():
    print("整理短句按类型分组")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document.cues = [
        docmod.Cue(start=0, end=10, text="嗯", kind="vo"),
        docmod.Cue(start=10, end=20, text="对", kind="sync", speaker="张三"),
    ]
    window.tidy_cues()
    check("导语和同期声不并句",
          len(window.document.cues) == 2
          and [cue.kind for cue in window.document.cues] == ["vo", "sync"],
          [(cue.text, cue.kind) for cue in window.document.cues])
    window.document.cues = [
        docmod.Cue(start=0, end=10, text="嗯", kind="vo"),
        docmod.Cue(start=10, end=20, text="好", kind="vo"),
    ]
    window.tidy_cues()
    check("同类型短句还能合",
          len(window.document.cues) == 1 and window.document.cues[0].start == 0
          and window.document.cues[0].end == 20,
          [(cue.text, cue.start, cue.end) for cue in window.document.cues])
    window.dirty = False
    window.close()
    application.processEvents()


def test_protocol():
    print("控制协议")
    import base64
    import json
    import socket
    import tempfile
    import threading

    from titlefx_timing.kino import Kino, KinoError

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    path = tempfile.mktemp(suffix=".sock")
    ready = threading.Event()
    seen = []

    def serve():
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(1)
        ready.set()
        conn, _ = server.accept()
        handle = conn.makefile("rwb")
        while True:
            line = handle.readline()
            if not line:
                break
            message = json.loads(line.decode("utf-8"))
            seen.append(message)
            command = message.get("command")
            if message.get("op") == "hello":
                reply = {"op": "hello", "protocol": 1, "app": "Kinoklip",
                         "version": "test", "name": "示例工程"}
            elif command == "version":
                reply = {"op": "result", "id": message["id"], "ok": True,
                         "data": {"name": "Kinoklip", "version": "9.9"}}
            elif command == "session.info":
                reply = {"op": "result", "id": message["id"], "ok": True,
                         "data": {"mode": "live", "name": "示例工程"}}
            elif command == "project.info":
                reply = {"op": "result", "id": message["id"], "ok": True,
                         "data": {"fps": 25.0, "name": "示例工程"}}
            elif command == "frame.view":
                reply = {"op": "result", "id": message["id"], "ok": True,
                         "data": {"frame": message["arguments"].get("at"), "width": 640},
                         "image": base64.b64encode(png).decode("ascii")}
            else:
                reply = {"op": "result", "id": message["id"], "ok": False,
                         "errorCode": "unknown_clip", "error": "没有这个剪辑"}
            handle.write((json.dumps(reply) + "\n").encode("utf-8"))
            handle.flush()
        conn.close()
        server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    ready.wait(2.0)
    kino = Kino(path)
    ok, message = kino.connect()
    check("握手", ok and "示例工程" in message, message)
    check("protocol 字段", kino.hello.get("protocol") == 1, kino.hello)
    check("版本号", kino.version().get("version") == "9.9", kino.version())
    check("会话模式", kino.session_info().get("mode") == "live", kino.session_info())
    info = kino.project_info()
    check("读工程信息", info.get("fps") == 25.0, info)
    data, image = kino.frame(10, 320)
    check("取帧带回图片", image == png and data.get("frame") == 10,
          (data, len(image or b"")))
    try:
        kino.call("clip.delete", clip=["1"])
        check("错误要抛异常", False, "没有抛")
    except KinoError as error:
        check("错误要抛异常", error.code == "unknown_clip", error.code)
    kino.close()
    check("请求是行式 JSON", all(isinstance(item, dict) for item in seen) and len(seen) >= 6,
          len(seen))
    if os.path.exists(path):
        os.unlink(path)


def test_rundown_model():
    print("节目单：段落与派生条目")
    document = docmod.Document(fps=25.0)
    document.cues = [docmod.Cue(uid=1, start=0, end=50, text="甲"),
                     docmod.Cue(uid=2, start=50, end=100, text="乙")]
    segments = rundown.effective_segments(document)
    check("无段落时隐式全片", len(segments) == 1 and segments[0].start == 0
          and segments[0].end == 100, segments)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "doc.json")
        document.save(path)
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        check("无段落不写 segments", "segments" not in data, data)
        document.segments = [docmod.Segment(id=1, name="A", start=0, end=50),
                             docmod.Segment(id=2, name="B", start=50, end=100)]
        document.save(path)
        loaded = docmod.Document.load(path)
        check("段落往返", len(loaded.segments) == 2 and loaded.segments[1].name == "B",
              [segment.name for segment in loaded.segments])
        check("跨段按起点归段", rundown.segment_id_at(loaded, 49) == 1
              and rundown.segment_id_at(loaded, 50) == 2,
              (rundown.segment_id_at(loaded, 49), rundown.segment_id_at(loaded, 50)))
        check("下一段 id", rundown.next_segment_id(loaded) == 3, rundown.next_segment_id(loaded))
        loaded.segments.append(docmod.Segment(id=3, name="C", start=80, end=120))
        check("段重叠可检出", len(rundown.overlapping_segments(loaded)) == 1,
              rundown.overlapping_segments(loaded))
        loaded.segments.append(docmod.Segment(id=4, name="D", start=10, end=20))
        check("嵌套重叠可检出", len(rundown.overlapping_segments(loaded)) == 2,
              rundown.overlapping_segments(loaded))
        check("空段可检出", any(issue.reason == "empty" for issue in rundown.segment_issues(
            docmod.Document(segments=[docmod.Segment(id=1, start=10, end=10)]))))
    document.segments = []
    document.cards = [docmod.Card(id=1, kind="static", start=80, end=120, template="lower_third")]
    check("隐式段覆盖卡片", rundown.effective_segments(document)[0].end == 120,
          rundown.effective_segments(document)[0])
    merged = rundown.items(document)
    check("连续同段同内容对白合并", len([item for item in merged if item.kind == "cue_run"]) == 1
          and len(merged[0].refs) == 2, merged)
    overlap = docmod.Document(fps=25.0)
    overlap.cues = [docmod.Cue(uid=1, start=0, end=50, text="甲"),
                    docmod.Cue(uid=2, start=40, end=90, text="乙")]
    overlap_items = rundown.items(overlap)
    check("重叠对白不合并", [(item.kind, tuple(item.refs)) for item in overlap_items]
          == [("cue_run", (1,)), ("cue_run", (2,))],
          [(item.kind, tuple(item.refs)) for item in overlap_items])
    overlap_issues = rundown.preflight(overlap)
    check("重叠对白报同车道错误", any(
        issue.level == "error" and issue.reason == "same_lane"
        and {tuple(issue.first.refs), tuple(issue.second.refs)} == {(1,), (2,)}
        for issue in overlap_issues), overlap_issues)
    pending = docmod.Document(fps=25.0)
    pending.cues = [docmod.Cue(uid=1, start=10, end=10, text="")]
    pending_items = rundown.items(pending)
    check("0 帧空句进入节目单",
          len(pending_items) == 1 and pending_items[0].placeholder
          and not rundown.preflight(pending), pending_items)
    card = docmod.Card(id=2, kind="scroll", start=30, end=40)
    document.cards.append(card)
    check("滚动卡推导全屏", rundown.lane_of(card) == "fullscreen"
          and rundown.priority_of(card) == 80, (rundown.lane_of(card), rundown.priority_of(card)))
    card.lane_class = "overlay"
    card.priority = 12
    check("卡片车道可覆盖", rundown.lane_of(card) == "overlay"
          and rundown.priority_of(card) == 12, (rundown.lane_of(card), rundown.priority_of(card)))


def test_rundown_blocks():
    print("节目单：块切分")
    document = make_doc("block", 25)
    groups = rundown.block_groups(document, document.cues)
    check("25 句切成 20+5", [len(group) for group in groups] == [20, 5],
          [len(group) for group in groups])
    document.segments = [docmod.Segment(id=1, name="A", start=0, end=50),
                         docmod.Segment(id=2, name="B", start=50, end=2000)]
    groups = rundown.block_groups(document, document.cues)
    check("段落边界切块", len(groups) >= 2 and groups[0][-1].start < 50,
          [[cue.start for cue in group] for group in groups])
    document.segments = []
    for cue in document.cues:
        cue.style = "variety"
    document.cues[5].style = "other"
    groups = rundown.block_groups(document, document.cues)
    check("样式变化切块", len(groups) == 3 and len(groups[0]) == 5,
          [len(group) for group in groups])
    for cue in document.cues:
        cue.style = "variety"
    document.cues[3].content = "vo"
    groups = rundown.block_groups(document, document.cues)
    check("内容类型变化切块", len(groups) == 4 and len(groups[0]) == 3,
          [len(group) for group in groups])
    check("块数不超过句数", sum(len(group) for group in groups) == len(document.cues), groups)


def test_rundown_conflicts():
    print("节目单：冲突预检")
    document = docmod.Document(fps=25.0, style="variety")
    document.cues = [docmod.Cue(uid=1, start=0, end=100, text="字幕")]
    overlay = docmod.Card(id=1, kind="static", start=20, end=40, template="lower_third")
    second = docmod.Card(id=2, kind="static", start=30, end=50, template="lower_third")
    full = docmod.Card(id=3, kind="scroll", start=10, end=30, template="credits")
    aux = docmod.Card(id=4, kind="static", start=60, end=70, template="lower_third",
                      lane_class="aux")
    document.cards = [overlay, second, full, aux]
    check("字幕+人名条不冲突", not [issue for issue in rundown.preflight(document)
                                   if {issue.first.lane_class, issue.second.lane_class}
                                   == {"subtitle", "overlay"}])
    issues = rundown.preflight(document)
    check("同车道重叠报 error", any(issue.level == "error" and issue.reason == "same_lane"
                                     and {tuple(issue.first.refs), tuple(issue.second.refs)}
                                     == {(1,), (2,)} for issue in issues), issues)
    check("全屏盖字幕报 warning", any(issue.level == "warning" and issue.reason == "covers"
                                      and {issue.first.lane_class, issue.second.lane_class}
                                      == {"subtitle", "fullscreen"} for issue in issues), issues)
    check("辅助层报 warning", any(issue.level == "warning" and issue.reason == "aux"
                                  for issue in issues), issues)
    full.conflict = "stack"
    check("显式 stack 放行跨层", not any(issue.reason == "covers" for issue in rundown.preflight(document)),
          rundown.preflight(document))
    full.conflict = "error"
    check("显式 error 阻止", any(issue.level == "error" and issue.reason == "explicit_error"
                                 for issue in rundown.preflight(document)), rundown.preflight(document))
    full.conflict = "replace"
    check("显式 replace 不再重复提示覆盖", not any(issue.reason == "covers"
                                                   for issue in rundown.preflight(document)),
          rundown.preflight(document))
    full.conflict = "stack"
    aux.start, aux.end, aux.conflict = 10, 30, "error"
    check("显式 error 优先于 stack", any(issue.level == "error" and issue.reason == "explicit_error"
                                         for issue in rundown.preflight(document)),
          rundown.preflight(document))
    full.conflict = ""
    overlay.lane_class = "fullscreen"
    overlay.conflict = "stack"
    check("同车道即使 stack 也报错", any(issue.level == "error" and issue.reason == "same_lane"
                                           for issue in rundown.preflight(document)),
          rundown.preflight(document))


def test_rundown_scope():
    print("节目单：发布范围过滤")
    document = docmod.Document(fps=25.0)
    document.cues = [docmod.Cue(uid=1, start=0, end=50, text="甲"),
                     docmod.Cue(uid=2, start=40, end=90, text="乙")]
    document.cards = [
        docmod.Card(id=1, kind="static", start=10, end=30, template="lower_third"),
        docmod.Card(id=2, kind="static", start=20, end=40, template="lower_third"),
        docmod.Card(id=3, kind="scroll", start=30, end=45, template="credits")]

    def has(issues, level, reason, kinds):
        return any(issue.level == level and issue.reason == reason
                   and {issue.first.kind, issue.second.kind} == set(kinds)
                   for issue in issues)

    every = rundown.preflight(document)
    check("全范围报字幕重叠", has(every, "error", "same_lane", ("cue_run", "cue_run")), every)
    check("全范围报卡片重叠", has(every, "error", "same_lane", ("card", "card")), every)

    cards = rundown.preflight(document, scope="card")
    check("发图文不报字幕重叠", not has(cards, "error", "same_lane",
                                        ("cue_run", "cue_run")), cards)
    check("发图文仍报卡片重叠", has(cards, "error", "same_lane", ("card", "card")), cards)
    check("发图文保留跨层提示", has(cards, "warning", "covers", ("card", "cue_run")), cards)

    subtitles = rundown.preflight(document, scope="subtitle")
    check("发字幕不报卡片重叠", not has(subtitles, "error", "same_lane",
                                        ("card", "card")), subtitles)
    check("发字幕仍报字幕重叠", has(subtitles, "error", "same_lane",
                                    ("cue_run", "cue_run")), subtitles)
    check("发字幕保留跨层提示", has(subtitles, "warning", "covers",
                                    ("card", "cue_run")), subtitles)

    nameplates = rundown.preflight(document, scope="nameplate")
    check("人名条按字幕范围检查", has(nameplates, "error", "same_lane",
                                      ("cue_run", "cue_run"))
          and not has(nameplates, "error", "same_lane", ("card", "card")), nameplates)

    segmented = docmod.Document(fps=25.0)
    segmented.segments = [docmod.Segment(id=1, start=0, end=100),
                          docmod.Segment(id=2, start=100, end=200)]
    segmented.cues = [docmod.Cue(uid=1, start=10, end=50, text="一"),
                      docmod.Cue(uid=2, start=40, end=80, text="二"),
                      docmod.Cue(uid=3, start=110, end=150, text="三"),
                      docmod.Cue(uid=4, start=140, end=180, text="四")]
    pairs = {(tuple(issue.first.refs), tuple(issue.second.refs))
             for issue in rundown.preflight(segmented, segment_id=1)
             if issue.level == "error"}
    check("段落预检只报本段错误", pairs == {((1,), (2,))}, pairs)


def test_publish_segment():
    print("按段落发布")
    document = make_doc("block", 3)
    document.segments = [docmod.Segment(id=1, name="A", start=0, end=100),
                         docmod.Segment(id=2, name="B", start=100, end=200)]
    first, second, third = document.cues
    first_card = docmod.Card(id=1, kind="static", start=0, end=40,
                             template="lower_third", fields={"name": "甲"})
    second_card = docmod.Card(id=2, kind="static", start=120, end=160,
                              template="lower_third", fields={"name": "乙"})
    document.cards = [first_card, second_card]
    kino = FakeKino(tracks=("V1", "V2"))
    report = publish.publish(kino, document, "block", scope="all", segment=1)
    check("段落发布只发本段字幕",
          first.clip > 0 and second.clip > 0 and third.clip == 0,
          (first.clip, second.clip, third.clip))
    check("段落发布只发本段卡片",
          bool(first_card.clip_ids) and not second_card.clip_ids,
          (first_card.clip_ids, second_card.clip_ids))
    check("段落发布报告", report.blocks == 1 and report.cards == 1 and not report.errors,
          report.summary())
    check("段落发布提示全局项", any("按段落发布" in note for note in report.notes),
          report.notes)
    first_state = (first.clip, second.clip, list(first_card.clip_ids))
    report = publish.publish(kino, document, "block", scope="all", segment=2)
    check("第二段发布不影响第一段",
          (first.clip, second.clip, list(first_card.clip_ids)) == first_state
          and third.clip > 0 and bool(second_card.clip_ids),
          (first.clip, second.clip, first_card.clip_ids,
           third.clip, second_card.clip_ids))
    document.cues[0].block = 0
    try:
        publish.publish(kino, document, "block", scope="all", segment=2)
        check("段落发布拒绝形态不一致", False, "没有抛")
    except KinoError as error:
        check("段落发布拒绝形态不一致",
              error.code == "segment_publish_requires_full", error.code)
    try:
        publish.publish(kino, document, "block", scope="all", segment=2, force=True)
        check("段落发布拒绝整体重建", False, "没有抛")
    except KinoError as error:
        check("段落发布拒绝整体重建", error.code == "segment_publish_requires_full",
              error.code)


def test_rundown_dialog():
    print("节目单窗口")
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QAbstractItemView, QApplication, QDialog, QWidget
    except Exception as error:
        check("节目单 Qt 可用", False, error)
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing import rundowndlg
    from titlefx_timing.rundowndlg import RundownDialog

    document = docmod.Document(fps=25)
    document.segments = [docmod.Segment(id=1, name="导语", start=0, end=25),
                         docmod.Segment(id=2, name="正文", start=25, end=100)]
    document.cues = [docmod.Cue(uid=1, start=0, end=20, text="第一句"),
                     docmod.Cue(uid=2, start=20, end=24, text="第二句")]
    document.cards = [
        docmod.Card(id=1, kind="static", start=10, end=20, template="lower_third",
                    fields={"name": "张三"}, lane_class="overlay"),
        docmod.Card(id=2, kind="static", start=12, end=18, template="announcement",
                    fields={"title": "公告"}, lane_class="fullscreen"),
    ]

    class FakeMain(QWidget):
        def __init__(self):
            super().__init__()
            self.document = document
            self.kino = None

        def _now_frames(self):
            return 0

        def _compositions(self):
            return []

        def _snapshot(self):
            pass

        def _refresh_all(self):
            pass

        def _select_card(self, index):
            pass

        def select_rundown_object(self, kind, index, follow=False):
            self.selected = (kind, index, follow)

        def edit_card_from_rundown(self, index):
            self.edited = index

        def do_publish(self, rebuild=False, scope=None, segment=None):
            self.published = (rebuild, scope, segment)

    main = FakeMain()
    dialog = RundownDialog(main)
    check("节目单按段落分组", dialog.tree.topLevelItemCount() == 2,
          dialog.tree.topLevelItemCount())
    check("节目单派生条目", sum(dialog.tree.topLevelItem(i).childCount()
                               for i in range(dialog.tree.topLevelItemCount())) == 3,
          [dialog.tree.topLevelItem(i).childCount()
           for i in range(dialog.tree.topLevelItemCount())])
    check("节目单识别跨层覆盖", any(issue.level == "warning" for issue in dialog._issues),
          dialog._issues)
    dialog.filter_box.setCurrentIndex(1)
    visible = [row for i in range(dialog.tree.topLevelItemCount())
               for row in (dialog.tree.topLevelItem(i).child(j)
                           for j in range(dialog.tree.topLevelItem(i).childCount()))
               if not row.isHidden() and not dialog.tree.topLevelItem(i).isHidden()]
    check("只看冲突过滤", len(visible) == 3, len(visible))
    dialog.filter_box.setCurrentIndex(0)
    root = dialog.tree.topLevelItem(0)
    root.setExpanded(False)
    dialog.reload()
    check("折叠状态保留", not dialog.tree.topLevelItem(0).isExpanded(),
          dialog.tree.topLevelItem(0).isExpanded())
    dialog.tree.topLevelItem(0).setExpanded(True)
    document.segments[1].start = 20
    dialog.reload()
    check("段落重叠标出", len(dialog._segment_issues) == 1
          and dialog.tree.topLevelItem(1).foreground(0).color()
          == rundowndlg.status_color("error"), dialog._segment_issues)
    check("段落问题写进摘要", "段落问题" in dialog.summary.text(), dialog.summary.text())
    document.segments[1].start = 25
    dialog.reload()

    snaps = []
    main._snapshot = lambda: snaps.append(1)
    panel = rundowndlg.ConflictDialog(document, dialog._issues, document.fps, dialog,
                                      before_change=main._snapshot)
    check("冲突面板列出全部", panel.table.rowCount() == len(dialog._issues),
          panel.table.rowCount())
    check("冲突面板可切换处理对象", panel.target_box.count() == 2,
          panel.target_box.count())
    card_issue = next(issue for issue in panel.issues
                      if issue.first.kind == "card" and issue.second.kind == "card")
    panel.change_lane(card_issue.first, "aux")
    check("冲突面板换车道写回",
          document.card_by_id(int(card_issue.first.refs[0])).lane_class == "aux",
          document.card_by_id(int(card_issue.first.refs[0])).lane_class)
    document.card_by_id(int(card_issue.first.refs[0])).lane_class = "overlay"
    panel.deleteLater()

    panel = rundowndlg.ConflictDialog(document, rundown.preflight(document),
                                      document.fps, dialog, before_change=main._snapshot)
    warning = next(issue for issue in panel.issues
                   if issue.level == "warning" and issue.reason == "covers")
    panel.confirm_override(warning)
    check("冲突面板确认覆盖", any(card.conflict == "replace" for card in document.cards),
          [card.conflict for card in document.cards])
    for card in document.cards:
        card.conflict = ""
    panel.deleteLater()

    sup_doc = docmod.Document(fps=25)
    sup_doc.cues = [docmod.Cue(uid=1, start=12, end=28, text="字幕")]
    sup_doc.cards = [docmod.Card(id=9, kind="static", start=10, end=30,
                                 template="lower_third", lane_class="fullscreen")]
    panel = rundowndlg.ConflictDialog(sup_doc, rundown.preflight(sup_doc),
                                      sup_doc.fps, dialog, before_change=main._snapshot)
    warning = next(issue for issue in panel.issues if issue.reason == "covers")
    check("冲突面板可改为抑制", panel._suppress_target(warning) is not None)
    panel.suppress_override(warning)
    check("抑制写回高车道卡", sup_doc.card_by_id(9).conflict == "suppress",
          sup_doc.card_by_id(9).conflict)
    check("抑制后不再提示覆盖", not rundown.preflight(sup_doc),
          rundown.preflight(sup_doc))
    panel.deleteLater()

    partial_doc = docmod.Document(fps=25)
    partial_doc.cues = [docmod.Cue(uid=1, start=0, end=40, text="字幕")]
    partial_doc.cards = [docmod.Card(id=9, kind="static", start=10, end=30,
                                     template="lower_third", lane_class="fullscreen",
                                     conflict="suppress")]
    partial_issues = rundown.preflight(partial_doc)
    check("部分覆盖仍提示不能隐藏",
          any(issue.reason == "covers" for issue in partial_issues), partial_issues)
    panel = rundowndlg.ConflictDialog(partial_doc, partial_issues, partial_doc.fps,
                                      dialog, before_change=main._snapshot)
    warning = next(issue for issue in panel.issues if issue.reason == "covers")
    check("部分覆盖不能改为抑制", panel._suppress_target(warning) is None)
    panel.deleteLater()

    panel = rundowndlg.ConflictDialog(document, rundown.preflight(document),
                                      document.fps, dialog, before_change=main._snapshot)
    cue_run = next(issue.first for issue in panel.issues if issue.first.kind == "cue_run")
    panel.move_entry(cue_run, 5, 29)
    check("字幕段整体平移", (document.cues[0].start, document.cues[0].end,
                          document.cues[1].start, document.cues[1].end) == (5, 25, 25, 29),
          [(cue.start, cue.end) for cue in document.cues])
    panel.deleteLater()
    document.cues[0].start, document.cues[0].end = 0, 20
    document.cues[1].start, document.cues[1].end = 20, 24
    dialog.reload()

    panel = rundowndlg.ConflictDialog(document, rundown.preflight(document),
                                      document.fps, dialog, before_change=main._snapshot)
    target = next(issue.second for issue in panel.issues
                  if issue.second.kind == "card" and int(issue.second.refs[0]) == 2)
    panel.move_entry(target, 30, 40)
    check("冲突面板改时间写回", (document.card_by_id(2).start, document.card_by_id(2).end)
          == (30, 40), (document.card_by_id(2).start, document.card_by_id(2).end))
    check("冲突面板改动前先快照", len(snaps) >= 4, len(snaps))
    panel.deleteLater()
    document.cards[1].start, document.cards[1].end = 12, 18
    document.cards[1].lane_class = "fullscreen"
    dialog.reload()
    dialog.highlight("card", 1)
    dialog._selection_changed()
    check("节目单同步选中", getattr(main, "selected", None) == ("card", 1, False),
          getattr(main, "selected", None))
    root_text = dialog.tree.topLevelItem(0).text(0)
    check("段落行显示句/卡统计", "2 句" in root_text and "2 卡" in root_text, root_text)
    dialog.tree.setCurrentItem(dialog._items[("card", (1,))])
    check("选中条目启用改时间", dialog.time_button.isEnabled(),
          dialog.time_button.isEnabled())
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    check("选中段落禁用改时间", not dialog.time_button.isEnabled(),
          dialog.time_button.isEnabled())
    check("选中段落启用发布本段", dialog.publish_button.isEnabled(),
          dialog.publish_button.isEnabled())
    dialog.publish_segment()
    check("发布本段传入段落 id", getattr(main, "published", None) == (False, "all", 1),
          getattr(main, "published", None))

    snaps.clear()
    card_entry = dialog._entries[("card", (2,))]
    check("节目单改卡片时间", dialog.apply_time(card_entry, 30, 40)
          and (document.card_by_id(2).start, document.card_by_id(2).end) == (30, 40)
          and len(snaps) == 1,
          (document.card_by_id(2).start, document.card_by_id(2).end, snaps))
    cue_entry = dialog._entries[("cue_run", (1, 2))]
    check("节目单整体平移字幕段", dialog.apply_time(cue_entry, 5, 29)
          and (document.cues[0].start, document.cues[0].end,
               document.cues[1].start, document.cues[1].end) == (5, 25, 25, 29)
          and len(snaps) == 2,
          ([(cue.start, cue.end) for cue in document.cues], snaps))
    document.cues[0].start, document.cues[0].end = 0, 20
    document.cues[1].start, document.cues[1].end = 20, 24
    document.cards[1].start, document.cards[1].end = 12, 18
    dialog.reload()

    ripple_doc = docmod.Document(fps=25.0)
    ripple_doc.segments = [docmod.Segment(id=1, start=0, end=200)]
    ripple_doc.cues = [docmod.Cue(uid=1, start=0, end=20, text="一"),
                       docmod.Cue(uid=2, start=50, end=70, text="二"),
                       docmod.Cue(uid=3, start=90, end=110, text="三")]
    ripple_doc.cards = [docmod.Card(id=1, kind="static", start=30, end=40,
                                    template="lower_third")]
    first_item = next(item for item in rundown.items(ripple_doc)
                      if item.kind == "cue_run" and list(item.refs) == [1])
    moved = rundowndlg.move_entry_with_ripple(ripple_doc, first_item, 10, 30, ripple=True)
    check("顺延移动字幕", moved
          and (ripple_doc.cues[0].start, ripple_doc.cues[0].end) == (10, 30)
          and (ripple_doc.cues[1].start, ripple_doc.cues[1].end) == (60, 80)
          and (ripple_doc.cues[2].start, ripple_doc.cues[2].end) == (100, 120)
          and (ripple_doc.card_by_id(1).start, ripple_doc.card_by_id(1).end) == (40, 50),
          ([(cue.start, cue.end) for cue in ripple_doc.cues],
           (ripple_doc.card_by_id(1).start, ripple_doc.card_by_id(1).end)))
    check("顺延拒绝越界", not rundowndlg.move_entry_with_ripple(
        ripple_doc, first_item, 100, 120, ripple=True))
    main2 = FakeMain()
    main2.document = ripple_doc
    dialog2 = RundownDialog(main2)
    source = dialog2._items[("card", (1,))]
    dialog2._drop_entry(source, dialog2.tree.topLevelItem(0),
                        QAbstractItemView.DropIndicatorPosition.OnItem)
    check("拖拽到段落起点", (ripple_doc.card_by_id(1).start,
                            ripple_doc.card_by_id(1).end) == (0, 10),
          (ripple_doc.card_by_id(1).start, ripple_doc.card_by_id(1).end))
    dialog2.deleteLater()

    csv_rows = rundowndlg.rundown_csv_rows(document, rundown.items(document))
    check("节目单导出表头",
          csv_rows[0][:4] == ["segment_id", "segment_name", "segment_start", "segment_end"],
          csv_rows[0])
    imported = rundowndlg.segments_from_csv(
        [dict(zip(csv_rows[0], row)) for row in csv_rows[1:]])
    check("导出 CSV 可回读段落", len(imported) == 2 and imported[0].name == "导语",
          [(segment.name, segment.start, segment.end) for segment in imported])
    try:
        rundowndlg.segments_from_csv([
            {"segment_name": "A", "segment_start": "0", "segment_end": "10"},
            {"segment_name": "B", "segment_start": "5", "segment_end": "20"}])
        check("导入拒绝重叠段落", False, "没有抛")
    except ValueError as error:
        check("导入拒绝重叠段落", True, str(error))

    class FakeCardDialog:
        def __init__(self, *args, **kwargs):
            self.args = args
            class Spin:
                def setValue(self, value):
                    self.value = value
            self.end_spin = Spin()

        def exec(self):
            return QDialog.Accepted

        def result_values(self):
            return self.values()

        def values(self):
            return {"kind": "static", "start": 30, "end": 50,
                    "template": "lower_third", "fields": {"name": "李四"},
                    "track": "", "transition": {}, "cue": -1, "cue_uid": 0,
                    "positions": {}}

    original = __import__("titlefx_timing.rundowndlg", fromlist=["CardDialog"]).CardDialog
    __import__("titlefx_timing.rundowndlg", fromlist=["CardDialog"]).CardDialog = FakeCardDialog
    try:
        before = len(document.cards)
        dialog.insert_card("lower_third", "overlay", 4)
        check("节目单插入卡片", len(document.cards) == before + 1, len(document.cards))
        check("插入卡片写 overlay 车道", document.cards[-1].lane_class == "overlay",
              document.cards[-1].lane_class)
    finally:
        __import__("titlefx_timing.rundowndlg", fromlist=["CardDialog"]).CardDialog = original
    dialog.close()


def test_cards():
    print("定时图文卡")
    first = docmod.Card.from_json({"cue": 0, "cue_uid": 5})
    check("卡片绑定第 0 句不会丢", first.cue == 0 and first.cue_uid == 5,
          (first.cue, first.cue_uid))
    legacy = docmod.Card.from_json({"cue": 2})
    check("旧卡片绑定下标仍可读", legacy.cue == 2 and legacy.cue_uid == 0,
          (legacy.cue, legacy.cue_uid))
    binder = docmod.Document(fps=25)
    binder.cues = [docmod.Cue(text="甲"), docmod.Cue(text="乙")]
    binder.cards = [docmod.Card(id=1, cue=1)]
    binder.ensure_cue_uids()
    check("旧下标绑定迁移成 uid",
          binder.cards[0].cue_uid == binder.cues[1].uid
          and binder.cues[1].uid != 0, binder.cards[0].cue_uid)
    kino = FakeKino(tracks=("V1", "V2"))
    document = make_doc("block", 1)
    document.anchor = 10
    card = docmod.Card(id=1, kind="static", start=100, end=160,
                       template="lower_third",
                       fields={"name": "张三", "title": "记者"})
    document.cards = [card]
    report = publish.publish(kino, document)
    check("发布一张静态卡", report.cards == 1, report.summary())
    check("卡片记下剪辑", len(card.clip_ids) == 1, card.clip_ids)
    clip_id = card.clip_ids[0]
    adds = [item for item in kino.named("title.add")
            if int(item.get("at") or 0) == 110]
    check("卡片起点 = anchor + start", len(adds) == 1, adds)
    check("卡片时长", adds and int(adds[0].get("duration") or 0) == 60, adds)
    stack = [item["kind"] for item in kino.layers.get(clip_id, [])]
    check("卡片层序：底板在文字下", stack == ["shape", "text", "text"], stack)
    check("主文本是姓名", adds and adds[0].get("text") == "张三", adds)
    texts = [item.get("text") for item in kino.named("title.layer_add")
             if int(item.get("clip") or 0) == clip_id]
    check("第二层是职务", "记者" in texts, texts)
    check("自动图文轨不在画面轨", "V1" not in document.card_clips and
          all(card_id not in {item["id"] for item in kino.clips.get("V1", [])}
              for card_id in card.clip_ids), kino.clips)

    report = publish.publish(kino, document)
    check("没变化的卡跳过", report.cards == 0 and len(card.clip_ids) == 1,
          report.summary())
    first = card.clip_ids[0]
    check("跳过时不动剪辑", first not in {int(value) for value in kino.deleted})

    card.fields["title"] = ""
    report = publish.publish(kino, document)
    stack = [item["kind"] for item in kino.layers.get(card.clip_ids[0], [])]
    check("空字段不建层", report.cards == 1 and stack == ["shape", "text"], stack)

    credits = docmod.Card(id=2, kind="scroll", start=200, end=500,
                          template="credits",
                          fields={"credits": ["导演 张三 摄影 李四 剪辑 王五 音乐 赵六",
                                              "感谢收看"]})
    document.cards = [credits]
    report = publish.publish(kino, document)
    check("发布一张滚动卡", report.cards == 1 and len(credits.clip_ids) == 1,
          report.summary())
    scroll_id = credits.clip_ids[0]
    scroll_add = [item for item in kino.named("title.add")
                  if int(item.get("clip") or 0) == 0 and
                  int(item.get("at") or 0) == 210]
    scroll_text = (scroll_add[0].get("text") if scroll_add else "") or ""
    check("滚动文本按宽度折行", "\n" in scroll_text, scroll_text)
    check("滚动文本保留第二行", "感谢收看" in scroll_text, scroll_text)
    sets = [item.get("set") or [] for item in kino.named("title.layer_set")
            if int(item.get("clip") or 0) == scroll_id]
    check("滚动层打开 scroll", any("scroll=true" in items for items in sets), sets)
    scroll_adds = [item for item in kino.named("title.add")
                   if str(item.get("preset") or "") == "title_scroll"]
    check("滚动卡用宿主的 title_scroll 预设", bool(scroll_adds),
          [item.get("preset") for item in kino.named("title.add")])

    document.cards = []
    report = publish.publish(kino, document)
    check("删卡后清掉旧剪辑", not document.card_clips and
          scroll_id in {int(value) for value in kino.deleted}, kino.deleted)

    busy = docmod.Card(id=3, kind="static", start=600, end=660,
                       template="lower_third", track="V3",
                       fields={"name": "李四"})
    document.cards = [busy]
    kino.call("track.add", type="video")
    kino.clips["V3"] = [{"id": 77, "start": 600, "duration": 60}]
    report = publish.publish(kino, document)
    check("卡片轨被占时只报错不中断", report.errors and not busy.clip_ids,
          (report.errors, busy.clip_ids))
    check("占用错误码是 track_busy",
          any("track_busy" in error or "已有其他剪辑" in error
              for error in report.errors), report.errors)

    document.cards = []
    document.cues = [docmod.Cue(start=0, end=20, text="今日要闻", speaker="央视 李四")]
    bound = docmod.Card(id=5, kind="static", start=800, end=860,
                        template="lower_third", cue=0)
    document.cards = [bound]
    report = publish.publish(kino, document)
    texts = [item.get("text") for item in kino.named("title.layer_add")
             if int(item.get("clip") or 0) in bound.clip_ids]
    base = [item.get("text") for item in kino.named("title.add")
            if int(item.get("at") or 0) == 810]
    check("绑定台词后主文本取姓名", report.cards == 1 and base == ["李四"],
          (report.summary(), base))
    check("绑定台词后副文本取职务", "央视" in texts, texts)

    document.cards = []
    positioned = docmod.Card(id=6, kind="static", start=900, end=960,
                             template="lower_third",
                             fields={"name": "张三"},
                             positions={"name": {"x": 0.8, "y": 0.2}})
    document.cards = [positioned]
    report = publish.publish(kino, document)
    add = [item for item in kino.named("title.add")
           if int(item.get("at") or 0) == 910]
    sets = (add[0].get("set") if add else []) or []
    check("卡片位置覆盖生效", report.cards == 1 and "textPosX=0.8" in sets, sets)


def test_publish_scope():
    print("按类型发布")
    document = make_doc("block", 1)
    document.anchor = 0
    card = docmod.Card(id=1, kind="static", start=100, end=160,
                       template="lower_third",
                       fields={"name": "张三", "title": "记者"})
    document.cards = [card]
    kino = FakeKino(tracks=("V1", "V2"))
    report = publish.publish(kino, document, "block", scope="card")
    check("只发图文卡不动字幕",
          report.cards == 1 and document.cues[0].clip == 0 and bool(card.clip_ids),
          (report.cards, document.cues[0].clip, card.clip_ids))
    card_clips = list(card.clip_ids)
    report = publish.publish(kino, document, "block", scope="subtitle")
    check("只发字幕不动图文卡",
          document.cues[0].clip > 0 and card.clip_ids == card_clips
          and report.cards == 0,
          (document.cues[0].clip, card.clip_ids, report.cards))
    report = publish.publish(kino, document, "block", scope="all")
    check("全部发布仍按类型计数",
          report.cards == 0 and report.skipped >= 1,
          (report.cards, report.skipped))


def test_card_lanes():
    print("图文卡车道与优先级")
    document = docmod.Document(fps=25.0, mode="block", style="variety")
    overlay = docmod.Card(id=1, kind="static", start=0, end=40, template="lower_third",
                          fields={"name": "下"}, lane_class="overlay")
    full = docmod.Card(id=2, kind="static", start=0, end=40, template="lower_third",
                       fields={"name": "上"}, lane_class="fullscreen")
    document.cards = [full, overlay]
    kino = FakeKino(tracks=("V1", "V2"))
    publish.publish(kino, document, "block", scope="card")
    tracks = {item.get("text"): item.get("track") for item in kino.named("title.add")}
    check("全屏车道在叠加车道上方",
          int(tracks["上"][1:]) > int(tracks["下"][1:]), tracks)

    low = docmod.Card(id=1, kind="static", start=0, end=40, template="lower_third",
                      fields={"name": "低"}, lane_class="overlay", priority=10)
    high = docmod.Card(id=2, kind="static", start=0, end=40, template="lower_third",
                       fields={"name": "高"}, lane_class="overlay", priority=90)
    document.cards = [high, low]
    kino = FakeKino(tracks=("V1", "V2"))
    publish.publish(kino, document, "block", scope="card")
    tracks = {item.get("text"): item.get("track") for item in kino.named("title.add")}
    check("同车道高优先级在上",
          int(tracks["高"][1:]) > int(tracks["低"][1:]), tracks)


def test_lane_pools():
    print("车道到轨道池")
    document = docmod.Document(fps=25.0)
    check("默认车道槽位",
          rundown.lane_slots(document) == {"aux": 0, "overlay": 1, "fullscreen": 1},
          rundown.lane_slots(document))
    document.card_lanes = 3
    check("旧 card_lanes 推导全屏槽位",
          rundown.lane_slots(document)["fullscreen"] == 2,
          rundown.lane_slots(document))
    document.lane_slots = {"aux": 1, "overlay": 2, "fullscreen": 1}
    slots = rundown.lane_slots(document)
    check("显式车道槽位优先",
          slots == {"aux": 1, "overlay": 2, "fullscreen": 1}, slots)
    pools = rundown.lane_pool_tracks(["V2", "V3", "V4", "V5"], slots)
    check("连续轨切成车道池",
          pools == {"aux": ["V2"], "overlay": ["V3", "V4"], "fullscreen": ["V5"]},
          pools)
    low = docmod.Card(id=1, kind="static", start=0, end=40, template="lower_third",
                      lane_class="overlay", priority=10)
    high = docmod.Card(id=2, kind="static", start=0, end=40, template="lower_third",
                       lane_class="overlay", priority=90)
    full = docmod.Card(id=3, kind="static", start=0, end=40, template="lower_third",
                       lane_class="fullscreen")
    plan, notes = rundown.lane_track_plan([full, high, low],
                                          ["V2", "V3", "V4", "V5"], slots)
    tracks = {int(item["card"].id): item["track"] for item in plan}
    check("同车道高优先级在更高轨",
          int(tracks[2][1:]) > int(tracks[1][1:]) and tracks[3] == "V5",
          (tracks, notes))

    path = tempfile.mktemp(suffix=".json")
    try:
        document.path = path
        document.save()
        loaded = docmod.Document.load(path)
        check("车道槽位随文档保存", loaded.lane_slots == slots, loaded.lane_slots)
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_lane_slot_settings():
    print("图文车道槽位设置")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.ui import MainWindow

    window = MainWindow()
    check("槽位默认跟随车道数",
          (window.slot_aux_spin.value(), window.slot_overlay_spin.value(),
           window.slot_fullscreen_spin.value()) == (0, 1, 1)
          and window.document.lane_slots == {},
          (window.slot_aux_spin.value(), window.slot_overlay_spin.value(),
           window.slot_fullscreen_spin.value(), window.document.lane_slots))
    window.slot_overlay_spin.setValue(2)
    check("改槽位写入文档",
          window.document.lane_slots == {"aux": 0, "overlay": 2, "fullscreen": 1},
          window.document.lane_slots)
    check("槽位摘要显示总数", "共 3 个槽位" in window.slot_summary.text(),
          window.slot_summary.text())
    window.document.cards = [
        docmod.Card(id=1, kind="static", start=0, end=40,
                    template="lower_third", lane_class="overlay"),
        docmod.Card(id=2, kind="static", start=10, end=40,
                    template="lower_third", lane_class="overlay"),
        docmod.Card(id=3, kind="static", start=20, end=40,
                    template="lower_third", lane_class="overlay"),
    ]
    window._update_slot_summary()
    check("槽位摘要提示溢出",
          "溢出 1" in window.slot_summary.text()
          and theme.color("danger").name() in window.slot_summary.styleSheet(),
          (window.slot_summary.text(), window.slot_summary.styleSheet()))
    window._reset_slot_defaults()
    check("恢复默认清空显式槽位",
          window.document.lane_slots == {}
          and window.slot_overlay_spin.value() == 1,
          (window.document.lane_slots, window.slot_overlay_spin.value()))


def test_publish_summary():
    print("发布汇总")
    document = docmod.Document(fps=25.0)
    document.segments = [docmod.Segment(id=1, name="导语", start=0, end=100),
                         docmod.Segment(id=2, name="正文", start=100, end=200)]
    document.cues = [docmod.Cue(uid=1, start=10, end=20, text="已发布"),
                     docmod.Cue(uid=2, start=30, end=40, text="未发布"),
                     docmod.Cue(uid=3, start=210, end=220, text="段外")]
    document.cues[0].clip = 5
    document.cards = [
        docmod.Card(id=1, kind="static", start=10, end=30,
                    template="lower_third", lane_class="overlay"),
        docmod.Card(id=2, kind="static", start=20, end=40,
                    template="lower_third", lane_class="overlay"),
        docmod.Card(id=3, kind="static", start=150, end=160,
                    template="announcement", lane_class="fullscreen"),
    ]
    document.cards[0].clip_ids = [9]
    rows = rundown.segment_summary(document)
    check("段落汇总按段计数",
          len(rows) == 3 and rows[0]["cues"] == 2 and rows[0]["cards"] == 2
          and rows[1]["cards"] == 1 and rows[2]["cues"] == 1,
          rows)
    check("段落汇总发布状态",
          rows[0]["published"] == 2 and rows[0]["unpublished"] == 2
          and rows[2]["unpublished"] == 1, rows)
    lanes = {row["lane"]: row for row in rundown.lane_capacity(document)}
    check("车道容量峰值与溢出",
          lanes["overlay"]["peak"] == 2 and lanes["overlay"]["slots"] == 1
          and lanes["overlay"]["overflow"] == 1,
          lanes)
    check("未超槽位的车道正常",
          lanes["fullscreen"]["peak"] == 1 and lanes["fullscreen"]["overflow"] == 0
          and lanes["aux"]["peak"] == 0,
          lanes)


def test_suppress_v1():
    print("suppress 覆盖策略")
    document = docmod.Document(fps=25.0, mode="block", style="broadcast")
    document.cues = [docmod.Cue(uid=1, start=0, end=20, text="被盖"),
                     docmod.Cue(uid=2, start=25, end=45, text="保留")]
    document.cards = [docmod.Card(id=1, kind="static", start=0, end=20,
                                  template="lower_third", fields={"name": "公告"},
                                  lane_class="fullscreen", conflict="suppress")]
    kino = FakeKino(tracks=("V1", "V2"))
    publish.publish(kino, document, "block", scope="all")
    cue = document.cues[0]
    keys = [item for item in kino.named("keyframe.set")
            if int(item.get("clip") or 0) == cue.clip
            and int(item.get("layer") or 0) == cue.layer
            and item.get("param") == "layerOpacity"]
    check("被覆盖字幕全程透明",
          cue.clip > 0 and keys
          and not any(int(item.get("value") or 0) == 100 for item in keys),
          keys)
    check("被覆盖字幕记下状态", (cue.pub or {}).get("suppressed") is True, cue.pub)
    check("未覆盖字幕仍显示",
          any(int(item.get("value") or 0) == 100
              for item in kino.named("keyframe.set")
              if int(item.get("clip") or 0) == document.cues[1].clip
              and int(item.get("layer") or 0) == document.cues[1].layer
              and item.get("param") == "layerOpacity"))

    document = docmod.Document(fps=25.0, mode="block", style="broadcast")
    document.cards = [
        docmod.Card(id=1, kind="static", start=0, end=40, template="lower_third",
                    fields={"name": "低"}, lane_class="overlay"),
        docmod.Card(id=2, kind="static", start=0, end=40, template="lower_third",
                    fields={"name": "高"}, lane_class="fullscreen", conflict="suppress"),
    ]
    kino = FakeKino(tracks=("V1", "V2"))
    publish.publish(kino, document, "block", scope="card")
    texts = [item.get("text") for item in kino.named("title.add")]
    check("整卡覆盖时跳过低车道卡", "低" not in texts and "高" in texts, texts)
    check("被覆盖卡不保留剪辑", not document.card_by_id(1).clip_ids,
          document.card_by_id(1).clip_ids)


def test_coexist():
    print("字幕/人名条/图文卡同显")
    document = make_doc("block", 2)
    document.cues[0].kind, document.cues[0].speaker = "sync", "李四"
    document.nameplate = True
    card = docmod.Card(id=1, kind="static", start=0, end=80,
                       template="lower_third",
                       fields={"name": "张三", "title": "记者"})
    document.cards = [card]
    kino = FakeKino()
    report = publish.publish(kino, document, "block")
    tracks = [item.get("track") for item in kino.named("title.add")]
    check("三类对象同时发布", report.cards == 1 and report.nameplates == 1
          and not report.errors, (report.summary(), report.errors))
    check("字幕/人名条/卡片各占一条轨",
          tracks[-3:] == ["V2", "V3", "V4"], tracks)
    check("卡片没有落到人名条轨", card.clip_ids and
          all(int(value) not in {clip["id"] for clip in kino.clip_list("V3")}
              for value in card.clip_ids), (card.clip_ids, kino.clips))

    # 先有卡片、后加人名条：人名条要往上让，不能把卡片顶掉。
    later = make_doc("block", 1)
    later.cards = [docmod.Card(id=2, kind="static", start=0, end=80,
                              template="lower_third",
                              fields={"name": "张三"})]
    kino = FakeKino()
    publish.publish(kino, later, "block")
    card_track = later.card_clips and [
        track for track in kino.video_tracks()
        if any(clip["id"] in later.card_clips for clip in kino.clip_list(track))]
    later.cues[0].kind, later.cues[0].speaker = "sync", "李四"
    later.nameplate = True
    report = publish.publish(kino, later, "block")
    nameplate_adds = [item for item in kino.named("title.add")
                      if str(item.get("text") or "") == "李四"]
    check("后加人名条时卡片不被挤掉",
          report.nameplates == 1 and report.cards == 0 and card_track == ["V3"],
          (report.summary(), card_track))
    check("人名条让到卡片上面",
          bool(nameplate_adds) and nameplate_adds[-1]["track"] == "V4",
          [(item.get("track"), item.get("at")) for item in kino.named("title.add")])

    # 人名条与固定文本同显：固定文本要落在人名条上面，不能撞轨。
    original = docmod.load_style
    style = make_style()
    style["elements"].append({"id": "badge", "kind": "text", "role": "label",
                              "to": "frame", "dy": 0.3, "size": 24, "color": "#ffffff"})
    style["clips"].append({"id": "label", "name": "固定文本", "role": "label",
                           "elements": ["badge"], "bind": "fixed:直播中",
                           "copies": "none", "track": "above"})
    docmod.load_style = lambda style_id: style
    try:
        document = docmod.Document(fps=25.0, mode="block", style="broadcast")
        document.insert(0, 25, 60, "一")
        document.cues[0].kind, document.cues[0].speaker = "sync", "李四"
        document.nameplate = True
        kino = FakeKino()
        report = publish.publish(kino, document, "block")
        tracks = [item.get("track") for item in kino.named("title.add")]
        check("人名条与固定文本不抢轨",
              report.nameplates == 1 and report.statics == 1 and not report.errors,
              (report.summary(), report.errors))
        check("固定文本在人名条上面",
              [item for item in tracks if item not in ("V2",)] == ["V3", "V4"], tracks)
    finally:
        docmod.load_style = original


def test_card_pages():
    print("图文卡翻页")
    kino = FakeKino(tracks=("V1", "V2"))
    document = make_doc("block", 1)
    document.anchor = 0
    card = docmod.Card(id=1, kind="pages", start=100, end=400,
                       template="announcement",
                       fields={"pages": [
                           {"title": "停水通知",
                            "body": "因管网改造，今晚十点到明早六点停水，请提前储水。"},
                           {"title": "影响范围", "body": "东区、南区和工业园。"},
                           {"title": "恢复时间", "body": "明早六点，如有变化另行通知。"},
                       ]},
                       transition={"type": "push", "frames": 8})
    document.cards = [card]
    report = publish.publish(kino, document)
    check("发布翻页卡", report.cards == 1 and len(card.clip_ids) == 3,
          (report.summary(), card.clip_ids))
    adds = [item for item in kino.named("title.add")
            if int(item.get("at") or 0) in (100, 200, 300)
            and 0 < int(item.get("duration") or 0) <= 100]
    check("三页各一条剪辑", len(adds) == 3, [(item.get("at"), item.get("duration")) for item in adds])
    check("每页时长均分", [int(item.get("duration") or 0) for item in adds] == [100, 100, 100],
          adds)
    check("第一页标题", adds and adds[0].get("text") == "停水通知", adds)
    labels = [item.get("text") for item in kino.named("title.layer_add")
              if int(item.get("clip") or 0) in card.clip_ids]
    check("页码自动注入", "1 / 3" in labels and "3 / 3" in labels, labels)
    bodies = [item.get("text") or "" for item in kino.named("title.layer_add")
              if int(item.get("clip") or 0) == card.clip_ids[0]]
    check("正文按 wrap 折行", any("\n" in text for text in bodies), bodies)
    transitions = kino.named("transition.add")
    check("页间加了两条转场", len(transitions) == 2, transitions)
    check("转场在页头且类型正确",
          all(item.get("edge") == "head" and item.get("type") == "push"
              for item in transitions), transitions)
    check("转场时长不超过页长",
          all(int(item.get("duration") or 0) == 8 for item in transitions), transitions)

    clone = docmod.Card.from_json(card.to_json())
    check("转场参数往返", clone.transition == {"type": "push", "frames": 8},
          clone.transition)

    report = publish.publish(kino, document)
    check("翻页卡幂等跳过", report.cards == 0 and len(card.clip_ids) == 3,
          report.summary())

    old = list(card.clip_ids)
    card.fields["pages"] = card.fields["pages"][:2]
    report = publish.publish(kino, document)
    check("改页数后重建成两页", report.cards == 1 and len(card.clip_ids) == 2,
          (report.summary(), card.clip_ids))
    check("旧页剪辑被删", all(int(value) in {int(item) for item in kino.deleted}
                              for value in old), kino.deleted)

    kino.transition_error = "edit_refused"
    short = docmod.Card(id=2, kind="pages", start=500, end=600,
                        template="announcement",
                        fields={"pages": [{"title": "第一页"}, {"title": "第二页"}]})
    document.cards = [short]
    report = publish.publish(kino, document)
    check("转场失败不阻断翻页", report.cards == 1 and len(short.clip_ids) == 2,
          (report.summary(), short.clip_ids))
    check("转场失败有提示", any("转场" in note for note in report.notes), report.notes)


def test_slots_and_drivers():
    print("槽位与驱动")
    check("驱动缺省按卡片推断",
          template.infer_driver({"card": {"mode": "static"}}) == ["single"])
    check("驱动缺省按人名条推断",
          template.infer_driver({"usage": "nameplate"}) == ["merged"])
    check("驱动缺省按连续字幕",
          template.infer_driver({"usage": "subtitle"}) == ["sequence"])
    check("显式驱动保留顺序",
          template.infer_driver({"driver": ["merged", "sequence"]}) == ["merged", "sequence"])
    normalized = template.normalize({
        "usage": "card", "card": {"mode": "scroll"},
        "elements": [{"id": "a", "kind": "text"}],
    })
    check("归一化写入驱动与呈现",
          normalized.get("driver") == ["single"] and normalized.get("presentation") == "scroll",
          (normalized.get("driver"), normalized.get("presentation")))
    check("槽位字符串简写",
          template.slot_of({"slot": "cue.speaker.name"}) == {"source": "cue.speaker.name"})
    slot = template.slot_of({"slot": {"source": "field:name",
                                    "fallback": "cue.text", "prefix": "记者："}})
    check("槽位字典", slot.get("source") == "field:name"
          and slot.get("fallback") == "cue.text" and slot.get("prefix") == "记者：", slot)
    check("呈现方式显式优先",
          template.presentation_of({"presentation": "pages",
                                  "card": {"mode": "static"}}) == "pages")

    original = docmod.load_card_template
    card_template = {
        "id": "slotcard", "version": 2, "usage": "card",
        "card": {"mode": "static"},
        "elements": [
            {"id": "bg", "kind": "shape", "role": "plate", "to": "frame",
             "dx": 0, "dy": -0.3, "w": 800, "h": 120},
            {"id": "title", "kind": "text", "to": "frame", "dy": 0.1, "size": 30,
             "slot": {"source": "field:title", "fallback": "cue.text",
                      "prefix": "标题："}},
        ],
        "clips": [{"id": "card", "role": "card", "elements": ["bg", "title"],
                   "copies": "none"}],
    }
    docmod.load_card_template = lambda _template_id: card_template
    try:
        document = make_doc("block", 1)
        document.cues[0].text = "第一句"
        document.ensure_cue_uids()
        card = docmod.Card(id=1, kind="static", start=0, end=40,
                           template="slotcard", cue_uid=document.cues[0].uid,
                           fields={"title": "栏目标题"})
        document.cards = [card]
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, document)
        adds = kino.named("title.add")
        check("卡片槽位取字段并加前缀",
              bool(adds) and adds[-1].get("text") == "标题：栏目标题", adds)

        card.fields = {}
        card.sig = ""
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, document)
        adds = kino.named("title.add")
        check("卡片槽位回退到绑定句",
              bool(adds) and adds[-1].get("text") == "标题：第一句", adds)

        card_template["driver"] = ["sequence"]
        card.sig = ""
        kino = FakeKino(tracks=("V1", "V2"))
        report = publish.publish(kino, document)
        check("不支持单条的模板不硬发",
              report.cards == 0 and any("不支持单条图文" in note for note in report.notes),
              (report.cards, report.notes))
    finally:
        docmod.load_card_template = original

    original_style = docmod.load_style
    style = make_style(size=40)
    style["elements"].append({"id": "label", "kind": "text", "role": "label",
                              "to": "frame", "dy": 0.2, "size": 24,
                              "slot": {"source": "fixed:直播中"}})
    style["clips"].append({"id": "label1", "name": "角标", "role": "label",
                           "elements": ["label"], "copies": "per_cue", "track": "auto"})
    docmod.load_style = lambda _style_id: style
    try:
        document = make_doc("block", 1)
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, document)
        texts = [item.get("text") for item in kino.named("title.add")]
        texts += [item.get("text") for item in kino.named("title.layer_add")]
        check("额外文本层用槽位取字", "直播中" in texts, texts)

        block_style = make_style(size=40)
        block_style["elements"].append(
            {"id": "tag", "kind": "text", "role": "tag", "to": "sub",
             "dy": 0.1, "size": 18, "slot": {"source": "fixed:录播"}})
        block_style["clips"][0]["elements"].append("tag")
        docmod.load_style = lambda _style_id: block_style
        document = make_doc("block", 1)
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, document)
        texts = [item.get("text") for item in kino.named("title.layer_add")]
        check("字幕额外层用槽位取字", "录播" in texts, texts)

        block_style["elements"][0]["wrap"] = 4
        document = make_doc("block", 1)
        document.cues[0].text = "一二三四五六七八九十"
        kino = FakeKino(tracks=("V1", "V2"))
        publish.publish(kino, document)
        wraps = [str(item.get("text") or "") for item in kino.named("title.layer_add")]
        wraps = [text for text in wraps if "\n" in text]
        check("按每行字数折行",
              bool(wraps) and all(len(line) <= 4
                                  for text in wraps for line in text.splitlines()),
              wraps[:1])
        block_style["elements"][0].pop("wrap", None)
    finally:
        docmod.load_style = original_style


def test_card_ui():
    print("图文卡界面")
    try:
        from PySide6.QtWidgets import QApplication, QTableWidgetItem
    except Exception as error:
        check("Qt 可用", False, error)
        return
    application = QApplication.instance() or QApplication([])
    document = docmod.Document(fps=25)
    document.cues = [docmod.Cue(start=0, end=20, text="第一句", speaker="央视 李四")]
    dialog = cardui.CardDialog(document, template_id="lower_third")
    check("卡片模板可选", dialog.template_box.currentData() == "lower_third",
          dialog.template_box.currentData())
    check("静态卡字段齐全", {"name", "title"} <= set(dialog.field_widgets), dialog.field_widgets)
    dialog.field_widgets["name"].setText("李四")
    dialog.field_widgets["title"].setText("记者")
    dialog.start_spin.setValue(10)
    dialog.end_spin.setValue(80)
    values = dialog.values()
    check("静态卡取值", values["fields"].get("name") == "李四"
          and values["start"] == 10 and values["end"] == 80, values)
    preview = " ".join(str(element.get("text") or "")
                       for element in (dialog.canvas.draft or {}).get("elements") or [])
    check("画布预览跟随字段", "李四" in preview, preview)
    resolved = {element["id"]: element for element in dialog.canvas.elements()}
    check("预览模板已解析坐标", "x" in resolved.get("name", {})
          and resolved["name"]["x"] < 0.5, resolved.get("name"))
    before = resolved["name"]
    expected_x = float(before["x"]) + 0.1
    expected_y = float(before["y"]) + 0.05
    # 画布发的是相对锚点的 dx/dy，不是绝对坐标：拖 0.1 只能走 0.1，不能跳。
    dialog._canvas_moved("name", float(before["dx"]) + 0.1,
                         float(before["dy"]) + 0.05)
    stored = dialog.values()["positions"].get("name", {})
    check("拖动按相对位移换算成绝对坐标",
          abs(stored.get("x", 0) - expected_x) < 1e-6
          and abs(stored.get("y", 0) - expected_y) < 1e-6, stored)
    moved = {element["id"]: element for element in dialog.canvas.elements()}
    check("拖动后预览坐标更新",
          abs(float(moved["name"]["x"]) - expected_x) < 1e-6, moved["name"])
    check("卡片可绑定台词", dialog.cue_box.count() == 2
          and dialog.cue_box.itemData(1) == dialog.document.cues[0].uid,
          dialog.cue_box.count())
    dialog.cue_box.setCurrentIndex(1)
    dialog.field_widgets["name"].clear()
    dialog.field_widgets["title"].clear()
    dialog._update_preview()
    bound_preview = " ".join(str(element.get("text") or "")
                             for element in (dialog.canvas.draft or {}).get("elements") or [])
    check("预览解析 cue 绑定", "李四" in bound_preview and "央视" in bound_preview,
          bound_preview)
    check("取值带 cue 下标", dialog.values()["cue"] == 0
          and dialog.values()["cue_uid"] == dialog.document.cues[0].uid, dialog.values())
    dialog.close()

    card = docmod.Card(id=7, kind="pages", start=0, end=100, template="announcement",
                       fields={"pages": [{"title": "A"}, {"title": "B"}]})
    pages = cardui.CardDialog(document, card=card)
    check("翻页表读出现有页", pages.pages_table.rowCount() == 2,
          pages.pages_table.rowCount())
    pages.pages_table.insertRow(2)
    pages.pages_table.setItem(2, 0, QTableWidgetItem("C"))
    pv = pages.values()
    check("翻页表写回三页", len(pv["fields"].get("pages") or []) == 3, pv["fields"])
    check("翻页卡带转场", pv["transition"].get("type") == "wipe", pv["transition"])
    pages.close()

    panel = cardui.CardPanel()
    panel.set_document(document)
    document.cards = [card]
    panel.refresh()
    check("图表面板列出卡片", panel.table.rowCount() == 1, panel.table.rowCount())

    from titlefx_timing.ui import MainWindow
    window = MainWindow()
    window.document.cues = [docmod.Cue(start=10, end=20, text="正文一句",
                                      kind="vo", content="vo")]
    window.document.cards = [docmod.Card(id=9, kind="static", start=0, end=60,
                                         template="lower_third",
                                         fields={"name": "李四", "title": "记者"})]
    window._refresh_all()
    window.view_box.setCurrentIndex(window.view_box.findData("all"))
    check("统一列表按时间合并字幕与卡片",
          window.model.rowCount() == 2
          and table_text(window, 0, 1) == "图文卡"
          and table_text(window, 1, 1) == "正文",
          [table_text(window, row, 1) for row in range(window.model.rowCount())])
    window.table.selectRow(0)
    check("选中图文卡切换属性区",
          window.current_card == 0 and window.current == -1
          and "图文卡" in window.meta_title.text() and not window.kind_box.isEnabled(),
          (window.current_card, window.current, window.meta_title.text()))
    window.table.selectRow(1)
    check("选中字幕恢复属性区",
          window.current == 0 and window.current_card == -1
          and window.kind_box.isEnabled(),
          (window.current_card, window.current))
    check("统一列表有新建图文卡入口", window.card_add.text() == "+ 图文卡")
    window._snapshot()
    window.document.cards[0].fields["name"] = "王五"
    window.undo()
    check("撤销覆盖图文卡改动",
          window.document.cards[0].fields.get("name") == "李四",
          window.document.cards[0].fields)
    window.dirty = False
    window.close()
    check("新闻条模板带记者前缀",
          str(next((element.get("prefix") for element in
                    docmod.load_card_template("news_bar").get("elements") or []
                    if element.get("id") == "reporter"), "")) == "记者：")
    news_resolved = {element["id"]: element for element in
                     template.resolve(docmod.load_card_template("news_bar"))}
    check("新闻条模板按绝对坐标定位",
          abs(news_resolved["title"]["x"] - 0.42) < 1e-6
          and abs(news_resolved["reporter"]["y"] - 0.13) < 1e-6,
          {key: (value["x"], value["y"]) for key, value in news_resolved.items()})
    seen = {}
    original_dialog = cardui.CardDialog

    class _FakeCardDialog:
        def __init__(self, document, card=None, template_id="", parent=None,
                     start_frame=None, kino=None, compositions=None):
            seen["template"] = template_id
            seen["start_frame"] = start_frame

        def exec(self):
            return 0

    cardui.CardDialog = _FakeCardDialog
    try:
        panel.add_card("news_bar")
    finally:
        cardui.CardDialog = original_dialog
    check("可从模板库指定卡片模板", seen.get("template") == "news_bar", seen)
    kino = FakeKino(tracks=("V1", "V2"))
    news_doc = make_doc("block", 1)
    news_doc.anchor = 0
    news = docmod.Card(id=8, kind="static", start=0, end=60, template="news_bar",
                       fields={"title": "今日要闻", "reporter": "王五"})
    news_doc.cards = [news]
    publish.publish(kino, news_doc)
    layers = [item.get("text") for item in kino.named("title.layer_add")
              if int(item.get("clip") or 0) in news.clip_ids]
    check("新闻条署名前缀生效", "记者：王五" in layers, layers)

    folder = tempfile.mkdtemp(prefix="titlefx-card-")
    path = docmod.save_card_template("my_card", docmod.load_card_template("lower_third"),
                                     name="我的卡", folder=folder)
    with open(path, "r", encoding="utf-8") as handle:
        saved = json.load(handle)
    check("卡片模板可另存", saved.get("id") == "cards/my_card"
          and saved.get("name") == "我的卡", saved.get("id"))
    panel.deleteLater()
    application.processEvents()



def test_player_stop_and_limit():
    print("播放器退出")
    import subprocess

    class SlowProcess:
        def __init__(self):
            self.killed = False
            self.ret = None

        def poll(self):
            return self.ret

        def terminate(self):
            pass

        def kill(self):
            self.killed = True
            self.ret = -9

        def wait(self, timeout=None):
            if timeout is None:
                time.sleep(0.3)
                return -9
            raise subprocess.TimeoutExpired("ffplay", timeout)

    player = audio.Player()
    process = SlowProcess()
    player._process = process
    begin = time.monotonic()
    player.stop()
    elapsed = time.monotonic() - begin
    check("暂停不再等 ffplay 退出", elapsed < 0.25, elapsed)
    check("不退出就杀掉", process.killed, process.killed)

    player._anchor = 10.0
    player._t0 = time.monotonic() - 5.0
    player._limit = 12.0
    player._process = SlowProcess()
    player._process.ret = 0          # 已经自然退出
    check("播完停在结束处而不是跳回 0", player.position() == 12.0, player.position())


def test_theme():
    print("明暗主题")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPalette, QPixmap
        from PySide6.QtWidgets import QApplication, QDialog
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing import theme
    from titlefx_timing import ui as ui_module
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    check("非法主题回落自动", theme.normalize("rainbow") == "auto")
    check("手动选择深/浅", theme.resolve("dark") == "dark"
          and theme.resolve("light") == "light")
    check("GTK 风格识别", theme._style_is_gtk("gtk3")
          and theme._style_is_gtk("GTK2") and not theme._style_is_gtk("Fusion"))

    theme.apply(application, "dark")
    dark = application.palette().color(QPalette.Window)
    check("深色调色板暗底", dark.lightness() < 80, dark.name())
    qss = application.styleSheet()
    check("QSS 统一面板与下拉箭头",
          'menuArrow="true"' in qss and "#bottom_drawer" in qss
          and "#inspector_panel" in qss and "QDialog" in qss)
    theme.apply(application, "light")
    light = application.palette().color(QPalette.Window)
    check("浅色调色板亮底", light.lightness() > 180, light.name())

    source = QImage(32, 32, QImage.Format_ARGB32)
    source.fill(Qt.transparent)
    painter = QPainter(source)
    painter.fillRect(8, 8, 16, 16, QColor("black"))
    painter.end()
    for scheme in theme.SCHEMES:
        theme.apply(application, scheme)
        adapted = theme.adapt_icon(QIcon(QPixmap.fromImage(source)))
        pixel = adapted.pixmap(32, 32).toImage().pixelColor(16, 16)
        check("单色图标按%s提亮" % scheme,
              pixel.name() == theme.color("icon").name(),
              (pixel.name(), theme.color("icon").name()))
    for scheme in theme.SCHEMES:
        path = theme._ensure_arrow(scheme)
        check("下拉箭头图片存在(%s)" % scheme,
              bool(path) and os.path.exists(path), path)
    from PySide6.QtWidgets import QStyle
    check("图标搜索路径含系统目录",
          "/usr/share/icons" in QIcon.themeSearchPaths(),
          QIcon.themeSearchPaths())
    fallback_icon = theme.icon("definitely-no-such-icon-xyz",
                               fallback=QStyle.StandardPixmap.SP_MediaPlay)
    check("缺图标回退标准图标", not fallback_icon.isNull())

    theme.apply(application, "dark")
    window = MainWindow()
    window.resize(1200, 800)
    window.show()
    application.processEvents()
    check("主题选择器三项",
          [window.theme_box.itemData(index) for index in range(window.theme_box.count())]
          == ["auto", "dark", "light"],
          [window.theme_box.itemData(index) for index in range(window.theme_box.count())])
    check("下拉按钮预留箭头位置",
          window.insert_type_button.property("menuArrow") is True
          and 'QToolButton[menuArrow="true"]' in application.styleSheet())
    check("不再使用旧的深色常量",
          not any(hasattr(ui_module, name) for name in
                  ("DARK_PAGE_QSS", "DARK_CHROME_QSS", "DARK_MENU_QSS")))

    dialog = QDialog(window)
    dialog.show()
    application.processEvents()
    check("对话框继承深色主题",
          dialog.palette().color(QPalette.Window).name()
          == theme.color("window").name(),
          dialog.palette().color(QPalette.Window).name())
    theme.apply(application, "light")
    window._refresh_theme()
    application.processEvents()
    check("对话框跟随切到浅色",
          dialog.palette().color(QPalette.Window).name()
          == theme.color("window").name(),
          dialog.palette().color(QPalette.Window).name())
    dialog.close()
    theme.apply(application, "dark")
    window._refresh_theme()
    window.dirty = False
    window.close()
    application.processEvents()


def test_perf_guards():
    print("性能守卫")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.ui import MainWindow, Waveform

    samples = [0.0, 0.5, -1.0, 1.0, 0.25, -0.25]
    try:
        import numpy as np
        array = np.array(samples, dtype="float32")
        lows, highs = media.peaks(array, 3, 0.0, 2.0, 2)
        check("波形峰值按列取最小/最大",
              list(lows) == [-1.0, -0.25] and list(highs) == [0.5, 1.0],
              (lows, highs))
    except Exception as error:
        print("  skip  波形峰值 %s" % error)

    wave = Waveform()
    wave.resize(320, 160)
    wave.set_media(None, 8000, 10.0, "空")
    document = docmod.Document(fps=25.0)
    document.cues = [docmod.Cue(start=index * 10, end=index * 10 + 8, text="x")
                     for index in range(200)]
    wave.set_document(document)
    wave._bg = wave._build_background()
    first = wave._bg
    wave.set_playhead(1.0)
    check("走带只叠播放头，不重画背景", wave._bg is first,
          (wave._bg is first))
    wave.set_document(document)
    check("文档变化会让波形背景失效", wave._bg is None)

    window = MainWindow()
    window.kino = FakeKino(tracks=("V1", "V2"))
    window._external_scan_at = 0.0
    before = window.kino.lookups
    window._scan_external()
    first_scan = window.kino.lookups - before
    window._scan_external()
    check("1.5 秒内不重复扫描外部标题",
          window.kino.lookups - before == first_scan and first_scan > 0,
          (first_scan, window.kino.lookups - before))
    window._scan_external(force=True)
    check("强制扫描会重新问宿主", window.kino.lookups - before > first_scan,
          window.kino.lookups - before)
    cache = window._audio_cache_path()
    check("时间线音频写入用户缓存目录", "titlefx" in cache and cache.endswith(".wav"), cache)


def test_gap_hold():
    print("连续打轴留白")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.ui import MainWindow

    window = MainWindow()
    window.document = docmod.Document(fps=25.0)
    window.document.cues = [docmod.Cue(start=0, end=10, text="一"),
                            docmod.Cue(start=10, end=20, text="二")]
    window.document.gap_frames = 2
    window._refresh_all()
    window.select_cue(0)
    clock = [12]
    window._now_frames = lambda: clock[0]

    window.step()
    check("回车收句并开下一句", window.document.cues[0].end == 10
          and window.document.cues[1].start == 12, window.document.cues[0].end)
    clock[0] = 30
    window.close_and_hold()
    check("Shift+回车只收句不新建", len(window.document.cues) == 2
          and window.document.cues[1].end == 28 and window._gap_hold,
          (len(window.document.cues), window.document.cues[1].end))
    clock[0] = 60
    window.step()
    check("留白后回车从当前帧起句", len(window.document.cues) == 3
          and window.document.cues[2].start == 60 and not window._gap_hold,
          len(window.document.cues))
    clock[0] = 70
    window.current = 2
    window.document.cues[2].text = "三"
    window.step()
    check("末句后回车不再补空句", len(window.document.cues) == 3,
          len(window.document.cues))


def test_waveform_view():
    print("波形缩放与拖边界")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent, QPointF, Qt
    except Exception:
        print("  skip  没装 PySide6")
        return
    application = QApplication.instance() or QApplication([])
    from titlefx_timing.ui import MainWindow, Waveform

    wave = Waveform()
    wave.resize(400, 160)
    wave.set_media(None, 16000, 100.0, "空")
    document = docmod.Document(fps=25.0)
    document.cues = [docmod.Cue(start=250, end=500, text="一", uid=1),
                     docmod.Cue(start=500, end=750, text="二", uid=2)]
    wave.set_document(document)
    wave.set_view(20.0, 10.0)
    check("缩放后坐标按时间窗映射", abs(wave._x_to_s(200) - 25.0) < 1e-6
          and abs(wave._s_to_x(25.0) - 200) < 1e-6,
          (wave._x_to_s(200), wave._s_to_x(25.0)))
    edge = wave._cue_edge_at(wave._s_to_x(10.0), 0.15 * wave.height())
    check("cue 入点可命为拖拽把手", edge == (0, "start"), edge)
    wave.reset_view()
    check("双击/复位回到全览", wave.view_span == 0.0, wave.view_span)

    wave.set_playhead(12.9)
    wave.set_cursor(8.0)
    wave.set_media(None, 16000, 0.0, "空")
    check("换媒体重置走带且零时长坐标安全",
          wave.playhead_s == 0.0 and wave.cursor_s == 0.0
          and wave._s_to_x(12.9) == 0.0,
          (wave.playhead_s, wave.cursor_s, wave._s_to_x(12.9)))
    zero_image = wave.grab()
    check("零时长波形重绘不溢出", not zero_image.isNull(), zero_image.size())
    wave.set_media(None, 16000, 100.0, "空")
    wave.set_playhead(1e12)
    huge_image = wave.grab()
    check("超大播放头坐标不写坏画布", not huge_image.isNull(), huge_image.size())
    wave.set_media(None, 16000, 100.0, "空")

    events = []
    wave.cueEdgePressed.connect(lambda i, e: events.append(("press", i, e)))
    wave.cueEdgeDragged.connect(lambda i, e, f: events.append(("drag", i, e, f)))
    wave.cueEdgeReleased.connect(lambda: events.append(("release",)))
    y = 0.15 * wave.height()
    start_x = wave._s_to_x(10.0)
    wave.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(start_x, y),
                                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    wave.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(wave._s_to_x(12.0), y),
                                    Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    wave.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(wave._s_to_x(12.0), y),
                                       Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    check("拖动发出帧号并收尾", [item[0] for item in events] == ["press", "drag", "release"]
          and events[1][3] == 300, events)

    window = MainWindow()
    window.document = docmod.Document(fps=25.0)
    window.document.cues = [docmod.Cue(start=250, end=500, text="一", uid=1),
                            docmod.Cue(start=500, end=750, text="二", uid=2)]
    window._refresh_all()
    window._cue_edge_pressed(1, "start")
    window._cue_edge_dragged(1, "start", 100)
    window._cue_edge_released()
    check("拖入点不越过上一句出点", window.document.cues[1].start == 500,
          window.document.cues[1].start)
    window._cue_edge_pressed(0, "end")
    window._cue_edge_dragged(0, "end", 900)
    window._cue_edge_released()
    check("拖出点不越过下一句入点", window.document.cues[0].end == 500,
          window.document.cues[0].end)


def test_i18n():
    """英文目录：键覆盖、占位符一致、缺项回落中文。"""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(base, "titlefx_timing", "data", "i18n", "en.json"),
              encoding="utf-8") as handle:
        catalog = json.load(handle)
    check("英文目录非空", len(catalog) > 700, str(len(catalog)))
    pattern = re.compile(r"%(?:\d+\$)?[-+ #0]*\d*(?:\.\d+)?[sdgfr%]")
    bad = []
    chinese = []
    for source, text in catalog.items():
        if not isinstance(text, str) or not text.strip():
            bad.append(source)
            continue
        if sorted(pattern.findall(source)) != sorted(pattern.findall(text)):
            bad.append(source)
        if re.search(r"[\u4e00-\u9fff]", text) and "键幕" not in text:
            chinese.append(source)
    check("英文占位符一致", not bad, str(bad[:5]))
    check("英文残留中文", not chinese, str(chinese[:5]))
    old = i18n.language()
    try:
        i18n.set_language("en")
        check("英文取词", i18n.T("保存") == "Save")
        check("缺项回落", i18n.T("没有这条") == "没有这条")
        try:
            from PySide6.QtWidgets import QApplication, QLabel, QMenu, QWidget
            application = QApplication.instance() or QApplication([])
            holder = QWidget()
            label = QLabel("保存", holder)
            menu = QMenu(holder)
            menu.addAction("保存")
            holder.show()
            i18n.translate_widget_tree(holder)
            application.processEvents()
            check("英文控件取词", label.text() == "Save", label.text())
            check("英文菜单取词", menu.actions()[0].text() == "Save",
                  menu.actions()[0].text())
            holder.hide()
        except Exception as error:
            check("英文控件取词", False, str(error))
        i18n.set_language("zh-Hans")
        check("中文取词", i18n.T("保存") == "保存")
    finally:
        i18n.set_language(old)


def test_copy_style():
    """界面文案风格守卫：口语、旧术语、提示词式口吻不再回流。"""
    print("界面文案风格守卫")
    import ast
    banned = ["吧", "靠耳朵", "腾轨", "腾给", "建不上", "没有建上", "删不掉",
              "写不了", "解不出来", "看看位置", "对不对", "话音", "孤儿",
              "不用重断", "不用整理", "换个轨道", "拼声音", "粘贴台词", "绑定台词"]
    package = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "titlefx_timing")
    hits = []
    total = 0
    for name in sorted(os.listdir(package)):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(package, name), encoding="utf-8").read())
        skip = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                        and isinstance(first.value.value, str):
                    skip.add(id(first.value))
            if isinstance(node, ast.JoinedStr):
                for child in ast.walk(node):
                    skip.add(id(child))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if id(node) in skip or not re.search(r"[\u4e00-\u9fff]", node.value):
                continue
            total += 1
            for word in banned:
                if word in node.value:
                    hits.append((name, node.lineno, word, node.value))
                    break
    check("界面文案无口语/旧术语残留", not hits, hits[:5])
    check("中文界面文案已覆盖", total > 900, total)
    with open(os.path.join(package, "data", "i18n", "en.json"), encoding="utf-8") as handle:
        catalog = json.load(handle)
    pattern = re.compile(
        r"Use your ears|Can't |nothing here yet|extra lines are uncued|"
        r"Check them and click|click OK|the ones to take over", re.I)
    informal = [key for key, value in catalog.items()
                if isinstance(value, str) and pattern.search(value)]
    check("英文文案无口语残留", not informal, informal[:5])


def test_cue_focus_flow():
    print("连续打轴：专注与侧面板动线")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.document = docmod.Document(fps=25.0)
    window.document.cues = [docmod.Cue(uid=index + 1, start=index * 50,
                                       end=index * 50 + 25, text="第%d句" % (index + 1))
                            for index in range(8)]
    window._refresh_all()
    window.resize(1360, 880)
    window.show()
    application.processEvents()

    window._show_bottom_tab("rundown")
    application.processEvents()
    window._set_focus_mode(True)
    application.processEvents()
    check("普通专注仍收底部抽屉", not window.bottom_drawer.isVisible())
    window._set_focus_mode(False)
    application.processEvents()

    window.begin_cue_run(0)
    application.processEvents()
    check("连续打轴展开对象列表",
          window.bottom_drawer.isVisible()
          and window._bottom_key(window.bottom_tabs.currentWidget()) == "list")
    check("打轴进行中标记", window._cue_running is True)

    window._set_focus_mode(True)
    application.processEvents()
    check("打轴中专注保留列表",
          window.bottom_drawer.isVisible() and not window.inspector_panel.isVisible(),
          (window.bottom_drawer.isVisible(), window.inspector_panel.isVisible()))
    check("专注提示说明保留列表", "Ctrl+Shift+F" in window.statusBar().currentMessage(),
          window.statusBar().currentMessage())
    window._set_focus_mode(False)
    application.processEvents()
    check("退出专注恢复检查器", window.inspector_panel.isVisible())

    window._hide_inspector_by_user()
    application.processEvents()
    check("手关检查器提示调回", "Ctrl+Shift+I" in window.statusBar().currentMessage(),
          window.statusBar().currentMessage())
    window.step()
    application.processEvents()
    check("手关检查器后回车不弹开",
          not window.inspector_panel.isVisible() and window._inspector_auto is False,
          (window.inspector_panel.isVisible(), window._inspector_auto))
    window.act_inspector_visible.setChecked(True)
    application.processEvents()
    check("再手动打开恢复自动",
          window.inspector_panel.isVisible() and window._inspector_auto is True)

    window.act_bottom_panel.setChecked(False)
    application.processEvents()
    window.step()
    application.processEvents()
    check("列表收起时提示调回",
          "Ctrl+Shift+B" in window.statusBar().currentMessage(),
          window.statusBar().currentMessage())
    window.act_bottom_panel.setChecked(True)
    application.processEvents()

    window.set_lens("publish")
    application.processEvents()
    check("离开打轴镜头清标记", window._cue_running is False)

    window.dirty = False
    window.close()
    application.processEvents()


def test_snippet_library():
    print("字幕片段库（纯逻辑）")
    import shutil
    from titlefx_timing import snippet as snipmod

    folder = tempfile.mkdtemp(prefix="titlefx-snip-")
    builtin = os.path.join(folder, "builtin")
    os.makedirs(builtin)
    saved_env = os.environ.get("TITLEFX_DATA_DIR")
    saved_builtin = snipmod.BUILTIN_DIR
    try:
        os.environ["TITLEFX_DATA_DIR"] = os.path.join(folder, "data")
        snipmod.BUILTIN_DIR = builtin
        cues = [
            docmod.Cue(uid=1, start=100, end=150, text="各位观众朋友，大家好",
                       kind="vo", content="lead"),
            docmod.Cue(uid=2, start=160, end=220, text="欢迎收看今天的《新闻》",
                       kind="vo", content="lead", speaker="张三"),
            docmod.Cue(uid=3, start=230, end=260, text="   "),
            docmod.Cue(uid=4, start=280, end=310, text="先来看今天的内容提要",
                       kind="sync"),
        ]
        built = snipmod.from_cues(cues, fps=25.0, keep_gaps=True, name="开篇问候",
                                   tags="问候, 开篇")
        check("片段取首句归零", [c.offset for c in built.cues] == [0, 60, 180],
              [c.offset for c in built.cues])
        check("片段保留时长与间隔", [c.duration for c in built.cues] == [50, 60, 30],
              [c.duration for c in built.cues])
        check("片段跳过空白句", len(built.cues) == 3
              and built.cues[0].text == "各位观众朋友，大家好", len(built.cues))
        check("片段保留语义字段", built.cues[1].speaker == "张三"
              and built.cues[2].kind == "sync", built.to_json())
        check("片段标签解析", built.tags == ["问候", "开篇"], built.tags)
        packed = snipmod.from_cues(cues, fps=25.0, keep_gaps=False, name="紧贴")
        check("取消保留空隙改为紧贴", [c.offset for c in packed.cues] == [0, 50, 110],
              [c.offset for c in packed.cues])

        saved = snipmod.save(built)
        check("片段落盘用户目录", os.path.isfile(saved) and "snippets" in saved, saved)
        check("片段 id 由名称生成", built.id == "开篇问候", built.id)
        check("可从用户目录读回", snipmod.list_ids() == ["开篇问候"]
              and snipmod.load("开篇问候").cues[0].text == "各位观众朋友，大家好",
              snipmod.list_ids())
        check("用户片段判定", snipmod.is_user("开篇问候")
              and not snipmod.is_builtin("开篇问候"), "")
        duplicate = snipmod.from_cues(cues[:2], fps=25.0, name="开篇问候")
        check("重名自动加后缀", snipmod.unique_id(duplicate.name) == "开篇问候_2",
              snipmod.unique_id(duplicate.name))

        raw = snipmod.Snippet(
            id="内置示例", name="内置示例", fps=25.0,
            cues=[snipmod.SnippetCue(offset=0, duration=20, text="内置台词")]).to_json()
        with open(os.path.join(builtin, "内置示例.json"), "w", encoding="utf-8") as handle:
            json.dump(raw, handle, ensure_ascii=False)
        loaded_builtin = snipmod.load("内置示例")
        check("内置片段可读且只读",
              loaded_builtin is not None and snipmod.is_builtin("内置示例")
              and not snipmod.is_user("内置示例"), loaded_builtin)
        check("内置片段不能删除/重命名",
              not snipmod.delete("内置示例") and not snipmod.rename("内置示例", "改名"), "")
        user_override = snipmod.Snippet(
            id="内置示例", name="内置示例", fps=25.0,
            cues=[snipmod.SnippetCue(offset=0, duration=30, text="用户覆盖")])
        snipmod.save(user_override)
        check("用户同名片段覆盖内置", snipmod.is_user("内置示例")
              and snipmod.load("内置示例").cues[0].text == "用户覆盖",
              snipmod.load("内置示例").to_json())
        check("列表去重只留一份", snipmod.list_ids().count("内置示例") == 1,
              snipmod.list_ids())
        check("删除用户片段后回落内置", snipmod.delete("内置示例")
              and snipmod.is_builtin("内置示例")
              and snipmod.load("内置示例").cues[0].text == "内置台词",
              snipmod.load("内置示例").to_json())

        check("用户片段可重命名", snipmod.rename("开篇问候", "开篇问候（新闻）")
              and snipmod.load("开篇问候").name == "开篇问候（新闻）",
              snipmod.load("开篇问候").name)
        export_path = os.path.join(folder, "share.json")
        check("导出写文件", snipmod.export_file("开篇问候", export_path) == export_path
              and os.path.isfile(export_path), export_path)
        imported = snipmod.import_file(export_path)
        check("导入生成不冲突 id",
              imported is not None and imported.id == "开篇问候新闻"
              and imported.name == "开篇问候（新闻）", imported)
        bad_path = os.path.join(folder, "bad.json")
        with open(bad_path, "w", encoding="utf-8") as handle:
            json.dump({"format": "other/1", "cues": []}, handle)
        check("非片段 JSON 拒绝导入", snipmod.import_file(bad_path) is None, "")
        doc_like = os.path.join(folder, "doc.json")
        with open(doc_like, "w", encoding="utf-8") as handle:
            json.dump({"format": "titlefx-cues/1", "fps": 25,
                       "cues": [{"start": 0, "end": 25, "text": "x"}]}, handle)
        check("打轴文档不能当片段导入", snipmod.import_file(doc_like) is None, "")
        tolerant = snipmod.Snippet.from_json({
            "format": "titlefx-snippets/1", "fps": -3,
            "cues": [{"offset": "abc", "duration": -5, "text": "后句"},
                     {"offset": 12, "duration": 8, "text": "前句"}]})
        check("坏字段被规范化", tolerant is not None and tolerant.fps == 25.0
              and [(c.offset, c.duration, c.text) for c in tolerant.cues]
              == [(0, 1, "后句"), (12, 8, "前句")],
              tolerant and tolerant.to_json())

        specs = snipmod.cues_for(built, anchor=250, fps=25.0)
        check("插入按锚点平移", specs[0]["start"] == 250
              and specs[0]["end"] == 300 and specs[1]["start"] == 310, specs)
        check("插入结果不带样式与发布状态",
              all(set(item) == {"start", "end", "text", "kind", "content", "speaker"}
                  for item in specs), specs[0])
        doubled = snipmod.cues_for(built, anchor=0, fps=50.0)
        check("跨 fps 按秒换算", [(s["start"], s["end"] - s["start"]) for s in doubled]
              == [(0, 100), (120, 120), (360, 60)], doubled)
        check("重叠统计跳过被替换句",
              snipmod.overlap_count(
                  [{"start": 0, "end": 100}, {"start": 200, "end": 300}],
                  [docmod.Cue(start=50, end=60), docmod.Cue(start=80, end=90),
                   docmod.Cue(start=250, end=320)], skip=[0]) == 2, "")
    finally:
        snipmod.BUILTIN_DIR = saved_builtin
        if saved_env is None:
            os.environ.pop("TITLEFX_DATA_DIR", None)
        else:
            os.environ["TITLEFX_DATA_DIR"] = saved_env
        shutil.rmtree(folder, ignore_errors=True)


def test_snippet_dialog():
    print("字幕片段库：保存 / 插入 / 替换 / 撤销")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    except Exception:
        print("  skip  没装 PySide6")
        return
    import shutil
    from titlefx_timing import snippet as snipmod
    from titlefx_timing.snippetdlg import InsertSnippetDialog, SaveSnippetDialog
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    folder = tempfile.mkdtemp(prefix="titlefx-snips-")
    saved_env = os.environ.get("TITLEFX_DATA_DIR")
    saved_builtin = snipmod.BUILTIN_DIR
    saved_question = QMessageBox.question
    saved_warning = QMessageBox.warning
    saved_information = QMessageBox.information
    warnings = []
    QMessageBox.question = lambda *args, **kwargs: QMessageBox.Yes
    QMessageBox.warning = lambda *args, **kwargs: warnings.append(args) or QMessageBox.Ok
    QMessageBox.information = lambda *args, **kwargs: QMessageBox.Ok
    try:
        os.environ["TITLEFX_DATA_DIR"] = os.path.join(folder, "data")
        snipmod.BUILTIN_DIR = os.path.join(folder, "builtin")
        window = MainWindow()
        check("空文档时保存为片段不可用", not window.act_save_snippet.isEnabled(),
              window.act_save_snippet.isEnabled())
        window.document = docmod.Document(fps=25.0)
        window.document.cues = [
            docmod.Cue(uid=1, start=100, end=150, text="各位观众朋友，大家好", kind="vo"),
            docmod.Cue(uid=2, start=160, end=220, text="欢迎收看今天的《新闻》", kind="vo"),
            docmod.Cue(uid=3, start=230, end=260, text="先来看今天的内容提要", kind="vo"),
            docmod.Cue(uid=4, start=300, end=330, text="旧占位第二句", kind="vo"),
            docmod.Cue(uid=5, start=400, end=430, text="旧占位第三句", kind="vo"),
            docmod.Cue(uid=6, start=700, end=750, text="其他句子", kind="vo"),
        ]
        window._refresh_all()
        check("有字幕句后保存为片段可用", window.act_save_snippet.isEnabled(),
              window.act_save_snippet.isEnabled())
        window.current = 0

        save_dialog = SaveSnippetDialog(window.document, 0, window)
        check("保存对话框默认当前句起 3 句",
              save_dialog.from_spin.value() == 1 and save_dialog.to_spin.value() == 3,
              (save_dialog.from_spin.value(), save_dialog.to_spin.value()))
        check("名称为空时不能保存", not save_dialog.save_button.isEnabled(),
              save_dialog.save_button.isEnabled())
        save_dialog.name_edit.setText("开篇问候")
        check("填名后可保存", save_dialog.save_button.isEnabled(), "")
        save_dialog.tags_edit.setText("问候 开篇")
        check("预览列出所选句", "欢迎收看今天的《新闻》" in save_dialog.preview.toPlainText(),
              save_dialog.preview.toPlainText())
        save_dialog.save_button.click()
        check("保存对话框产出片段",
              save_dialog.saved is not None and len(save_dialog.saved.cues) == 3
              and save_dialog.saved.cues[1].offset == 60,
              save_dialog.saved and save_dialog.saved.to_json())
        target = window.save_snippet_entry(save_dialog.saved)
        check("片段存进用户库", target == "开篇问候" and snipmod.is_user("开篇问候"), target)
        check("编辑菜单有片段入口",
              window.act_insert_snippet.shortcut().toString() == "Ctrl+Shift+P"
              and "片段" in window.act_save_snippet.text(),
              window.act_insert_snippet.shortcut().toString())
        window.show_shortcuts()
        application.processEvents()
        tree = window.shortcut_tree
        listed = {(tree.topLevelItem(index).text(0), tree.topLevelItem(index).text(1))
                  for index in range(tree.topLevelItemCount())}
        check("快捷键表补全片段/粘贴/合并",
              ("插入片段…", "Ctrl+Shift+P") in listed
              and ("粘贴文本…", "Ctrl+Shift+V") in listed
              and ("合并下一句", "Ctrl+J") in listed
              and ("按宿主样式重建", "Ctrl+Alt+P") in listed,
              sorted(listed)[:4])
        window._shortcut_dialog.close()
        application.processEvents()

        second = snipmod.from_cues(window.document.cues[5:6], fps=25.0,
                                    name="过场句", tags=["过场"])
        second.id = "过场句"
        snipmod.save(second)
        insert = InsertSnippetDialog(window.document, 2, 300, window)
        check("选择器列出片段", insert.list.count() == 2, insert.list.count())
        insert.search_edit.setText("内容提要")
        check("搜索按台词过滤", insert.list.count() == 1
              and insert._selected().id == "开篇问候", insert.list.count())
        insert.search_edit.setText("不存在的词")
        check("无匹配显示空态", "无匹配" in insert.title_label.text()
              and not insert.insert_button.isEnabled(), insert.title_label.text())
        insert.search_edit.setText("过场")
        check("按标签过滤", insert.list.count() == 1
              and insert._selected().id == "过场句", insert.list.count())
        insert.search_edit.setText("")
        for row in range(insert.list.count()):
            item = insert.list.item(row)
            if insert._items[str(item.data(Qt.UserRole))].id == "开篇问候":
                insert.list.setCurrentRow(row)
        insert.anchor_edit.setText(docmod.format_tc(300, 25))
        check("替换按钮带句数", "3" in insert.replace_button.text(),
              insert.replace_button.text())
        insert.anchor_edit.setText("abc")
        warnings.clear()
        insert._accept_action("insert")
        check("无效起点拦住并提示",
              bool(warnings) and insert.result() != QDialog.Accepted, warnings)
        insert.anchor_edit.setText(docmod.format_tc(300, 25))
        insert._accept_action("replace")
        check("替换动作记录片段/起点/当前句",
              insert.result() == QDialog.Accepted and insert.action == "replace"
              and insert.replace_from == 2 and insert.anchor == 300
              and insert.snippet.id == "开篇问候",
              (insert.action, insert.replace_from, insert.anchor))
        plan = window._snippet_plan(insert.snippet, 100, "insert", None)
        check("计划统计与现有字幕重叠", plan[3] == 3, plan[3])

        window.document.cues[2].clip = 77
        window.document.cues[2].pub = {"start": 230, "end": 260, "text": "x",
                                       "style": "", "motion": "fade"}
        window.document.cues[3].clip = 78
        window.document.cues[5].clip = 78
        before = [(c.uid, c.start, c.end, c.text, c.clip, c.pub)
                  for c in window.document.cues]
        window.current = 2
        written = window.apply_snippet(insert.snippet, 300, "replace", 2)
        check("替换写入 3 句", written == 3, written)
        texts = [c.text for c in window.document.cues]
        check("替换删旧加新并排序",
              texts == ["各位观众朋友，大家好", "欢迎收看今天的《新闻》",
                        "各位观众朋友，大家好", "欢迎收看今天的《新闻》",
                        "先来看今天的内容提要", "其他句子"], texts)
        replaced = window.document.cues[2:5]
        check("替换后的相对时值",
              [(c.start, c.end) for c in replaced]
              == [(300, 350), (360, 420), (430, 460)],
              [(c.start, c.end) for c in replaced])
        check("新句清空样式与发布状态",
              all(c.style == "" and c.motion == "fade" and c.clip == 0
                  and c.layer == 0 and c.block == 0 and c.pub is None
                  and c.paragraph == 0 for c in replaced),
              [(c.style, c.clip, c.pub) for c in replaced])
        check("替换旧剪辑记入 retired 且不误伤共享剪辑",
              77 in window.document.retired and 78 not in window.document.retired,
              window.document.retired)
        check("选中第一句新句", window.current == 2, window.current)
        window.undo()
        check("一次撤销恢复原文档",
              [(c.uid, c.start, c.end, c.text, c.clip, c.pub)
               for c in window.document.cues] == before,
              [(c.start, c.end, c.text) for c in window.document.cues])

        over = snipmod.load("过场句")
        window.current = -1
        written2 = window.apply_snippet(over, 800, "insert", None)
        check("插入动作在锚点落句",
              written2 == 1
              and any(c.start == 800 and c.end == 850 and c.text == "其他句子"
                      for c in window.document.cues)
              and any(c.start == 700 and c.end == 750 for c in window.document.cues),
              [(c.start, c.end, c.text) for c in window.document.cues])
        check("插入后标脏", window.dirty is True, window.dirty)
        window.dirty = False
        window.close()
        application.processEvents()
    finally:
        QMessageBox.question = saved_question
        QMessageBox.warning = saved_warning
        QMessageBox.information = saved_information
        snipmod.BUILTIN_DIR = saved_builtin
        if saved_env is None:
            os.environ.pop("TITLEFX_DATA_DIR", None)
        else:
            os.environ["TITLEFX_DATA_DIR"] = saved_env
        shutil.rmtree(folder, ignore_errors=True)


def test_projectbind():
    print("字幕文档：宿主绑定与命名")
    import shutil
    from titlefx_timing import projectbind

    folder = tempfile.mkdtemp(prefix="titlefx-bind-")
    try:
        proj_dir = os.path.join(folder, "proj")
        os.makedirs(proj_dir)
        project = os.path.join(proj_dir, "新闻.kkproj")
        open(project, "w", encoding="utf-8").write("x")
        legacy = os.path.join(proj_dir, "新闻.titlefx.json")
        check("单时间线沿用旧命名",
              projectbind.sidecar_path(project, "主时间线", 1) == legacy,
              projectbind.sidecar_path(project, "主时间线", 1))
        multi = projectbind.sidecar_path(project, "主/时间线:一", 2)
        check("多时间线按时间线命名并清洗非法字符",
              multi == os.path.join(proj_dir, "新闻.主_时间线_一.titlefx.json"),
              multi)
        open(legacy, "w", encoding="utf-8").write("{}")
        unique = projectbind.unique_sidecar(legacy)
        check("目标已存在补副本后缀",
              os.path.basename(unique) == "新闻 (2).titlefx.json", unique)
        binding = {"project": "新闻工程", "path": project, "timeline": "主时间线"}
        normalized = projectbind.normalize_binding({"path": project,
                                                    "timeline": "主时间线"})
        check("绑定字段容错归一化",
              normalized["project"] == "新闻.kkproj"
              and normalized["path"] == os.path.normpath(os.path.abspath(project))
              and normalized["timeline"] == "主时间线", normalized)
        check("绑定空字段视为未绑定",
              projectbind.normalize_binding({}) == {}
              and projectbind.normalize_binding("bad") == {}, "")

        path = os.path.join(proj_dir, "带绑定.json")
        document = docmod.Document(fps=25.0, cues=[docmod.Cue(text="一", start=0, end=10)])
        document.host = binding
        document.save(path)
        loaded = docmod.Document.load(path)
        check("host 随 sidecar 往返", loaded.host == binding, loaded.host)
        raw = json.loads(open(path, encoding="utf-8").read())
        check("sidecar host 是可选块",
              set(raw.get("host") or {}) == {"project", "path", "timeline"}
              and raw.get("format") == "titlefx-cues/1", raw.get("host"))
        raw.pop("host")
        old_path = os.path.join(proj_dir, "旧文档.json")
        with open(old_path, "w", encoding="utf-8") as handle:
            json.dump(raw, handle, ensure_ascii=False)
        check("无 host 的旧文档按未绑定载入",
              docmod.Document.load(old_path).host == {}, "")

        other_tl = projectbind.host_binding(project, "新闻工程", "时间线2")
        other_proj = projectbind.host_binding(
            os.path.join(proj_dir, "其它.kkproj"), "其它工程", "主时间线")
        check("同工程同时间线一致",
              projectbind.mismatch(binding, binding) == "", "")
        check("切换时间线被识别",
              projectbind.mismatch(binding, other_tl) == "timeline", "")
        check("切换工程被识别",
              projectbind.mismatch(binding, other_proj) == "project", "")
        check("未绑定不报冲突",
              projectbind.mismatch({}, other_proj) == "", "")
        check("候选匹配要求时间线一致",
              projectbind.matches(binding, binding)
              and not projectbind.matches(binding, other_tl)
              and not projectbind.matches({}, binding), "")
        check("同工程判断忽略时间线",
              projectbind.same_project(binding, other_tl)
              and not projectbind.same_project(binding, other_proj), "")

        moved_dir = os.path.join(folder, "moved")
        os.makedirs(moved_dir)
        moved_project = os.path.join(moved_dir, "新闻.kkproj")
        moved_binding = projectbind.host_binding(moved_project, "新闻工程", "主时间线")
        moved_doc = os.path.join(moved_dir, "新闻.titlefx.json")
        check("工程搬目录按同目录+工程名回退匹配",
              projectbind.matches(binding, moved_binding)
              and projectbind.is_moved_binding(binding, moved_binding, moved_doc),
              (moved_binding, moved_doc))

        a_path = os.path.join(proj_dir, "a.titlefx.json")
        b_path = os.path.join(proj_dir, "b.titlefx.json")
        with open(a_path, "w", encoding="utf-8") as handle:
            json.dump({"format": "titlefx-cues/1", "fps": 25,
                       "host": binding}, handle, ensure_ascii=False)
        with open(b_path, "w", encoding="utf-8") as handle:
            json.dump({"format": "titlefx-cues/1", "fps": 25,
                       "host": other_tl}, handle, ensure_ascii=False)
        found = projectbind.find_matching(project, "新闻工程", "主时间线")
        check("同目录按工程与时间线找已有文档",
              [os.path.basename(item["path"]) for item in found]
              == ["a.titlefx.json"], found)
        bad_path = os.path.join(proj_dir, "坏文档.titlefx.json")
        with open(bad_path, "w", encoding="utf-8") as handle:
            handle.write("{bad")
        check("坏 sidecar 不阻断候选扫描", projectbind.read_host(bad_path) == {}, "")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class _NoHostKino:
    """离线测试宿主：不让自检误连到本机正在运行的 Kinoklip。"""

    connected = False

    def connect(self):
        return False, "测试不连接宿主"

    def close(self):
        pass


class _LiveKino:
    """测试用 live 宿主：可切工程、时间线与时间线数量。"""

    def __init__(self, project_path, media_path, name="新闻工程",
                 timeline="主时间线", timelines=1):
        self.connected = False
        self.project_path = project_path
        self.media_path = media_path
        self.name = name
        self.timeline = timeline
        self.timelines = timelines
        self.fps = 25.0

    def connect(self):
        self.connected = True
        return True, ""

    def close(self):
        self.connected = False

    def version(self):
        return {"version": "test"}

    def session_info(self):
        return {"mode": "live", "name": self.name,
                "activeTimelineName": self.timeline, "fps": self.fps,
                "unsaved": False,
                "playhead": {"frame": 0, "timecode": "00:00:00:00"},
                "selection": {"clips": []}, "undo": {}}

    def project_info(self):
        timelines = [{"active": index == 0, "durationFrames": 50}
                     for index in range(self.timelines)]
        return {"fps": self.fps, "name": self.name,
                "path": self.project_path, "timelines": timelines}

    def track_list(self):
        return [{"track": "V1", "type": "video"},
                {"track": "A1", "type": "audio", "muted": False, "solo": False}]

    def video_tracks(self):
        return ["V1"]

    def media_list(self):
        return [{"id": "m1", "kind": "file", "path": self.media_path}]

    def clip_list(self, track=None):
        if track:
            return []
        return [{"id": 1, "track": "A1", "start": 0, "duration": 50,
                 "sourceInUs": 0, "speed": 1.0, "volumeDb": 0.0,
                 "fadeIn": 0, "fadeOut": 0, "mediaId": "m1",
                 "enabled": True}]


def test_new_subtitle_document():
    print("新建字幕文档与宿主切换")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if np is None:
        print("  skip  缺 numpy，跳过时间线合成")
        return
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("  skip  没装 PySide6")
        return
    import shutil
    from titlefx_timing import projectbind, settings
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    folder = tempfile.mkdtemp(prefix="titlefx-new-")
    data_dir = os.path.join(folder, "data")
    saved_data = os.environ.get("TITLEFX_DATA_DIR")
    os.environ["TITLEFX_DATA_DIR"] = data_dir
    saved_config = settings.CONFIG
    settings.CONFIG = os.path.join(folder, "ui.json")
    project = os.path.join(folder, "新闻.kkproj")
    media_path = os.path.join(folder, "素材.wav")
    open(project, "w", encoding="utf-8").write("x")
    open(media_path, "wb").write(b"x")
    saved_mix = timeline.mix
    timeline.mix = lambda cut, rate=timeline.MIX_RATE, decode=None, progress=None: \
        np.zeros(1600, dtype="float32")
    window = None
    try:
        window = MainWindow()
        window.kino = _NoHostKino()
        window.host_ctx = {}
        window._reset_host_tracking()
        window._host_timer.stop()
        window.show()
        application.processEvents()
        check("新建动作与快捷键",
              window.act_new_document.text() == "新建字幕文档…"
              and window.act_new_document.shortcut().toString() == "Ctrl+Shift+N",
              (window.act_new_document.text(),
               window.act_new_document.shortcut().toString()))
        file_menu = window.menuBar().actions()[0].menu()
        check("文件菜单顶部是新建字幕文档",
              not file_menu.actions()[0].isSeparator()
              and file_menu.actions()[0] is window.act_new_document,
              [action.text() for action in file_menu.actions()[:3]])
        window.show_shortcuts()
        application.processEvents()
        shortcut_rows = {(window.shortcut_tree.topLevelItem(index).text(0),
                          window.shortcut_tree.topLevelItem(index).text(1))
                         for index in range(window.shortcut_tree.topLevelItemCount())}
        check("快捷键表列出新建字幕文档",
              ("新建字幕文档…", "Ctrl+Shift+N") in shortcut_rows,
              sorted(shortcut_rows)[:5])
        window._shortcut_dialog.close()
        application.processEvents()

        original = window.document
        original.language = "zh-Hans"
        original.style = "variety"
        original.mode = "clips"
        original.block_max = 12
        original.lanes = 3
        original.lane_slots = {"aux": 0, "overlay": 2, "fullscreen": 1}
        original.card_lanes = 3
        original.cue_max_chars = 20
        original.cue_default_seconds = 4.0
        original.gap_frames = 5
        original.snap_lead = 4
        original.snap_window_ms = 150
        original.qc_cps = 11.0
        original.qc_line_chars = 22
        original.qc_max_lines = 3
        original.clean_punctuation = False
        original.latency_ms = 40
        original.markers = False
        original.save_after = True
        original.cues = [docmod.Cue(uid=1, start=0, end=25, text="旧工程句")]
        window._refresh_all()
        window.dirty = False
        window.set_workspace_mode("publish")
        application.processEvents()
        check("离线新建成功", window.new_subtitle_document() is True, "")
        fresh = window.document
        check("离线新建为未绑定空白文档",
              fresh is not original and fresh.path == "" and fresh.host == {}
              and fresh.cues == [] and fresh.cards == [] and fresh.segments == []
              and window.dirty is False and window.current == -1,
              (fresh.path, fresh.host, len(fresh.cues)))
        check("新建沿用工作偏好白名单",
              fresh.style == "variety" and fresh.mode == "clips"
              and fresh.block_max == 12 and fresh.lanes == 3
              and fresh.lane_slots == {"aux": 0, "overlay": 2, "fullscreen": 1}
              and fresh.cue_max_chars == 20
              and abs(fresh.cue_default_seconds - 4.0) < 1e-6
              and fresh.gap_frames == 5 and fresh.snap_lead == 4
              and fresh.snap_window_ms == 150
              and abs(fresh.qc_cps - 11.0) < 1e-6
              and fresh.qc_line_chars == 22 and fresh.qc_max_lines == 3
              and fresh.clean_punctuation is False
              and fresh.latency_ms == 40 and fresh.markers is False
              and fresh.save_after is True,
              (fresh.style, fresh.mode, fresh.lanes, fresh.qc_cps))
        check("新建清空撤销并回到打轴字幕视图",
              window._undo == [] and window._redo == []
              and window.lens == "timing" and window.view_filter == "cue",
              (len(window._undo), window.lens, window.view_filter))
        check("旧文档对象未被清空", len(original.cues) == 1, original.cues)

        blank_cache = window._audio_cache_path()
        saved_doc = window.document
        window.document = docmod.Document()
        other_cache = window._audio_cache_path()
        window.document = saved_doc
        check("未保存文档缓存路径不共用", blank_cache != other_cache,
              (blank_cache, other_cache))

        window.document.cues = [docmod.Cue(uid=2, start=0, end=25, text="保留句")]
        window._refresh_all()
        window.dirty = True
        saved_confirm = window._confirm_discard
        window._confirm_discard = lambda: False
        before_document = window.document
        check("脏文档取消新建不改文档",
              window.new_subtitle_document() is False
              and window.document is before_document
              and len(window.document.cues) == 1,
              len(window.document.cues))
        window._confirm_discard = saved_confirm
        window.document.cues = []
        window._refresh_all()
        window.dirty = False

        host = _LiveKino(project, media_path)
        window.kino = host
        check("连接 live 宿主", window._connect(quiet=True), window.host_ctx)
        check("在线新建成功", window.new_subtitle_document() is True, "")
        binding = projectbind.host_binding(project, "新闻工程", "主时间线")
        a_path = os.path.join(folder, "新闻.titlefx.json")
        check("在线新建绑定宿主并落盘旧命名",
              window.document.path == a_path
              and window.document.host == binding
              and window.document.source == "timeline"
              and os.path.isfile(a_path) and window.dirty is False,
              (window.document.path, window.document.host))
        check("在线新建自动同步音频",
              window.wave.samples is not None
              and window.document.media
              and os.path.isfile(window.document.media)
              and window.frame_count == 50,
              (window.wave.samples is not None, window.document.media,
               window.frame_count))
        check("在线新建保留偏好且不含旧句",
              window.document.style == "variety"
              and window.document.mode == "clips"
              and window.document.cues == [], window.document.cues)
        check("在线新建后撤销栈为空",
              window._undo == [] and window._redo == [], len(window._undo))

        window.document.cues = [docmod.Cue(uid=1, start=0, end=25, text="主时间线句")]
        window._refresh_all()
        window.dirty = True
        window.save_document()
        a_bytes = open(a_path, "rb").read()
        saved_choose = window._choose_existing_document
        prompt_seen = []
        window._choose_existing_document = \
            lambda matches: prompt_seen.append([m["path"] for m in matches]) or "copy"
        check("同时间线再次新建可选建副本",
              window.new_subtitle_document() is True
              and window.document.path == os.path.join(folder, "新闻 (2).titlefx.json")
              and prompt_seen and a_path in prompt_seen[0],
              (window.document.path, prompt_seen))
        copy_path = window.document.path
        window._choose_existing_document = saved_choose
        if os.path.isfile(copy_path):
            os.remove(copy_path)

        host.timelines = 2
        host.timeline = "时间线2"
        window._poll_host()
        application.processEvents()
        check("宿主切换第一次轮询不误报",
              not window.host_banner.isVisible() and window._host_seen_count == 1,
              (window.host_banner.isVisible(), window._host_seen_count))
        window._poll_host()
        application.processEvents()
        check("宿主切时间线出现非模态切换条",
              window.host_banner.isVisible()
              and "时间线2" in window.host_banner_label.text()
              and window.host_banner_open.isHidden()
              and window.host_banner_new.text() == "新建字幕文档",
              (window.host_banner_label.text(),
               window.host_banner_open.isHidden(),
               window.host_banner_new.text()))
        window.host_banner_new.click()
        application.processEvents()
        t2_path = os.path.join(folder, "新闻.时间线2.titlefx.json")
        check("切换条新建使用时间线后缀且隔离旧 sidecar",
              window.document.path == t2_path
              and window.document.host.get("timeline") == "时间线2"
              and os.path.isfile(t2_path)
              and open(a_path, "rb").read() == a_bytes
              and not window.host_banner.isVisible(),
              (window.document.path, window.document.host,
               window.host_banner.isVisible()))
        window.document.cues = [docmod.Cue(uid=3, start=0, end=25, text="时间线2句")]
        window._refresh_all()
        window.dirty = True
        window.save_document()

        host.timeline = "主时间线"
        window._poll_host()
        window._poll_host()
        application.processEvents()
        check("切回已有文档的时间线时可打开已有",
              window.host_banner.isVisible()
              and not window.host_banner_open.isHidden()
              and "新闻.titlefx.json" in window.host_banner_open.text()
              and window.host_banner_new.text() == "新建副本",
              (window.host_banner_open.isHidden(),
               window.host_banner_open.text(),
               window.host_banner_new.text()))
        window.wave.set_playhead(12.9)
        window.wave.set_cursor(8.0)
        window.host_banner_open.click()
        application.processEvents()
        switched_image = window.grab()
        check("切换有数据文档后旧走带位置清零且重绘正常",
              window.wave.playhead_s == 0.0 and window.wave.cursor_s == 0.0
              and not switched_image.isNull(),
              (window.wave.playhead_s, window.wave.cursor_s))
        check("打开已有文档恢复主时间线内容",
              window.document.path == a_path
              and window.document.host == binding
              and [cue.text for cue in window.document.cues] == ["主时间线句"]
              and window._undo == [] and window.lens == "timing"
              and window.view_filter == "cue"
              and not window.dirty and not window.host_banner.isVisible(),
              ([cue.text for cue in window.document.cues],
               window.document.path, window.dirty,
               window.host_banner.isVisible()))
    finally:
        timeline.mix = saved_mix
        settings.CONFIG = saved_config
        if saved_data is None:
            os.environ.pop("TITLEFX_DATA_DIR", None)
        else:
            os.environ["TITLEFX_DATA_DIR"] = saved_data
        if window is not None:
            window.dirty = False
            window.close()
            application.processEvents()
        shutil.rmtree(folder, ignore_errors=True)


def test_host_switch_guards():
    print("宿主切换：同步/发布/打开守卫")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if np is None:
        print("  skip  缺 numpy，跳过时间线合成")
        return
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        print("  skip  没装 PySide6")
        return
    import shutil
    from titlefx_timing import projectbind, settings
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    folder = tempfile.mkdtemp(prefix="titlefx-guard-")
    data_dir = os.path.join(folder, "data")
    saved_data = os.environ.get("TITLEFX_DATA_DIR")
    os.environ["TITLEFX_DATA_DIR"] = data_dir
    saved_config = settings.CONFIG
    settings.CONFIG = os.path.join(folder, "ui.json")
    project_a = os.path.join(folder, "工程A.kkproj")
    project_b = os.path.join(folder, "工程B.kkproj")
    media_path = os.path.join(folder, "素材.wav")
    for path in (project_a, project_b):
        open(path, "w", encoding="utf-8").write("x")
    open(media_path, "wb").write(b"x")
    saved_mix = timeline.mix
    timeline.mix = lambda cut, rate=timeline.MIX_RATE, decode=None, progress=None: \
        np.zeros(1600, dtype="float32")
    saved_warning = QMessageBox.warning
    saved_publish = publish.publish
    window = None
    try:
        window = MainWindow()
        host = _LiveKino(project_a, media_path, name="工程A")
        window.kino = host
        window._host_timer.stop()
        window.show()
        application.processEvents()
        window._connect(quiet=True)
        window.new_subtitle_document()
        window.document.cues = [docmod.Cue(uid=1, start=0, end=25, text="A句")]
        window._refresh_all()
        window.dirty = True
        window.save_document()
        a_path = window.document.path
        a_bytes = open(a_path, "rb").read()

        host.project_path = project_b
        host.name = "工程B"
        saved_ask = window._ask_host_mismatch
        window._ask_host_mismatch = lambda identity, conflict="": "cancel"
        before = (window.document.path, window.document.host,
                  [cue.text for cue in window.document.cues])
        check("跨工程同步被守卫拦截",
              window.take_timeline(quiet=True) is False
              and (window.document.path, window.document.host,
                   [cue.text for cue in window.document.cues]) == before
              and open(a_path, "rb").read() == a_bytes,
              window.document.host)

        warnings = []
        published = []
        QMessageBox.warning = lambda *args, **kwargs: warnings.append(args) or QMessageBox.Ok
        publish.publish = lambda *args, **kwargs: published.append(1)
        try:
            window.do_publish()
        finally:
            QMessageBox.warning = saved_warning
            publish.publish = saved_publish
        check("跨工程发布被守卫取消且不发命令",
              not published and any("宿主工程不一致" in str(args[1])
                                    for args in warnings)
              and open(a_path, "rb").read() == a_bytes,
              warnings)

        window._ask_host_mismatch = lambda identity, conflict="": "new"
        saved_confirm = window._confirm_discard
        window._confirm_discard = lambda: True
        check("跨工程同步选新建得到 B 绑定文档",
              window.take_timeline(quiet=True) is True
              and window.document.host.get("path")
              == os.path.normpath(os.path.abspath(project_b))
              and window.document.path
              == os.path.join(folder, "工程B.titlefx.json")
              and os.path.isfile(window.document.path),
              (window.document.path, window.document.host))
        check("新建 B 文档后 A sidecar 逐字节未变",
              open(a_path, "rb").read() == a_bytes, a_path)
        window._confirm_discard = saved_confirm
        window._ask_host_mismatch = saved_ask

        stale = docmod.Document(
            fps=25.0, source="timeline", media="",
            host=projectbind.host_binding(project_a, "工程A", "主时间线"),
            cues=[docmod.Cue(uid=1, start=0, end=25, text="旧工程句")])
        stale_path = os.path.join(folder, "迁移文档.titlefx.json")
        stale.save(stale_path)
        recorded = []
        saved_take = window.take_timeline
        window.take_timeline = lambda quiet=False, cut=None: recorded.append(quiet) or True
        ok = window._open_document_path(stale_path, confirm=False, prepare=True)
        check("打开跨工程文档不自动同步当前宿主音频",
              ok and window.document.path == stale_path
              and window.document.host.get("path")
              == os.path.normpath(os.path.abspath(project_a))
              and recorded == [],
              (window.document.path, recorded))
        check("打开跨工程文档显示切换提示",
              window.host_banner.isVisible()
              and "工程B" in window.host_banner_label.text()
              and "工程A" in window.host_banner_label.text(),
              (window.host_banner.isVisible(),
               window.host_banner_label.text()))

        host.project_path = project_a
        host.name = "工程A"
        host.timeline = "主时间线"
        host.timelines = 2
        legacy = docmod.Document(
            fps=25.0, source="timeline", media="",
            cues=[docmod.Cue(uid=1, start=0, end=25, text="旧无绑定句")])
        legacy_path = os.path.join(folder, "旧无绑定.titlefx.json")
        legacy.save(legacy_path)
        saved_legacy = window._choose_legacy_binding
        window._choose_legacy_binding = lambda identity: "keep"
        window._open_document_path(legacy_path, confirm=False, prepare=True)
        check("多时间线旧文档保持未绑定",
              window.document.host == {} and recorded == [],
              (window.document.host, recorded))
        window._choose_legacy_binding = lambda identity: "bind"
        window._open_document_path(legacy_path, confirm=False, prepare=True)
        check("多时间线旧文档可绑定当前时间线",
              window.document.host.get("path")
              == os.path.normpath(os.path.abspath(project_a))
              and window.document.host.get("timeline") == "主时间线"
              and len(recorded) == 1,
              (window.document.host, recorded))
        window._choose_legacy_binding = saved_legacy
        window.take_timeline = saved_take
    finally:
        timeline.mix = saved_mix
        QMessageBox.warning = saved_warning
        publish.publish = saved_publish
        settings.CONFIG = saved_config
        if saved_data is None:
            os.environ.pop("TITLEFX_DATA_DIR", None)
        else:
            os.environ["TITLEFX_DATA_DIR"] = saved_data
        if window is not None:
            window.dirty = False
            window.close()
            application.processEvents()
        shutil.rmtree(folder, ignore_errors=True)


def test_p2_document_management():
    print("P2：最近文档、同工程文档、复制与改名迁移")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if np is None:
        print("  skip  缺 numpy，跳过时间线合成")
        return
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        print("  skip  没装 PySide6")
        return
    import shutil
    from titlefx_timing import projectbind, settings
    from titlefx_timing.ui import MainWindow

    application = QApplication.instance() or QApplication([])
    folder = tempfile.mkdtemp(prefix="titlefx-p2-")
    data_dir = os.path.join(folder, "data")
    saved_data = os.environ.get("TITLEFX_DATA_DIR")
    os.environ["TITLEFX_DATA_DIR"] = data_dir
    saved_config = settings.CONFIG
    settings.CONFIG = os.path.join(folder, "ui.json")
    project = os.path.join(folder, "新闻.kkproj")
    media_path = os.path.join(folder, "素材.wav")
    open(project, "w", encoding="utf-8").write("x")
    open(media_path, "wb").write(b"x")
    saved_mix = timeline.mix
    timeline.mix = lambda cut, rate=timeline.MIX_RATE, decode=None, progress=None: \
        np.zeros(1600, dtype="float32")
    saved_warning = QMessageBox.warning
    window = None
    try:
        window = MainWindow()
        host = _LiveKino(project, media_path, name="新闻工程")
        window.kino = host
        window._host_timer.stop()
        window.show()
        application.processEvents()
        window._connect(quiet=True)
        window.new_subtitle_document()
        check("空文档复制入口禁用",
              not window.act_duplicate_document.isEnabled()
              and window.duplicate_document_as_new() is False, "")

        source_cue = docmod.Cue(uid=1, start=0, end=25, text="原句",
                                clip=77, layer=2, block=1,
                                pub={"start": 0, "end": 25, "text": "原句",
                                     "style": "", "motion": "fade"})
        source_card = docmod.Card(
            id=1, kind="static", start=0, end=25, template="lower_third",
            fields={"name": "张三"}, track="V4")
        source_card.clip_ids = [99]
        source_card.sig = "old-sig"
        window.document.cues = [source_cue]
        window.document.cards = [source_card]
        window.document.tracks = ["V2"]
        window.document.plate_track = "V3"
        window.document.retired = [88]
        window.document.api = {"id": 9}
        window._refresh_all()
        window.dirty = True
        window.save_document()
        source_doc = window.document
        a_path = source_doc.path
        check("有内容后可复制并出现在文件菜单",
              window.act_duplicate_document.isEnabled()
              and window.act_duplicate_document in
              window.menuBar().actions()[0].menu().actions(), "")

        check("复制当前字幕为新项目", window.duplicate_document_as_new() is True, "")
        clone = window.document
        copy_path = os.path.join(folder, "新闻 (2).titlefx.json")
        check("复制新项目用新路径并绑定当前宿主",
              clone is not source_doc and clone.path == copy_path
              and os.path.isfile(copy_path)
              and clone.host.get("timeline") == "主时间线"
              and window.dirty is False,
              (clone.path, clone.host, window.dirty))
        check("复制保留内容并清发布记录与宿主轨道",
              [cue.text for cue in clone.cues] == ["原句"]
              and clone.cues[0].clip == 0 and clone.cues[0].pub is None
              and clone.cues[0].layer == 0 and clone.cues[0].block == 0
              and clone.retired == [] and clone.tracks == []
              and clone.plate_track == "" and clone.api == {}
              and len(clone.cards) == 1 and clone.cards[0].clip_ids == []
              and clone.cards[0].sig == "" and clone.cards[0].track == "",
              (clone.cues[0].clip, clone.cues[0].pub, clone.retired,
               clone.tracks, clone.api))
        check("原文档发布记录与宿主数据不变",
              source_doc.cues[0].clip == 77 and source_doc.tracks == ["V2"]
              and source_doc.plate_track == "V3" and source_doc.api == {"id": 9},
              (source_doc.cues[0].clip, source_doc.tracks))

        window._fill_host_docs_menu()
        docs_actions = [action for action in window.file_docs_menu.actions()
                        if not action.isSeparator()]
        docs_texts = [action.text() for action in docs_actions]
        check("同工程字幕文档菜单列出两份文档并标记当前",
              len(docs_actions) == 2
              and any("新闻.titlefx.json" in text and "(2)" not in text
                      for text in docs_texts)
              and any("新闻 (2).titlefx.json" in text for text in docs_texts)
              and any(text.startswith("● ") and "(2)" in text
                      for text in docs_texts),
              docs_texts)
        window._fill_recent_menu()
        recent_actions = [action for action in window.recent_menu.actions()
                          if not action.isSeparator()]
        recent_texts = [action.text() for action in recent_actions]
        check("最近字幕文档菜单记录保存/打开的文档",
              len(recent_actions) >= 2
              and any("新闻 (2).titlefx.json" in text for text in recent_texts)
              and any(text.endswith("新闻.titlefx.json") for text in recent_texts),
              recent_texts)
        target_action = next(action for action in docs_actions
                             if "新闻.titlefx.json" in action.text()
                             and "(2)" not in action.text())
        target_action.trigger()
        application.processEvents()
        check("同工程菜单点击切换到原文档",
              window.document.path == a_path
              and [cue.text for cue in window.document.cues] == ["原句"],
              (window.document.path,
               [cue.text for cue in window.document.cues]))

        host.timeline = "新主时间线"
        window._poll_host()
        window._poll_host()
        application.processEvents()
        check("时间线改名时切换条提供迁移",
              window.host_banner.isVisible()
              and not window.host_banner_migrate.isHidden()
              and window.host_banner_migrate.text() == "迁移当前文档",
              (window.host_banner.isVisible(),
               window.host_banner_migrate.isHidden()))
        window.host_banner_migrate.click()
        application.processEvents()
        check("迁移后绑定写入改名时间线且文件同步",
              window.document.host.get("timeline") == "新主时间线"
              and window.document.path == a_path
              and not window.host_banner.isVisible()
              and docmod.Document.load(a_path).host.get("timeline")
              == "新主时间线",
              (window.document.host, window.document.path))

        new_project = os.path.join(folder, "新闻改名.kkproj")
        open(new_project, "w", encoding="utf-8").write("x")
        os.remove(project)
        host.project_path = new_project
        host.name = "新闻工程2"
        window._poll_host()
        window._poll_host()
        application.processEvents()
        check("工程改名时切换条提供迁移",
              window.host_banner.isVisible()
              and not window.host_banner_migrate.isHidden(),
              (window.host_banner.isVisible(),
               window.host_banner_migrate.isHidden()))
        window.host_banner_migrate.click()
        application.processEvents()
        new_doc_path = os.path.join(folder, "新闻改名.titlefx.json")
        check("工程改名迁移文档路径与绑定并移除旧 sidecar",
              window.document.path == new_doc_path
              and os.path.isfile(new_doc_path) and not os.path.exists(a_path)
              and window.document.host.get("path")
              == os.path.normpath(os.path.abspath(new_project))
              and not window.host_banner.isVisible(),
              (window.document.path, os.path.exists(a_path),
               window.document.host))
        window._fill_host_docs_menu()
        new_docs_texts = [action.text() for action in
                          window.file_docs_menu.actions()
                          if not action.isSeparator()]
        check("迁移后同工程菜单找到新文档",
              any("新闻改名.titlefx.json" in text for text in new_docs_texts),
              new_docs_texts)
    finally:
        timeline.mix = saved_mix
        QMessageBox.warning = saved_warning
        settings.CONFIG = saved_config
        if saved_data is None:
            os.environ.pop("TITLEFX_DATA_DIR", None)
        else:
            os.environ["TITLEFX_DATA_DIR"] = saved_data
        if window is not None:
            window.dirty = False
            window.close()
            application.processEvents()
        shutil.rmtree(folder, ignore_errors=True)


def test_paths_and_windows():
    print("用户目录：Linux / Windows")
    from titlefx_timing import paths, rules as rulemod, settings

    original = paths._windows
    saved = dict(os.environ)
    base_config, base_data = paths.config_dir(), paths.data_dir()
    try:
        for name in ("TITLEFX_CONFIG_DIR", "TITLEFX_DATA_DIR", "TITLEFX_CACHE_DIR",
                     "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            os.environ.pop(name, None)
        paths._windows = lambda: False
        home = os.path.expanduser("~")
        check("POSIX 配置目录", paths.config_dir() == os.path.join(home, ".config", "titlefx"),
              paths.config_dir())
        check("POSIX 数据目录",
              paths.data_dir() == os.path.join(home, ".local", "share", "titlefx"),
              paths.data_dir())
        check("POSIX 缓存目录", paths.cache_dir() == os.path.join(home, ".cache", "titlefx"),
              paths.cache_dir())
        check("配置落在配置目录", settings.CONFIG == os.path.join(base_config, "ui.json"),
              settings.CONFIG)
        check("用户模板落在数据目录",
              docmod.TEMPLATE_DIRS[-1] == os.path.join(base_data, "templates"),
              docmod.TEMPLATE_DIRS[-1])
        check("规则覆盖落在数据目录",
              rulemod.USER_DIR == os.path.join(base_data, "data"), rulemod.USER_DIR)

        os.environ["XDG_CONFIG_HOME"] = "/tmp/kk-xdg-config"
        os.environ["XDG_DATA_HOME"] = "/tmp/kk-xdg-data"
        os.environ["XDG_CACHE_HOME"] = "/tmp/kk-xdg-cache"
        check("XDG 变量生效",
              paths.config_dir() == "/tmp/kk-xdg-config/titlefx"
              and paths.data_dir() == "/tmp/kk-xdg-data/titlefx"
              and paths.cache_dir() == "/tmp/kk-xdg-cache/titlefx",
              (paths.config_dir(), paths.data_dir(), paths.cache_dir()))
        os.environ["TITLEFX_DATA_DIR"] = "/tmp/kk-docs"
        check("TITLEFX_DATA_DIR 覆盖", paths.data_dir() == "/tmp/kk-docs", paths.data_dir())
        os.environ.pop("TITLEFX_DATA_DIR")

        paths._windows = lambda: True
        os.environ["APPDATA"] = "C:\\Users\\me\\AppData\\Roaming"
        os.environ["LOCALAPPDATA"] = "C:\\Users\\me\\AppData\\Local"
        check("Windows 配置走 APPDATA",
              paths.config_dir() == os.path.join("C:\\Users\\me\\AppData\\Roaming", "titlefx"),
              paths.config_dir())
        check("Windows 数据走 LOCALAPPDATA",
              paths.data_dir() == os.path.join("C:\\Users\\me\\AppData\\Local", "titlefx"),
              paths.data_dir())
        check("Windows 缓存单独一层",
              paths.cache_dir() == os.path.join("C:\\Users\\me\\AppData\\Local", "titlefx", "cache"),
              paths.cache_dir())
        os.environ["TITLEFX_CACHE_DIR"] = "D:\\kk-cache"
        check("缓存目录也可覆盖", paths.cache_dir() == "D:\\kk-cache", paths.cache_dir())
    finally:
        paths._windows = original
        os.environ.clear()
        os.environ.update(saved)

    package = os.path.dirname(docmod.__file__)
    offenders = []
    for name in sorted(os.listdir(package)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(package, name), encoding="utf-8") as handle:
            if "/tmp/" in handle.read():
                offenders.append(name)
    check("包里不再硬编码 /tmp", not offenders, offenders)


def test_kino_windows():
    print("控制连接：Windows 命名管道")
    from titlefx_timing import kino as kinomod

    original = kinomod._windows
    saved = os.environ.pop("KK_CONTROL_SOCKET", None)
    try:
        kinomod._windows = lambda: True
        check("Windows 的 socket 名用 0", kinomod.control_name() == "kinoklip-control-0.sock",
              kinomod.control_name())
        check("Windows 落在临时目录",
              kinomod.socket_path() == os.path.join(tempfile.gettempdir(),
                                                    "kinoklip-control-0.sock"),
              kinomod.socket_path())
        candidates = kinomod.socket_candidates(
            "C:\\Users\\me\\AppData\\Local\\Temp\\kinoklip-control-0.sock")
        check("候选都带管道前缀",
              bool(candidates) and all(item.startswith("\\\\.\\pipe\\") for item in candidates),
              candidates)
        check("候选含 temp 全路径",
              "\\\\.\\pipe\\C:/Users/me/AppData/Local/Temp/kinoklip-control-0.sock" in candidates,
              candidates)
        check("候选含裸名字",
              "\\\\.\\pipe\\kinoklip-control-0.sock" in candidates
              and "\\\\.\\pipe\\kinoklip-control-0" in candidates, candidates)
        check("已带前缀原样返回",
              kinomod.socket_candidates("\\\\.\\pipe\\kk") == ["\\\\.\\pipe\\kk"],
              kinomod.socket_candidates("\\\\.\\pipe\\kk"))

        class FakeHandle:
            """一次 read 只给一块（模拟字节模式管道），write 每次只收 1 字节。"""

            def __init__(self, chunks):
                self.chunks = list(chunks)
                self.data = bytearray()

            def read(self, size):
                return self.chunks.pop(0) if self.chunks else b""

            def write(self, view):
                self.data += bytes(view[:1])
                return 1

            def close(self):
                pass

        pipe = kinomod._PipeFile.__new__(kinomod._PipeFile)
        pipe._handle = FakeHandle([b'{"a":1}\n{"b"', b':2}\n'])
        pipe._pending = b""
        check("管道按行返回",
              pipe.readline() == b'{"a":1}\n' and pipe.readline() == b'{"b":2}\n',
              pipe._pending)
        pipe._handle = FakeHandle([b"tail"])
        pipe._pending = b""
        check("对端关闭交出残留",
              pipe.readline() == b"tail" and pipe.readline() == b"", "EOF")
        pipe._handle = FakeHandle([])
        pipe.write(b"abcdef")
        check("短写要写满", bytes(pipe._handle.data) == b"abcdef", bytes(pipe._handle.data))

        kino = kinomod.Kino("C:\\Users\\me\\AppData\\Local\\Temp\\kinoklip-control-0.sock")
        check("未连接时 connected 为假", not kino.connected)
        ok, message = kino.connect()
        check("连不上时列出候选",
              not ok and "Kinoklip" in message and "\\\\.\\pipe\\" in message, message)
    finally:
        kinomod._windows = original
        if saved is not None:
            os.environ["KK_CONTROL_SOCKET"] = saved


def test_packaging():
    print("打包：双端安装脚本")
    import importlib.util
    import zipfile

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for rel in ("install/install.sh", "install/install.ps1", "install/install.cmd",
                "install/keytitler.svg", "install/keytitler.ico"):
        check("安装件存在：%s" % rel, os.path.isfile(os.path.join(root, rel)), rel)

    with open(os.path.join(root, "install", "install.ps1"), "rb") as handle:
        raw = handle.read()
    check("install.ps1 带 UTF-8 BOM", raw.startswith(b"\xef\xbb\xbf"), raw[:3])
    text = raw.decode("utf-8-sig")
    for token in ("-m venv", "PySide6", "numpy", "kinoklip\\Kinoklip\\plugins",
                  "winget install Gyan.FFmpeg", "WScript.Shell", "-m titlefx_timing"):
        check("install.ps1 含 %s" % token, token in text)
    with open(os.path.join(root, "install", "keytitler.ico"), "rb") as handle:
        icon = handle.read()
    check("图标是 ico", icon[:4] == b"\x00\x00\x01\x00" and len(icon) > 1000,
          (icon[:4], len(icon)))

    spec = importlib.util.spec_from_file_location("kk_pack", os.path.join(root, "pack.py"))
    pack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pack)
    with tempfile.TemporaryDirectory() as tmp:
        target = os.path.join(tmp, "windows.zip")
        pack.write_app_zip(target, pack.WINDOWS_EXTRA)
        names = zipfile.ZipFile(target).namelist()
        check("Windows 包带安装脚本",
              "install/install.ps1" in names and "install/install.cmd" in names, names)
        check("Windows 包带图标", "install/keytitler.ico" in names, names)
        check("Windows 包不带 Linux 脚本", "install/install.sh" not in names, names)
        check("包里有程序入口", "timing/titlefx_timing/__main__.py" in names, names)
        check("包里有样式与模板",
              any(name.startswith("io.github.monstorix.keytitler/styles/") for name in names)
              and any(name.startswith("io.github.monstorix.keytitler/templates/")
                      for name in names), names)


def main():
    print("titlefx 打轴台自检（不需要 Kinoklip）")
    test_time()
    test_doc()
    test_publish_clips()
    test_publish_blocks()
    test_plate()
    test_plate_repair()
    test_style_follow()
    test_nameplate()
    test_track_selection()
    test_nameplate_override()
    test_rebuild_after_delete()
    test_keys_inside_clip()
    test_clip_model()
    test_clip_bind()
    test_static_clip()
    test_aux_per_cue()
    test_p1_incremental()
    test_track_replan()
    test_clip_copies()
    test_line_start_rules()
    test_plate_media()
    test_clip_media_bind()
    test_plate_ownership()
    test_trailing_visible_span()
    test_canvas()
    test_clip_effects()
    test_generator_plate()
    test_composition_plate()
    test_main_menu()
    test_toolbar_balance()
    test_theme()
    test_cue_focus_flow()
    test_player_stop_and_limit()
    test_perf_guards()
    test_gap_hold()
    test_waveform_view()
    test_template_library()
    test_template_edit()
    test_w3_designer()
    test_template_new()
    test_nameplate_template()
    test_api()
    test_settings()
    test_i18n()
    test_copy_style()
    test_snippet_library()
    test_snippet_dialog()
    test_projectbind()
    test_new_subtitle_document()
    test_host_switch_guards()
    test_p2_document_management()
    test_manuscript_dialog()
    test_incremental_update()
    test_tidy_runs()
    test_style_override()
    test_template()
    test_animation()
    test_plate_animation()
    test_follow_style()
    test_mode_switch()
    test_p0_regressions()
    test_dialog()
    test_segment_bar()
    test_rundown_tab()
    test_insert_types()
    test_publish_options()
    test_rundown_model()
    test_rundown_blocks()
    test_rundown_conflicts()
    test_rundown_scope()
    test_publish_segment()
    test_rundown_dialog()
    test_cards()
    test_card_lanes()
    test_lane_pools()
    test_lane_slot_settings()
    test_publish_summary()
    test_suppress_v1()
    test_slots_and_drivers()
    test_publish_scope()
    test_coexist()
    test_card_pages()
    test_card_ui()
    test_view_filter_and_card_band()
    test_arrange_timeline()
    test_timeline_edit()
    test_timeline_canvas_shell()
    test_inline_cue_edit()
    test_cue_default_length()
    test_object_table_model()
    test_w2_current_frame()
    test_lanes()
    test_occupancy()
    test_m53_external()
    test_w1_takeover()
    test_takeover_dialog()
    test_timeline_sync_dialog()
    test_m54_reconcile()
    test_host_context_and_style()
    test_timeline_read()
    test_timeline_mix()
    test_checkup()
    test_snap()
    test_segmentation()
    test_manuscript()
    test_clean_publish()
    test_resplit()
    test_tidy()
    test_retired()
    test_rules()
    test_paths_and_windows()
    test_kino_windows()
    test_packaging()
    test_protocol()
    print("")
    if FAILED:
        print("%d 项未通过：%s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
