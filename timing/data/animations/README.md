# 动画预设（数据）

台子发布时按层发关键帧，用的就是这里的记录。样式/模板里写 `"animation": "<文件名>"` 即可。

| 字段 | 含义 |
|---|---|
| `in_frames` | 入场占多少帧（0 = 硬切） |
| `in_interp` | 入场插值：`linear` / `easeIn` / `easeOut` / `easeInOut` / `smooth` |
| `in_shift_y` | 入场时的 `textPosY` 偏移（负数=从下方抬上来） |
| `in_shift_x` | 入场时的 `textPosX` 偏移（负数=从左侧滑入） |
| `in_scale` | 入场时的字号偏移（负数=从小放大） |
| `out_frames` | 出场淡出多少帧 |
| `out_interp` | 出场插值 |

规则：

- 第一句从块首开始时没有提前空间，自动退化为硬切；
- 不带 `animation` 的样式输出与旧版逐键一致（全是 `hold`）；
- 想在本机试一个新数值：放到 `~/.local/share/titlefx/data/animations/`，同名覆盖，不进仓库。

内置：`fade`（淡入）、`slide_up`（上滑）、`slide_x`（横滑）、`pop`（弹一下）。
