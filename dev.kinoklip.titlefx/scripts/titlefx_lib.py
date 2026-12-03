# SPDX-License-Identifier: GPL-3.0-or-later
"""Kinoklip 字幕特效插件的共用逻辑。

这个文件不是脚本入口：它被 scripts/ 下的几个脚本 import。规则部分（禁则断行、唱词格式、
QC 阈值、打轴配对）移植自 LibreTitle（MIT，Copyright (c) 2026 libretitle contributors）。

约定：
  * 时间是**时间轴帧**（整数）；字幕文件里的时间码在入口处按 fps 换算。
  * 字幕条是 **Title 剪辑**（不是字幕轨）：字幕轨不参与图层合成，挂不上特效。
  * 每个 cue 一条 Title 剪辑，落在专用的视频轨上（车道），一条轨道内不允许时间重叠。
"""

from __future__ import annotations

import html
import json
import os
import re

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(PLUGIN_DIR, "titlefx.config.json")
# 状态写在用户数据目录：插件目录在升级/重装时会被整目录替换，状态放里面会丢。
LEGACY_STATE_FILE = os.path.join(PLUGIN_DIR, "titlefx.state.json")
STATE_FILE = os.environ.get("TITLEFX_STATE") or os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
    "titlefx", "plugin-state.json")

DEFAULT_CONFIG = {
    "source": "media",          # media | text | tracks
    "media": "",                # media.list 里的字幕媒体 id / 名字（空 = 第一个）
    "text": "",                 # 唱词文本路径（相对插件目录或绝对路径）
    "text_format": "auto",      # auto | lines | pairs | timed_lines | single_timecode | numbered_table | timed_table
    "text_pairs": False,        # 打轴时把文本按“双行文本”读（一行中文一行译文）
    "markers_mode": "auto",     # 打轴：auto | pair（入/出交替）| single（单点推断）
    "style": "broadcast",       # styles/*.json 的 id
    "preset": "title_typewriter",  # title.add 的 preset（Effect 库 > Titles 的 id）
    "lanes": 3,                 # 用几条视频轨；0 = 只用 cfg["tracks"]
    "tracks": [],               # 显式轨道名，例如 ["V10","V11"]；非空时覆盖 lanes
    "plate_track": "",          # 底板轨（显式，例如 "V1"）；空 = 不铺底板
    "offset": 0,                # 所有 cue 整体后移的帧数（可为负）
    "gap": 2,                   # 同轨两条字幕之间至少留的帧数
    "max_lines": 2,
    "max_line_chars": 42,
    "cps": 20.0,
    "min_seconds": 0.833,
    "max_seconds": 7.0,
    "batch": 50,                # 一次运行最多生成多少条（撤销/超时保护）
    "cursor": 0,                # 批处理游标（上一次没做完时脚本会把它写回来）
    "rebuild": False,           # True = 先删掉上一次生成的（同轨道）再重建
    "dry_run": False,           # 只报告，不修改工程
    "export_path": "",          # 导出路径；空 = 工程旁边与工程同名
}

# ---------------------------------------------------------------------------
# 命令桥
# ---------------------------------------------------------------------------


def bridge():
    import kinoklip  # 由 Kinoklip 注入（resources/plugin-sdk/kinoklip.py）
    return kinoklip


def call(command, _args=None, **kwargs):
    args = dict(_args or {})
    args.update(kwargs)
    return bridge().call(command, args)


def log(*parts):
    bridge().log(*parts)


class Abort(Exception):
    """给用户看的失败：脚本以非零退出，Kinoklip 的 Scripts 窗口显示这句话。"""


# ---------------------------------------------------------------------------
# 配置与状态
# ---------------------------------------------------------------------------


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    env = {
        "source": "TITLEFX_SOURCE",
        "media": "TITLEFX_MEDIA",
        "text": "TITLEFX_TEXT",
        "style": "TITLEFX_STYLE",
        "preset": "TITLEFX_PRESET",
    }
    for key, name in env.items():
        value = os.environ.get(name)
        if value:
            cfg[key] = value
    for key, name in (("lanes", "TITLEFX_LANES"), ("cursor", "TITLEFX_CURSOR"),
                      ("offset", "TITLEFX_OFFSET"), ("batch", "TITLEFX_BATCH")):
        value = os.environ.get(name)
        if value:
            cfg[key] = int(value)
    if os.environ.get("TITLEFX_DRY_RUN"):
        cfg["dry_run"] = os.environ["TITLEFX_DRY_RUN"] not in ("0", "", "false", "no")
    return cfg


def save_config_patch(patch):
    """把几个字段写回配置文件（批处理游标用），其余内容原样保留。"""
    cfg = {}
    if os.path.isfile(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    cfg.update(patch)
    with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def load_state():
    path = STATE_FILE
    if not os.path.isfile(path):
        # 老版本把状态写在插件目录里：能读到就继续用，下次保存自然迁到用户目录。
        path = LEGACY_STATE_FILE
    if not os.path.isfile(path):
        return {"version": 1, "cues": []}
    with open(path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    state.setdefault("version", 1)
    state.setdefault("cues", [])
    return state


def save_state(state):
    folder = os.path.dirname(STATE_FILE)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------


def stamp_to_seconds(text, fps):
    """'00:01:02,500' / '00:01:02.500' / '00:01:02:12'（帧）/ '12.5' → 秒。"""
    value = (text or "").strip()
    if not value:
        raise ValueError("empty time")
    if ":" not in value:
        return float(value.replace(",", "."))
    parts = value.replace(",", ".").split(":")
    if len(parts) == 4:
        hours, minutes, seconds, frames = parts
        return (int(hours) * 3600 + int(minutes) * 60 + int(seconds)
                + float(frames) / max(float(fps), 1.0))
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    raise ValueError("not a time: %r" % text)


def seconds_to_frames(seconds, fps):
    return int(round(float(seconds) * float(fps)))


def frames_to_srt(frames, fps, comma=True):
    frames = max(0, int(frames))
    seconds = frames / float(fps)
    ms = int(round(seconds * 1000.0))
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    secs, ms = divmod(ms, 1000)
    sep = "," if comma else "."
    return "%02d:%02d:%02d%s%03d" % (hours, minutes, secs, sep, ms)


def frames_to_ass(frames, fps):
    centis = int(round(max(0, int(frames)) / float(fps) * 100.0))
    hours, centis = divmod(centis, 360000)
    minutes, centis = divmod(centis, 6000)
    secs, centis = divmod(centis, 100)
    return "%d:%02d:%02d.%02d" % (hours, minutes, secs, centis)


# ---------------------------------------------------------------------------
# 字幕文件
# ---------------------------------------------------------------------------

_TIMING = re.compile(r"(?P<a>[0-9:.,]+)\s*-->\s*(?P<b>[0-9:.,]+)")
_LEADING_TIME = re.compile(r"^\s*\d+:\d+")
_TAG = re.compile(r"<[^>]{0,40}>|\{\\[^}]{0,80}\}")
_SETTINGS = re.compile(r"\s+(align|line|position|size|region|vertical):\S+")


def decode_bytes(data):
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def clean_markup(text):
    text = _TAG.sub("", text)
    return html.unescape(text).strip()


def parse_subtitle_file(path, fps=25.0):
    """SRT 或 WebVTT → [(startSec, endSec, text)]，按文件顺序。

    fps 只影响带帧号的 `HH:MM:SS:FF` 写法；工程是多少帧就传多少，别写死 25。
    """
    with open(path, "rb") as fh:
        raw = decode_bytes(fh.read())
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n{2,}", raw):
        lines = [ln for ln in block.split("\n")]
        if not lines or not lines[0].strip():
            continue
        head = lines[0].strip()
        if head.upper().startswith("WEBVTT") or head.upper().startswith("NOTE"):
            continue
        index = 0
        while index < len(lines) and not _TIMING.search(lines[index]):
            index += 1
        if index >= len(lines):
            continue
        match = _TIMING.search(lines[index])
        first = match.group("a")
        second = _SETTINGS.sub("", match.group("b")).strip()
        body = "\n".join(lines[index + 1:])
        body = clean_markup(body)
        if not body:
            continue
        cues.append((stamp_to_seconds(first, fps), stamp_to_seconds(second, fps), body))
    return cues


def find_subtitle_media(cfg):
    """媒体池里的字幕媒体：返回 (名字, 路径)。"""
    items = call("media.list").get("media", [])
    subtitles = [i for i in items if i.get("kind") == "subtitle"]
    if not subtitles:
        raise Abort("媒体池里没有字幕文件。只想加一两句不用脚本："
                    "Effects > Titles > Text 新建一条（会自动选中），再双击预设「套用 · 播控」。"
                    "批量才需要文件：File > Import > Subtitle 导入 .srt/.vtt，"
                    "或把配置里的 source 改成 text。")
    wanted = (cfg.get("media") or "").strip()
    if wanted:
        for item in subtitles:
            if wanted in (item.get("id"), item.get("name")):
                return item
        raise Abort("媒体池里没有叫 %r 的字幕媒体" % wanted)
    return subtitles[0]


# ---------------------------------------------------------------------------
# 唱词文本（六种格式，移植自 LibreTitle cue_text.hpp 的约定）
# ---------------------------------------------------------------------------


def _cue_from_timed_line(line, fps):
    parts = line.split(None, 2)
    if len(parts) < 3:
        parts = line.split("\t", 2)
    if len(parts) != 3:
        return None
    return (stamp_to_seconds(parts[0], fps), stamp_to_seconds(parts[1], fps), parts[2])


def parse_cue_text(text, fmt, fps):
    """唱词文本 → [(startSec, endSec, text)]；没有时间码的行返回 start=end=-1。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if fmt == "auto":
        fmt = detect_cue_text_format(text)
    if fmt == "pairs":
        lines = [ln for ln in text.split("\n")]
        cues = []
        index = 0
        while index < len(lines):
            first = lines[index].strip()
            second = lines[index + 1].strip() if index + 1 < len(lines) else ""
            if first:
                body = first + ("\n" + second if second else "")
                cues.append((-1.0, -1.0, body))
            index += 2
        return cues
    if fmt in ("numbered_table", "timed_table"):
        cues = []
        for block in re.split(r"\n{2,}", text):
            lines = [ln for ln in block.split("\n") if ln.strip()]
            if not lines:
                continue
            if fmt == "numbered_table":
                lines = lines[1:]
            if not lines:
                continue
            head = lines[0].split("\t")
            if len(head) < 2:
                head = lines[0].split(None, 1)
            if len(head) < 2:
                continue
            cues.append((stamp_to_seconds(head[0], fps), stamp_to_seconds(head[1], fps),
                         "\n".join(lines[1:]).replace("\\\\", "\n")))
        return cues
    cues = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if fmt == "timed_lines":
            cue = _cue_from_timed_line(line, fps)
            if cue:
                cues.append(cue)
            continue
        if fmt == "single_timecode":
            parts = line.split(None, 1)
            if len(parts) == 2:
                cues.append((stamp_to_seconds(parts[0], fps), -1.0, parts[1].replace("\\\\", "\n")))
            continue
        cues.append((-1.0, -1.0, line.replace("\\\\", "\n")))
    if fmt == "single_timecode":
        # 出点 = 下一句的入点；末句按字数补。
        fixed = []
        for index, (start, _end, body) in enumerate(cues):
            if index + 1 < len(cues):
                end = cues[index + 1][0]
            else:
                end = start + max(1.5, len(body) / 4.0)
            fixed.append((start, end, body))
        return fixed
    return cues


def detect_cue_text_format(text):
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return "lines"
    if any("-->" in ln for ln in lines):
        return "timed_lines"
    timed = sum(1 for ln in lines if _LEADING_TIME.match(ln))
    if timed >= max(1, len(lines) // 2):
        return "timed_lines" if len(lines[0].split()) >= 3 else "single_timecode"
    if "\t" in text:
        return "timed_table"
    return "lines"


# ---------------------------------------------------------------------------
# 禁则断行（移植自 LibreTitle subcore/line_break.hpp，MIT）
# ---------------------------------------------------------------------------

_NO_LINE_START = set("，。、；：！？）】」』》〉,.;:!?)]}”’·…％℃")
_NO_LINE_END = set("（【「『《〈([{“‘")


def is_cjk(ch):
    code = ord(ch)
    return (0x2E80 <= code <= 0x303F or 0x3040 <= code <= 0x30FF
            or 0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF
            or 0xF900 <= code <= 0xFAFF or 0xAC00 <= code <= 0xD7AF
            or 0xFF00 <= code <= 0xFF60 or 0xFFE0 <= code <= 0xFFE6
            or 0x20000 <= code <= 0x2FA1F)


def may_start_line(ch):
    return ch not in _NO_LINE_START


def may_end_line(ch):
    return ch not in _NO_LINE_END


def line_break_positions(text):
    """可行的断行位置（升序，不含 0）。行首/行尾禁则都不违反才算。"""
    out = []
    for index in range(1, len(text)):
        left, right = text[index - 1], text[index]
        if not (left == " " or is_cjk(left) or is_cjk(right)):
            continue
        if not may_end_line(left) or not may_start_line(right):
            continue
        out.append(index)
    return out


def _best_break(text, limit):
    positions = [p for p in line_break_positions(text) if p <= limit]
    if positions:
        return positions[-1]
    space = text.rfind(" ", 0, limit + 1)
    if space > 0:
        return space
    return limit


def wrap_line(text, limit):
    out = []
    rest = text.strip()
    while len(rest) > limit:
        cut = _best_break(rest, limit)
        out.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        out.append(rest)
    return out


def wrap_text(text, max_chars, max_lines):
    """硬换行优先；每一段再按禁则折行。返回带 \\n 的文本（可能超过 max_lines，由 QC 报）。"""
    lines = []
    for hard in text.split("\n"):
        hard = hard.strip()
        if not hard:
            continue
        lines.extend(wrap_line(hard, max_chars))
    if not lines:
        return ""
    return "\n".join(lines)


def is_cjk_char(ch):
    return is_cjk(ch)


def count_reading_chars(text):
    """CPS 用的字数：码点计，跳过空格（调用方可决定是否计入标点）。"""
    return sum(1 for ch in text if not ch.isspace())


# ---------------------------------------------------------------------------
# cue 模型与车道
# ---------------------------------------------------------------------------


class Cue:
    __slots__ = ("text", "start", "end", "lane", "track", "clip", "plate", "source_id")

    def __init__(self, text, start=-1, end=-1, source_id=""):
        self.text = text
        self.start = start          # 帧；-1 = 还没有时间
        self.end = end
        self.lane = 0
        self.track = ""
        self.clip = 0
        self.plate = 0
        self.source_id = source_id

    @property
    def pending(self):
        return self.start < 0 or self.end <= self.start

    def duration(self):
        return max(0, self.end - self.start)

    def key(self):
        return (self.start, self.end, self.text)


def allocate_lanes(cues, lane_count, gap):
    """贪心装箱：先找已空闲的车道，找不到就放最早空出来的那条并记一次重叠。"""
    if lane_count < 1:
        lane_count = 1
    ends = [None] * lane_count
    overlaps = []
    for cue in cues:
        chosen = None
        for index in range(lane_count):
            if ends[index] is None or cue.start >= ends[index] + gap:
                chosen = index
                break
        if chosen is None:
            chosen = min(range(lane_count), key=lambda i: ends[i] if ends[i] is not None else -1)
            overlaps.append(cue)
        cue.lane = chosen
        ends[chosen] = cue.end
    return overlaps


# ---------------------------------------------------------------------------
# 样式（v2：layout + elements + clips + animation）
# ---------------------------------------------------------------------------

# 文本元素能写进 title.set 的字段（与 timing/titlefx_timing/template.py 的 TEXT_KEYS 一致）
TEXT_KEYS = ("size", "font", "color", "bold", "italic", "underline", "strikethrough",
             "align", "anchor", "tracking", "lineSpacing", "outlineColor", "outlineWidth",
             "shadow", "bgEnabled", "bgColor", "bgOpacity")

# 逐条生成时也用得上的可选文本参数（v2 模板不写，v1 样式可能带）
EXTRA_TEXT_KEYS = ("writeOnStart", "writeOnEnd", "scroll")

# 形状元素的字段 → 命令参数名
SHAPE_KEYS = (("shape", "shapeType"), ("w", "shapeWidth"), ("h", "shapeHeight"),
              ("radius", "cornerRadius"), ("fill", "color"), ("fillOpacity", "fillOpacity"),
              ("outlineColor", "outlineColor"), ("outlineWidth", "outlineWidth"),
              ("rotation", "layerRotation"), ("opacity", "layerOpacity"))

# 与 timing/data/animations/*.json 的四个内置动效保持一致；用户目录同名文件优先。
DEFAULT_ANIMATIONS = {
    "fade": {"in_frames": 6, "in_interp": "easeOut", "in_shift_y": 0, "in_scale": 0,
             "out_frames": 4, "out_interp": "easeIn"},
    "slide_up": {"in_frames": 8, "in_interp": "easeOut", "in_shift_y": -0.06, "in_scale": 0,
                 "out_frames": 4, "out_interp": "easeIn"},
    "slide_x": {"in_frames": 8, "in_interp": "easeOut", "in_shift_x": 0.08,
                "out_frames": 4, "out_interp": "easeIn"},
    "pop": {"in_frames": 10, "in_interp": "easeOut", "in_shift_y": 0, "in_scale": -12,
            "out_frames": 4, "out_interp": "easeIn"},
}


def style_dirs():
    """样式/模板查找顺序与打轴台一致：插件 styles → 插件 templates → 用户模板。"""
    return [
        os.path.join(PLUGIN_DIR, "styles"),
        os.path.join(PLUGIN_DIR, "templates"),
        os.path.join(os.path.expanduser("~"), ".local", "share", "titlefx", "templates"),
    ]


def load_style(style_id):
    for folder in style_dirs():
        path = os.path.join(folder, "%s.json" % style_id)
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
    available = sorted({name[:-5] for folder in style_dirs() if os.path.isdir(folder)
                        for name in os.listdir(folder) if name.endswith(".json")})
    raise Abort("没有样式 %r（可用：%s）" % (style_id, ", ".join(available)))


def _value_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = ("%.4f" % value).rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def resolve_elements(style):
    """把 v2 的 `to/dx/dy` 解析成绝对 `(x, y)`；返回底 → 顶的元素列表。"""
    layout = style.get("layout") or {}
    group = {"x": float(layout.get("x", 0.5)), "y": float(layout.get("y", 0.1))}
    resolved = {}
    out = []
    for element in style.get("elements") or []:
        anchor = element.get("to") or "group"
        if anchor == "frame":
            parent = {"x": 0.5, "y": 0.5}
        elif anchor == "group":
            parent = group
        else:
            parent = resolved.get(anchor, group)
        x = float(parent["x"]) + float(element.get("dx") or 0)
        y = float(parent["y"]) + float(element.get("dy") or 0)
        item = dict(element, x=x, y=y)
        resolved[item.get("id")] = item
        out.append(item)
    return out


def subtitle_clip(style):
    """字幕剪辑定义（v2 的 clips[role=subtitle]），没有 v2 结构时返回空 dict。"""
    for item in style.get("clips") or []:
        if item.get("role") == "subtitle":
            return item
    return (style.get("clips") or [{}])[0]


def subtitle_parts(style):
    """按字幕剪辑的 `elements` 取图层：(文本元素, 其他元素)；跳过 `enabled: false`。"""
    elements = [item for item in resolve_elements(style) if item.get("enabled", True)]
    clip = None
    for item in style.get("clips") or []:
        if item.get("role") == "subtitle":
            clip = item
            break
    if clip is None and style.get("clips"):
        clip = style["clips"][0]
    if clip:
        wanted = set(clip.get("elements") or [])
        chosen = [item for item in elements if item.get("id") in wanted]
        if chosen:
            elements = chosen
    text = next((item for item in elements if item.get("kind") == "text"), None)
    extras = [item for item in elements if item is not text]
    return text, extras


def element_text(element, cue):
    """额外文本层的字：fixed: 前缀是常量，其余取 cue.text。"""
    bind = str(element.get("bind") or "")
    if bind.startswith("fixed:"):
        return bind[6:]
    if bind in ("", "cue.text"):
        return cue.text
    return str(element.get("text") or "")


def plate_source(style, cfg):
    """字幕剪辑声明的底板来源：generator > composition > media，轨道必须显式。

    `plate_track` 为空时不铺底板——批量脚本没有可靠办法猜“字幕轨下面那条”，
    猜错会盖住画面或压到别的剪辑。
    """
    if any(item.get("role") == "plate" and not item.get("enabled", True)
           for item in resolve_elements(style)):
        return None
    clip = subtitle_clip(style) or {}
    source = {}
    for key in ("media", "composition", "generator"):
        value = clip.get(key) or cfg.get("plate_" + key)
        if value:
            source[key] = value
    track = clip.get("plate_track") or cfg.get("plate_track") or ""
    if not track or not source:
        return None
    source["track"] = str(track)
    return source


def media_pool():
    return list(call("media.list").get("media") or [])


def find_media(value, pool):
    text = str(value)
    for item in pool:
        if text in (str(item.get("id") or ""), str(item.get("name") or ""),
                    str(item.get("path") or "")):
            return item
    return None


def generator_settings(source):
    if isinstance(source, dict):
        values = list(source.get("set") or [])
        for key, value in (source.get("params") or {}).items():
            values.append("%s=%s" % (key, value))
        return values
    return []


def place_plate(cue, source, pool, fps):
    """把一条底板放到 source["track"]；返回剪辑 id。失败抛 Abort，由调用方回滚。"""
    track = source["track"]
    start = int(cue.start)
    duration = max(1, int(cue.duration()))
    if source.get("generator"):
        value = source["generator"]
        generator = value.get("type") or value.get("id") if isinstance(value, dict) else value
        if not generator:
            raise Abort("底板生成器没有写 type/id")
        args = {"generator": generator, "track": track, "at": start, "duration": duration}
        values = generator_settings(value)
        if values:
            args["set"] = values
        result = call("generator.add", **args)
        clip_id = int((result.get("clip") or {}).get("id") or 0)
        if clip_id <= 0:
            raise Abort("generator.add 没有返回剪辑 id")
        return clip_id
    value = source.get("media") or source.get("composition")
    item = find_media(value, pool)
    if item is None:
        raise Abort("底板素材不在媒体池：%s（先在媒体池导入/建好）" % value)
    length = 0
    if item.get("durationUs") and fps:
        length = int(int(item["durationUs"]) * float(fps) / 1000000)
    use = min(duration, length) if length > 0 else duration
    result = call("clip.add", media=str(item.get("id") or ""), track=track, at=start,
                  **{"source-in": 0, "source-out": max(1, use)})
    clips = result.get("clips") or []
    clip_id = int((clips[0].get("id") if clips else 0) or 0)
    if clip_id <= 0:
        raise Abort("clip.add 没有返回底板剪辑 id")
    return clip_id


def text_element(style):
    """字幕用的文本元素（已解析绝对坐标）；v1 样式返回 None。"""
    text, _extras = subtitle_parts(style)
    return text


def text_params(element):
    out = []
    for key in TEXT_KEYS:
        if key not in element:
            continue
        value = element[key]
        if isinstance(value, str) and not value:
            continue            # 空字体名 = 用宿主默认，不写
        out.append("%s=%s" % (key, _value_text(value)))
    for key in EXTRA_TEXT_KEYS:
        if key in element:
            out.append("%s=%s" % (key, _value_text(element[key])))
    out.append("textPosX=%s" % _value_text(element.get("x", 0.5)))
    out.append("textPosY=%s" % _value_text(element.get("y", 0.1)))
    return out


def shape_params(element):
    out = []
    for key, param in SHAPE_KEYS:
        if key in element:
            out.append("%s=%s" % (param, _value_text(element[key])))
    out.append("textPosX=%s" % _value_text(element.get("x", 0.5)))
    out.append("textPosY=%s" % _value_text(element.get("y", 0.1)))
    return out


def title_set_list(style):
    """样式字典 → title.add/title.set 的 --set 列表（键名与 ParamKeys 一致）。

    v2 样式按 `clips[role=subtitle]` 的第一个文本元素取值；没有 `elements` 的旧样式
    仍按 `title` 字典读，避免用户手里的老文件直接失效。
    """
    if style.get("elements"):
        element = text_element(style)
        return text_params(element) if element else []
    title = style.get("title") or {}
    out = []
    for key in ("size", "font", "color", "bold", "italic", "underline", "strikethrough",
                "tracking", "lineSpacing", "align", "anchor", "textPosX", "textPosY",
                "outlineColor", "outlineWidth", "shadow", "bgEnabled", "bgColor", "bgOpacity",
                "writeOnStart", "writeOnEnd", "scroll"):
        if key in title:
            out.append("%s=%s" % (key, _value_text(title[key])))
    return out


def animation_spec(spec):
    """动画：字典直接用；名字先查用户覆盖，再落到内置四个动效。"""
    if isinstance(spec, dict):
        return spec
    name = str(spec or "").strip()
    if not name:
        return {}
    for folder in (
        # 用户覆盖（与打轴台同一目录）
        os.path.join(os.path.expanduser("~"), ".local", "share", "titlefx", "data", "animations"),
        # 仓库开发态：timing/data/animations 是权威定义；安装后这个路径不存在
        os.path.join(PLUGIN_DIR, "..", "timing", "data", "animations"),
    ):
        path = os.path.join(folder, "%s.json" % name)
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                pass
    return dict(DEFAULT_ANIMATIONS.get(name) or {})


def effect_set_list(effect):
    params = effect.get("params") or {}
    return ["%s=%s" % (key, _value_text(value)) for key, value in params.items()]


# ---------------------------------------------------------------------------
# 工程读写
# ---------------------------------------------------------------------------


def project_fps():
    info = call("project.info")
    return float(info.get("fps") or 25.0), int(info.get("width") or 1920), int(info.get("height") or 1080), info


def video_tracks():
    tracks = call("track.list").get("tracks", [])
    return [t for t in tracks if t.get("type") == "video"]


def target_tracks(cfg, create=True):
    """要用的轨道名列表（自下而上）。create=True 时缺轨就加；dry-run 只算名字。"""
    explicit = [t for t in (cfg.get("tracks") or []) if t]
    if explicit:
        names = [t["track"] for t in video_tracks()]
        missing = [t for t in explicit if t not in names]
        if missing:
            raise Abort("配置里的轨道不存在：%s（现有：%s）"
                        % (", ".join(missing), ", ".join(names) or "无"))
        return explicit, False
    lanes = max(1, int(cfg.get("lanes") or 1))
    videos = video_tracks()
    before = len(videos)
    if create:
        while len(videos) < lanes:
            call("track.add", type="video")
            videos = video_tracks()
    final = max(len(videos), lanes)
    names = ["V%d" % (final - lanes + 1 + i) for i in range(lanes)]
    created = create and len(videos) > before
    return names, created


def clips_on(track):
    return call("clip.list", track=track).get("clips", [])


def check_occupancy(tracks, cues, own_clip_ids, known=None):
    """目标轨道上不能压到别的剪辑（除了我们自己上一次生成的）。返回冲突列表。"""
    conflicts = []
    by_track = {}
    for cue in cues:
        by_track.setdefault(cue.track, []).append(cue)
    for track, list_in_track in by_track.items():
        if known is not None and track not in known:
            continue  # dry-run：这条轨道还没建，没有东西可压
        existing = clips_on(track)
        for clip in existing:
            if clip.get("id") in own_clip_ids:
                continue
            start = int(clip.get("start") or 0)
            end = start + int(clip.get("duration") or 0)
            for cue in list_in_track:
                if cue.start < end and start < cue.end:
                    conflicts.append((track, clip.get("id"), clip.get("kind"), cue.start, cue.end))
                    break
    return conflicts


def sort_cues(cues):
    return sorted(cues, key=lambda c: (c.start, c.end))


def clear_previous(state, tracks, dry):
    """rebuild：删掉上一次生成的、还在目标轨道上的字幕条。返回删除条数。"""
    live = [int(clip["id"]) for _entry, clip in title_entries(state)
            if clip.get("track") in tracks]
    live += [int(entry.get("plate") or 0) for entry in state.get("cues", [])
             if entry.get("plate")]
    live = [clip_id for clip_id in dict.fromkeys(live) if clip_id > 0]
    if not live:
        return 0
    if dry:
        return len(live)
    call("clip.delete", clip=[str(clip_id) for clip_id in live])
    removed = set(live)
    state["cues"] = [entry for entry in state.get("cues", [])
                     if int(entry.get("clip") or 0) not in removed]
    save_state(state)
    return len(live)


def describe_cue(cue):
    return "%d-%d %s" % (cue.start, cue.end, cue.text.replace("\n", " / "))


# ---------------------------------------------------------------------------
# 下发：把 cue 变成 Title 剪辑
# ---------------------------------------------------------------------------


def _apply_animation(clip_id, cue, anim, base, layer=0):
    """按 v2 `animation` 记录给一个图层打首尾关键帧（语义与打轴台逐条发布一致）。"""
    if not anim:
        return
    start = int(cue.start)
    duration = max(1, int(cue.duration()))
    in_frames = max(0, int(anim.get("in_frames") or 0))
    out_frames = max(0, int(anim.get("out_frames") or 0))
    in_interp = str(anim.get("in_interp") or "easeOut")
    out_interp = str(anim.get("out_interp") or "easeIn")
    hold = "hold"

    def key(param, offset, value, interp):
        call("keyframe.set", clip=clip_id, layer=layer, param=param,
             at=start + int(offset), value=_value_text(value), interp=interp)

    if 0 < in_frames < duration:
        key("layerOpacity", 0, 0, in_interp)
        if anim.get("in_shift_x") and base.get("x") is not None:
            key("textPosX", 0, float(base["x"]) + float(anim["in_shift_x"]), in_interp)
            key("textPosX", in_frames, base["x"], hold)
        if anim.get("in_shift_y") and base.get("y") is not None:
            key("textPosY", 0, float(base["y"]) + float(anim["in_shift_y"]), in_interp)
            key("textPosY", in_frames, base["y"], hold)
        if anim.get("in_scale") and base.get("size") is not None:
            key("size", 0, float(base["size"]) + float(anim["in_scale"]), in_interp)
            key("size", in_frames, base["size"], hold)
        key("layerOpacity", in_frames, 100, hold)
    else:
        key("layerOpacity", 0, 100, hold)
    if 0 < out_frames < duration:
        last = duration - 1
        key("layerOpacity", max(0, last - out_frames), 100, out_interp)
        key("layerOpacity", last, 0, hold)


def _apply_legacy_motion(clip_id, cue, style):
    """旧的 `motion` 记录（v1 样式）：保留原样，避免用户手里的老样式失效。"""
    motion = style.get("motion") or {}
    kind_in = motion.get("in") or "none"
    frames_in = max(1, int(motion.get("inFrames") or 12))
    kind_out = motion.get("out") or "none"
    frames_out = max(1, int(motion.get("outFrames") or 10))

    start = cue.start
    end = cue.end
    last = max(start, cue.end - 1)      # 关键帧 at 必须落在 [start, start+duration-1]
    tail = max(start + 1, last - frames_out)

    if kind_in == "fade":
        call("keyframe.set", clip=clip_id, param="opacity", at=start, value="0")
        call("keyframe.set", clip=clip_id, param="opacity", at=start + frames_in, value="100", interp="easeOut")
    elif kind_in == "pop":
        call("keyframe.set", clip=clip_id, param="opacity", at=start, value="0")
        call("keyframe.set", clip=clip_id, param="opacity", at=min(start + frames_in, end - 1), value="100", interp="easeOut")
        call("keyframe.set", clip=clip_id, param="zoomX", at=start, value="0.82")
        call("keyframe.set", clip=clip_id, param="zoomX", at=min(start + frames_in, end - 1), value="1", interp="easeOut")
        call("keyframe.set", clip=clip_id, param="zoomY", at=start, value="0.82")
        call("keyframe.set", clip=clip_id, param="zoomY", at=min(start + frames_in, end - 1), value="1", interp="easeOut")
    elif kind_in in ("slideUp", "slideDown"):
        offset = 40 if kind_in == "slideUp" else -40
        call("keyframe.set", clip=clip_id, param="opacity", at=start, value="0")
        call("keyframe.set", clip=clip_id, param="opacity", at=min(start + frames_in, end - 1), value="100", interp="easeOut")
        call("keyframe.set", clip=clip_id, param="posY", at=start, value=str(offset))
        call("keyframe.set", clip=clip_id, param="posY", at=min(start + frames_in, end - 1), value="0", interp="easeOut")
    elif kind_in == "typewriter":
        call("keyframe.set", clip=clip_id, param="writeOnEnd", at=start, value="0")
        call("keyframe.set", clip=clip_id, param="writeOnEnd",
             at=min(start + frames_in, end - 1), value="1", interp="linear")

    if kind_out == "fade" and last - start > frames_out:
        call("keyframe.set", clip=clip_id, param="opacity", at=tail, value="100")
        call("keyframe.set", clip=clip_id, param="opacity", at=last, value="0", interp="easeIn")


def apply_motion(clip_id, cue, style, base=None):
    """入场/退场关键帧：v2 用 `animation`，老样式退回 `motion`。

    写死帧数，所以拖过剪辑边界后要重跑一次；`in_frames` 比整句还长时退化为硬切。
    """
    anim = animation_spec(style.get("animation"))
    if anim:
        _apply_animation(clip_id, cue, anim, base or {})
        return
    _apply_legacy_motion(clip_id, cue, style)


def ensure_plate_bottom(clip_id, plate_id):
    """底板必须在文字下面：先查层序，需要才移动（已是最底时 layer_move 会报错）。"""
    if plate_id <= 0:
        return
    layers = call("title.layer_list", clip=clip_id).get("layers") or []
    order = [int(item.get("index") or 0) for item in layers]
    try:
        index = order.index(plate_id)
    except ValueError:
        return
    if index > 0:
        call("title.layer_move", clip=clip_id, layer=plate_id, by=-index)


def emit_cue(cue, style, cfg, plate=None, pool=None, fps=25.0):
    text, extras = subtitle_parts(style) if style.get("elements") else (None, [])
    text = text or {}
    args = {
        "preset": cfg.get("preset") or "title_typewriter",
        "track": cue.track,
        "at": int(cue.start),
        "duration": int(max(1, cue.duration())),
        "text": cue.text,
        "set": title_set_list(style),
    }
    result = call("title.add", **args)
    clip_id = int((result.get("clip") or {}).get("id") or 0)
    if clip_id <= 0:
        raise Abort("title.add 没有返回剪辑 id：%r" % (result,))
    cue.clip = clip_id

    apply_motion(clip_id, cue, style, base=text)

    # 底板/其他形状：按 clip 的 elements 顺序加层，底板最后压回最底。
    # 额外文本层（例如人名条的职务）不在批量生成里出现，这里只处理形状。
    plate_id = 0
    for element in extras:
        if element.get("kind") == "text":
            shown = element_text(element, cue)
            if not shown:
                continue
            layer = call("title.layer_add", clip=clip_id, kind="text",
                         duplicate=0, text=shown)
            layer_id = int(layer.get("layer") or 0)
            if layer_id <= 0:
                continue
            call("title.layer_set", clip=clip_id, layer=layer_id, visible=True,
                 set=text_params(element))
            _apply_animation(clip_id, cue,
                             animation_spec(element.get("animation") or style.get("animation")),
                             element, layer=layer_id)
            continue
        if element.get("kind") != "shape":
            continue
        layer = call("title.layer_add", clip=clip_id, kind="shape",
                     shape=element.get("shape", "rect"),
                     set=shape_params(element))
        layer_id = int(layer.get("layer") or 0)
        if layer_id <= 0:
            continue
        if element.get("role") == "plate":
            plate_id = layer_id
        _apply_animation(clip_id, cue,
                         animation_spec(element.get("animation") or style.get("animation")),
                         element, layer=layer_id)
    if plate_id:
        ensure_plate_bottom(clip_id, plate_id)

    # 顶层 effects 是全样式共用，clip.effects 是这一条剪辑自己的；两处都要发。
    clip_spec = subtitle_clip(style)
    effects = list(style.get("effects") or []) + list(clip_spec.get("effects") or [])
    for effect in effects:
        effect_args = {"clip": clip_id, "type": effect.get("type")}
        values = effect_set_list(effect)
        if values:
            effect_args["set"] = values
        call("effect.add", **effect_args)

    if plate:
        cue.plate = place_plate(cue, plate, pool or [], fps)
    return clip_id


def build(cues, cfg, state=None, style=None):
    """公共入口：断行 → 车道 → 安全检查 → 下发 → 状态。返回统计字典。"""
    style = style or load_style(cfg.get("style") or "broadcast")
    dry = bool(cfg.get("dry_run"))

    # 先处理 cue（断行、位移、过滤），全都不可用时直接报错，不动工程。
    offset = int(cfg.get("offset") or 0)
    pending = []
    for cue in cues:
        if cue.pending:
            continue
        cue.start = max(0, int(cue.start) + offset)
        cue.end = max(cue.start + 1, int(cue.end) + offset)
        cue.text = wrap_text(cue.text, int(cfg.get("max_line_chars") or 42),
                             int(cfg.get("max_lines") or 2))
        if cue.text:
            pending.append(cue)
    pending = sort_cues(pending)
    if not pending:
        untimed = sum(1 for cue in cues if cue.pending)
        if untimed:
            raise Abort("这 %d 条都没有时间码。打轴请用「标记转字幕」，"
                        "或把 text_format 换成带时间码的格式（timed_lines / single_timecode）。" % untimed)
        raise Abort("没有可用的 cue（文本为空，或 offset 把整段推到了时间轴之外）")

    tracks, created = target_tracks(cfg, create=not dry)
    overlaps = allocate_lanes(pending, len(tracks), int(cfg.get("gap") or 0))
    if overlaps and not cfg.get("allow_overlaps"):
        raise Abort("车道不够：%d 条字幕挤不进 %d 条轨（%s）。加 lanes / tracks，"
                    "或把 allow_overlaps 设成 true 接受重叠。"
                    % (len(overlaps), len(tracks), ", ".join(tracks)))
    for cue in pending:
        cue.lane = min(cue.lane, len(tracks) - 1)
        cue.track = tracks[cue.lane]

    state = state or load_state()
    removed = 0
    if cfg.get("rebuild"):
        removed = clear_previous(state, tracks, dry)
        if removed:
            log("rebuild：先删掉 %d 条上一次生成的字幕%s" % (removed, "（预演）" if dry else ""))
    own = {int(entry.get("clip") or 0) for entry in state.get("cues", [])}
    known = {t["track"] for t in video_tracks()} if dry else None
    conflicts = check_occupancy(tracks, pending, own, known)
    if conflicts:
        detail = "; ".join("%s 上的剪辑 %s (%s) 与 %d-%d 重叠" % c for c in conflicts[:5])
        raise Abort("目标轨道上有别的剪辑，先换轨道或清出位置：%s" % detail)

    batch = max(1, int(cfg.get("batch") or 50))
    cursor = max(0, int(cfg.get("cursor") or 0))
    window = pending[cursor:cursor + batch]
    if not window:
        raise Abort("cursor=%d 已经超过 %d 条 cue，没有要做的了" % (cursor, len(pending)))

    plate = plate_source(style, cfg)
    pool = []
    fps = project_fps()[0]
    if plate:
        names = {t["track"] for t in video_tracks()}
        if plate["track"] not in names:
            raise Abort("plate_track=%s 不存在（现有：%s）"
                        % (plate["track"], ", ".join(sorted(names)) or "无"))
        if plate["track"] in tracks:
            raise Abort("plate_track=%s 是字幕轨，底板要放到字幕下面的一条轨"
                        % plate["track"])
        own_plates = {int(entry.get("plate") or 0) for entry in state.get("cues", [])}
        for existing in clips_on(plate["track"]):
            if int(existing.get("id") or 0) in own_plates:
                continue
            start = int(existing.get("start") or 0)
            end = start + int(existing.get("duration") or 0)
            for cue in window:
                if cue.start < end and start < cue.end:
                    raise Abort("底板轨 %s 上的剪辑 %s 与 %d-%d 重叠"
                                % (plate["track"], existing.get("id"), cue.start, cue.end))
        pool = media_pool()

    if dry:
        for cue in window:
            log("[dry-run] %s  %s" % (cue.track, describe_cue(cue)))
        return {"planned": len(pending), "emitted": 0, "dry_run": True,
                "overlaps": len(overlaps), "tracks": tracks, "created_tracks": created,
                "removed": removed}

    emitted = 0
    for cue in window:
        try:
            emit_cue(cue, style, cfg, plate=plate, pool=pool, fps=fps)
        except Exception as error:  # 一条失败不该留下半截工程
            for clip_id, label in ((cue.clip, "剪辑"), (cue.plate, "底板")):
                if not clip_id:
                    continue
                try:
                    call("clip.delete", clip=[str(clip_id)])
                    log("回滚未完成的%s %s" % (label, clip_id))
                except Exception:
                    pass
            cue.clip = 0
            cue.plate = 0
            log("停止于 %s：%s" % (describe_cue(cue), error))
            break
        emitted += 1
        if emitted % 10 == 0:
            log("  已生成 %d / %d" % (emitted, len(window)))

    state["cues"] = state.get("cues", [])
    for cue in window[:emitted]:
        entry = {"clip": cue.clip, "track": cue.track, "start": cue.start,
                 "end": cue.end, "text": cue.text, "lane": cue.lane, "plate": cue.plate}
        replaced = False
        for old in state["cues"]:
            if old.get("clip") == cue.clip:
                old.update(entry)
                replaced = True
                break
        if not replaced:
            state["cues"].append(entry)
    state["style"] = style.get("id")
    state["preset"] = cfg.get("preset")
    save_state(state)

    next_cursor = cursor + emitted
    if next_cursor < len(pending):
        save_config_patch({"cursor": next_cursor})
    elif cursor:
        save_config_patch({"cursor": 0})

    return {"planned": len(pending), "emitted": emitted, "cursor": cursor,
            "next_cursor": next_cursor if next_cursor < len(pending) else 0,
            "remaining": max(0, len(pending) - next_cursor), "overlaps": len(overlaps),
            "tracks": tracks, "created_tracks": created, "removed": removed,
            "dry_run": False}


def report(result):
    log("计划 %d 条，本次生成 %d 条%s" % (
        result["planned"], result["emitted"],
        "（dry-run，未修改工程）" if result.get("dry_run") else ""))
    if result.get("removed"):
        log("rebuild 删除了 %d 条上一次生成的字幕" % result["removed"])
    log("轨道：%s%s" % (", ".join(result["tracks"]),
                       "（本次新建）" if result.get("created_tracks") else ""))
    if result.get("overlaps"):
        log("注意：%d 条 cue 在 %d 条车道上仍然重叠，QC 会报出来" % (result["overlaps"], len(result["tracks"])))
    if result.get("remaining"):
        log("还有 %d 条没做：再运行一次本脚本即可（cursor=%d）"
            % (result["remaining"], result["next_cursor"]))
    log("状态文件：%s" % STATE_FILE)


# ---------------------------------------------------------------------------
# 反向读取：工程里的字幕条
# ---------------------------------------------------------------------------


def title_entries(state):
    """状态文件里的字幕条，仍存在于工程中的那些 → [(entry, clipDict)]。"""
    live = {}
    for track in video_tracks():
        name = track["track"]
        for clip in clips_on(name):
            if clip.get("kind") == "title":
                clip = dict(clip)
                clip.setdefault("track", name)
                live[int(clip["id"])] = clip
    out = []
    for entry in state.get("cues", []):
        clip = live.get(int(entry.get("clip") or 0))
        if clip:
            out.append((entry, clip))
    return out


def clip_text(clip_id):
    layers = call("title.layer_list", clip=clip_id).get("layers", [])
    for layer in layers:
        if layer.get("kind") == "text" and layer.get("index") == 0:
            return layer.get("text") or ""
    return layers[0].get("text") if layers else ""


def collect_entries(state, cfg=None):
    """要检查/导出的字幕条，按来源返回 (entries, 来源说明)。

    优先用状态文件（批量脚本记的）；没有状态时退回“轨道上的全部 Title”，
    这样用预设手动做的那几条也能直接检查和导出。
    """
    entries = title_entries(state)
    if entries:
        return entries, "状态文件"
    only = [t for t in ((cfg or {}).get("tracks") or []) if t]
    out = []
    for track in video_tracks():
        name = track["track"]
        if only and name not in only:
            continue
        for clip in clips_on(name):
            if clip.get("kind") != "title":
                continue
            clip = dict(clip)
            clip.setdefault("track", name)
            out.append(({"clip": int(clip["id"]), "text": ""}, clip))
    out.sort(key=lambda pair: int(pair[1].get("start") or 0))
    return out, ("轨道 %s 上的 Title" % ", ".join(only) if only else "时间轴上全部 Title")


def project_base_path(info):
    path = info.get("path") or ""
    if not path:
        return os.path.join(PLUGIN_DIR, "subtitles")
    folder = os.path.dirname(path)
    return os.path.join(folder, os.path.splitext(os.path.basename(path))[0])
