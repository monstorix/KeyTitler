#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""把 io.github.monstorix.keytitler/ 打成一个可安装的 .kkplugin（就是 zip）。

    python3 pack.py

输出：dist/io.github.monstorix.keytitler.kkplugin
跳过 __pycache__ 与 .pyc；文件按路径排序写，便于 diff 与复现。
"""

import datetime
import json
import os
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "io.github.monstorix.keytitler")
APP = os.path.join(ROOT, "timing")
DIST = os.path.join(ROOT, "dist")
OUT = os.path.join(DIST, "io.github.monstorix.keytitler.kkplugin")
APP_OUT = os.path.join(DIST, "keytitler-timing.zip")


def collect(root):
    files = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git"))
        for name in names:
            if name.endswith(".pyc") or name.startswith("."):
                continue
            files.append(os.path.relpath(os.path.join(base, name), ROOT))
    return sorted(files)


def build_stamp():
    try:
        commit = subprocess.check_output(
            ["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
            text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    return {
        "commit": commit,
        "built_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def main():
    if not os.path.isfile(os.path.join(SRC, "plugin.json")):
        print("找不到 %s/plugin.json" % SRC)
        return 1
    files = collect(SRC)
    os.makedirs(DIST, exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            archive.write(os.path.join(ROOT, rel), rel)
    print("插件 %d 个文件 → %s（%.1f KiB）" % (len(files), OUT, os.path.getsize(OUT) / 1024.0))
    for rel in files:
        print("  " + rel)

    if os.path.isdir(APP):
        # 打轴台要读插件自带的样式与模板；zip 里必须一起带上，否则解压后
        # 找不到 io.github.monstorix.keytitler/styles，会退回空样式。
        app_files = collect(APP)
        app_files += collect(os.path.join(SRC, "styles"))
        app_files += collect(os.path.join(SRC, "templates"))
        with zipfile.ZipFile(APP_OUT, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel in app_files:
                archive.write(os.path.join(ROOT, rel), rel)
            archive.writestr("timing/titlefx_timing/build.json",
                             json.dumps(build_stamp(), ensure_ascii=False, indent=2))
        print("\n打轴台 %d 个文件 → %s（%.1f KiB）"
              % (len(app_files), APP_OUT, os.path.getsize(APP_OUT) / 1024.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
