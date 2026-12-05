# 性能排查（2026-12-06）

范围：打轴台自身（`timing/titlefx_timing/`）与 titlefx 插件（GLSL / 模板资产）。
目标：不拖慢 Kinoklip 的渲染与交互；打轴台不因走带、扫描、发布出现高占用、卡顿或资源泄漏。

## 结论

- 打轴台最严重的问题不是发布，而是**波形在每一次播放头 tick（30 ms）都整段重画**：2000 句时一次 36 ms，相当于每秒烧掉一整核；在 HiDPI（`devicePixelRatio > 1`）下缓存判断写错，缓存完全失效，问题变成常态。
- 其次是**暂停/点击时同步等 `ffplay` 退出**（最多 1 秒），这是“点击几乎停不住”的直接原因。
- 插件没有 CPU 逐帧逻辑；最重的 `glow` 是每像素 32 次纹理采样，应只用于小面积标题，不要给全屏滚动字幕加。
- 发布 500 句块模式约 2551 条命令；真实 socket 下约 0.5–2.5 秒，仍在 UI 线程同步执行，发布期间窗口会短暂无响应（见“未改”）。

## 已修

### 1. 波形背景缓存（打轴台）

`ui.Waveform` 原本在 `paintEvent()` 里重算峰值、重画全部句子/卡片带。现在：

- `_build_background()` 把波形与字幕/卡片带画进 `QPixmap`，只在文档、媒体、尺寸变化时重建；
- `paintEvent()` 平时只 `drawPixmap` + 播放头/光标两条线；
- `set_playhead()` / `set_cursor()` 对 1e-4 秒内的重复值直接返回；
- 缓存判定用逻辑尺寸 `_bg_for`，不再用 `QPixmap.size()` 与控件尺寸比较（HiDPI 下前者是设备像素，会永远不相等）；
- HiDPI：按 `devicePixelRatioF()` 建图并 `setDevicePixelRatio()`；QPainter 已按逻辑像素自动缩放，**不再**手动 `painter.scale()`（否则会二次缩放、波形被裁到下半屏）。缓存键包含 DPR，跨屏切换会重建。

实测（离屏，2000 句）：首帧背景 **36 ms**，之后每次走带 **0.118 ms**。2× DPR 下连续 3 次 `render()` 只重建 1 次。

### 2. 走带定时器

- 播放时 30 ms，暂停时 200 ms（原来暂停也 33 Hz）；
- 只有时间码/按钮文案变化才 `setText`/`setIcon`。

### 3. 波形峰值

`media.peaks()` 从 Python 逐列 `min/max` 改为 `np.minimum.reduceat` / `np.maximum.reduceat`，减少大段 Python 循环与切片分配。60 秒音频、600/1000/1600 列，未命中缓存约 **0.12 / 0.18 / 0.17 ms**。

### 4. `ffplay` 退出不阻塞 UI

`audio.Player.stop()` 原来 `terminate()` 后同步 `wait(timeout=1.0)`。现在：

- `terminate()` 后最多等 50 ms，不退就 `kill()`；
- 收尸放到后台 daemon 线程；
- 真实 `ffplay` 实测 `stop()` 约 **15 ms**（原来最长 1 秒）。

同时修了播放自然结束时 `position()` 返回 `None` 导致播放头跳回 0 的问题：按 `_anchor + elapsed` 收敛到 `_limit`（片段播放的终点）后停在结束处。

### 5. 时间线音频缓存

- 原 `tempfile.mkdtemp(prefix="titlefx-cut-")` 每取一次时间线就留下一个 WAV，且文档指向临时目录，重启即失效；
- 改为 `$XDG_DATA_HOME/titlefx/audio/cut-<文档路径 sha1>.wav`，同一工程复用；
- 启动清理一天前的旧 `/tmp/titlefx-cut-*`；
- 只保留最新 8 个缓存 WAV，避免无限增长。

### 6. 外部标题扫描

`_scan_external()` 原来每次 `_refresh_all()` 都 `track_list` + 每个视频轨 `clip_list`。现在 1.5 秒 TTL，`force=True` 或传入候选时立即重扫；未连接时直接清空。

### 7. 其他

- `timeline.write_wav()` 按 30 秒分块转换/写入，避免整段 PCM 再复制一份（2 分钟约 2.5 ms）。
- 预览请求按面板宽度要图（320–960 px，按 DPR），不再固定 640 px，减少宿主 `frame.view` 的渲染成本。
- `QTimer` 在暂停时降到 5 Hz；`Waveform` 不再每 tick 触发整段重绘。

## 插件（GLSL）

| 效果 | 每像素纹理采样 | 说明 |
| --- | ---: | --- |
| `gradient_fill` | 1 | 生成渐变，成本低 |
| `reveal` | 1 | 位置/软边/方向/描边 |
| `glitch` | 3 | RGB 分离 + 扫描线 |
| `glow` | **32** | 16 方向 × 2 半径；1080p 全屏标题约 6600 万采样/帧 |

- 插件没有 CPU 逐帧逻辑，也没有常驻线程/定时器；性能成本全部在宿主渲染的标题区域像素上。
- `glow` 只建议用于人名条、标题条等小面积；不要给全屏滚动字幕（片尾）加，否则 1080p 下每帧多出数千万次采样。
- 插件已无脚本、无状态文件，不参与发布循环；打轴台发布只发命令，不参与宿主渲染。

## 内存与规模

- 粗剪拼声固定 16 kHz 单声道 float32：**约 230 MB/小时**（2 小时约 460 MB），另加解码单段的临时数组；这是长素材的主要内存上限。
- 波形 8 kHz float32：约 115 MB/小时，与拼声同时存在时按两倍估算。
- 发布规模：500 句、块模式 20 句/块 → 25 个标题剪辑、约 2551 条命令；逐条模式 500 个剪辑。宿主侧同时只有一个标题在画面上，图层/关键帧数随句数线性增长，不随工程时长增长。
- 发布基准（FakeKino，无网络）：200 句 0.016 s / 1021 命令；500 句 0.033 s / 2551 命令。

## 未改 / 后续

1. **发布同步阻塞 UI**：发布在 UI 线程执行，真实 socket 下 500 句约 0.5–2.5 秒，窗口会短暂无响应。若要彻底解决，需要把发布移到工作线程 + 进度对话框，并保证文档只在主线程读写；当前规模可接受，先记录。
2. **16 kHz 拼声内存**：1 小时 230 MB、2 小时 460 MB。可改为流式拼接/按需解码，或把 `MIX_RATE` 降到 8 kHz（人声打轴够用，但试听音质下降）；需要产品取舍。
3. **`glow` 全屏成本**：代码不限制作用区域，使用说明已标注；若真机发现掉帧，可把 16 方向降到 8 方向，或在插件里按标题高度自动降采样。
4. **卡片/字幕带的批量绘制**：背景缓存后已不是热点；若单文档超过 5000 句，可把带子合并成 `QPainterPath` 一次画。

## 验证

- `cd timing && QT_QPA_PLATFORM=offscreen HOME=/tmp/tfx-home python3 -B tests/selftest.py`：**802 项全过**。
- 性能回归用例在 `tests/selftest.py::test_perf_guards` 与 `test_player_stop_and_limit`：峰值列值、背景缓存不因走带失效、`set_document` 失效、扫描 TTL、音频缓存路径、暂停不等 `ffplay`、播完不跳 0。
- 离屏 HiDPI 验证：`QT_SCALE_FACTOR=2` 连续 3 次 render 只重建 1 次背景；200% 下波形垂直居中且铺满宽度。
- `ffplay` 实测：3 秒 WAV 播放位置按 0.2 s 递增，`stop()` 15 ms。
