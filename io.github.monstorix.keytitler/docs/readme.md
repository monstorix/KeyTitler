# KeyTitler 键幕 字幕特效

面向 Kinoklip 的**独立字幕特效渲染资产包**（由 KeyTitler 项目维护，非 Kinoklip 官方组件）：4 个着色器（扫显 / 外发光 / 渐变填充 / 故障）。
配套的 KeyTitler 打轴台（`KeyTitler/timing`）负责编辑、打轴与发布；本插件只提供渲染端资产与
`styles/`、`templates/` 两处样式/图文卡模板。不改 Kinoklip 源码。

目标与边界以 [`docs/goal-and-scope.md`](../../docs/goal-and-scope.md) 为准；
能力评估见 [`docs/subtitle-plugin-evaluation.md`](../../docs/subtitle-plugin-evaluation.md)。

## 目录

```
io.github.monstorix.keytitler/
  plugin.json       只声明 4 个着色器（无脚本、无预设）
  effects/          扫显、外发光、渐变填充、故障
  styles/           样式字典（打轴台读取：broadcast / variety / film）
  templates/        图文卡模板（lower_third / news_bar / credits / announcement）与 newsbar
```

## 为什么是 Title 剪辑，不是字幕轨

Kinoklip 的字幕轨（ST1）是**覆盖层**：`src/render/GlRenderer.cpp` 的 `ClipKind::Subtitle` 分支
直接返回，字幕不参与图层合成，挂不上特效、变换与遮罩。

Title 剪辑走正常图层路径，能挂任意特效与关键帧。所以字幕 = **一条专用视频轨上的 Title 剪辑**，
每句一条。

## 安装（AppImage）

以 AppImage 运行时，用户插件目录是 `~/.local/share/Kinoklip/plugins/`（可用环境变量
`KK_PLUGIN_USER_DIR` 改；开发版程序名不同时会换成对应的目录）。三种装法任选：

| 方式 | 做法 |
|---|---|
| **拖放**（最快） | 把 `io.github.monstorix.keytitler.kkplugin` 拖到 Kinoklip 窗口 |
| **Install…** | Preferences > Plugins > **Install…**，选 `.kkplugin` 文件 |
| **Install Folder…** | Preferences > Plugins > **Install Folder…**，选 `io.github.monstorix.keytitler/`（含 `plugin.json` 的那个目录）；或直接拷到 `~/.local/share/Kinoklip/plugins/` 再按 **Reload** |

装好后在 Preferences > Plugins 按 **Reload** 即可；着色器无需启用即出现在
Effects 库的「字幕特效」文件夹（着色器只在 GPU 上跑）。

## 与打轴台的配合

编辑、打轴、发布都在打轴台（`KeyTitler/timing`）里完成，本插件只作为渲染端：

- 打轴台发布字幕时用 `title.add` / `title.set` / `keyframe.set` 直接写参数，
  需要特效时 `effect.add type=plugin:io.github.monstorix.keytitler/glow` 引用本插件的着色器；
- 打轴台读 `styles/` 与 `templates/` 作为默认样式与图文卡模板（用户另存的写在用户目录）；
- 不再提供批量脚本与"拖到剪辑"的预设——那两条路是早期"脚本优先"工作流的遗留，
  已按北极星收敛到打轴台（见 `goal-and-scope.md §5`）。

## 着色器

| 特效 | 用途 |
|---|---|
| 字幕扫显 | `position` 0→1 关键帧 = 擦除/开合，可带边缘亮边 |
| 字幕外发光 | 按 alpha 扩散的可着色光晕（带 80 px 透明边） |
| 字幕渐变填充 | 两色渐变替换文字颜色，原色可按比例保留 |
| 字幕故障 | 条带错位 + 红蓝分离，随机种子只依赖帧号，导出可复现 |

`uTime` 是"剪辑开始后多少秒"，拿不到剪辑长度，所以**退场一律用关键帧**，不要用 `uTime` 硬算。

## 局限

- **没有面板**：不提供波形/预卷/自动推进的打轴台——那些在配套打轴台里。
- **CPU 回退渲染下插件特效不显示**（Kinoklip 的既有行为），此时字幕仍靠 Title 原生参数显示。

## 许可与出处

- 本插件：GPL-3.0-or-later（与 Kinoklip 的捆绑要求一致）。
- 着色器为本插件原创。
