# SPDX-License-Identifier: GPL-3.0-or-later
"""纯逻辑自检（不连 Kinoklip，不算脚本条目）。

    python3 scripts/titlefx_selftest.py

覆盖：时间码、SRT/VTT 解析、唱词六种格式、禁则断行、车道分配、标记配对、导出格式。
这些规则错了会静默地排错版，所以每条都配一个断言。
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import titlefx_lib as fx
import titlefx_export as ex
import titlefx_markers as mk

FAILED = []


def check(name, condition, detail=""):
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILED.append(name)


def test_time():
    print("时间码")
    check("srt→秒", abs(fx.stamp_to_seconds("00:00:01,500", 25) - 1.5) < 1e-9)
    check("vtt→秒", abs(fx.stamp_to_seconds("00:01:02.250", 25) - 62.25) < 1e-9)
    check("帧时间码", abs(fx.stamp_to_seconds("00:00:01:12", 25) - 1.48) < 1e-9)
    check("纯秒", abs(fx.stamp_to_seconds("3.5", 25) - 3.5) < 1e-9)
    check("帧→srt", fx.frames_to_srt(25, 25) == "00:00:01,000")
    check("帧→ass", fx.frames_to_ass(25, 25) == "0:00:01.00")


def test_subtitle():
    print("字幕文件")
    srt = ("1\n00:00:01,000 --> 00:00:02,500\n<i>第一句</i>\n\n"
           "2\n00:00:03,000 --> 00:00:04,000\n第二句\n第二行\n").encode("utf-8")
    path = "/tmp/titlefx_selftest.srt"
    with open(path, "wb") as fh:
        fh.write(srt)
    rows = fx.parse_subtitle_file(path)
    os.unlink(path)
    check("条数", len(rows) == 2, rows)
    check("去掉斜体标签", rows[0][2] == "第一句", rows[0][2])
    check("两行保留", rows[1][2] == "第二句\n第二行", rows[1][2])
    check("起点", abs(rows[0][0] - 1.0) < 1e-9)
    check("终点", abs(rows[0][1] - 2.5) < 1e-9)

    vtt = ("WEBVTT\n\nNOTE x\n\n00:01.000 --> 00:02.000 align:start\n"
           "a &amp; b\n").encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(vtt)
    rows = fx.parse_subtitle_file(path)
    os.unlink(path)
    check("vtt 一条", len(rows) == 1, rows)
    check("vtt 实体", rows[0][2] == "a & b", rows[0][2])


def test_cue_text():
    print("唱词格式")
    pairs = "你好\nHello\n再见\nBye\n"
    rows = fx.parse_cue_text(pairs, "pairs", 25)
    check("双行 2 条", len(rows) == 2, rows)
    check("双行内容", rows[0][2] == "你好\nHello", rows[0][2])

    timed = "00:00:01:00 00:00:02:00 第一句\n00:00:03:00 00:00:04:00 第二句\n"
    rows = fx.parse_cue_text(timed, "timed_lines", 25)
    check("带时间码 2 条", len(rows) == 2, rows)
    check("带时间码起点", abs(rows[0][0] - 1.0) < 1e-9, rows[0][0])

    single = "00:00:01,000 第一句\n00:00:03,000 第二句\n"
    rows = fx.parse_cue_text(single, "single_timecode", 25)
    check("单时间码推断出点", abs(rows[0][1] - 3.0) < 1e-9, rows)
    check("单时间码末句有出点", rows[1][1] > rows[1][0], rows[1])

    check("自动识别 双行→lines", fx.detect_cue_text_format(pairs) == "lines")
    check("自动识别 时间码", fx.detect_cue_text_format(timed) == "timed_lines")


def test_break():
    print("禁则断行")
    text = "他说，我们今天要讨论的是一个非常非常重要的问题。"
    lines = fx.wrap_text(text, 10, 2).split("\n")
    check("每行不超长", all(len(line) <= 10 for line in lines), lines)
    check("行首不出现逗号句号", all(line[0] not in "，。、" for line in lines), lines)
    check("不丢字", "".join(lines) == text, (lines, text))

    english = "the quick brown fox jumps over the lazy dog"
    lines = fx.wrap_text(english, 20, 2).split("\n")
    check("英文不在词中间断", all(" " not in line[:1] for line in lines), lines)

    long_line = "一二三四五六七八九十一二三四五六七八九十"
    lines = fx.wrap_line(long_line, 6)
    check("无断点硬切", len(lines) == 4 and "".join(lines) == long_line, lines)


def test_lanes():
    print("车道")
    cues = [fx.Cue("a", 0, 10), fx.Cue("b", 5, 12), fx.Cue("c", 20, 30)]
    overlaps = fx.allocate_lanes(cues, 2, 0)
    check("不重叠时无冲突", not overlaps, overlaps)
    check("重叠句换道", cues[0].lane != cues[1].lane, [c.lane for c in cues])
    check("后面的句回到第一道", cues[2].lane == 0, [c.lane for c in cues])

    cues = [fx.Cue("a", 0, 10), fx.Cue("b", 5, 12), fx.Cue("c", 6, 9)]
    overlaps = fx.allocate_lanes(cues, 2, 0)
    check("车道不够时报重叠", len(overlaps) == 1, [c.lane for c in cues])


def test_motion_frames():
    print("关键帧边界")
    calls = []
    original = fx.call
    fx.call = lambda command, **kw: calls.append((command, kw)) or {}
    try:
        cue = fx.Cue("x", 100, 130)
        fx._apply_legacy_motion(1, cue, {"motion": {"out": "fade", "outFrames": 10}})
        ats = [kw.get("at") for command, kw in calls if command == "keyframe.set"]
        check("退场关键帧不落在 end 帧",
              ats and all(100 <= at <= 129 for at in ats), ats)
        calls[:] = []
        short = fx.Cue("x", 100, 104)
        fx._apply_legacy_motion(1, short, {"motion": {"out": "fade", "outFrames": 10}})
        ats = [kw.get("at") for command, kw in calls if command == "keyframe.set"]
        check("短剪辑不打越界退场键", all(100 <= at <= 103 for at in ats), ats)
        calls[:] = []
        fx._apply_legacy_motion(1, cue, {"motion": {"in": "pop"}})
        fx._apply_legacy_motion(1, cue, {"motion": {"in": "typewriter"}})
        ats = [kw.get("at") for command, kw in calls if command == "keyframe.set"]
        check("pop/typewriter 的关键字不引用未定义的 end",
              ats and all(100 <= at <= 129 for at in ats), ats)
    finally:
        fx.call = original


def test_state_location():
    print("状态文件位置")
    check("状态不在插件目录里", not os.path.abspath(fx.STATE_FILE).startswith(
        os.path.abspath(fx.PLUGIN_DIR) + os.sep), fx.STATE_FILE)


def test_fps_parsing():
    print("字幕文件按工程帧率")
    path = "/tmp/titlefx_selftest_fps.srt"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("1\n00:00:01:12 --> 00:00:02:00\n帧号\n")
    rows25 = fx.parse_subtitle_file(path, 25.0)
    rows50 = fx.parse_subtitle_file(path, 50.0)
    os.unlink(path)
    check("25fps 的帧号解释", abs(rows25[0][0] - 1.48) < 1e-9, rows25[0][0])
    check("50fps 的帧号解释", abs(rows50[0][0] - 1.24) < 1e-9, rows50[0][0])


def test_markers():
    print("标记配对")
    bodies = ["一", "二", "三"]
    cues, mode = mk.pair_markers([10, 20, 30, 40, 50, 60], 3, "auto", 25, bodies)
    check("交替配对", mode == "pair" and [(c.start, c.end) for c in cues] ==
          [(10, 20), (30, 40), (50, 60)], cues)
    cues, mode = mk.pair_markers([10, 30, 50], 3, "auto", 25, bodies)
    check("单点推断", mode == "single" and cues[0].end == 30 and cues[1].end == 50, cues)
    check("末句有长度", cues[2].end > cues[2].start, cues[2].end)


def test_export():
    print("导出")
    rows = [(0, 25, "第一行\n第二行"), (25, 50, "下一条")]
    srt = ex.write_srt(rows, 25)
    check("srt 序号", srt.startswith("1\n00:00:00,000 --> 00:00:01,000\n"), srt[:40])
    check("srt 条数", srt.count("-->") == 2, srt)
    vtt = ex.write_vtt(rows, 25)
    check("vtt 头", vtt.startswith("WEBVTT"), vtt[:20])
    ass = ex.write_ass(rows, 25, {"title": {"size": 52}}, (1920, 1080))
    check("ass 解析头", "[Script Info]" in ass and "[Events]" in ass, ass[:40])
    check("ass 换行", "第一行\\N第二行" in ass, ass[-200:])
    ass_v2 = ex.write_ass(rows, 25, {
        "layout": {"x": 0.5, "y": 0.11},
        "elements": [{"id": "sub", "kind": "text", "role": "subtitle", "to": "group",
                      "size": 58, "font": "Test Sans", "color": "#fff2a8", "bold": True,
                      "outlineColor": "#20103a", "outlineWidth": 5, "shadow": True}],
        "clips": [{"id": "subtitle", "role": "subtitle", "elements": ["sub"]}],
    }, (1920, 1080))
    check("ass 读 v2 字号", ",Test Sans,58," in ass_v2, ass_v2[:200])
    check("ass 颜色 BGR", ex.ass_color("#112233") == "&H00332211", ex.ass_color("#112233"))
    check("ass 用剪辑位置", "{\\an5\\pos(960,961)}" in ass_v2, ass_v2[-200:])
    check("ass 对齐改为居中", ",5,10,10,0,1" in ass_v2, ass_v2[:240])


def test_state_roundtrip():
    print("状态")
    saved = fx.STATE_FILE
    fx.STATE_FILE = "/tmp/titlefx_selftest.state.json"
    try:
        state = {"version": 1, "cues": [{"clip": 1, "text": "x"}]}
        fx.save_state(state)
        again = fx.load_state()
        check("状态可往返", again["cues"][0]["clip"] == 1, again)
        check("缺失时不报错", os.path.isfile(fx.STATE_FILE))
    finally:
        if os.path.isfile(fx.STATE_FILE):
            os.unlink(fx.STATE_FILE)
        fx.STATE_FILE = saved


def test_timing_presets():
    print("打轴台 Title 预设")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "plugin.json"), "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    entries = [item for item in manifest.get("presets") or []
               if str(item.get("id") or "").startswith("titlefx_")]
    check("插件包包含打轴台预设", len(entries) == 3,
          [item.get("id") for item in entries])
    markers = {}
    for entry in entries:
        path = os.path.join(root, entry["file"])
        check("预设文件存在：%s" % entry["id"], os.path.isfile(path), path)
        with open(path, "r", encoding="utf-8") as handle:
            recipe = json.load(handle)
        first = (recipe.get("commands") or [{}])[0]
        args = first.get("args") or {}
        check("预设先打标记：%s" % entry["id"],
              first.get("command") == "clip.set"
              and str(args.get("name") or "").startswith("titlefx:"),
              first)
        check("预设目标是当前剪辑：%s" % entry["id"],
              entry.get("target") == "clip", entry.get("target"))
        markers[entry["id"]] = str(args.get("name") or "")
    check("三类标记互不重复", len(set(markers.values())) == len(markers), markers)


def main():
    print("titlefx 自检（纯逻辑，不连 Kinoklip）")
    test_time()
    test_subtitle()
    test_cue_text()
    test_break()
    test_lanes()
    test_motion_frames()
    test_state_location()
    test_fps_parsing()
    test_markers()
    test_export()
    test_state_roundtrip()
    test_timing_presets()
    print("")
    if FAILED:
        print("%d 项未通过：%s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
