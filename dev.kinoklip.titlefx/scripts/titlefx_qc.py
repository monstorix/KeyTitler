# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕特效 · 检查（QC）。

阈值照搬 LibreTitle 的默认口径（lint_rules.hpp），都可在 titlefx.config.json 里改：
  cps 20、行长 42 码点、两行、最短 0.833 s、最长 7 s、同轨间隙 2 帧。
只读工程，不修改任何东西。
"""

import sys

import titlefx_lib as fx


def reading_seconds(frames, fps):
    return max(1e-6, float(frames) / float(fps))


def check(entries, cfg, fps):
    problems = []
    ordered = sorted(entries, key=lambda pair: (pair[1].get("track"), pair[1].get("start")))
    previous = {}
    for index, (entry, clip) in enumerate(ordered, start=1):
        track = clip.get("track")
        start = int(clip.get("start") or 0)
        duration = int(clip.get("duration") or 0)
        text = fx.clip_text(int(clip["id"]))
        label = "第 %d 条 [%s %s]" % (index, track, fx.frames_to_srt(start, fps))

        if not text.strip():
            problems.append("%s 没有文字" % label)
            continue

        lines = text.split("\n")
        seconds = reading_seconds(duration, fps)
        chars = fx.count_reading_chars(text)
        cps = chars / seconds
        if cps > float(cfg.get("cps") or 20.0):
            problems.append("%s 语速 %.1f 字/秒（上限 %s）" % (label, cps, cfg.get("cps")))
        if seconds < float(cfg.get("min_seconds") or 0.833):
            problems.append("%s 只有 %.2f 秒（下限 %.2f）" % (label, seconds, float(cfg.get("min_seconds") or 0.833)))
        if seconds > float(cfg.get("max_seconds") or 7.0):
            problems.append("%s 有 %.2f 秒（上限 %s）" % (label, seconds, cfg.get("max_seconds")))
        if len(lines) > int(cfg.get("max_lines") or 2):
            problems.append("%s 有 %d 行（上限 %s）" % (label, len(lines), cfg.get("max_lines")))
        for line_index, line in enumerate(lines, start=1):
            if len(line) > int(cfg.get("max_line_chars") or 42):
                problems.append("%s 第 %d 行 %d 字（上限 %s）"
                                % (label, line_index, len(line), cfg.get("max_line_chars")))
            if line != line.strip():
                problems.append("%s 第 %d 行首尾有空格" % (label, line_index))
            if "  " in line:
                problems.append("%s 第 %d 行有连续空格" % (label, line_index))
        latin = [ch for ch in text if ch.isalpha()]
        if len(latin) > 3 and all(ch.isupper() for ch in latin):
            problems.append("%s 全是大写" % label)

        last = previous.get(track)
        if last is not None:
            last_end, last_label = last
            if start < last_end:
                problems.append("%s 与 %s 重叠 %d 帧" % (label, last_label, last_end - start))
            elif start - last_end < int(cfg.get("gap") or 0):
                problems.append("%s 与 %s 只隔 %d 帧（要求 %s）"
                                % (label, last_label, start - last_end, cfg.get("gap")))
        previous[track] = (start + duration, label)
    return problems


def main():
    cfg = fx.load_config()
    fps, _width, _height, _info = fx.project_fps()
    state = fx.load_state()
    entries, scope = fx.collect_entries(state, cfg)
    if not entries:
        raise fx.Abort("时间轴上没有 Title 剪辑。先用 Effects > Titles > Text 建一条，"
                       "或跑「字幕 · 批量：从 SRT/VTT/唱词生成」。")
    problems = check(entries, cfg, fps)
    fx.log("检查 %d 条字幕（来源：%s）" % (len(entries), scope))
    if not problems:
        fx.log("通过：没有发现问题。")
        return
    for line in problems:
        fx.log("  · " + line)
    fx.log("共 %d 个问题。" % len(problems))
    sys.exit(1)          # 让 CI / 批处理能把“有问题”当失败


if __name__ == "__main__":
    try:
        main()
    except fx.Abort as error:
        fx.log("错误：%s" % error)
        sys.exit(1)
