#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""连上打开着的 Kinoklip，跑一遍只读握手（用来判断"连不上"是哪一环）。

    python3 tools/probe.py [帧号]

输出：socket 路径、hello、version、session.info、project.info、frame.view 的图片尺寸，
并把那一帧存到用户缓存目录（`titlefx-probe.png`）。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from titlefx_timing import paths
from titlefx_timing.kino import Kino, KinoError, socket_path


def main() -> int:
    args = [item for item in sys.argv[1:] if not item.startswith("--")]
    frame_arg = int(args[0]) if args else None
    do_mix = "--mix" in sys.argv[1:]
    do_onsets = "--onsets" in sys.argv[1:]
    path = socket_path()
    # Windows 的命名管道不能当普通文件探测，只能直接连。
    mark = "" if os.name == "nt" else ("(存在)" if os.path.exists(path) else "(不存在)")
    print("socket   :", path, mark)
    kino = Kino(path)
    ok, message = kino.connect()
    print("connect  :", ok, message)
    if not ok:
        print("\n排查：Kinoklip 里 Preferences > System > Local Control 是否打开？窗口是否还开着？")
        print("      另一台用户/容器里运行时，KK_CONTROL_SOCKET 要指到同一个路径。")
        return 1
    try:
        print("version  :", kino.version())
        session = kino.session_info()
        print("session  :", session)
        info = kino.project_info()
        timelines = info.get("timelines") or []
        active = next((item for item in timelines if item.get("active")), {})
        print("project  : %s · %s fps · %s 帧"
              % (info.get("name"), info.get("fps"), active.get("durationFrames")))
        duration = int(active.get("durationFrames") or 0)
        if duration <= 0:
            print("frame    : 跳过（时间线是空的）")
            return 0
        frame = frame_arg if frame_arg is not None else min(duration - 1, int(duration * 0.25))
        frame = max(0, min(frame, duration - 1))
        data, png = kino.frame(frame, 640)
        if not png:
            print("frame    : %d 没有返回图片（%r）" % (frame, data))
            return 1
        target = os.path.join(paths.ensure(paths.cache_dir()), "titlefx-probe.png")
        with open(target, "wb") as handle:
            handle.write(png)
        print("frame    : %d → %s × %s，%d 字节 → %s"
              % (frame, data.get("width"), data.get("height"), len(png), target))

        if do_mix or do_onsets:
            from titlefx_timing import timeline as cutlib
            cut = cutlib.read(kino)
            spans = cut.usable()
            print("cut      : %d 段可用音频 / 共 %d 段，%d 帧 @ %g fps，音轨 %s"
                  % (len(spans), len(cut.spans), cut.frames, cut.fps,
                     ",".join(cut.audio_tracks) or "无"))
            if not spans:
                print("mix      : 跳过（没有可用音频片段）")
                return 0
            samples = cutlib.mix(cut)
            if samples is None:
                print("mix      : 失败（缺 numpy 或 ffmpeg）")
                return 1
            wav = os.path.join(paths.ensure(paths.cache_dir()), "titlefx-probe-cut.wav")
            cutlib.write_wav(samples, cutlib.MIX_RATE, wav)
            print("mix      : %.1f 秒 @ %d Hz，→ %s（%.1f MiB）"
                  % (len(samples) / cutlib.MIX_RATE, cutlib.MIX_RATE, wav,
                     os.path.getsize(wav) / 1048576.0))
            if do_onsets:
                from titlefx_timing import checkup
                times = checkup.speech_starts(samples, cutlib.MIX_RATE)
                print("starts   : %d 个语音段起点，前 12 个：%s"
                      % (len(times), ", ".join("%.2f" % t for t in times[:12])))
                print("           对帧体检靠它；如果这里是 0，说明这条粗剪没有可分的语音段。")
        return 0
    except KinoError as error:
        print("error    : %s: %s" % (error.code, error.message))
        return 1
    finally:
        kino.close()


if __name__ == "__main__":
    sys.exit(main())
