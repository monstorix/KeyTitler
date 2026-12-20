# 借 Kinoklip 特效做动画底板：能力研判（2026-12-03）

> 结论先行：**能借，但要分三层看**。
>
> 1. **剪辑特效链**（`effect.*` + `keyframe.set`）——打轴台**今天就能用**，含 OFX 与 DCTL；
> 2. **节点合成**（Compositing page）——宿主能力完整，但**控制协议没有 `comp.*` 命令**，
>    只能在 Kinoklip 界面里建；台子最多把做好的 composition 当媒体剪辑**放置/对齐**；
> 3. **转场**（`transition.*`）——有命令，但属于相邻剪辑之间的关系，不适合底板。
>
> 所以近期最优仍是：**底板独立成剪辑**（已实现），需要特效时给那条剪辑挂 `effect`/DCTL/关键帧；
> 复杂节点图交给用户在 Kinoklip 做，台子只负责放对位置与时间。

## 0. 上游复核（2026-12-03 初核 `cd73050`，2026-12-05 再核 `13087de4`）

2026-12-03 初核（`dev`，`cd73050`），重新克隆上游对本地 fork 比对：

- **命令层完全一致**：`diff -rq` 两个仓库的 `src/app/commands` 无差异——就我们能调到的能力而言，
  本地 fork 不落后；
- **上游仍无 `comp.*`**：`grep 'comp\.' src/app/commands` 为空，composition 仍只能界面建；
- 上游有而我们在报告里补上的能力：`generator.add` 可建**程序化生成剪辑**——
  `solid_color`、`linear_gradient`、`radial_gradient`、`four_color_gradient`、
  `composition_clip`（自带空节点图的透明剪辑）、各类模板调整剪辑（`Generators.h`）；
- 这意味着**不依赖任何外部素材**也能做底板：渐变/纯色剪辑的参数（center/angle/radius…）都可打关键帧。

2026-12-05 再核（HEAD `13087de4`）：命令层仍 76 个命令，与上次清单**无新增**；
`comp.*` / `title.get` / `playhead.*` / `transport.*` / `clip.duplicate` / `preset.apply` /
`selection.*` / `subtitle.*` 全部仍无。插件预设配方仍只有
`$clip / $start / $end / $duration / $playhead / $last_effect`（无 `$last_clip`），
脚本仍无 argv / 对话框。本轮上游更新集中在 UI（Resolve 风格 hover/pressed）、滚轮缩放、
启动 trace、反向缓存解码，**命令层与插件 API 零变化**。

再对照上游 `docs/roadmap.md` 的「Now / Version 1.2」规划（当时的 roadmap），与当时的命令层缺口零交集；
当时判断“没有在推进这些缺口”。

2026-12-20 再核（HEAD `048dd43b`，Kinoklip **1.16.1 ~ 1.17.3**，458 commits）：
GitHub issue #26 在 v1.16.1 落地，**命令层新增 9 个命令 + 2 处读回扩展**，缺口一半被补上：

| 新能力 | 形式 | 说明 |
|---|---|---|
| 读标题图层参数（title.get） | `title.layer_list params=true`（`keyframes=true`、`at=`） | 每层 `params` 返回完整有效参数（字体/字号/颜色/位置/对齐/描边/阴影/背景/间距…，格式同 `title.layer_set set`）；`keyframes` 附 `[{at,value,interp}]` |
| 读播放头 / 选择集 / 撤销位置 | `session.info`（live）新增 `playhead{frame,timecode}`、`selection{clips,tracks,currentClip}`、`undo{index,count,undoText,redoText}`、`activeTimelineName`、`fps` | 与 `kinoklip mcp` 共用 `executeLive`（Local Control 也走这里，`ctx.selection` = 窗口选择模型），titlefx 现有 Local Control 连接可直接拿到 |
| 批量命令 = 一个撤销步 | `batch.run`（`steps:[{command,arguments}]` ≤200 步） | 失败整批回滚；步骤间**不能引用上一步返回结果**；不能含 save/select timeline/render/create project |
| 撤销历史 / 撤销 / 重做 | `undo.info`、`undo.undo`、`undo.redo`（`steps` + `expect`） | live only；`expect` 校验下一步名，防误撤 |
| 原生字幕轨 cue 命令 | `subtitle.track_list`、`subtitle.cue_list`、`subtitle.cue_add`、`subtitle.cue_set`、`subtitle.cue_delete` | 可自动建 ST 轨、默认 3 秒、防重叠；`cue_set` 只改 text/start/end/enabled，**不改样式**；字幕轨仍是覆盖层（`ClipKind::Subtitle` 仍 `return false`，不参与图层合成、挂不上特效） |

**这 1.16.1 的 make-ready 已在 2026-12-09 评估并接入**（见 `upstream-1.16-assessment.md` 与 `handover.md`）：
`title.layer_list params`（读回/样式核对与写回）、live `session.info`（`hostctx.py` 轮询，状态栏播放头/选中数、
定位宿主选中标题、宿主当前帧新建）、`batch.run`（已有 id 的更新/样式/标记批处理，≤200 步/批）、
`undo.info`（发布前后记录撤销位置）。原生字幕命令未接入（与不变量 3 不兼容）。
1.16.1 仍未做（`docs/behavior-spec.md` 235.7）：change feed（仍需轮询 `session.info`）、
`clip.duplicate`、`track.delete/move`；插件预设/脚本已在 2026-12-05 随插件瘦身移除，
`preset.apply` / `$last_clip` / 脚本参数对 titlefx 已不再需要。

2026-12-20 再核 **1.16.2 ~ 1.17.3（`de761d03..048dd43b`，282 commits）**：**没有新可借能力**——
命令名仍 83 个（无新增/删除）、无新增命令参数、`PresetRecipe`/插件 API 无变化；
命令层代码 diff 只有 `transition.add/set` 的 overlap 语义（titlefx 不发 `transition.*`）、
`.kinoklip` 输出防误写、`plugin.copy_builtin` 的 CRLF 容错；插件层是 Windows `python` 查找与 probe 容错。
1.16.2–1.17.3 的发布说明集中在 UI/特效/追踪/Inspector 预设/性能/导出。
结论：本轮上游更新**对 titlefx 无可借用新能力**；维持 1.16.1 已接入的读回/批量/撤销记录即可。

## 1. 可调用能力（有命令）

### 1.1 剪辑特效链

| 命令 | 作用 | 源码 |
|---|---|---|
| `effect.list [category]` | 列特效/转场/生成器/标题的 id（含 OFX 插件） | `src/app/commands/EffectCommands.cpp` |
| `effect.add clip= type= [set=[k=v…]]` | 给剪辑加一个特效，返回实例 id | `ClipEffectCommands.cpp:225` |
| `effect.stack clip=` | 按生效顺序列出实例 id、开关、参数值 | `ClipEffectCommands.cpp:235` |
| `effect.set clip= effect= key= value=` | 改参数（会按描述符校验范围/选项） | `ClipEffectCommands.cpp:241` |
| `effect.enable/remove` | 开关 / 删除 | `ClipEffectCommands.cpp:253-263` |
| `keyframe.set clip= effect= param= at= value= interp=` | **特效参数也能打关键帧**（`effect` 传实例 id） | `KeyframeCommands.cpp:33,239` |

- 特效类别：`video / audio / generator / title`（`EffectRegistry.h`）；
- `effect.add` 只接受 `VideoEffect`、`AudioEffect`（转场走 `transition.*`）；
- 视频剪辑上的标题（我们的字幕剪辑）同样能加视频特效——现用的
  `plugin:io.github.monstorix.keytitler/glow`、`gradient_fill` 就是这么发的。

### 1.2 OFX（OpenFX）

- 宿主扫描插件目录后，把每个 OFX 注册成普通视频特效：
  `id = "ofx:" + <identifier>`（`OfxRegistry.cpp:801,849-856`，`kOfxIdPrefix` 在 `OfxRegistry.h:27`）；
- **同时注册成节点类型**（`NodeRegistry::registerEffectNode`，`OfxRegistry.cpp:864`）——
  也就是说 OFX 在编辑页是特效、在合成页是节点；
- 台子侧无需特殊处理：`effect.list` 看得到，`effect.add type=ofx:...` 就能用；
  插件没装/加载失败时 `effect.add` 会报 `unknown_effect`。

### 1.3 DCTL

- DCTL 是一个**内置视频特效**：`id = "dctl"`（`VideoEffectKeys9.h:18`），
  参数 `dctlFile`（绝对路径）+ 按 .dctl 里 `DEFINE_UI_PARAMS` 生成的滑杆/颜色参数
  （`BuiltinVideoEffects9.cpp:187-195`）；
- 编译器是 `DctlTranslator`（.dctl → GLSL），像素在 GPU 上跑（`GlDctl.cpp`）；
- 用法：`effect.add clip= type=dctl set=["dctlFile=/path/x.dctl"]`，
  之后可以 `effect.set` 改滑杆、`keyframe.set effect=<实例> param=<滑杆key>` 打关键帧。

### 1.4 转场（备查，不用）

`transition.add / set / remove`（`TransitionCommands.cpp:197-238`）作用于 `clip.transitionIn/Out`，
是“相邻两个剪辑之间”的效果；对底板这种独立元素没有意义，除非要做整块字幕的进出转场。

## 2. 节点合成：能力强，但**不可编程**

`src/core/Composition.h` + `docs/compositing-page.md`：

- 每个视频剪辑可以挂一张**节点图**，结果替换该剪辑的画面；
- 节点集：`MediaIn/Out`、`Merge`、`Transform`、`Tracker`、`PlanarTracker`、`Polygon Mask`、
  `Blur/Filters`、`Color/Curves`、`Scene3D`、`Particles`、`Paint`、`Group/Macro`；
- 参数是 `ParamSet`，关键帧按 **composition 帧**存；GPU（`GlComposition`）与 CPU（`CpuComposition`）
  走同一套数学（`CompMath`），保证两路一致；
- **命令层没有 expose**：`grep "composition" src/app/commands/*.cpp` 为 0，
  app 内只有 `Screenshot.cpp` 读 composition 做截图。所以台子**不能创建/连线/改节点**。

能做的只有一件事：**把已存在的 composition 当媒体放上去**。
`media.list` 的 `kind` 里有 `composition`；拿到 id 后
`clip.add media=<composition id> track=… at=… source-out=…` 即可按块放置、对齐——
和现在放 MOV 底板完全同一条路径。

## 3. 三条落地路线

| 路线 | 做法 | 现在能做吗 | 限制 |
|---|---|---|---|
| **R0 生成器底板** | `generator.add generator=linear_gradient/radial_gradient/solid_color` 建底板剪辑（无素材），参数打关键帧做流动/扫光 | ✅ **已实现**（`clip.generator`） | 渐变参数有限；复杂图案仍要外部素材或节点图 |
| **R1 剪辑特效 + 关键帧** | 底板独立成剪辑（`clip.media` 已支持）；对该剪辑 `effect.add`（glow/blur/渐变/DCTL）+ `keyframe.set` 做闪烁/扫光 | ✅ **已实现**（`clip.effects` + `keys`） | 特效是**剪辑级**，一个 Title 里的文字与底板会被一起处理；要分开就拆剪辑 |
| **R2 放置 composition** | 用户在 Kinoklip 合成页做好节点图 → 媒体池出现 composition → 台子按块 `clip.add` | ✅ **已实现**（`clip.composition`） | 节点图只能 UI 建；composition id 属于工程，换工程失效；不能改节点 |
| **R3 数据驱动节点图** | 让台子生成 `MediaIn→…→MediaOut` 的节点图 | ❌ 需上游 | 需要 `comp.*` 命令或插件 API；不建议直接改工程文件 |

R1 与 R2 可以并存：R1 负责“小效果”（发光、DCTL 调色），R2 负责“复杂合成”（粒子、3D、跟踪）。

## 4. 命令样例（可直接粘）

```text
# 1) 给某个底板剪辑加 OFX 发光（视插件是否装了）
effect.add clip=301 type=ofx:com.example.glow set=["radius=20", "intensity=60"]

# 2) 查实例 id 并给参数打关键帧（clip 内帧）
effect.stack clip=301
keyframe.set clip=301 effect=1 param=radius at=0 value=8 interp=easeIn
keyframe.set clip=301 effect=1 param=radius at=12 value=28 interp=easeOut

# 3) DCTL
effect.add clip=301 type=dctl set=["dctlFile=/home/me/looks/warm.dctl"]
keyframe.set clip=301 effect=2 param="Amount" at=0 value=0 interp=linear

# 4) 放置用户做好的 composition（id 来自 media.list 的 kind=composition）
clip.add media=<composition-id> track=V2 at=25 source-out=85
```

## 5. 约束与坑

1. **没有 layer 级特效**：`title.layer_*` 只有可见性/参数，没有 effect；想只给底板加效果，
   底板必须是**独立剪辑**（现有 `clip.media` 路线正好满足）。
2. **关键帧时间轴**：以剪辑内帧计（0 = 剪辑头）。按块对齐时要减剪辑起点，越界会报
   `the time must be inside clip`。
3. **DCTL 路径是绝对路径**：换机器/换目录要 `effect.set` 重指；建议把 .dctl 放工程旁并写
   相对路径的转换由使用者负责。
4. **OFX 依宿主加载**：`OfxRegistry::load()/loadAsync()` 在宿主启动时跑；台子连的是一个**已启动**的
   Kinoklip，所以要看它启动时插件是否可用（`effect.list` 可查）。
5. **composition 不可编程**：目前没有 `comp.*`；R2 只能是“用户建、台子放”。
6. **转场不是底板**：`transition.*` 作用于相邻剪辑边界，会改变剪辑时长语义。

## 6. 建议分期

| 期 | 内容 | 成本 | 备注 |
|---|---|---|---|
| **P1** | 模板剪辑加 `effects`（列表，含 DCTL/OFX）+ `keys`（相对块首的帧偏移） | 0.5 天 | ✅ 已实现：发布时对该剪辑发 `effect.add` + `keyframe.set`，见 `publish.clip_effects()` |
| **P1.5** | 程序化底板 `clip.generator`（渐变/纯色）+ 关键帧，优先于媒体底板 | 0.5 天 | ✅ 已实现：`publish.clip_plate()/place_plate()`，不需要 `media.import` |
| **P2** | 「媒体池 composition 选择器」：`media.list` 里挑 `kind=composition`，按块 `clip.add` | 0.5 天 | ✅ 已实现：`clip.composition`（填 id 或名称），找不到只提示 |
| **P3** | 推动上游 `comp.*` 命令（或插件 API） | 需上游| 才能“模板生成节点图”；在那之前不要写工程文件绕 |

## 7. 一句话总结

- **能拿的**：剪辑特效链（含 OFX/DCTL）+ 关键帧，今天就能用；
- **拿不到的**：节点图的编程接口；
- **正确的分工**：台子负责“什么时候、放在哪”，Kinoklip 负责“长什么样、怎么动”；
  底板独立成剪辑是唯一能同时吃到这两边的能力边界。
