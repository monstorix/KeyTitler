# KeyTitler 键幕 — Subtitle Cueing and Graphic Layout

English | [简体中文](README.md)

User-facing documents have English versions (`.en.md`); design records under `docs/` stay in Chinese unless an English version exists.

KeyTitler 键幕 is a keyboard-driven subtitle tool in two parts: a title-rendering plugin for
[Kinoklip](https://github.com/SeniorMatt/kinoklip), and a timing app that handles listening, cue syncing and publishing.
The plugin ships under its own namespace, `io.github.monstorix.keytitler`, and installs straight into Kinoklip. You edit against the rough cut and press Enter to drop a marker,
so text, timing and style are all done in one pass; once published it is a Title clip on the timeline, with no dragging into place afterwards.

"Key" is the keyboard: while cueing continuously your hands stay on it — Space plays, Enter closes a cue, Shift+Enter closes it with a hold,
Ctrl+N creates a new cue, and the waveform and canvas are there only for checking.

Repo: <https://github.com/monstorix/KeyTitler>.
The initial import is in **SHA-256** object format, so no special setup is needed after cloning; older SHA-1 toolchains need git ≥ 2.42.

**If you are taking over, read [`docs/handover.en.md`](docs/handover.en.md) first**: architecture, command contracts, release process, key decisions,
the pitfall list, open TODOs and "the first step after taking over".

**Goals and boundaries are governed by [`docs/goal-and-scope.en.md`](docs/goal-and-scope.en.md)** (the one-sentence goal, the north-star metric, the three invariants,
and the fences cut away from LibreTitle). What follows is only the operator's manual.

Everything is produced here, **not inside the Kinoklip source tree**; no Kinoklip source code is modified.

```
KeyTitler/                                  Repository directory (GitHub repo name)
  io.github.monstorix.keytitler/            The plugin itself (maintained separately, in folder form, installable as-is)
    plugin.json                             Manifest: 4 shaders (no scripts / presets)
    effects/                                reveal, outer glow, gradient fill, glitch
    styles/                                 Style dictionary (read by the timing app)
    templates/                              Graphic card templates (read by the timing app)
    docs/readme.md                          Usage notes (install, shaders, working with the timing app)
  docs/
    goal-and-scope.md                       **Sole authority**: goal, north-star metric, three invariants, fences cut away from LibreTitle
    subtitle-plugin-evaluation.md           Evaluation: what the Kinoklip plugin API can and cannot do, and why it is designed this way
    timing-app-spec.md                      Timing app spec (audio from the rough cut, publish semantics, gestures, acceptance)
    animated-elements.md                    Animated entrances / lower thirds / per-cue plates: paths, risks, phasing
    element-model.md                        Template element model (element array + relative positioning + field-table window)
    template-editor-ux.md                   Title designer workflow and phasing
    plate-media.md                          Animated plates (media with alpha) feasibility
    visual-editor.md                        Visual template editing and the template library
    rules.md                                One ruleset per language (segmentation/kinsoku/tags/job titles) plus user overrides
    manuscript-api.md                       Manuscript system API integration
    cue-reuse-assessment.md                 Cue snippet reuse assessment and landing record
    ui-usability-audit.md                   UI usability audit after adding the snippet library
    toolbar-menu-balance.md                 Toolbar / menu balance assessment (candidates and landing plan)
    ui-copy-style.md                        UI copy style guide (terms, banned informal wording, guard test)
    new-subtitle-document-assessment.md     New subtitle document / host-switch assessment
    handover.md                             Handover: architecture, contracts, decisions, pitfalls, TODOs
    kk-effects.md                           What can and cannot be borrowed from Kinoklip effects
  dist/
    io.github.monstorix.keytitler.kkplugin  Plugin package (it is just a zip); drag it onto the Kinoklip window to install
    keytitler-timing.zip                    Timing app source package (after unzipping: cd timing && python3 -m titlefx_timing)
  timing/                                   Companion timing app (PySide6): cue table + waveform + key-driven markers + publish
  pack.py                                   Repackage (run once after changing the plugin)
```

## How to use

Editing, cueing and publishing all happen in the **timing app** (`cd timing && python3 -m titlefx_timing`).
Once installed, the plugin only provides 4 shaders (the 「字幕特效」 folder in the Effects library) and two places for styles and graphic-card templates, `styles/` and `templates/`;
the timing app references them as needed at publish time (e.g. the outer glow `plugin:io.github.monstorix.keytitler/glow`).
The plugin contains no batch scripts and no "drag it onto the edit" presets.

## Timing app

```sh
cd timing && python3 -m titlefx_timing
```

Type in the table, press Space to play, **Enter steps forward** (one key per cue) — once the cueing is done, press **Publish** once: a passage of speech becomes **one** Title clip
(each cue is a text layer inside it), and every point lands on exactly the frame you hit. Requires PySide6 + numpy + FFmpeg.
Audio does not come from the source file: when you click **Get Timeline Audio…**, the app stitches the audio segments along the timeline into one cached track (without modifying the project).
See [`timing/README.md`](timing/README.en.md); the spec is in [`docs/timing-app-spec.md`](docs/timing-app-spec.md) (Chinese).

## Light/dark theme

The timing app follows the system scheme by default; Document Settings (`Ctrl+4`) lets you choose Follow system / Dark / Light.
The main window, timeline, waveform and every Qt dialog share one palette; toolbar, menus and icons adapt to the scheme.
GTK/XApps desktops (Linux Mint and friends) get the system icon directories plus Adwaita/breeze/Papirus fallbacks, and a GTK platform style automatically switches to Fusion rendering; file pickers stay native.

## Installing as a desktop app

Both platforms install with one step and then start from the Start/Applications menu — no Python commands to remember.

**Linux**

```sh
cd KeyTitler
chmod +x install/install.sh   # extracting from an archive often drops the exec bit
./install/install.sh          # installs to ~/.local; PREFIX=/usr/local changes the location
```

Search the menu for "KeyTitler" and double-click it, or run `keytitler-timing` from a terminal (the old `titlefx-timing` command is kept as an alias).

- Requirements: `python3` + `PySide6` + `numpy` (`jieba` is optional and gives more accurate segmentation); `ffmpeg/ffplay` for the waveform and playback.
- What gets installed: `~/.local/share/titlefx/{timing,io.github.monstorix.keytitler}`, `~/.local/bin/keytitler-timing`,
  the desktop entry `~/.local/share/applications/keytitler.desktop`, and icons.
- Updating: just overwrite `~/.local/share/titlefx/timing`; the menu entry does not need reinstalling.
- Uninstalling: `bash install/install.sh --uninstall` (your `.titlefx.json` and Kinoklip projects are left alone).

**Windows (Kinoklip compatibility build)**

Unzip `keytitler-timing-windows.zip` and double-click `install\install.cmd` (or run
`powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1`).

- Needs Python 3.10+: the script looks for `python`/`py -3` and otherwise prints `winget install Python.Python.3.12`.
  It creates a virtual environment at `%LOCALAPPDATA%\KeyTitler\venv` with PySide6 and numpy, leaving the system Python alone.
- What gets installed: program and render assets under `%LOCALAPPDATA%\KeyTitler\app`, the launchers
  `keytitler-timing.cmd` and `keytitler-timing-console.cmd` (the latter shows errors), and a Start menu shortcut "KeyTitler 键幕".
- The plugin is copied to `%APPDATA%\kinoklip\Kinoklip\plugins\io.github.monstorix.keytitler` (unless
  `KK_PLUGIN_USER_DIR` says otherwise); press **Reload** under Kinoklip's Preferences > Plugins.
- FFmpeg is not bundled: `winget install Gyan.FFmpeg`, or put `ffmpeg.exe/ffprobe.exe/ffplay.exe` on PATH.
- Updating: run the installer again (it overwrites the program and keeps your config and documents).
- Uninstalling: `install.cmd -Uninstall` (removes the program and shortcuts; the venv is kept and the script tells you how to delete it).

## Once you have the package: test checklist

**A. Install the plugin**

1. Drag `dist/io.github.monstorix.keytitler.kkplugin` onto the Kinoklip window (or Preferences > Plugins > Install…), then press Reload.
2. You should see: a 「字幕特效」 folder in the Effects library (the four shaders).
3. This plugin has no scripts or presets and requests no project/file permissions, so it works as soon as it is installed.

**C. Timing app (turn on Local Control first)**

1. Kinoklip: open the rough cut project, go to Preferences > System > **Local Control** and turn it on; leave the window open.
2. Terminal: `cd KeyTitler/timing && python3 -m titlefx_timing`, or open KeyTitler from the desktop menu.
3. Click **Get Timeline Audio…** (do not open the source file: the dialogue is already in the rough cut) → press Space to play → press Enter at each cue boundary → **Publish to Kinoklip**.

Passing looks like: the toolbar reports "Connected · Kinoklip version · project · fps"; the status bar reports "N audio segments / M seconds"; a **still preview** appears above the panel;
"Subtitle block 1" appears on the timeline, each cue landing on the frame where you hit the key (no dragging needed).

**D. After cueing, press Ctrl+K to run Frame Check**

The report opens in a dialog (and is written to `check.txt` in the user cache directory:
`~/.cache/titlefx/check.txt`, or `%LOCALAPPDATA%\titlefx\cache\check.txt` on Windows): median offset, cues outside ±2 frames, and delay-calibration suggestions.

**E. The feedback we most want**

- Whether the connection worked (the success message / the raw error)
- Whether switching between cues inside a block feels smooth, and whether dragging the timeline stutters
- How far the SRT export drifts from what you hear (in frames)
- How the gradient/glow looks (are the default radius and amount right)

## Installing into the AppImage build of Kinoklip

User plugin directory (Qt AppData location; on Linux the org and app names are lower-case/mixed as shown):
`~/.local/share/kinoklip/Kinoklip/plugins/` (`KK_PLUGIN_USER_DIR` overrides it; a dev build with a different program name uses a different directory name).
On Windows it is `%APPDATA%\kinoklip\Kinoklip\plugins\`, and the installer copies the plugin there for you.

| Method | How |
|---|---|
| Drag and drop | Drag `dist/io.github.monstorix.keytitler.kkplugin` onto the Kinoklip window |
| Install… | Preferences > Plugins > **Install…**, then pick that `.kkplugin` |
| Install Folder… | Preferences > Plugins > **Install Folder…**, then pick `io.github.monstorix.keytitler/` |
| Manual | `mkdir -p ~/.local/share/kinoklip/Kinoklip/plugins && cp -a io.github.monstorix.keytitler ~/.local/share/kinoklip/Kinoklip/plugins/`, then press **Reload** under Preferences > Plugins |

Once installed, just press **Reload** under Preferences > Plugins; the shaders do not need enabling,
and a 「字幕特效」 folder appears in the Effects library.

## Updating

After editing files under `io.github.monstorix.keytitler/`:

```sh
python3 pack.py          # regenerates dist/: the plugin .kkplugin + three timing app zips
```

Then install once more as described above. During development you can edit
`~/.local/share/kinoklip/Kinoklip/plugins/io.github.monstorix.keytitler/` directly and press **Reload** under Preferences > Plugins.

## Plugin address and legacy identifiers

The plugin id is `io.github.monstorix.keytitler`, using the project's own namespace. The install script also removes the old
`dev.kinoklip.keytitler` directory; effects in old projects that reference `plugin:dev.kinoklip.keytitler/...` must be re-attached.

The following internal identifiers are deliberately left unchanged, so that existing projects, templates and installs keep working:

- The Python package `titlefx_timing` and the document suffix `.titlefx.json`;
- The user directories: on Linux `~/.config/titlefx`, `~/.local/share/titlefx`, `~/.cache/titlefx`;
  on Windows `%APPDATA%\titlefx` (config) and `%LOCALAPPDATA%\titlefx` (data, cache); the
  `TITLEFX_CONFIG_DIR` / `TITLEFX_DATA_DIR` / `TITLEFX_CACHE_DIR` variables override them;
- The clip markers published to the host, `titlefx:cues` / `titlefx:card:<id>` (scanning and light reconciliation depend on them).

## Self-check

- Timing app: `cd timing && python3 -B tests/selftest.py` (currently 1199 items, all green).
- Plugin: still needs `plugin validate` confirmed on a real machine (dual compile of GL 3.3 / ES 3.0), and
  `plugin render preview` (all four shaders produce output).

## License

Plugin: GPL-3.0-or-later. Rules ported from LibreTitle (MIT); attribution is in the plugin's `docs/readme.md` and in the source comments.
