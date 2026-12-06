# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m titlefx_timing"""

import sys

from . import build_label


def run() -> int:
    # 界面语言要在导入 ui 之前确定：ui 的模块级常量会按当时语言取文案。
    from . import i18n, settings
    i18n.set_language(settings.load().get("ui_language"))
    from .ui import main
    return main()


if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        print(build_label())
        sys.exit(0)
    sys.exit(run())
