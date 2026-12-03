# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 生成字幕条。

读 titlefx.config.json：
  source=media  → 用媒体池里已导入的 .srt/.vtt（用户在 File > Import > Subtitle 里导入）
  source=text   → 用 text 指名的唱词文本（六种格式之一）

生成的是 **Title 剪辑**（字幕轨挂不上特效），落在专用视频轨上。
一次最多生成 cfg["batch"] 条；没做完就把 cursor 写回配置，再运行一次即可。
"""

import os
import sys

import titlefx_lib as fx


def load_cues(cfg, fps):
    source = (cfg.get("source") or "media").strip()
    if source == "text":
        path = (cfg.get("text") or "").strip()
        if not path:
            raise fx.Abort("source=text 但配置里没有 text（唱词文本路径）")
        if not os.path.isabs(path):
            path = os.path.join(fx.PLUGIN_DIR, path)
        if not os.path.isfile(path):
            raise fx.Abort("找不到唱词文本：%s" % path)
        with open(path, "rb") as fh:
            text = fx.decode_bytes(fh.read())
        rows = fx.parse_cue_text(text, cfg.get("text_format") or "auto", fps)
        fx.log("唱词文本：%s（%d 条）" % (path, len(rows)))
        return [fx.Cue(body, fx.seconds_to_frames(a, fps), fx.seconds_to_frames(b, fps))
                for a, b, body in rows]
    if source == "markers":
        raise fx.Abort("打轴请用脚本“字幕特效 · 标记转字幕（打轴）”，它会把标记配对成入/出点")
    if source != "media":
        raise fx.Abort("未知的 source=%r（media / text）" % source)

    item = fx.find_subtitle_media(cfg)
    path = item.get("path") or ""
    if not path or not os.path.isfile(path):
        raise fx.Abort("字幕媒体的文件不见了：%s（media.relink）" % (path or item.get("name")))
    rows = fx.parse_subtitle_file(path, fps)
    fx.log("字幕文件：%s（%d 条）" % (path, len(rows)))
    if not rows:
        raise fx.Abort("这个字幕文件里没有读到任何一句：%s" % path)
    return [fx.Cue(body, fx.seconds_to_frames(a, fps), fx.seconds_to_frames(b, fps))
            for a, b, body in rows]


def main():
    cfg = fx.load_config()
    fps, _width, _height, _info = fx.project_fps()
    fx.log("时间轴 %.3f fps，样式 %s，预设 %s" % (fps, cfg.get("style"), cfg.get("preset")))
    cues = load_cues(cfg, fps)
    result = fx.build(cues, cfg)
    fx.report(result)


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
