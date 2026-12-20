# KeyTitler 键幕 — 字幕打轴与图文编排

[English](README.en.md) | 简体中文

KeyTitler 键幕是一款以键盘打轴为中心的字幕工具，由两部分组成：一个面向
[Kinoklip](https://github.com/SeniorMatt/kinoklip) 的标题渲染插件，和一个负责听打、对轴与发布的打轴台。
插件以独立命名空间 `io.github.monstorix.keytitler` 发布，直接装进 Kinoklip。编辑对着粗剪按回车打点，
文字、时间与样式一次做完，发布后就是时间线上的 Title 剪辑，不需要再拖位置。

Key 指键盘：连续打轴时手不离开键盘，空格播放、回车收句、Shift+Enter 留白、
Ctrl+N 新建，波形与画布只做校对。

仓库：<https://github.com/monstorix/KeyTitler>。
初始导入为 **SHA-256** 对象格式，克隆后无需特殊配置；老的 SHA-1 工具链需 git ≥ 2.42。

**接手先读 [`docs/handover.md`](docs/handover.md)**：架构、命令契约、发布流程、关键决策、
踩坑清单、待办与“接手第一步”。

**目标与边界以 [`docs/goal-and-scope.md`](docs/goal-and-scope.md) 为准**（一句话目标、北极星指标、三个不变量、
从 LibreTitle 拆掉的围栏）。下面只是操作手册。

这里是全部产出，**不在 Kinoklip 源码目录里**；不修改 Kinoklip 源码。

```
KeyTitler/                           仓库目录（GitHub 仓库名）
  io.github.monstorix.keytitler/      插件本体（独立维护，文件夹形态，可直接装）
    plugin.json                      清单：4 个着色器（无脚本 / 预设）
    effects/                         扫显、外发光、渐变填充、故障
    styles/                          样式字典（打轴台读取）
    templates/                       图文卡模板（打轴台读取）
    docs/readme.md                   使用说明（安装、着色器、与打轴台的配合）
  docs/
    goal-and-scope.md                **唯一权威**：目标、北极星指标、三个不变量、从 LibreTitle 拆掉的围栏
    subtitle-plugin-evaluation.md    评估报告：Kinoklip 插件接口能做什么、做不了什么、为什么这样设计
    timing-app-spec.md               打轴台规格（声从粗剪来、发布语义、手势、验收）
    animated-elements.md             动画入场 / 人名条 / 每句独立底板：路径、风险、分期
    element-model.md                 模板元素模型（元素数组 + 相对定位 + 字段表窗口）
    template-editor-ux.md            标题设计器的工作流与分期
    plate-media.md                   动画底板（带 Alpha 素材）可行性
    visual-editor.md                 可视化模板编辑与模板库
    rules.md                         按语言一份规则（断句/禁则/标签/职务词）与用户覆盖
    manuscript-api.md                稿件系统 API 对接
    cue-reuse-assessment.md          字幕片段复用（cue snippets）研判与落地
    ui-usability-audit.md            加入片段库后的界面易用性审计
    toolbar-menu-balance.md          工具栏 / 菜单栏平衡研判（候选与落点）
    ui-copy-style.md                 界面文案规范（术语、禁用口语与守卫测试）
    new-subtitle-document-assessment.md  新建字幕项目与宿主切换接入研判
    handover.md                      交接：架构、契约、决策、踩坑、待办
    kk-effects.md                    借 Kinoklip 特效的能力与边界
  dist/
    io.github.monstorix.keytitler.kkplugin   插件包（就是 zip），拖到 Kinoklip 窗口即可安装
    keytitler-timing.zip              打轴台源码包（Linux/Windows 安装脚本都在里面）
    keytitler-timing-linux.zip        同上，只带 install.sh
    keytitler-timing-windows.zip      同上，只带 install.ps1 / install.cmd
  timing/                            配套打轴台（PySide6）：cue 表 + 波形 + 按键打点 + 发布
  pack.py                            重新打包（改完插件后跑一次）
```

## 怎么用

编辑、打轴、发布都在**打轴台**（`cd timing && python3 -m titlefx_timing`）里完成。
插件装好后只提供 4 个着色器（Effects 库「字幕特效」文件夹）与 `styles/`、`templates/`
两处样式/图文卡模板；发布时打轴台按需引用（如外发光 `plugin:io.github.monstorix.keytitler/glow`）。
插件不含批量脚本或“拖到剪辑”的预设。

## 打轴台

```sh
cd timing && python3 -m titlefx_timing
```

表格里打字、空格播放、**回车步进**（一句一键）打完轴，按一次「发布」：一段话生成**一个** Title 剪辑
（每句是它的一个文本图层），时间点直接落在你打的那一帧上。依赖 PySide6 + numpy + FFmpeg。
声音不从源文件来：点「获取时间轴声音…」时，台子按时间线把音频段拼成一条缓存音轨（不改工程）。
详见 [`timing/README.md`](timing/README.md)，规格在 [`docs/timing-app-spec.md`](docs/timing-app-spec.md)。

## 界面语言

视图 → 界面语言 可在简体中文与 English 之间切换，保存后重启生效。界面语言与「字幕 → 语言（断句/判定规则）」相互独立：前者决定菜单与提示，后者决定分词和断句规则。

## 明暗主题

打轴台默认跟随系统明暗，文档设置（`Ctrl+4`）可切「跟随系统 / 深色 / 浅色」。
主窗口、时间线、波形与所有 Qt 对话框共用同一套配色；工具栏、菜单与图标按明暗自动提亮。
GTK/XApps 桌面（Linux Mint 等）会补系统图标目录并回退到 Adwaita/breeze/Papirus 等，
平台是 GTK 风格时自动改用 Fusion 渲染；文件选择框保持系统原生。

## 装成桌面应用

Windows 与 Linux 都是一条命令，装完直接从开始菜单/应用菜单启动，不用记 python 命令。

**Linux**

```sh
cd KeyTitler
chmod +x install/install.sh   # 从压缩包解压后执行位常常丢了，补一下
./install/install.sh          # 装到 ~/.local；PREFIX=/usr/local 可改位置
```

菜单里搜「KeyTitler」双击即开，终端也能用 `keytitler-timing`（旧命令 `titlefx-timing` 保留为别名）。

- 依赖：`python3` + `PySide6` + `numpy`（`jieba` 可选，装了断句更准）；`ffmpeg/ffplay` 用于波形与试听。
- 装什么：`~/.local/share/titlefx/{timing,io.github.monstorix.keytitler}`、`~/.local/bin/keytitler-timing`、
  桌面项 `~/.local/share/applications/keytitler.desktop`、图标。
- 更新：覆盖 `~/.local/share/titlefx/timing` 即可，菜单项不用重装。
- 卸载：`bash install/install.sh --uninstall`（不碰你的 `.titlefx.json` 与 Kinoklip 工程）。

**Windows（Kinoklip 兼容版）**

把 `keytitler-timing-windows.zip` 解压，双击 `install\install.cmd`（或在 PowerShell 里跑
`powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1`）。

- 要 Python 3.10+：脚本自己找 `python`/`py -3`，找不到就提示 `winget install Python.Python.3.12`；
  已在 `%LOCALAPPDATA%\KeyTitler\venv` 建虚拟环境，装 PySide6 与 numpy，不污染系统 Python。
- 装什么：程序与渲染资产在 `%LOCALAPPDATA%\KeyTitler\app`，启动脚本 `keytitler-timing.cmd`
  （另有 `keytitler-timing-console.cmd` 看报错），开始菜单快捷方式「KeyTitler 键幕」。
- 插件自动复制到 `%APPDATA%\kinoklip\Kinoklip\plugins\io.github.monstorix.keytitler`
  （设了 `KK_PLUGIN_USER_DIR` 就听它的），再去 Kinoklip 的 Preferences > Plugins 按 **Reload**。
- FFmpeg 不内置：`winget install Gyan.FFmpeg`，或把 `ffmpeg.exe/ffprobe.exe/ffplay.exe` 放进 PATH。
- 更新：重跑一次安装脚本（覆盖程序，保留配置与文档）。
- 卸载：`install.cmd -Uninstall`（只删程序与快捷方式；`%LOCALAPPDATA%\KeyTitler\venv` 留着，要删会提示命令）。

## 拿到包之后：测试清单

**A. 装插件**

1. 把 `dist/io.github.monstorix.keytitler.kkplugin` 拖到 Kinoklip 窗口（或 Preferences > Plugins > Install…），再按 Reload。
2. 应看到：Effects 库出现「字幕特效」（四个着色器）。
3. 本插件没有脚本与预设，也不申请工程/文件权限，装完即可用。

**C. 打轴台（先开 Local Control）**

1. Kinoklip：打开粗剪工程，Preferences > System > **Local Control** 打开，窗口留着别关。
2. 终端：`cd KeyTitler/timing && python3 -m titlefx_timing`，或桌面菜单打开 KeyTitler。
3. 点「**获取时间轴声音…**」（不打开源文件：对白已经在粗剪里）→ 空格播放 → 每句边界按回车 → 「发布到 Kinoklip」。

过：工具栏「已连接 · Kinoklip 版本 · 工程 · fps」；状态栏报「N 段音频 / M 秒」；面板上方出现**静帧预览**；
时间线出现「字幕块 1」，句句落在你打点的那一帧上（不用再拖）。

**D. 打完轴按一下 Ctrl+K「对帧体检」**

报告会弹窗（并写到用户缓存目录 `~/.cache/titlefx/check.txt`，Windows 是
`%LOCALAPPDATA%\titlefx\cache\check.txt`）：中位偏移、超出 ±2 帧的句子、延迟校准建议。

**E. 最想知道的反馈**

- 连接是否成功（成功文案 / 报错原文）
- 块内句间切换顺不顺，拖动时间线卡不卡
- 导出 SRT 与听感的偏差（几帧）
- 渐变/发光的观感（半径、强度默认值合不合适）

## 装到 AppImage 版 Kinoklip

用户插件目录（Qt 的 AppData 位置，Linux 是小写组织名 + 程序名）：
`~/.local/share/kinoklip/Kinoklip/plugins/`（`KK_PLUGIN_USER_DIR` 可改；开发版程序名不同则目录名不同）。
Windows 上是 `%APPDATA%\kinoklip\Kinoklip\plugins\`，安装脚本会自动复制过去。

| 方式 | 做法 |
|---|---|
| 拖放 | 把 `dist/io.github.monstorix.keytitler.kkplugin` 拖到 Kinoklip 窗口 |
| Install… | Preferences > Plugins > **Install…**，选那个 `.kkplugin` |
| Install Folder… | Preferences > Plugins > **Install Folder…**，选 `io.github.monstorix.keytitler/` |
| 手动 | `mkdir -p ~/.local/share/kinoklip/Kinoklip/plugins && cp -a io.github.monstorix.keytitler ~/.local/share/kinoklip/Kinoklip/plugins/`，然后在 Preferences > Plugins 按 **Reload** |

装好后按 Preferences > Plugins 里的 **Reload** 即可；着色器无需启用，
Effects 库会出现「字幕特效」文件夹。

## 更新

改完 `io.github.monstorix.keytitler/` 里的文件后：

```sh
python3 pack.py          # 重新生成 dist/：插件 .kkplugin + 三个打轴台包
```

再按上面的方式装一次即可。开发期可直接编辑
`~/.local/share/kinoklip/Kinoklip/plugins/io.github.monstorix.keytitler/`，在 Preferences > Plugins 按 **Reload**。

## 插件地址与旧标识

插件 id 是 `io.github.monstorix.keytitler`，使用项目自己的命名空间。安装脚本会把旧目录
`dev.kinoklip.keytitler` 一并清掉；旧工程里引用 `plugin:dev.kinoklip.keytitler/...` 的特效需要重新挂。

以下内部标识暂不改，避免破坏既有工程、模板与安装：

- Python 包 `titlefx_timing`、文档后缀 `.titlefx.json`；
- 用户目录：Linux 是 `~/.config/titlefx`、`~/.local/share/titlefx`、`~/.cache/titlefx`；
  Windows 是 `%APPDATA%\titlefx`（配置）与 `%LOCALAPPDATA%\titlefx`（数据、缓存）；
  `TITLEFX_CONFIG_DIR` / `TITLEFX_DATA_DIR` / `TITLEFX_CACHE_DIR` 可整体改；
- 发布到宿主的剪辑标记 `titlefx:cues` / `titlefx:card:<id>`（扫描与轻对账依赖它）。

## 自检

- 打轴台：`cd timing && python3 -B tests/selftest.py`（当前 1199 项，全绿）。
- 插件：仍需在真机确认 `plugin validate`（GL 3.3 / ES 3.0 双编译）、
  `plugin render preview`（四个着色器出图）。

## 许可

插件 GPL-3.0-or-later；规则移植自 LibreTitle（MIT），出处写在插件 `docs/readme.md` 与源码注释里。
