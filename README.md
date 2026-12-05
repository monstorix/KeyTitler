# Title FX — 给 Kinoklip 用的特效字幕插件（独立工作目录）

仓库：<https://github.com/monstorix/KeyTitler>（初始导入为 **SHA-256** 对象格式，克隆后无需特殊配置；
老的 SHA-1 工具链需 git ≥ 2.42）。

**接手先读 [`docs/handover.md`](docs/handover.md)**：架构、命令契约、发布流程、关键决策、
踩坑清单、待办与"接手第一步"。

**目标与边界以 [`docs/goal-and-scope.md`](docs/goal-and-scope.md) 为准**（一句话目标、北极星指标、三个不变量、
从 LibreTitle 拆掉的围栏）。下面只是操作手册。

这里是全部产出，**不在 Kinoklip 源码目录里**：Kinoklip 只当它是"装好的插件"，源码一行没改。

```
titlefx/
  dev.kinoklip.titlefx/            插件本体（文件夹形态，可直接装）
    plugin.json                     清单：4 个着色器 / 13 个预设 / 6 个脚本
    effects/                        扫显、外发光、渐变填充、故障
    presets/                        外观 ×3、动效 ×6、特效栈 ×1、打轴台同步 ×3
    styles/                         样式字典（脚本与预设共用）
    scripts/                        生成 / 打轴 / 检查 / 导出 / 只更新文本 / 加深光
    samples/                        demo.srt 与同一段台词的纯文本
    titlefx.config.json             运行配置（编辑器里改）
    docs/readme.md                  使用说明（安装、五步流程、局限）
  docs/
    goal-and-scope.md               **唯一权威**：目标、北极星指标、三个不变量、从 LibreTitle 拆掉的围栏
    subtitle-plugin-evaluation.md   评估报告：KinoKlip 插件接口能做什么、做不了什么、为什么这样设计
    timing-app-spec.md              打轴台规格（声从粗剪来、发布语义、手势、验收）
    animated-elements.md            动画入场 / 人名条 / 每句独立底板：路征、风险、分期
    element-model.md                模板元素模型（元素数组 + 相对定位 + 字段表窗口）：研判与三步计划
    template-editor-ux.md           模板编辑器双栏方案（输出剪辑 / 图层 / 合成预览）与分期
    plate-media.md                  动画底板（带 Alpha 素材）可行性：命令、约束、P1 方案
    visual-editor.md                可视化模板编辑（画布拖柄/工具/吸附）与模板库：研判与分期
    rules.md                        规则模块：按语言一份配置（断句/禁则/标签/职务词）与用户覆盖
    manuscript-api.md               稿件系统 API 对接研判：接口、映射、客户端与同步策略
    handover.md                     交接：架构、契约、决策、踩坑、待办（接手先读）
    kk-effects.md                   借 Kinoklip 特效：剪辑特效链/OFX/DCTL/节点合成的能力与边界
  dist/
    dev.kinoklip.titlefx.kkplugin   插件包（就是 zip），拖到 Kinoklip 窗口即可安装
    titlefx-timing.zip              打轴台源码包（解压后 cd timing && python3 -m titlefx_timing）
  timing/                           配套打轴台（PySide6）：cue 表 + 波形 + 按键打点 + 发布
  pack.py                           重新打包（改完插件后跑一次）
```

## 怎么用（两次双击，不用脚本）

1. Effects 库 > **Titles** > **Text** 双击 → 播放头生成一条 Title 并自动选中，直接打字。
2. Effects 库 > **Toolbox > Presets > 字幕特效** > 双击「**套用 · 播控**」（或综艺 / 影片）→
   样式 + 淡入淡出 + （综艺）渐变/发光 一次到位，一个撤销步。

**整段**字幕才用 Workspace > Scripts 里的「字幕 · 批量：…」脚本。

## 打轴台（配套应用）

```sh
cd timing && python3 -m titlefx_timing
```

表格里打字、空格播放、**回车步进**（一句一键）打完轴，按一次「发布」：一段话生成**一个** Title 剪辑
（每句是它的一个文本图层），时间点直接落在你打的那一帧上。依赖 PySide6 + numpy + FFmpeg。
声音不从源文件来：点「获取时间轴声音…」时，台子按时间线把音频段拼成一条临时音轨（不改工程）。
详见 [`timing/README.md`](timing/README.md)，规格在 [`docs/timing-app-spec.md`](docs/timing-app-spec.md)。

## 装成桌面应用（给最终用户）

```sh
cd titlefx
./install/install.sh          # 装到 ~/.local；PREFIX=/usr/local 可改位置
```

菜单里搜「字幕打轴台」双击即开，终端也能用 `titlefx-timing`。

- 依赖：`python3` + `PySide6` + `numpy`（`jieba` 可选，装了断句更准）；`ffmpeg/ffplay` 用于波形与试听。
- 装什么：`~/.local/share/titlefx/{timing,dev.kinoklip.titlefx}`、`~/.local/bin/titlefx-timing`、
  桌面项 `~/.local/share/applications/titlefx-timing.desktop`、图标。
- 更新：覆盖 `~/.local/share/titlefx/timing` 即可，菜单项不用重装。
- 卸载：`./install/install.sh --uninstall`（不碰你的 `.titlefx.json` 与 Kinoklip 工程）。

## 拿到包之后：测试清单

**A. 装插件**

1. 把 `dist/dev.kinoklip.titlefx.kkplugin` 拖到 Kinoklip 窗口（或 Preferences > Plugins > Install…），再按 Reload。
2. 应看到：Effects 库出现「字幕特效」（四个着色器）；Toolbox > Presets（字幕特效 10 个 + 打轴台同步 3 个）。
3. 批量脚本默认是关的；要用就在 Preferences > Plugins 里启用（会提示要的权限）。

**B. 两步上字幕（不用脚本）**

1. Effects > Titles > Text 双击 → 播放头出条并自动选中 → 直接打字。
2. Presets > 字幕特效 > 「套用 · 综艺」双击 → 渐变填充 + 外发光 + 弹入。

过：字有渐变色、外圈发光、开头有弹入；撤销一步能全退。
不过：如果只见白字没特效，看看是不是 CPU 回退渲染（插件特效只在 GPU 上跑）。

**C. 打轴台（先开 Local Control）**

1. Kinoklip：打开粗剪工程，Preferences > System > **Local Control** 打开，窗口留着别关。
2. 终端：`cd titlefx/timing && python3 -m titlefx_timing`。
3. 点「**获取时间轴声音…**」（不打开源文件：对白已经在粗剪里）→ 空格播放 → 每句边界按回车 → 「发布到 Kinoklip」。

过：工具栏「已连接 · Kinoklip 版本 · 工程 · fps」；状态栏报「N 段音频 / M 秒」；面板上方出现**静帧预览**；
时间线出现「字幕块 1」，句句落在你打点的那一帧上（不用再拖）。
不过：先跑 `python3 timing/tools/probe.py --mix` 看卡在哪一环（握手 / 取帧 / 拼声）。

**D. 打完轴按一下 Ctrl+K「对帧体检」**

报告会弹窗（并写到 `/tmp/titlefx-check.txt`）：中位偏移、超出 ±2 帧的句子、延迟校准建议。
这份报告就是下一步（自动校准 / 块标记 / 就地更新）的依据。

**E. 最想知道的反馈**

- 连接是否成功（成功文案 / 报错原文）
- 块内句间切换顺不顺，拖动时间线卡不卡
- 导出 SRT 与听感的偏差（几帧）
- 渐变/发光的观感（半径、强度默认值合不合适）

## 装到 AppImage 版 Kinoklip

用户插件目录：`~/.local/share/Kinoklip/plugins/`（`KK_PLUGIN_USER_DIR` 可改；开发版程序名不同则目录名不同）。

任选一种：

| 方式 | 做法 |
|---|---|
| 拖放 | 把 `dist/dev.kinoklip.titlefx.kkplugin` 拖到 Kinoklip 窗口 |
| Install… | Preferences > Plugins > **Install…**，选那个 `.kkplugin` |
| Install Folder… | Preferences > Plugins > **Install Folder…**，选 `dev.kinoklip.titlefx/` |
| 手动 | `mkdir -p ~/.local/share/Kinoklip/plugins && cp -a dev.kinoklip.titlefx ~/.local/share/Kinoklip/plugins/`，然后在 Preferences > Plugins 按 **Reload** |

装好后**还要启用**：插件带脚本（会改工程、读写文件），装完默认是关闭的，
在 Preferences > Plugins 里看一眼权限再打开。着色器与预设不需要启用就能用
（Effects 库的「字幕特效」文件夹）。

## 更新

改完 `dev.kinoklip.titlefx/` 里的文件后：

```sh
python3 pack.py          # 重新生成 dist/：插件 .kkplugin + 打轴台 .zip
```

再按上面的方式装一次。注意 `titlefx.config.json` 与 `titlefx.state.json` 是写在**已安装**的插件目录里的，
卸载/重装会以包内的默认配置为准；要保留配置就先从装好的目录里拷出来。

开发期更快的办法：直接编辑 `~/.local/share/Kinoklip/plugins/dev.kinoklip.titlefx/` 里的文件，
在 Preferences > Plugins 按 **Reload**（着色器与预设热重载，脚本下次运行生效）。

## 自检（不启动 Kinoklip）

```sh
cd dev.kinoklip.titlefx
python3 scripts/titlefx_selftest.py          # 42 项规则与格式
python3 scripts/titlefx_bridge_selftest.py   # 27 项，假命令层跑完整生成流程
```

仍需在真机确认：`plugin validate`（GL 3.3 / ES 3.0 双编译）、`plugin render preview`（四个着色器出图）、
以及真实素材上的打轴手感。

## 许可

插件 GPL-3.0-or-later；规则移植自 LibreTitle（MIT），出处写在插件 `docs/readme.md` 与源码注释里。
