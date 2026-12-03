# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 标记转字幕（打轴）。

用法（KinoKlip 内的打点法）：
  1. 把素材摆到时间轴上，字幕文本放进 text 指名的文件（一行一句，或“双行文本”）。
  2. 播放，在每句的入点按 M，出点再按 M（交替）。
  3. 运行本脚本：标记按顺序配对成 (入, 出)，再交给生成器变成 Title 剪辑。

配置：
  markers_mode = auto | pair | single      auto：标记数 = 句数×2 时配对，否则按单点推断
  offset       全局位移（帧），用来抵消人耳平均提前/滞后
"""

import os
import sys

import titlefx_lib as fx


def marker_frames():
    markers = call_markers()
    frames = sorted({int(m.get("frame") or 0) for m in markers})
    return frames


def call_markers():
    return fx.call("marker.list").get("markers", [])


def load_text_lines(cfg, fps=25.0):
    path = (cfg.get("text") or "").strip()
    if not path:
        raise fx.Abort("打轴需要字幕文本：把路径写进 titlefx.config.json 的 text")
    if not os.path.isabs(path):
        path = os.path.join(fx.PLUGIN_DIR, path)
    if not os.path.isfile(path):
        raise fx.Abort("找不到字幕文本：%s" % path)
    with open(path, "rb") as fh:
        text = fx.decode_bytes(fh.read())
    fmt = cfg.get("text_format") or "auto"
    if fmt in ("auto", "lines"):
        fmt = "pairs" if cfg.get("text_pairs") else "lines"
    rows = fx.parse_cue_text(text, fmt, fps)
    bodies = [body for _a, _b, body in rows]
    fx.log("字幕文本：%s（%d 句）" % (path, len(bodies)))
    return bodies


def pair_markers(frames, count, mode, fps, bodies):
    if mode == "auto":
        mode = "pair" if len(frames) >= count * 2 else "single"
    if mode == "pair":
        if len(frames) < count * 2:
            raise fx.Abort("标记只有 %d 个，%d 句需要 %d 个（入/出交替）"
                           % (len(frames), count, count * 2))
        cues = []
        for index in range(count):
            start = frames[index * 2]
            end = frames[index * 2 + 1]
            cues.append(fx.Cue(bodies[index], start, end))
        return cues, "pair"
    if len(frames) < count:
        raise fx.Abort("标记只有 %d 个，%d 句至少需要 %d 个（单点推断）"
                       % (len(frames), count, count))
    cues = []
    for index in range(count):
        start = frames[index]
        if index + 1 < count:
            end = frames[index + 1]
        else:
            # 末句按字数补：每字 0.22 秒，至少 1.5 秒
            end = start + max(int(round(1.5 * fps)),
                              int(round(len(bodies[index]) * 0.22 * fps)))
        cues.append(fx.Cue(bodies[index], start, end))
    return cues, "single"


def main():
    cfg = fx.load_config()
    fps, _width, _height, _info = fx.project_fps()
    bodies = load_text_lines(cfg, fps)
    frames = marker_frames()
    if not frames:
        raise fx.Abort("时间轴上没有标记。播放时按 M 打入点、再按 M 打出点。")
    fx.log("标记 %d 个" % len(frames))

    cues, used = pair_markers(frames, len(bodies), cfg.get("markers_mode") or "auto", fps, bodies)
    short = [c for c in cues if c.end - c.start < 2]
    if short:
        fx.log("注意：有 %d 句短于 2 帧（打点挨得太近），生成后请用 QC 检查" % len(short))
    fx.log("配对方式：%s（%d 句）" % (used, len(cues)))

    result = fx.build(cues, cfg)
    fx.report(result)


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
