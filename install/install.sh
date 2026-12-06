#!/usr/bin/env bash
# 把 KeyTitler 打轴台装成普通桌面应用：菜单里能搜到，双击就能开，不用记 python 命令。
#
#   ./install.sh                 # 装到 ~/.local
#   PREFIX=/usr/local ./install.sh   # 换安装位置
#   ./install.sh --uninstall     # 卸载（保留文档 .titlefx.json，那是你的数据）
#
# 装什么：timing/（程序）+ io.github.monstorix.keytitler/（渲染资产）→ $PREFIX/share/titlefx
#         可执行 $PREFIX/bin/keytitler-timing（兼容旧名 titlefx-timing）、菜单项与图标。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
SHARE="$PREFIX/share/titlefx"
BIN="$PREFIX/bin"
APPS="$PREFIX/share/applications"
ICONS="$PREFIX/share/icons/hicolor/scalable/apps"
ACTION="${1:-install}"

say() { printf '%s\n' "$*"; }

check_deps() {
    local missing=""
    for module in PySide6 numpy; do
        if ! python3 -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$module') else 1)" 2>/dev/null; then
            missing="$missing $module"
        fi
    done
    if [ -n "$missing" ]; then
        say "缺少 Python 模块：$missing"
        say "  Arch/CachyOS: sudo pacman -S python-pyside6 python-numpy python-jieba"
        say "  Debian/Mint:  sudo apt install python3-pyside6.qtwidgets python3-numpy python3-jieba"
        return 1
    fi
    for tool in ffmpeg ffplay; do
        command -v "$tool" >/dev/null 2>&1 || say "提醒：没找到 $tool（波形/试听需要 FFmpeg）"
    done
    return 0
}

do_install() {
    check_deps || say "（仍会安装；装好依赖后即可运行）"
    mkdir -p "$SHARE" "$BIN" "$APPS" "$ICONS"
    rm -rf "$SHARE/timing" "$SHARE/dev.kinoklip.titlefx" "$SHARE/dev.kinoklip.keytitler" "$SHARE/io.github.monstorix.keytitler"
    cp -a "$ROOT/timing" "$SHARE/timing"
    cp -a "$ROOT/io.github.monstorix.keytitler" "$SHARE/io.github.monstorix.keytitler"
    find "$SHARE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true

    cat > "$BIN/keytitler-timing" <<EOF
#!/bin/sh
# 由 KeyTitler/install.sh 生成
export PYTHONPATH="$SHARE/timing\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m titlefx_timing "\$@"
EOF
    chmod +x "$BIN/keytitler-timing"
    ln -sf keytitler-timing "$BIN/titlefx-timing"   # 兼容旧命令

    cp "$ROOT/install/keytitler.svg" "$ICONS/keytitler.svg"
    cat > "$APPS/keytitler.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=KeyTitler 键幕
Name[en]=KeyTitler
Comment=字幕打轴、图文编排与发布
GenericName=Subtitle timing and design
Exec=$BIN/keytitler-timing
Icon=keytitler
Terminal=false
Categories=AudioVideo;Video;Qt;
Keywords=subtitle;timing;caption;kinoklip;字幕;打轴;
EOF
    chmod 644 "$APPS/keytitler.desktop"
    rm -f "$APPS/titlefx-timing.desktop" "$ICONS/titlefx-timing.svg"

    command -v update-desktop-database >/dev/null 2>&1 \
        && update-desktop-database "$APPS" 2>/dev/null || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 \
        && gtk-update-icon-cache -q "$PREFIX/share/icons/hicolor" 2>/dev/null || true

    say "已安装到 $SHARE"
    say "启动：桌面菜单搜「KeyTitler 键幕」，或终端 $BIN/keytitler-timing"
    if ! printf '%s' ":$PATH:" | grep -q ":$BIN:"; then
        say "提示：$BIN 不在 PATH 里，想用命令启动就把它加进去"
    fi
}

do_uninstall() {
    # 只删程序与插件；$SHARE/templates 是用户模板，保留。
    rm -rf "$SHARE/timing" "$SHARE/dev.kinoklip.titlefx" "$SHARE/dev.kinoklip.keytitler" "$SHARE/io.github.monstorix.keytitler"
    rmdir "$SHARE" 2>/dev/null || true
    rm -f "$BIN/keytitler-timing" "$BIN/titlefx-timing" \
          "$APPS/keytitler.desktop" "$APPS/titlefx-timing.desktop" \
          "$ICONS/keytitler.svg" "$ICONS/titlefx-timing.svg"
    command -v update-desktop-database >/dev/null 2>&1 \
        && update-desktop-database "$APPS" 2>/dev/null || true
    say "已卸载。你的 .titlefx.json 文档、用户模板和 Kinoklip 工程没有被碰。"
}

case "$ACTION" in
    install) do_install ;;
    --uninstall|uninstall) do_uninstall ;;
    *) say "用法：$0 [install|--uninstall]"; exit 2 ;;
esac
