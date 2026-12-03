# 字幕模板的元素模型：研判（2026-12-02）

> 结论：窗口写死"字幕/人名条"两页是**表象**，根因是样式 JSON 只有 `title/plate` 两个固定槽、
> 位置各自绝对。
>
> **2026-12-02：模型已落地**（无旧样式包袱，直接 v2）：`template.py` + 样式改为
> `layout + elements`，发布器按元素遍历；对话框改为**字段表驱动**（`data/fields.json`），
> 每个元素自动生成一组表单——P1/P2/P3 全部到位。

## 1. 现状与问题

| 现象 | 根因 |
|---|---|
| 对话框只有两页 | `StyleDialog` 按"字幕/人名条"硬编码布局，元素类型写在代码里 |
| 加一个元素（比如角标、台标条、题花）要改代码 | 样式只认 `title` / `plate` 两个槽 |
| 调字幕位置要改 3–4 个值 | 文字 `textPosY`、底板 `posY`、有时还要改 `height`；三者没有父子关系 |
| 人名条与字幕的间距靠肉眼对 | 两者各自绝对定位，互不知情 |
| 动画只能选预设 | `animation` 是固定记录；复杂动画无法表达（用户已定：复杂动画在外部做好后当背景板导入） |

**关键约束（来自宿主）**：

1. 一个 Title 剪辑的"副本"只能从**基础层（第 0 层）**复制 → 每个剪辑只能有**一个**可复制的文本层；
2. 图层没有分组/父子变换 → 相对位置必须在**发送前**折算成绝对值；
3. 图层数影响纹理缓存（24 个状态）→ 元素越多，块内句数上限越低。

## 2. 目标模型

### 2.1 三层结构

```json
{
  "id": "newsbar", "name": "播控·底板条", "version": 2,
  "canvas": { "w": 1920, "h": 1080 },
  "layout": { "x": 0.5, "y": 0.11 },           // 字幕组基准点（底部量）
  "elements": [
    { "id": "sub", "kind": "text", "role": "subtitle", "name": "字幕文字",
      "pos": { "to": "group", "dx": 0, "dy": 0 },
      "font": { "size": 52, "color": "#fff2a8", "bold": false },
      "outline": { "color": "#20103a", "width": 5 },
      "text": { "align": "center", "lineSpacing": 100 } },

    { "id": "sub-plate", "kind": "shape", "role": "plate", "name": "字幕底板",
      "pos": { "to": "sub", "dx": 0, "dy": -0.012 },   // 相对字幕文字
      "shape": "rect", "size": { "w": 1500, "h": 170 },
      "fill": { "color": "#10131a", "opacity": 62 } }
  ],
  "clips": [
    { "id": "subtitle", "elements": ["sub", "sub-plate"],
      "text": "cue", "copies": "per_cue", "repeat": "block" },
    { "id": "nameplate", "elements": ["np-text", "np-plate"],
      "text": "speaker", "copies": "none",
      "when": { "kind": ["sync", "live"] }, "merge": "same_speaker",
      "track": "above" }
  ],
  "animation": { "in": "fade", "out": "fade" }
}
```

三层的分工：

- **elements**：画什么（每个元素 = 一个图层），位置可写 `to: "frame" | "group" | <element-id>`；
- **clips**：谁在什么条件下被生成（字幕按句复制、人名条按说话人合并）；
- **animation**：时间轴上的行为，仍走现有 `data/animations/*.json`。

### 2.2 相对定位怎么落地

发送前做一次**解析**（layered layout resolve）：

```
abs(element) = abs(element.pos.to) + (dx, dy)
abs(frame) = 原点
```

解析后仍然是"每层一个绝对 `textPosX/textPosY`"——**不需要宿主支持分组**。
于是"字幕上移 2%"只改 `layout.y` 一个值，底板因为 `to: "sub"` 自动跟着走。

### 2.3 与命令层的映射

| 模型 | 发布命令 |
|---|---|
| `clips[i]` 里第一个 `text` 元素 | `title.add set=…`（基础层，带文案） |
| 其余元素 | `title.layer_add kind=text/shape set=…` |
| 副本（`copies: per_cue/block`） | `title.layer_add duplicate=0` + 显式 `visible=true` |
| 层序 | 按 `elements` 数组顺序**从下到上**发送 |
| 相对位置 | 解析成绝对 `textPosX/textPosY` 再发 |

**硬约束的落法**：`clips[i]` 只允许一个 `text` 元素参与复制（其余文本要合并成多行或用 `layer_add` 独立层）。

## 3. 分三步走

| 期 | 状态 | 内容 | 结果 |
|---|---|---|---|
| **P1** | ✅ 完成 | 位置联动：`layout{x,y}` + 元素 `to/dx/dy`，发布前解析 | 对话框里改“组位置”一个值，底板自动跟随 |
| **P3** | ✅ 完成 | 元素数组 + 发布器遍历元素；样式直接改为 v2 | 加元素不再改代码：在 `elements` 里加一项即可 |
| **P2** | ✅ 完成 | 字段表驱动：控件由 `data/fields.json` 描述，表单按元素生成 | 加字段/加元素不再改 UI 代码；新元素自动出表单 |

## 4. 迁移与兼容

- 加载：`v1`（`title/plate`）→ 自动转成 v2 的两个元素（`sub` + `sub-plate`，绝对位置），
  内存里只跑 v2；保存时按 v2 写，**旧文件仍可读**；
- 命令层不变：v2 只是"我们这边的组织方式"，发出去的仍是 `title.*`；
- 用户模板：转换在读取时做，模板文件升级一次即可；`template: true` 的保留。

## 5. 风险与限制

| 风险 | 说明 | 对策 |
|---|---|---|
| 只能有一个可复制文本层 | 宿主 `duplicate` 从第 0 层复制 | 多行文本合成一个层；独立文本元素用独立剪辑 |
| 没有分组变换 | 相对位置只能在发送前折算 | 解析器把所有 `to` 解析成绝对坐标，**不做**运行时联动 |
| 图层膨胀 | 每个元素每句一层 | 元素数 × 句数 ≤ 24 个状态；超过就把块句数降下来（P3 加自动分块） |
| 复杂动画 | 逐帧曲线无法用现有 `animation` 记录表达 | 按你的思路：外部做好带 Alpha 的背景板/底板，作为素材导入到独立轨道；台子只负责让**文字**对齐它 |

## 6. 与"外部背景板"的配合（你提的路线）

1. 在 Ae/达芬奇里做好动态底板，导出带 Alpha 的 MOV（或 PNG 序列）；
2. 在 Kinoklip 里把它放到**字幕轨下面的一条视频轨**；
3. 台子这边只需要知道"文字基准点"（`layout`）对齐到那块素材的位置——P1 的 `layout` 正好就是为此。

这样"复杂动画"完全不进模板，避免了逐帧关键帧的命令风暴（一次发布几百条 `keyframe.set` 会拖慢撤销栈）。

## 7. 验收（每期）

| 期 | 验收 |
|---|---|
| P1 | 只改 `layout.y`，文字与其底板一起移动；旧样式打开位置不变；发布输出与改前逐键一致（除位置值） |
| P2 | 在 `fields.json` 里加一个字段，对话框自动出现且能写回；删除字段不再显示 |
| P3 | 用一份含三个元素的模板发布出三层字幕；旧 v1 样式自动迁移；图层顺序与数组一致 |
