# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 只更新文本。

用途：工程里已经排好版、调过时间、手改过样式之后，又拿到一版新文本。
本脚本只把文本写回已有的字幕条，**不动样式、不动时间、不重建剪辑**。

文本来源与“生成字幕条”相同（config 的 text / text_format）；条数必须一致——
少一条或多一条都会拒绝执行，因为错位的重写比不写更糟。
"""

import os
import sys

import titlefx_lib as fx


def load_bodies(cfg, fps=25.0):
    path = (cfg.get("text") or "").strip()
    if not path:
        raise fx.Abort("配置里没有 text（新文本的路径）")
    if not os.path.isabs(path):
        path = os.path.join(fx.PLUGIN_DIR, path)
    if not os.path.isfile(path):
        raise fx.Abort("找不到文本：%s" % path)
    with open(path, "rb") as fh:
        text = fx.decode_bytes(fh.read())
    rows = fx.parse_cue_text(text, cfg.get("text_format") or "auto", fps)
    return [body for _a, _b, body in rows]


def main():
    cfg = fx.load_config()
    fps, _width, _height, _info = fx.project_fps()
    bodies = load_bodies(cfg, fps)
    state = fx.load_state()
    entries = fx.title_entries(state)
    if not entries:
        raise fx.Abort("状态文件里没有还存在的字幕条。「只更新文本」是给批量生成的条用的；"
                       "用预设手动做的那一条，直接在 Inspector 里改字就行。")
    entries.sort(key=lambda pair: int(pair[1].get("start") or 0))
    if len(bodies) != len(entries):
        raise fx.Abort("文本 %d 句，工程里 %d 条字幕条；数量不一致，先修文本或重新生成"
                       % (len(bodies), len(entries)))

    changed = 0
    for (entry, clip), body in zip(entries, bodies):
        wrapped = fx.wrap_text(body, int(cfg.get("max_line_chars") or 42),
                               int(cfg.get("max_lines") or 2))
        if not wrapped:
            continue
        if wrapped == entry.get("text"):
            continue
        fx.call("title.set", clip=int(clip["id"]), text=wrapped)
        entry["text"] = wrapped
        changed += 1
    fx.save_state(state)
    fx.log("更新 %d 条（共 %d 条，其余未变）" % (changed, len(entries)))
    fx.log("提示：条数或时间变了要重新生成，本脚本不改时间。")


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
