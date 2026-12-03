# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 -m titlefx_timing"""

import sys

from . import build_label
from .ui import main

if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        print(build_label())
        sys.exit(0)
    sys.exit(main())
