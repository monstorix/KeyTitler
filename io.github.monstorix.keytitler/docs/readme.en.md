# KeyTitler 键幕 Subtitle Effects

English | [简体中文](readme.md)

A **subtitle-effects rendering asset pack** for Kinoklip, maintained by the KeyTitler project and
published under its own plugin id: 4 shaders (reveal / outer glow / gradient fill / glitch).
The companion KeyTitler timing console (`KeyTitler/timing`) handles editing, timing and publishing;
this plugin only ships the render-side assets plus the style and graphic-card templates in
`styles/` and `templates/`. It does not modify Kinoklip's source.

Goals and boundaries are defined in [`docs/goal-and-scope.md`](../../docs/goal-and-scope.en.md);
for the capability assessment see [`docs/subtitle-plugin-evaluation.md`](../../docs/subtitle-plugin-evaluation.md).

## Contents

```
io.github.monstorix.keytitler/
  plugin.json       declares only the 4 shaders (no scripts, no presets)
  effects/          reveal, outer glow, gradient fill, glitch
  styles/           style dictionary (read by the timing console: broadcast / variety / film)
  templates/        graphic-card templates (lower_third / news_bar / credits / announcement) and newsbar
```

## Why Title clips instead of a subtitle track

Kinoklip's subtitle track (ST1) is an **overlay**: the `ClipKind::Subtitle` branch in
`src/render/GlRenderer.cpp` returns immediately, so subtitles take no part in layer compositing and
cannot carry effects, transforms or masks.

Title clips go through the normal layer path and can carry arbitrary effects and keyframes.
So a subtitle is **a Title clip on a dedicated video track**, one per sentence.

## Installation (AppImage)

When running as an AppImage, the user plugin directory is `~/.local/share/Kinoklip/plugins/` (it can
be changed with the `KK_PLUGIN_USER_DIR` environment variable; development builds with a different
program name use the corresponding directory). Any of the three methods will do:

| Method | How |
|---|---|
| **Drag and drop** (fastest) | Drag `io.github.monstorix.keytitler.kkplugin` onto the Kinoklip window |
| **Install…** | Preferences > Plugins > **Install…**, then pick the `.kkplugin` file |
| **Install Folder…** | Preferences > Plugins > **Install Folder…**, then pick `io.github.monstorix.keytitler/` (the directory containing `plugin.json`); or copy it directly into `~/.local/share/Kinoklip/plugins/` and press **Reload** |

After installing, press **Reload** under Preferences > Plugins; the shaders show up in the
"字幕特效" folder of the Effects library without having to be enabled (shaders only run on the GPU).

## Working with the timing console

Editing, timing and publishing all happen in the timing console (`KeyTitler/timing`); this plugin is
the render side only:

- When the timing console publishes subtitles, it writes text, position and keyframes through
  the host's title interface; when an effect is needed it references this plugin's shaders
  (for example the outer glow, `plugin:io.github.monstorix.keytitler/glow`);
- The timing console reads `styles/` and `templates/` for default styles and graphic-card templates
  (styles the user saves separately go into the user directory);
- Batch scripts and "drag onto the clip" presets are no longer provided — those two paths were
  leftovers of the earlier "script-first" workflow and have been narrowed down to the timing console
  per the north star (see `goal-and-scope.en.md` §5).

## Shaders

| Effect | Purpose |
|---|---|
| Subtitle reveal | A `position` 0→1 keyframe = wipe / open-close, optionally with a bright rim |
| Subtitle outer glow | A tintable halo that spreads by alpha (with an 80 px transparent border) |
| Subtitle gradient fill | Replaces the text color with a two-color gradient; the original color can be kept proportionally |
| Subtitle glitch | Band displacement + red/blue split; the random seed depends only on the frame number, so exports are reproducible |

`uTime` is the number of seconds since the clip started. The clip length is not available, so
exit transitions are built from keyframes rather than derived from `uTime`.

## Limitations

- **No panel**: no waveform / preroll / auto-advance timing console — those live in the companion
  timing console.
- **Plugin effects are not displayed under CPU fallback rendering** (existing Kinoklip behavior); in
  that case subtitles still display through Title's native parameters.

## License and provenance

- This plugin: GPL-3.0-or-later (matching Kinoklip's bundling requirement).
- The shaders are original to this plugin.
