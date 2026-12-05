# SPDX-License-Identifier: GPL-3.0-or-later
"""模板模型：元素数组 + 相对定位。

一份模板 = 一幅画布上的若干**元素**（每个元素对应 Kinoklip 的一个图层）：

    {
      "id": "broadcast", "version": 2, "name": "播控",
      "layout": {"x": 0.5, "y": 0.11},          # 字幕组基准点（Y 从画面底部量）
      "elements": [
        {"id": "sub", "kind": "text", "role": "subtitle", "name": "字幕文字",
         "to": "group", "dx": 0, "dy": 0, "size": 52, "color": "#fff2a8", ...},
        {"id": "plate", "kind": "shape", "role": "plate", "name": "底板",
         "to": "sub", "dx": 0, "dy": -0.01, "enabled": false, "w": 1620, ...}
      ],
      "animation": "fade", "effects": [...]
    }

- `to` 可以是 `frame` / `group` / 另一个元素的 id：相对位置在**发送前**解析成绝对坐标，
  宿主不需要支持分组；
- 元素字段是**扁平**的，直接对应命令参数（`size`、`textPosY`、`shapeWidth`…），
  对话框按字段表生成，加字段不必改 UI 代码。
"""

from __future__ import annotations

import copy

# 文本元素能写进 title.set 的字段
TEXT_KEYS = ("size", "font", "color", "bold", "italic", "underline", "strikethrough",
             "align", "anchor", "tracking", "lineSpacing", "outlineColor", "outlineWidth",
             "shadow", "bgEnabled", "bgColor", "bgOpacity")

# 形状元素的字段 → 命令参数名
SHAPE_KEYS = (("shape", "shapeType"), ("w", "shapeWidth"), ("h", "shapeHeight"),
              ("radius", "cornerRadius"), ("fill", "color"), ("fillOpacity", "fillOpacity"),
              ("outlineColor", "outlineColor"), ("outlineWidth", "outlineWidth"),
              ("rotation", "layerRotation"), ("opacity", "layerOpacity"))

TEXT_DEFAULTS = {
    "kind": "text", "to": "group", "dx": 0, "dy": 0,
    "size": 52, "font": "", "color": "#ffffff", "bold": False, "italic": False,
    "underline": False, "strikethrough": False, "align": "center", "anchor": "center",
    "tracking": 0, "lineSpacing": 100, "outlineColor": "#000000", "outlineWidth": 0,
    "shadow": True, "bgEnabled": False, "bgColor": "#000000", "bgOpacity": 55,
}

SHAPE_DEFAULTS = {
    "kind": "shape", "to": "group", "dx": 0, "dy": 0,
    "shape": "rect", "w": 1200, "h": 170, "radius": 0,
    "fill": "#10131a", "fillOpacity": 60, "outlineColor": "#000000", "outlineWidth": 0,
    "rotation": 0, "opacity": 100, "enabled": True,
}


CLIP_DEFAULTS = {
    "id": "subtitle", "name": "字幕", "role": "subtitle",
    "bind": "cue.text", "copies": "per_block", "track": "auto",
    "plate_track": "auto",
    # 剪辑自己的特效链：{"type": "ofx:…"/"dctl"/"plugin:…", "set": ["k=v"],
    # "keys": [{"param": "radius", "at": 0, "value": "20", "interp": "linear"}]}
    # `at` 相对剪辑头部（帧）。
    "effects": [],
    # 程序化底板（不需要素材）：{"type": "linear_gradient", "set": ["color1=…"],
    # "keys": [{"param": "angle", "at": 0, "value": "0"}]}
    "generator": {},
    # 宿主里建好的节点合成（媒体池 kind=composition）：填 id 或名称；优先于 media
    "composition": "",
}


def blank_template(template_id: str = "custom") -> dict:
    return {"id": template_id, "version": 2, "name": template_id,
            "layout": {"x": 0.5, "y": 0.11},
            "elements": [dict(TEXT_DEFAULTS, id="sub", role="subtitle", name="字幕文字")],
            "clips": [dict(CLIP_DEFAULTS, elements=["sub"])],
            "animation": "", "effects": []}


def normalize(data: dict) -> dict:
    """补齐缺省字段（元素按 kind 合默认值），不改调用方的对象。"""
    template = copy.deepcopy(data or {})
    template.setdefault("version", 2)
    template.setdefault("id", "custom")
    template.setdefault("layout", {"x": 0.5, "y": 0.11})
    if not isinstance(template.get("layout"), dict):
        template["layout"] = {"x": 0.5, "y": 0.11}
    elements = []
    for index, element in enumerate(template.get("elements") or []):
        item = copy.deepcopy(element)
        defaults = SHAPE_DEFAULTS if item.get("kind") == "shape" else TEXT_DEFAULTS
        merged = dict(defaults, **{key: value for key, value in item.items()})
        merged.setdefault("id", "el%d" % (index + 1))
        merged.setdefault("name", merged["id"])
        if "slot" in merged:
            slot = slot_of(merged)
            if slot:
                merged["slot"] = slot
            else:
                merged.pop("slot", None)
        elements.append(merged)
    if not elements:
        elements = [dict(TEXT_DEFAULTS, id="sub", role="subtitle", name="字幕文字")]
    template["elements"] = elements
    # clips：没写就按“一个字幕剪辑，用全部元素”合成（手工模板不至于打不开）
    clips = []
    for index, clip in enumerate(template.get("clips") or []):
        item = dict(CLIP_DEFAULTS, **{key: value for key, value in clip.items()})
        item.setdefault("id", "clip%d" % (index + 1))
        item.setdefault("name", item["id"])
        ids = [value for value in item.get("elements") or []
               if any(element["id"] == value for element in elements)]
        item["elements"] = ids
        if ids:
            clips.append(item)
    if not clips:
        clips = [dict(CLIP_DEFAULTS, elements=[element["id"] for element in elements])]
    template["clips"] = clips
    template.setdefault("animation", "")
    template.setdefault("effects", [])
    template["driver"] = infer_driver(template)
    if "presentation" in template or template.get("card"):
        template["presentation"] = presentation_of(template)
    return template


USAGES = ("subtitle", "card", "nameplate")

# 模板怎么变成时间线剪辑：连续多句 / 单个区间 / 同人合并。
# 这是能力声明，不是目录分类；一个模板可以同时支持多种驱动。
DRIVERS = ("sequence", "single", "merged")

# `single` 驱动的呈现方式；其它驱动忽略。
PRESENTATIONS = ("static", "scroll", "pages")


def infer_usage(template: dict) -> str:
    """模板用途：显式 usage 优先，否则按 card 元数据/剪辑名推断。

    用途决定它出现在哪个列表：subtitle 进样式下拉，card 进图文卡，
    nameplate 是宿主的人名条模板（特殊数据，不参与样式选择）。
    """
    usage = str((template or {}).get("usage") or "").strip()
    if usage in USAGES:
        return usage
    if (template or {}).get("card"):
        return "card"
    for clip in (template or {}).get("clips") or []:
        name = str(clip.get("name") or "").strip().lower()
        role = str(clip.get("role") or "").strip().lower()
        if name == "nameplate" or role == "nameplate":
            return "nameplate"
    return "subtitle"


def infer_driver(template: dict) -> list:
    """模板支持的驱动方式；缺省按旧的 usage/card 元数据推断。

    `driver` 是列表，顺序不重要；未知值被忽略。旧模板没有这个键时：
    card 模板 → single，人名条 → merged，其余 → sequence。
    """
    raw = (template or {}).get("driver")
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = []
    result = []
    for item in items:
        value = str(item or "").strip().lower()
        if value in DRIVERS and value not in result:
            result.append(value)
    if result:
        return result
    usage = str((template or {}).get("usage") or "").strip().lower()
    if usage == "nameplate":
        return ["merged"]
    if usage == "card" or (template or {}).get("card"):
        return ["single"]
    for clip in (template or {}).get("clips") or []:
        name = str(clip.get("name") or "").strip().lower()
        role = str(clip.get("role") or "").strip().lower()
        if name == "nameplate" or role == "nameplate":
            return ["merged"]
    return ["sequence"]


def supports_driver(template: dict, driver: str) -> bool:
    return str(driver or "") in infer_driver(template)


def presentation_of(template: dict) -> str:
    """`single` 驱动的呈现方式：显式 presentation 优先，其次卡片元数据。"""
    raw = str((template or {}).get("presentation") or "").strip().lower()
    if raw in PRESENTATIONS:
        return raw
    mode = str(((template or {}).get("card") or {}).get("mode") or "").strip().lower()
    return mode if mode in PRESENTATIONS else "static"


def slot_of(element: dict) -> dict:
    """元素的槽位定义：`{source, fallback, prefix}`。

    允许字符串简写 `"slot": "cue.text"`；旧模板只有 `bind` 时由调用方回退。
    """
    raw = (element or {}).get("slot")
    if isinstance(raw, str):
        raw = {"source": raw}
    if not isinstance(raw, dict):
        return {}
    out = {}
    source = str(raw.get("source") or "").strip()
    if source:
        out["source"] = source
    fallback = str(raw.get("fallback") or "").strip()
    if fallback:
        out["fallback"] = fallback
    if raw.get("prefix") is not None and str(raw.get("prefix")):
        out["prefix"] = str(raw.get("prefix"))
    return out


def slot_source(element: dict, fallback: str = "") -> str:
    return slot_of(element).get("source") or str(fallback or "")


def template_asset(template: dict) -> str:
    """资产类型：引用宿主节点合成 → `composition`，其余都是 `procedural`。

    模板库用它分“合成引用 / 程序化模板”两类；一个模板只要有一个剪辑引用
    composition，就视为合成资产。
    """
    for clip in (template or {}).get("clips") or []:
        if str(clip.get("composition") or "").strip():
            return "composition"
    return "procedural"


def apply_override(template: dict, override: dict | None) -> dict:
    """文档级覆盖。

    * `{"template": {…}}`：结构被改过（增删剪辑/图层），整份模板就是定稿；
    * 其余：`layout` 逐键、`elements` 按元素 id 逐键，其他键整体替换。
    """
    if not override:
        return template
    if isinstance(override.get("template"), dict):
        return normalize(override["template"])
    merged = copy.deepcopy(template)
    for key, value in override.items():
        if key == "layout" and isinstance(value, dict):
            merged["layout"] = dict(merged.get("layout") or {}, **value)
        elif key == "elements" and isinstance(value, dict):
            by_id = {element.get("id"): element for element in merged.get("elements") or []}
            for element_id, values in value.items():
                if element_id in by_id and isinstance(values, dict):
                    by_id[element_id].update(values)
        elif key == "clips" and isinstance(value, dict):
            by_id = {clip.get("id"): clip for clip in merged.get("clips") or []}
            for clip_id, values in value.items():
                if clip_id in by_id and isinstance(values, dict):
                    by_id[clip_id].update(values)
        else:
            merged[key] = value
    return merged


def sparse_diff(base: dict, current: dict) -> dict:
    """`current` 相对 `base` 的稀疏覆盖（只写变了的键）。

    对话框的“应用”结果用它：没碰过的键不写进 `style_override`，换样式文件时
    还能继续跟随；碰过的元素/剪辑字段按 id 落成 `elements`/`clips` 字典。
    结构变化（增删剪辑/图层、剪辑顺序、名称）不在这里表达，调用方应退回整份
    `{"template": current}`。
    """
    base = normalize(copy.deepcopy(base or {}))
    current = normalize(copy.deepcopy(current or {}))
    out: dict = {}
    layout = {key: value for key, value in (current.get("layout") or {}).items()
              if (base.get("layout") or {}).get(key) != value}
    if layout:
        out["layout"] = layout
    if base.get("animation") != current.get("animation"):
        out["animation"] = current.get("animation") or ""
    elements = {}
    base_elements = {element.get("id"): element for element in base.get("elements") or []}
    for element in current.get("elements") or []:
        before = base_elements.get(element.get("id")) or {}
        changed = {key: value for key, value in element.items()
                   if key not in ("id", "name") and before.get(key) != value}
        if changed:
            elements[element["id"]] = changed
    if elements:
        out["elements"] = elements
    clips = {}
    base_clips = {clip.get("id"): clip for clip in base.get("clips") or []}
    for clip in current.get("clips") or []:
        before = base_clips.get(clip.get("id")) or {}
        changed = {key: value for key, value in clip.items()
                   if key not in ("id", "name", "role", "elements")
                   and before.get(key) != value}
        if changed:
            clips[clip["id"]] = changed
    if clips:
        out["clips"] = clips
    return out


def resolve(template: dict) -> list:
    """把 `to/dx/dy` 解析成绝对 `(x, y)`；返回按数组顺序（底 → 顶）的元素列表。"""
    layout = template.get("layout") or {}
    group = {"x": float(layout.get("x", 0.5)), "y": float(layout.get("y", 0.1))}
    elements = list(template.get("elements") or [])
    by_id = {element.get("id"): element for element in elements}
    resolved: dict = {}

    def place(element, stack=()):
        element_id = element.get("id")
        if element_id in resolved:
            return resolved[element_id]
        anchor = element.get("to") or "group"
        if anchor == "frame":
            parent = {"x": 0.5, "y": 0.5}
        elif anchor == "group":
            parent = group
        elif anchor in by_id and anchor not in stack:
            # 允许前向引用：先解析被引用的元素，再算自己。
            parent = place(by_id[anchor], stack + (element_id,))
        else:
            parent = resolved.get(anchor, group)
        x = float(parent["x"]) + float(element.get("dx") or 0)
        y = float(parent["y"]) + float(element.get("dy") or 0)
        item = dict(element, x=x, y=y)
        resolved[element_id] = item
        return item

    out = [place(element) for element in elements]
    return out


def value_text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    text = ("%.4f" % float(value)).rstrip("0").rstrip(".")
    return text or "0"


def text_params(element: dict) -> list:
    """文本元素 → `title.set` / `title.layer_set` 的 key=value 列表。"""
    out = []
    for key in TEXT_KEYS:
        if key not in element:
            continue
        value = element[key]
        if isinstance(value, str) and not value:
            continue            # 空字体名 = 用宿主默认，不写
        out.append("%s=%s" % (key, value_text(value)))
    out.append("textPosX=%s" % value_text(element["x"]))
    out.append("textPosY=%s" % value_text(element["y"]))
    return out


def shape_params(element: dict) -> list:
    out = []
    for key, param in SHAPE_KEYS:
        if key in element:
            out.append("%s=%s" % (param, value_text(element[key])))
    out.append("textPosX=%s" % value_text(element["x"]))
    out.append("textPosY=%s" % value_text(element["y"]))
    return out


def layer_set_list(element: dict) -> list:
    return shape_params(element) if element.get("kind") == "shape" else text_params(element)


def find(elements: list, role: str = "", kind: str = "") -> dict | None:
    for element in elements:
        if role and element.get("role") == role:
            return element
        if not role and kind and element.get("kind") == kind:
            return element
    return None


def clips(template: dict) -> list:
    return template.get("clips") or []


def clip_by_role(template: dict, role: str) -> dict | None:
    for clip in clips(template):
        if clip.get("role") == role:
            return clip
    return None


def clip_elements(template: dict, clip: dict, only_enabled: bool = False) -> list:
    """剪辑的图层（按 `elements` 顺序、已解析绝对坐标）；可只取启用的。"""
    by_id = {element["id"]: element for element in resolve(template)}
    out = []
    for value in clip.get("elements") or []:
        element = by_id.get(value)
        if element is None:
            continue
        if only_enabled and not element.get("enabled", True):
            continue
        out.append(element)
    return out


def clip_parts(template: dict, clip: dict, only_enabled: bool = True) -> tuple:
    """按 clip 的 elements 顺序取图层：第一个文本元素当基础层，其余当额外图层。

    @p only_enabled 为 True 时跳过 `enabled: false` 的图层（发布用）；编辑器看结构时传 False。
    """
    elements = clip_elements(template, clip, only_enabled)
    text = next((element for element in elements if element.get("kind") == "text"), None)
    extras = [element for element in elements if element is not text]
    return text, extras


def subtitle_parts(template: dict) -> tuple:
    """字幕要用的 (文本元素, 其他元素)：只取字幕剪辑自己的元素。"""
    clip = clip_by_role(template, "subtitle")
    if clip is None:
        return None, []
    return clip_parts(template, clip)
