# SPDX-License-Identifier: GPL-3.0-or-later
"""cue 文档：打轴台的唯一真源。

时间一律是**时间线帧**（整数）。文档与工程并列存放：`<工程名>.titlefx.json`。

一个 cue 发布到 Kinoklip 之后记下 clip id 与"上次发布出去的快照"，用来做增量发布与
冲突检测（在 Kinoklip 里被手改过的文本能被发现）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import time
from dataclasses import dataclass, field

from . import paths as pathmod
from . import projectbind
from . import rules as rulemod
from . import template as tplmod

FORMAT = "titlefx-cues/1"
PLUGIN_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "io.github.monstorix.keytitler")
STYLE_DIR = os.path.join(PLUGIN_DIR, "styles")
# 模板 JSON：插件自带一份，用户另存的写在用户目录
TEMPLATE_DIRS = (
    os.path.join(PLUGIN_DIR, "templates"),
    os.path.join(pathmod.data_dir(), "templates"),
)


def round_half_up(value: float) -> int:
    """四舍五入（Python 的 round 是银行家舍入，半帧会跑偏）。"""
    return int(math.floor(float(value) + 0.5))


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------


def format_tc(frames: int, fps: float) -> str:
    """HH:MM:SS:FF（帧号按四舍五入后的整数帧率拆）。"""
    rate = max(1, int(round(fps)))
    frames = max(0, int(frames))
    ff = frames % rate
    total = frames // rate
    return "%02d:%02d:%02d:%02d" % (total // 3600, (total // 60) % 60, total % 60, ff)


def parse_time(text: str, fps: float) -> int | None:
    """'HH:MM:SS:FF' / 'MM:SS:FF' / '12.5'（秒）/ '125'（帧） → 帧。失败返回 None。"""
    value = (text or "").strip()
    if not value:
        return None
    rate = max(1, int(round(fps)))
    try:
        if ":" in value:
            parts = value.split(":")
            if len(parts) == 4:
                h, m, s, f = (int(part) for part in parts)
                return (h * 3600 + m * 60 + s) * rate + f
            if len(parts) == 3:
                m, s, f = (int(part) for part in parts)
                return (m * 60 + s) * rate + f
            return None
        if value.endswith("s"):
            return round_half_up(float(value[:-1]) * fps)
        number = float(value)
        return round_half_up(number) if number.is_integer() else round_half_up(number * fps)
    except ValueError:
        return None


def seconds_to_frames(seconds: float, fps: float) -> int:
    return round_half_up(float(seconds) * float(fps))


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------


@dataclass
class Cue:
    uid: int = 0            # 文档内稳定身份；卡片绑定用它，不用数组下标
    start: int = 0
    end: int = 0
    text: str = ""
    kind: str = ""          # "" | "vo"（正文）| "sync"（同期声）| "live"（现场声）
    content: str = ""       # 内容类型 id（导语/正文/同期声…）；空 = 按 kind 兼容旧文档
    paragraph: int = 0      # 稿件段落序号（0 = 手工输入/旧文档）；增量更新按它归组
    speaker: str = ""       # 同期声的说话人（不进字幕，只作备注）
    style: str = ""
    motion: str = ""
    clip: int = 0
    layer: int = 0          # 块模式：这一句在剪辑里的图层 id（0 = 未发布）
    block: int = 0          # 块模式下所属块的序号（0 = 还没发布）
    pub: dict | None = None  # 上次发布出去的快照

    def duration(self) -> int:
        return max(0, self.end - self.start)

    def chars(self) -> int:
        return sum(1 for ch in self.text if not ch.isspace())

    def cps(self, fps: float) -> float:
        seconds = self.duration() / max(float(fps), 1e-6)
        return self.chars() / seconds if seconds > 0 else 0.0

    def snapshot(self) -> dict:
        return {"start": self.start, "end": self.end, "text": self.text,
                "style": self.style, "motion": self.motion}

    def is_published(self, shown: str | None = None) -> bool:
        if self.clip <= 0 or not self.pub:
            return False
        # pub 里可能有额外字段（比如上屏用的去标点文本），只比快照里的键
        if not all(self.pub.get(key) == value for key, value in self.snapshot().items()):
            return False
        # 去标点开关、元素 bind 只改上屏文本：不传 shown 时维持原来的宽松判断
        return shown is None or self.pub.get("shown") == shown

    def to_json(self) -> dict:
        return {"uid": self.uid,
                "start": self.start, "end": self.end, "text": self.text,
                "kind": self.kind, "content": self.content,
                "paragraph": self.paragraph, "speaker": self.speaker,
                "style": self.style, "motion": self.motion,
                "clip": self.clip, "layer": self.layer, "block": self.block,
                "pub": self.pub}

    @staticmethod
    def from_json(data: dict) -> "Cue":
        cue = Cue()
        cue.uid = int(data.get("uid") or 0)
        cue.start = int(data.get("start") or 0)
        cue.end = int(data.get("end") or 0)
        cue.text = data.get("text") or ""
        cue.kind = data.get("kind") or ""
        cue.content = data.get("content") or ""
        cue.paragraph = int(data.get("paragraph") or 0)
        cue.speaker = data.get("speaker") or ""
        cue.style = data.get("style") or ""
        cue.motion = data.get("motion") or ""
        cue.clip = int(data.get("clip") or 0)
        cue.layer = int(data.get("layer") or 0)
        cue.block = int(data.get("block") or 0)
        cue.pub = data.get("pub") or None
        return cue


@dataclass
class Segment:
    """节目单的一段：只描述时间范围，不移动/拥有 cue 与 card。"""

    id: int = 0
    name: str = ""
    start: int = 0
    end: int = 0

    def contains(self, frame: int) -> bool:
        return self.start <= int(frame) < self.end

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "start": self.start, "end": self.end}

    @staticmethod
    def from_json(data: dict) -> "Segment":
        return Segment(id=int(data.get("id") or 0),
                       name=str(data.get("name") or ""),
                       start=int(data.get("start") or 0),
                       end=int(data.get("end") or 0))


@dataclass
class Card:
    """一张定时图文卡：人名条、标题条、滚动字幕、翻页公告。

    与 cue 共用同一条时间线（`start/end` 是时间线帧），但不参与断句/对轴：
    它只把模板里的 `fields` 填进去，发布成独立的一条（或几条）Title 剪辑。
    元素 id 就是字段名；`fields` 里的列表按行拼给滚动字幕。
    """

    id: int = 0
    kind: str = ""              # static | scroll | pages（模板里的 card.mode 优先）
    start: int = 0
    end: int = 0
    template: str = ""          # templates/cards/<id>.json
    fields: dict = field(default_factory=dict)
    track: str = ""             # 留空 = 自动分到图文轨
    transition: dict = field(default_factory=dict)  # pages：{"type": "wipe", "frames": 12}
    cue: int = -1               # 旧文档的绑定下标（仅兼容；新写入用 cue_uid）
    cue_uid: int = 0            # 绑定 cue 的稳定 uid（0 = 不绑定）
    positions: dict = field(default_factory=dict)   # 元素 id → {x, y, w, h} 覆盖
    clip_ids: list = field(default_factory=list)   # 上次发布生成的剪辑（发布时先删）
    sig: str = ""               # 上次发布的结构指纹（一致就跳过重建）
    lane_class: str = ""        # ""=按 kind 推导；subtitle/overlay/fullscreen/aux
    priority: int = 0           # 0=按车道默认；1..100 显式覆盖
    conflict: str = ""          # ""=按矩阵；stack/replace/suppress/error

    def duration(self) -> int:
        return max(0, self.end - self.start)

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind,
                "start": self.start, "end": self.end,
                "template": self.template, "fields": copy.deepcopy(self.fields),
                "track": self.track, "transition": copy.deepcopy(self.transition),
                "cue": self.cue, "cue_uid": self.cue_uid,
                "positions": copy.deepcopy(self.positions),
                "clip_ids": list(self.clip_ids), "sig": self.sig,
                "lane_class": self.lane_class, "priority": self.priority,
                "conflict": self.conflict}

    @staticmethod
    def from_json(data: dict) -> "Card":
        card = Card()
        card.id = int(data.get("id") or 0)
        card.kind = data.get("kind") or ""
        card.start = int(data.get("start") or 0)
        card.end = int(data.get("end") or 0)
        card.template = data.get("template") or ""
        card.fields = copy.deepcopy(data.get("fields") or {})
        card.track = data.get("track") or ""
        raw = data.get("transition")
        card.transition = copy.deepcopy(raw) if isinstance(raw, dict) else ({"type": raw} if raw else {})
        raw_cue = data.get("cue", -1)
        card.cue = -1 if raw_cue in (None, "") else int(raw_cue)
        card.cue_uid = int(data.get("cue_uid") or 0)
        card.positions = copy.deepcopy(data.get("positions") or {})
        card.clip_ids = [int(value) for value in data.get("clip_ids") or []]
        card.sig = str(data.get("sig") or "")
        card.lane_class = str(data.get("lane_class") or "")
        card.priority = int(data.get("priority") or 0)
        card.conflict = str(data.get("conflict") or "")
        return card


@dataclass
class Document:
    path: str = ""
    host: dict = field(default_factory=dict)  # 可选宿主绑定：{project, path, timeline}
    fps: float = 25.0
    anchor: int = 0                 # 发布偏移：文档 0 帧 → 时间线的第几帧
    anchor_published: int = -1      # 上次发布用的锚点；-1=没发布过，锚点变了要整体重建
    source: str = "file"            # timeline（从粗剪拼的）| file（直接打开的媒体）
    media: str = ""                 # timeline：拼出来的 WAV；file：源文件
    preset: str = "text_title"      # title.add 用的预设 id
    style: str = "broadcast"        # 默认样式 id
    language: str = "zh-Hans"      # 断句/判定规则的语言（data/languages/*.json）
    api: dict = field(default_factory=dict)   # 稿件来源：{id, ver, etag, fetched_at}
    tracks: list = field(default_factory=list)   # 发布用的视频轨（空 = 自动取最上面几条）
    lanes: int = 2
    mode: str = "block"             # block | clips
    block_max: int = 20             # 每块最多几句（纹理缓存 24）
    markers: bool = True            # 块模式发布时给每块加一个标记（时间线上看得见）
    save_after: bool = False        # 发布成功后让 Kinoklip 保存工程
    gap_frames: int = 2             # 回车步进时上一句提前这么多帧结束（0 = 首尾相接）
    snap_lead: int = 2              # 吸附后保留的前置帧（字幕先于话音）
    snap_window_ms: int = 200       # 吸附窗口：只在 ±这么多毫秒内找语音段起点
    qc_cps: float = 9.0             # 中文口径：每秒字数上限（拉丁 20）
    qc_line_chars: int = 20         # 单行字数上限
    qc_max_lines: int = 2
    cue_max_chars: int = 18         # 导入稿件时每句最多多少字（长句按分句符/连词补切）
    cue_default_seconds: float = 3.0  # 新建空句的默认时长（秒）
    clean_punctuation: bool = True  # 上屏时去标点（播出习惯）；文档里保留
    style_override: dict = field(default_factory=dict)   # 文档级样式覆盖（对话框改的项）
    nameplate: bool = False         # 同期声/现场声旁边加“姓名条”
    nameplate_track: str = ""       # 留空 = 自动选一条非字幕轨
    nameplate_template: str = ""    # 空=内置 data/nameplate.json；否则用户/插件 templates/nameplates/<id>
    nameplate_clips: list = field(default_factory=list)   # 上次生成的人名条剪辑（发布时先删）
    nameplate_sig: str = ""         # 上次人名条的结构指纹（一致就原地跳过，不反复重建）
    static_clips: list = field(default_factory=list)      # 固定文本剪辑（绑 fixed:…、不复制）
    static_sig: str = ""            # 上次固定文本的结构指纹
    aux_clips: list = field(default_factory=list)         # 非字幕逐条剪辑（copies: per_cue）
    aux_sig: str = ""               # 上次非字幕逐条的结构指纹
    plate_track: str = ""           # 字幕底板腾出来的轨（发布时自动记住）
    plate_clips: list = field(default_factory=list)
    plate_owners: dict = field(default_factory=dict)  # 底板剪辑 id → 属主（subtitle/nameplate/static/aux）
    nameplate_override: dict = field(default_factory=dict)  # 人名条的文档级覆盖（对话框改的项）
    cards: list = field(default_factory=list)      # 定时图文卡（人名条/标题条/滚动字幕/公告）
    segments: list = field(default_factory=list)   # 节目单段落；空 = 隐式“全片”
    card_lanes: int = 2         # 并排的图文轨数量（旧字段；lane_slots 为空时用它推导）
    lane_slots: dict = field(default_factory=dict)  # 图文车道槽位：aux/overlay/fullscreen
    card_clips: list = field(default_factory=list)  # 上次发布生成的卡片剪辑（用于清理）
    hidden_columns: list = field(default_factory=lambda: ["类型", "时长", "字数", "CPS"])
    latency_ms: int = 0
    cues: list = field(default_factory=list)
    retired: list = field(default_factory=list)   # 整理/重断时丢弃的剪辑 id，发布时删掉

    # ---- 基本 ----
    def timed(self) -> list:
        return [cue for cue in self.cues if cue.duration() > 0 and cue.text.strip()]

    def timed_cards(self) -> list:
        return sorted((card for card in self.cards if card.duration() > 0),
                      key=lambda card: (card.start, card.end))

    def ensure_defaults(self, style: str) -> None:
        for cue in self.cues:
            if not cue.style:
                cue.style = style
            if not cue.motion:
                cue.motion = "fade"

    # ---- 文件 ----
    def to_json(self) -> dict:
        data = {"format": FORMAT, "fps": self.fps, "anchor": self.anchor,
                "anchor_published": self.anchor_published,
                "source": self.source, "media": self.media,
                "preset": self.preset, "style": self.style, "language": self.language,
                "api": dict(self.api),
                "tracks": list(self.tracks), "lanes": self.lanes, "mode": self.mode,
                "block_max": self.block_max, "latency_ms": self.latency_ms,
                "markers": self.markers, "save_after": self.save_after,
                "gap_frames": self.gap_frames,
                "snap_lead": self.snap_lead, "snap_window_ms": self.snap_window_ms,
                "qc_cps": self.qc_cps, "qc_line_chars": self.qc_line_chars,
                "qc_max_lines": self.qc_max_lines, "cue_max_chars": self.cue_max_chars,
                "cue_default_seconds": self.cue_default_seconds,
                "clean_punctuation": self.clean_punctuation,
                "style_override": dict(self.style_override),
                "nameplate": self.nameplate, "nameplate_track": self.nameplate_track,
                "nameplate_template": self.nameplate_template,
                "nameplate_clips": list(self.nameplate_clips),
                "nameplate_sig": self.nameplate_sig,
                "static_clips": list(self.static_clips),
                "static_sig": self.static_sig,
                "aux_clips": list(self.aux_clips),
                "aux_sig": self.aux_sig,
                "plate_track": self.plate_track, "plate_clips": list(self.plate_clips),
                "plate_owners": dict(self.plate_owners),
                "nameplate_override": copy.deepcopy(self.nameplate_override),
                "cards": [card.to_json() for card in self.cards],
                "card_lanes": self.card_lanes,
                "card_clips": list(self.card_clips),
                "hidden_columns": list(self.hidden_columns),
                "retired": list(self.retired),
                "cues": [cue.to_json() for cue in self.cues]}
        if self.host:
            host = projectbind.normalize_binding(self.host)
            if host:
                data["host"] = host
        if self.segments:
            data["segments"] = [segment.to_json() for segment in self.segments]
        if self.lane_slots:
            data["lane_slots"] = {str(key): int(value)
                                  for key, value in self.lane_slots.items()}
        return data

    def save(self, path: str | None = None) -> str:
        target = path or self.path
        if not target:
            raise ValueError("document has no path")
        self.path = target
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(self.to_json(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        return target

    @staticmethod
    def load(path: str) -> "Document":
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        doc = Document(path=path)
        doc.fps = float(data.get("fps") or 25.0)
        doc.anchor = int(data.get("anchor") or 0)
        doc.anchor_published = int(data.get("anchor_published", -1)
                                   if data.get("anchor_published") is not None else -1)
        doc.source = data.get("source") or "file"
        doc.media = data.get("media") or ""
        doc.host = projectbind.normalize_binding(data.get("host") or {})
        doc.preset = data.get("preset") or "text_title"
        doc.style = data.get("style") or "broadcast"
        doc.language = data.get("language") or "zh-Hans"
        doc.api = dict(data.get("api") or {})
        doc.tracks = list(data.get("tracks") or [])
        doc.lanes = int(data.get("lanes") or 2)
        doc.mode = data.get("mode") or "block"
        doc.block_max = int(data.get("block_max") or 20)
        doc.markers = bool(data.get("markers", True))
        doc.save_after = bool(data.get("save_after", False))
        doc.gap_frames = int(data.get("gap_frames", 2))
        doc.snap_lead = int(data.get("snap_lead", 2))
        doc.snap_window_ms = int(data.get("snap_window_ms", 200))
        doc.qc_cps = float(data.get("qc_cps", 9.0))
        doc.qc_line_chars = int(data.get("qc_line_chars", 20))
        doc.qc_max_lines = int(data.get("qc_max_lines", 2))
        # 旧文档没有这个键时按语言取默认（英文 6 词、中文 18 字），
        # 不再一律写死 18。
        doc.cue_max_chars = int(data.get("cue_max_chars")
                                or cue_max_for_language(doc.language))
        doc.cue_default_seconds = min(
            10.0, max(0.5, float(data.get("cue_default_seconds") or 3.0)))
        doc.clean_punctuation = bool(data.get("clean_punctuation", True))
        doc.style_override = dict(data.get("style_override") or {})
        doc.nameplate = bool(data.get("nameplate", False))
        doc.nameplate_track = data.get("nameplate_track") or ""
        doc.nameplate_template = str(data.get("nameplate_template") or "")
        doc.nameplate_clips = [int(value) for value in data.get("nameplate_clips") or []]
        doc.nameplate_sig = str(data.get("nameplate_sig") or "")
        doc.static_clips = [int(value) for value in data.get("static_clips") or []]
        doc.static_sig = str(data.get("static_sig") or "")
        doc.aux_clips = [int(value) for value in data.get("aux_clips") or []]
        doc.aux_sig = str(data.get("aux_sig") or "")
        doc.plate_track = data.get("plate_track") or ""
        doc.plate_clips = [int(value) for value in data.get("plate_clips") or []]
        doc.plate_owners = {str(key): str(value)
                            for key, value in (data.get("plate_owners") or {}).items()}
        doc.nameplate_override = copy.deepcopy(data.get("nameplate_override") or {})
        doc.cards = [Card.from_json(item) for item in data.get("cards") or []]
        doc.segments = [Segment.from_json(item) for item in data.get("segments") or []]
        doc.card_lanes = max(1, int(data.get("card_lanes") or 2))
        doc.lane_slots = {str(key): max(0, int(value))
                          for key, value in (data.get("lane_slots") or {}).items()
                          if str(key) in ("aux", "overlay", "fullscreen")}
        doc.card_clips = [int(value) for value in data.get("card_clips") or []]
        doc.hidden_columns = list(data.get("hidden_columns") or ["类型", "时长", "字数", "CPS"])
        doc.latency_ms = int(data.get("latency_ms") or 0)
        doc.cues = [Cue.from_json(item) for item in data.get("cues") or []]
        doc.retired = [int(value) for value in data.get("retired") or []]
        doc.ensure_cue_uids()
        doc.sanitize_tracks()
        return doc

    def sanitize_tracks(self) -> bool:
        """旧文档可能把画面轨 V1 当字幕轨/人名条轨记下来。

        丢掉 V1 与其他非法记录；如果原来**只**记了画面轨，cue 上的发布
        引用也一并清掉（不删宿主剪辑，避免伤到画面）。返回是否有改动。
        """
        def usable(name) -> bool:
            return (isinstance(name, str) and name[:1] == "V" and name[1:].isdigit()
                    and int(name[1:]) >= 2)

        old_tracks = list(self.tracks)
        old_plate = self.nameplate_track
        old_plate_track = self.plate_track
        self.tracks = [name for name in self.tracks if usable(name)]
        if not usable(self.nameplate_track):
            self.nameplate_track = ""
        if not usable(self.plate_track):
            self.plate_track = ""
        changed = (self.tracks != old_tracks or self.nameplate_track != old_plate
                   or self.plate_track != old_plate_track)
        if changed and not self.tracks and "V1" in old_tracks:
            for cue in self.cues:
                cue.clip = 0
                cue.layer = 0
                cue.block = 0
                cue.pub = None
        return changed

    # ---- 编辑 ----
    def ensure_cue_uids(self) -> bool:
        """给旧文档/新插入的 cue 补稳定 uid；卡片的下标绑定迁移成 uid。"""
        used = set()
        next_uid = max([cue.uid for cue in self.cues] + [0]) + 1
        changed = False
        for cue in self.cues:
            if cue.uid <= 0 or cue.uid in used:
                cue.uid = next_uid
                next_uid += 1
                changed = True
            used.add(cue.uid)
        for card in self.cards:
            if not card.cue_uid and 0 <= card.cue < len(self.cues):
                card.cue_uid = self.cues[card.cue].uid
                changed = True
        return changed

    def insert(self, index: int, start: int, end: int, text: str = "", style: str = "") -> Cue:
        # style 留空 = 跟随文档样式；切换文档样式时这些句子会跟着变
        cue = Cue(uid=max([item.uid for item in self.cues] + [0]) + 1,
                  start=start, end=max(start + 1, end), text=text,
                  style=style, motion="fade")
        index = max(0, min(index, len(self.cues)))
        self.cues.insert(index, cue)
        return cue

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.cues):
            self.cues.pop(index)

    def retire_clip_ids(self, clip_ids) -> None:
        """把已删除对象留下的宿主剪辑 id 记进 retired，发布时先删。"""
        for value in clip_ids or []:
            try:
                clip_id = int(value)
            except (TypeError, ValueError):
                continue
            if clip_id > 0 and clip_id not in self.retired:
                self.retired.append(clip_id)

    def next_card_id(self) -> int:
        return max([card.id for card in self.cards] + [0]) + 1

    def card_by_id(self, card_id: int) -> "Card | None":
        for card in self.cards:
            if card.id == card_id:
                return card
        return None

    def sort_by_time(self) -> None:
        self.cues.sort(key=lambda cue: (cue.start, cue.end))

    def next_untimed(self, index: int) -> int:
        for pos in range(index + 1, len(self.cues)):
            if self.cues[pos].duration() <= 0:
                return pos
        return -1

    # ---- 导出 ----
    def to_srt(self) -> str:
        out = []
        number = 0
        for cue in self.cues:
            if cue.duration() <= 0 or not cue.text.strip():
                continue
            number += 1
            out.append("%d\n%s --> %s\n%s\n" % (
                number, srt_stamp(cue.start, self.fps), srt_stamp(cue.end, self.fps), cue.text))
        return "\n".join(out)

    def write_srt(self, path: str) -> str:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(self.to_srt())
        return path


def srt_stamp(frames: int, fps: float) -> str:
    ms = int(math.floor(max(0, frames) / max(float(fps), 1e-6) * 1000.0 + 0.5))
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (hours, minutes, seconds, ms)


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------


def _json_dirs() -> list:
    """样式/模板的查找路径：用户模板优先，其次插件样式与模板。"""
    return [template_dir(), STYLE_DIR, TEMPLATE_DIRS[0]]


def _template_dirs(usage: str | None = None) -> list:
    """按用途给出查找目录；图文卡/人名条只在各自的子目录里找。"""
    if usage == "card":
        return [os.path.join(template_dir(), "cards"),
                os.path.join(TEMPLATE_DIRS[0], "cards")]
    if usage == "nameplate":
        return [os.path.join(template_dir(), "nameplates"),
                os.path.join(TEMPLATE_DIRS[0], "nameplates")]
    return _json_dirs()


def load_template(template_id: str, usage: str | None = None):
    """统一模板加载：返回 (模板, 来源) 或 None。

    usage 为 subtitle/card/nameplate；不传则接受任意用途。用户目录优先，
    因此用户另存的同名模板会覆盖插件自带模板。
    """
    name = str(template_id or "").strip()
    if name.startswith("cards/"):
        name = name[len("cards/"):]
    if not name:
        return None
    if usage == "nameplate":
        for folder in _template_dirs("nameplate"):
            path = os.path.join(folder, "%s.json" % name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    loaded = tplmod.normalize(json.load(handle))
            except (OSError, ValueError):
                continue
            if tplmod.infer_usage(loaded) != "nameplate":
                continue
            source = "user" if os.path.dirname(path).startswith(template_dir()) else "plugin"
            return loaded, source
        if name in ("", "default"):
            return tplmod.normalize(load_nameplate()), "plugin"
        return None
    for folder in _template_dirs(usage):
        path = os.path.join(folder, "%s.json" % name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = tplmod.normalize(json.load(handle))
        except (OSError, ValueError):
            continue
        actual = tplmod.infer_usage(loaded)
        if usage is not None and actual != usage:
            continue
        source = "user" if os.path.dirname(path) in (
            template_dir(), os.path.join(template_dir(), "cards")) else "plugin"
        return loaded, source
    return None


def style_ids() -> list:
    found = []
    for folder in _json_dirs():
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not name.endswith(".json"):
                continue
            stem = name[:-5]
            if stem in found:
                continue
            loaded = load_template(stem, "subtitle")
            if loaded is not None:
                found.append(stem)
    return sorted(found)


def load_style(style_id: str) -> dict:
    loaded = load_template(style_id, "subtitle")
    if loaded is not None:
        return loaded[0]
    return tplmod.blank_template(style_id)


def card_dirs() -> list:
    """图文卡模板：插件/用户 templates 目录下的 `cards/` 子目录。"""
    return _template_dirs("card")


def insert_types() -> list:
    """主界面“在当前位置新建”的类型目录；只描述默认值，不持有内容。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "insert_types.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    return [dict(item) for item in data.get("types") or [] if isinstance(item, dict)]


def card_template_ids() -> list:
    found = []
    for folder in card_dirs():
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(".json") and name[:-5] not in found:
                found.append(name[:-5])
    return sorted(found)


def is_user_card_template(template_id: str) -> bool:
    """只在用户目录里存在（可改名/删除）。"""
    return os.path.isfile(os.path.join(card_template_dir(), "%s.json" % template_id))


def template_entries(usage: str | None = None) -> list:
    """统一模板清单：字幕样式 + 图文卡模板，供模板库一次列出。

    返回 [{id, usage, name, source, builtin, asset, driver, presentation}]；
    usage 只是资产归属，driver/presentation 描述它怎么发布；同名时各自独立。
    """
    entries = []
    if usage in (None, "", "subtitle"):
        for style_id in style_ids():
            loaded = load_template(style_id, "subtitle")
            template, source = loaded if loaded else (load_style(style_id), "plugin")
            builtin = source != "user"
            entries.append({"id": style_id, "usage": "subtitle",
                            "name": str(template.get("name") or style_id),
                            "source": source,
                            "builtin": builtin,
                            "asset": tplmod.template_asset(template),
                            "driver": tplmod.infer_driver(template),
                            "presentation": tplmod.presentation_of(template)})
    if usage in (None, "", "card"):
        for card_id in card_template_ids():
            loaded = load_template(card_id, "card")
            template, source = loaded if loaded else (load_card_template(card_id), "plugin")
            builtin = source != "user"
            entries.append({"id": card_id, "usage": "card",
                            "name": str(template.get("name") or card_id),
                            "source": source,
                            "builtin": builtin,
                            "asset": tplmod.template_asset(template),
                            "driver": tplmod.infer_driver(template),
                            "presentation": tplmod.presentation_of(template)})
    if usage in (None, "", "nameplate"):
        for nameplate_id in nameplate_template_ids():
            template = load_nameplate_template(nameplate_id)
            builtin = nameplate_id == "default" and not is_user_nameplate_template(nameplate_id)
            entries.append({"id": nameplate_id, "usage": "nameplate",
                            "name": str(template.get("name") or nameplate_id),
                            "source": "plugin" if builtin else "user",
                            "builtin": builtin,
                            "asset": tplmod.template_asset(template),
                            "driver": tplmod.infer_driver(template),
                            "presentation": tplmod.presentation_of(template)})
    return entries


def load_card_template(template_id: str) -> dict:
    """读 `templates/cards/<id>.json`；找不到返回空 dict，由发布器报缺口。"""
    loaded = load_template(template_id, "card")
    if loaded is not None:
        return loaded[0]
    return {}


def card_template_dir() -> str:
    """用户另存的卡片模板目录：`<用户数据目录>/templates/cards`。"""
    return os.path.join(TEMPLATE_DIRS[-1], "cards")


def unique_card_template_id(base: str) -> str:
    """把用户输入变成不冲突的模板 id（文件名）。"""
    stem = "".join(char for char in str(base or "").strip()
                   if char.isalnum() or char in "_-")
    stem = stem or "card"
    used = set(card_template_ids())
    if stem not in used:
        return stem
    index = 2
    while "%s_%d" % (stem, index) in used:
        index += 1
    return "%s_%d" % (stem, index)


def save_card_template(template_id: str, template: dict, name: str = "",
                       folder: str | None = None) -> str:
    """把编辑中的卡片模板另存到用户目录；返回写入的路径。"""
    target_dir = folder or card_template_dir()
    os.makedirs(target_dir, exist_ok=True)
    data = tplmod.normalize(copy.deepcopy(template or {}))
    data["id"] = "cards/%s" % template_id
    data["name"] = name or template_id
    data["template"] = True
    data["usage"] = "card"
    path = os.path.join(target_dir, "%s.json" % template_id)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def nameplate_template_dir() -> str:
    """用户人名条模板目录：`<用户数据目录>/templates/nameplates`。"""
    return os.path.join(TEMPLATE_DIRS[-1], "nameplates")


def nameplate_template_ids() -> list:
    """内置 `default` + 用户/插件 `templates/nameplates/*.json`。"""
    found = []
    for folder in _template_dirs("nameplate"):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(".json") and name[:-5] not in found:
                found.append(name[:-5])
    found = [name for name in found if name != "default"]
    return ["default"] + sorted(found)


def is_user_nameplate_template(template_id: str) -> bool:
    return os.path.isfile(os.path.join(nameplate_template_dir(),
                                       "%s.json" % template_id))


def load_nameplate_template(template_id: str = "default") -> dict:
    """读人名条模板；`default` 找不到用户覆盖时回落到 `data/nameplate.json`。"""
    name = str(template_id or "default").strip() or "default"
    for folder in _template_dirs("nameplate"):
        path = os.path.join(folder, "%s.json" % name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = tplmod.normalize(json.load(handle))
        except (OSError, ValueError):
            continue
        if tplmod.infer_usage(loaded) == "nameplate":
            return loaded
    if name == "default":
        return tplmod.normalize(load_nameplate())
    return {}


def unique_nameplate_template_id(base: str) -> str:
    stem = "".join(char for char in str(base or "").strip()
                   if char.isalnum() or char in "_-")
    stem = stem or "nameplate"
    used = set(nameplate_template_ids())
    if stem not in used:
        return stem
    index = 2
    while "%s_%d" % (stem, index) in used:
        index += 1
    return "%s_%d" % (stem, index)


def save_nameplate_template(template_id: str, template: dict, name: str = "",
                            folder: str | None = None) -> str:
    """把人名条模板另存到用户目录；返回写入路径。"""
    target_dir = folder or nameplate_template_dir()
    os.makedirs(target_dir, exist_ok=True)
    data = tplmod.normalize(copy.deepcopy(template or {}))
    data["id"] = template_id
    data["name"] = name or template_id
    data["template"] = True
    data["usage"] = "nameplate"
    path = os.path.join(target_dir, "%s.json" % template_id)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def rename_nameplate_template(template_id: str, name: str) -> bool:
    if not is_user_nameplate_template(template_id):
        return False
    template = load_nameplate_template(template_id)
    if not template:
        return False
    save_nameplate_template(template_id, template, name)
    return True


def delete_nameplate_template(template_id: str) -> bool:
    path = os.path.join(nameplate_template_dir(), "%s.json" % template_id)
    if not os.path.isfile(path):
        return False
    try:
        os.unlink(path)
    except OSError:
        return False
    return True


def derive_card_template(style_id: str, template_id: str, name: str = "",
                         mode: str = "static") -> str:
    """从字幕样式派生一份图文卡模板：继承版式/元素/配色/底板，清掉绑定与示例文本。"""
    style = load_style(style_id)
    clip = tplmod.clip_by_role(style, "subtitle")
    if not clip:
        clip = (style.get("clips") or [{}])[0]
    resolved = {element.get("id"): element for element in tplmod.resolve(style)}
    elements = []
    for source in tplmod.clip_elements(style, clip, only_enabled=False):
        element = dict(resolved.get(source.get("id"), source))
        x = float(element.pop("x", 0.5))
        y = float(element.pop("y", 0.5))
        element["to"] = "frame"
        element["dx"] = round(x - 0.5, 4)
        element["dy"] = round(y - 0.5, 4)
        element.pop("bind", None)
        if element.get("kind") == "text":
            element["text"] = ""
        elements.append(element)
    # 底板/背景先画：卡片发布按模板顺序排层，派生时不能把底板压到文字上面。
    elements.sort(key=lambda element: 0 if (
        element.get("kind") == "shape"
        and str(element.get("role") or "") in ("plate", "bg")) else 1)
    used = {element.get("id") for element in elements}
    texts = [element for element in elements if element.get("kind") == "text"]
    for index, element in enumerate(texts):
        if index == 0 and element.get("id") not in ("name", "title", "body"):
            candidate, suffix = "title", 2
            while candidate in used and candidate != element.get("id"):
                candidate = "title_%d" % suffix
                suffix += 1
            used.discard(element.get("id"))
            element["id"] = candidate
            used.add(candidate)
    template = {
        "version": int(style.get("version") or 2),
        "id": "cards/%s" % template_id,
        "name": name or template_id,
        "usage": "card",
        "template": True,
        "layout": dict(style.get("layout") or {"x": 0.5, "y": 0.5}),
        "animation": style.get("animation") or "",
        "card": {"mode": mode, "wrap": 20},
        "elements": elements,
        "clips": [{
            "id": "card",
            "name": "图文卡",
            "role": "card",
            "elements": [element.get("id") for element in elements],
            "bind": "",
            "copies": "none",
            "track": "auto",
        }],
        "effects": copy.deepcopy(style.get("effects") or []),
    }
    save_card_template(template_id, tplmod.normalize(template), name or template_id)
    return template_id


def template_dir() -> str:
    """用户模板（“另存为模板”写这里，不污染插件自带样式）。"""
    return TEMPLATE_DIRS[-1]


def save_template(style: dict, template_id: str, name: str = "") -> str:
    folder = template_dir()
    os.makedirs(folder, exist_ok=True)
    data = dict(style)
    data["id"] = template_id
    data["name"] = name or template_id
    data["template"] = True
    data["usage"] = "subtitle"
    path = os.path.join(folder, "%s.json" % template_id)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def is_user_template(style_id: str) -> bool:
    """只存在于用户模板目录（可改名/删除）。"""
    return os.path.isfile(os.path.join(template_dir(), "%s.json" % style_id))


def unique_template_id(name: str) -> str:
    slug = "".join(ch for ch in name if ch.isalnum() or ch in "_-") or "template"
    candidate, index = slug, 2
    while any(os.path.isfile(os.path.join(folder, "%s.json" % candidate))
              for folder in _json_dirs()):
        candidate = "%s-%d" % (slug, index)
        index += 1
    return candidate


def rename_template(style_id: str, name: str) -> bool:
    path = os.path.join(template_dir(), "%s.json" % style_id)
    if not os.path.isfile(path):
        return False
    data = load_style(style_id)
    data["name"] = name
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return True


def delete_template(style_id: str) -> bool:
    path = os.path.join(template_dir(), "%s.json" % style_id)
    if not os.path.isfile(path):
        return False
    os.remove(path)
    return True


def rename_card_template(template_id: str, name: str) -> bool:
    path = os.path.join(card_template_dir(), "%s.json" % template_id)
    if not os.path.isfile(path):
        return False
    data = load_card_template(template_id)
    data["name"] = name
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return True


def delete_card_template(template_id: str) -> bool:
    path = os.path.join(card_template_dir(), "%s.json" % template_id)
    if not os.path.isfile(path):
        return False
    os.remove(path)
    return True


def export_card_template(template_id: str, path: str) -> str:
    data = load_card_template(template_id)
    if not data:
        return ""
    data.pop("template", None)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def import_any_template(path: str):
    """导入字幕或卡片模板；返回 (id, usage) 或 ("", "")。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return "", ""
    if not isinstance(data, dict) or not data.get("elements"):
        return "", ""
    data = tplmod.normalize(data)
    usage = tplmod.infer_usage(data)
    name = str(data.get("name") or os.path.basename(path).rsplit(".", 1)[0] or "template")
    if usage == "card":
        new_id = unique_card_template_id(name)
        save_card_template(new_id, data, name)
        return new_id, "card"
    if usage == "nameplate":
        new_id = unique_nameplate_template_id(name)
        save_nameplate_template(new_id, data, name)
        return new_id, "nameplate"
    new_id = unique_template_id(name)
    save_template(data, new_id, name)
    return new_id, "subtitle"


def export_template(style_id: str, path: str) -> str:
    data = load_style(style_id)
    if not data or not data.get("elements"):
        return ""
    data.pop("template", None)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def import_template(path: str) -> str:
    """导入一份模板 JSON，写进用户模板目录；返回新 id（失败空串）。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict) or not data.get("elements"):
        return ""
    data = tplmod.normalize(data)
    name = str(data.get("name") or os.path.basename(path).rsplit(".", 1)[0] or "template")
    new_id = unique_template_id(name)
    save_template(data, new_id, name)
    return new_id


def convert_template_usage(template: dict, usage: str) -> dict:
    """把一份模板复制成另一种用途；不改原文件。

    字幕/图文卡/人名条共享 elements/clips，但 copies/bind/track 与元数据语义不同：
    转换只改这些“用法字段”，视觉元素原样保留。
    """
    data = tplmod.normalize(copy.deepcopy(template or {}))
    usage = usage if usage in ("subtitle", "card", "nameplate") else "subtitle"
    data["usage"] = usage
    if usage != "card":
        data.pop("card", None)
    else:
        data["card"] = dict({"mode": "static", "wrap": 0},
                            **(data.get("card") or {}))
    if usage == "nameplate":
        data.setdefault("lead_frames", 2)
        data.setdefault("lag_frames", 4)
        data.setdefault("merge_gap_frames", 50)
    for clip in data.get("clips") or []:
        if usage == "card":
            clip["copies"] = "per_block"
            clip["bind"] = "cue.text"
        elif usage == "nameplate":
            clip["copies"] = "merged"
            clip["bind"] = "cue.speaker"
            clip["track"] = "above"
        else:
            clip["copies"] = "per_block"
            clip["bind"] = "cue.text"
            clip["track"] = "auto"
    return data


def load_nameplate() -> dict:
    """人名条规则：提前/延后帧、合并间隔与样式。"""
    return rulemod.load("nameplate", {})


def nameplate_spec(override: dict | None = None, template_id: str = "") -> dict:
    """人名条模板（已补齐缺省值）+ 文档级覆盖。

    `template_id` 为空/`default` 时用内置 `data/nameplate.json`；
    其他 id 从 `templates/nameplates/` 读取（用户目录优先）。
    """
    template = load_nameplate_template(template_id or "default")
    if not template:
        template = load_nameplate()      # 模板文件被删/换机：回落内置，不让发布拿到空模板
    return tplmod.apply_override(tplmod.normalize(template), override)


def nameplate_spec_for(document) -> dict:
    """按文档当前选择的人名条模板取 spec；发布器和设计器共用。"""
    override = getattr(document, "nameplate_override", {}) or {}
    template = getattr(document, "nameplate_template", "") or ""
    return nameplate_spec(override, template) if template else nameplate_spec(override)


def language_ids() -> list:
    return rulemod.language_ids()


def load_language(language: str) -> dict:
    return rulemod.load_language(language)


def cue_max_for_language(language: str) -> int:
    """该语言的默认每句上限（中文按字，英文按词）；缺省回退 18。"""
    profile = load_language(language or "zh-Hans")
    cue = (profile.get("segmentation") or {}).get("cue") or {}
    try:
        return max(1, int(cue.get("max_chars") or 18))
    except (TypeError, ValueError):
        return 18


def apply_language(language: str) -> dict:
    """把某语言的规则应用到断句/稿件判定（发布与载入文档时调）。"""
    from . import manuscript, segmentation

    profile = rulemod.load_language(language or "zh-Hans")
    segmentation.apply_profile(profile)
    manuscript.apply_profile(profile)
    return profile


def load_fields() -> dict:
    """对话框的字段表（controls 由数据描述）。"""
    return rulemod.load("fields", {"layout": [], "kinds": {}, "extras": {}})


def animation_names() -> list:
    """`data/animations/*.json` 里的预设名（含用户目录）。"""
    names: list = []
    for folder in (rulemod.DATA_DIR, rulemod.USER_DIR):
        path = os.path.join(folder, "animations")
        if not os.path.isdir(path):
            continue
        for name in sorted(os.listdir(path)):
            if name.endswith(".json") and name[:-5] not in names:
                names.append(name[:-5])
    return names


def load_animation(spec) -> dict:
    """动画配置：可以直接是字典，也可以是 `data/animations/` 里的名字。"""
    if isinstance(spec, dict):
        return spec
    if isinstance(spec, str) and spec.strip():
        return rulemod.load("animations/%s" % spec.strip(), {})
    return {}


def style_hash(style: dict) -> str:
    """样式内容的指纹：值变了（不是 id 变了）也要能看出来。"""
    blob = json.dumps(style, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:12]


def value_text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return "%g" % value
    return str(value)


def default_doc_path(media: str) -> str:
    base = os.path.splitext(media)[0] if media else os.path.join(
        os.path.expanduser("~"), "untitled")
    return base + ".titlefx.json"


def stamp_now() -> str:
    return time.strftime("%H:%M:%S")
