# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 给字幕条加柔光（演示脚本通道）。

对状态文件里记录的那些字幕条加一层本插件的“字幕外发光”（已经有的跳过）。
它是 M0 的冒烟用例，也是“脚本 → 特效”这条路的样板。
"""

import sys

import titlefx_lib as fx

GLOW = "plugin:dev.kinoklip.titlefx/glow"


def has_effect(clip_id, effect_type):
    stack = fx.call("effect.stack", clip=clip_id).get("effects", [])
    return any(item.get("type") == effect_type for item in stack)


def main():
    state = fx.load_state()
    entries, scope = fx.collect_entries(state, fx.load_config())
    if not entries:
        raise fx.Abort("时间轴上没有 Title 剪辑。先用 Effects > Titles > Text 建一条，"
                       "或跑「字幕 · 批量：从 SRT/VTT/唱词生成」。")
    fx.log("来源：%s（%d 条）" % (scope, len(entries)))
    added = 0
    for _entry, clip in entries:
        clip_id = int(clip["id"])
        if has_effect(clip_id, GLOW):
            continue
        fx.call("effect.add", clip=clip_id, type=GLOW,
                set=["radius=20", "amount=55", "falloff=60"])
        added += 1
    fx.log("给 %d 条字幕加了外发光（共 %d 条）" % (added, len(entries)))


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
