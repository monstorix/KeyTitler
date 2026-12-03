# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 导出 SRT / VTT / ASS。

Kinoklip 的“导出字幕”只认字幕轨（ST）；我们的字幕是 Title 剪辑，所以由脚本反写文件。
输出放在工程旁边，文件名与工程同名（可在 titlefx.config.json 的 export_path 里改）。
"""

import os
import sys

import titlefx_lib as fx


def ass_color(hex_value):
    value = (hex_value or "#ffffff").lstrip("#")
    if len(value) == 8:
        value = value[2:]
    if len(value) != 6:
        value = "ffffff"
    red, green, blue = value[0:2], value[2:4], value[4:6]
    return "&H00%s%s%s" % (blue, green, red)


def ass_text(text):
    # ASS 的花括号是覆盖标签，正文里不能留。
    return text.replace("{", "（").replace("}", "）").replace("\n", "\\N")


def write_srt(rows, fps):
    out = []
    for index, (start, end, text) in enumerate(rows, start=1):
        out.append("%d\n%s --> %s\n%s\n" % (index, fx.frames_to_srt(start, fps),
                                            fx.frames_to_srt(end, fps), text))
    return "\n".join(out)


def write_vtt(rows, fps):
    out = ["WEBVTT", ""]
    for start, end, text in rows:
        out.append("%s --> %s" % (fx.frames_to_srt(start, fps, comma=False),
                                  fx.frames_to_srt(end, fps, comma=False)))
        out.append(text)
        out.append("")
    return "\n".join(out)


def ass_position(element, size):
    """textPosX/Y 归一化、y 从底部算；ASS 的 pos 标签从左上角算。"""
    x = float(element.get("x") or 0.5)
    y = float(element.get("y") or 0.1)
    return int(round(x * size[0])), int(round((1.0 - y) * size[1]))


def write_ass(rows, fps, style, size):
    # v2 样式按字幕剪辑的文本元素取字体/颜色；旧样式退回 title 字典。
    title = fx.text_element(style) or (style.get("title") or {})
    if "x" not in title and style.get("elements"):
        resolved = {item.get("id"): item for item in fx.resolve_elements(style)}
        title = resolved.get(title.get("id"), title)
    font = title.get("font") or "Sans Serif"
    font_size = int(float(title.get("size") or 52))
    outline = float(title.get("outlineWidth") or 0)
    primary = ass_color(title.get("color"))
    outline_colour = ass_color(title.get("outlineColor"))
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: %d" % size[0],
        "PlayResY: %d" % size[1],
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,%s,%d,%s,&H000000FF,%s,&H64000000,%d,0,0,0,100,100,0,0,1,%.1f,%d,5,10,10,0,1"
        % (font, font_size, primary, outline_colour,
           1 if title.get("bold") else 0, outline, 1 if title.get("shadow") else 0),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    pos_x, pos_y = ass_position(title, size)
    override = "{\\an5\\pos(%d,%d)}" % (pos_x, pos_y)
    for start, end, text in rows:
        header.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s%s"
                      % (fx.frames_to_ass(start, fps), fx.frames_to_ass(end, fps),
                         override, ass_text(text)))
    return "\n".join(header) + "\n"


def main():
    cfg = fx.load_config()
    fps, width, height, info = fx.project_fps()
    state = fx.load_state()
    entries, scope = fx.collect_entries(state, cfg)
    if not entries:
        raise fx.Abort("时间轴上没有 Title 剪辑。先用 Effects > Titles > Text 建一条，"
                       "或跑「字幕 · 批量：从 SRT/VTT/唱词生成」。")
    fx.log("来源：%s（%d 条）" % (scope, len(entries)))

    rows = []
    for _entry, clip in sorted(entries, key=lambda pair: int(pair[1].get("start") or 0)):
        start = int(clip.get("start") or 0)
        end = start + int(clip.get("duration") or 0)
        rows.append((start, end, fx.clip_text(int(clip["id"]))))

    base = (cfg.get("export_path") or "").strip() or fx.project_base_path(info)
    if not os.path.isabs(base):
        base = os.path.join(fx.PLUGIN_DIR, base)
    folder = os.path.dirname(base) or "."
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)

    style = fx.load_style(cfg.get("style") or "broadcast")
    written = []
    for suffix, writer in ((".srt", write_srt), (".vtt", write_vtt)):
        path = base + suffix
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(writer(rows, fps))
        written.append(path)
    path = base + ".ass"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(write_ass(rows, fps, style, (width, height)))
    written.append(path)

    fx.log("导出 %d 条字幕：" % len(rows))
    for path in written:
        fx.log("  " + path)


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
