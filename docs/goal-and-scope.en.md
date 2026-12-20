# KeyTitler 键幕: Goals and Boundaries (Single Source of Truth)

English | [简体中文](goal-and-scope.md)

This document defines what KeyTitler is, what it is not, and on what grounds that is decided. Every other document (evaluation reports, specs, readmes) is an expansion of it; when they conflict, this document wins.

Date: 2026-12-02 (renamed to KeyTitler (键幕) on 2026-12-06) · Scope: `KeyTitler/` (plugin + timing desk + docs)

---

## 1. One-sentence goal

**Inside Kinoklip, make a "one-line subtitle" go from hearing it and seeing it, through cue timing, to appearing in the cut with its styling and animation, all on this one timeline —
no export, no re-import, no second renderer.**

It is not "yet another subtitle editor", and not an "ASS workbench". It consists of **one independently published render plugin** and **one companion timing desk**, built on top of Kinoklip's existing title and command layers to supply the experience 雷特字幕 provides inside EDIUS, and implemented **using only what Kinoklip already has**.

## 2. North-star metric (the one-line acceptance test, settled 2026-12-02)

> A 2-minute rough cut, from opening the project to finished subtitles (styling and animation included), completed **within 10 minutes**, **every cue within ±1 frame**,
> and at delivery **no second program needs to be opened**.

This number is a product judgment, not a performance metric: it forces every feature to answer "which step does this make faster or more accurate".
If something does not move this number, it does not get built.

## 3. Three invariants (every new requirement passes these three gates first)

| # | Invariant | What it rules out |
|---|---|---|
| 1 | **Only Kinoklip renders the picture** | A home-grown rasterizer, font subsetting, ASS fidelity comparison, an abstraction layer built for "cross-host consistency" |
| 2 | **Only the timing desk owns time** | Chasing the host playhead, guessing clip positions, depending on host transport commands |
| 3 | **Subtitles have exactly one shape: a Title clip + layer keyframes** | A second subtitle format as the source of truth, subtitle tracks, external documents as the product |

Together the three reduce to one sentence: **Kinoklip is the render end, the timing desk is the edit end, the sidecar is the single source of truth.**

## 4. Shape: why it must be these three pieces

Not a preference — forced out by three rounds of hands-on measurement:

1. **Subtitle tracks cannot carry effects** (`ClipKind::Subtitle` does not take part in layer compositing) → subtitles can only be Title clips.
2. **A Title clip is itself a small animation machine** (multiple layers + keyframes per layer + `writeOn`) → no second renderer is needed;
   one passage can live in a single clip, and cue-to-cue switching is done with hold keyframes on `layerOpacity` (the shape 雷特字幕 has inside EDIUS).
3. **The command layer has no transport, but it can read timeline structure** (`clip.list` gives position / in-source start / volume / fade) →
   the timing desk assembles the rough cut's audio itself and runs its own transport; publishing is handled by the host's title and keyframe interfaces (`title.add` / `keyframe.set`).

Mapped to deliverables:

```
plugin io.github.monstorix.keytitler    render end (independently published): 4 shaders + style/graphic-card templates (for the timing desk to read)
timing desk KeyTitler/timing            edit end: cue table + rough-cut audio/waveforms + key-press cueing + publish
sidecar <project>.titlefx.json          single source of truth: cue time/text/style/animation, diffable, can go into version control
```

### 4.1 The reality of the input (clarified 2026-12-02)

What reporters hand over is a **structured script that has not been cue-timed**, not a subtitle file:

```
【正文】今天，领导召开了 XX 会议……，XXX 参加了会议。
【同期声 XXXX 公司经理：我们打算……，这样就可以……。将来还会 XXX】
```

So "import SRT" **is not a current requirement** (demoted to backlog); what really has to be ingested is **script parsing**: split body text / sync sound by the 【】 tags,
pull the speaker out of "name, position:", cut into cues at sentence-final punctuation, then hand over to step-by-step cueing. When an API is later wired up to the script delivery system,
the data model (kind / speaker) stays unchanged.

**Implemented (2026-12-02)**: `Ctrl+Shift+V` pastes a script and parses it immediately; `kind` / `speaker` land in the sidecar;
the table gains a "Type" column, `Alt+→` jumps to the next sync-sound cue (body-text paragraphs are skipped whole).
**Long-sentence splitting**: sentences longer than `cue_max_chars` (18 characters by default) pick break points with **dynamic programming**
(after a clause marker > before a conjunction > at a word start > hard cut, plus length balance), so the last character is never pushed into a sentence of its own;
with `jieba` installed, word starts serve as candidates, and it runs without it too.
**Punctuation removal**: a toolbar toggle, on by default — the document keeps punctuation, the screen drops it (broadcast convention), and SRT export still carries it.
**Re-splitting**: `Ctrl+Shift+D` / `Ctrl+Alt+D` re-split by "characters per cue", distributing time in proportion to character count when timing exists; jieba is pre-warmed at startup.
**Tidying short sentences**: `Ctrl+Shift+T` merges orphan sentences shorter than 6 characters back into a neighbour, or merges and splits evenly when they do not fit;
old clips merged away are recorded in `retired` and deleted first on publish, so no orphans are left behind.
**Live sound**: `【现场声 …】` is classified separately as live, split into multi-person dialogue by "name/position:", each part tagged with its speaker;
**Name recurrence**: names that appeared in live sound are remembered, and later mentions (village name + person name, name/position in reverse order) are recognized too, and do not stay in the dialogue.
**UI A**: table columns can be shown or hidden (by default only index/in/out/text remain, CPS shown by colour), low-frequency toolbar items fold into "More".
**UI B**: a "Current cue" panel on the left (type/speaker/style/animation + time and metrics), the table back to four columns.
**UI C**: menu bar categories (File/Edit/View/Subtitle/Publish/Help) + toolbar keeps only high-frequency items (read on the left, publish on the right);
the four toggles preview / block-start marker / punctuation removal / save move from the toolbar into the menu; connection status becomes a status-bar badge, click it to reconnect.
**Left column and preview**: the current-cue panel is sectioned (cue number / properties / time + nudge / metrics / document statistics), the empty state gives a hint instead of showing dashes;
subtitle style dialog: **two pages, subtitle / lower third** (switched by `QStackedWidget`), each with a 16:9 canvas; the lower-third page can toggle elements and edit every property,
stored into the document as `nameplate_override`; **Y is measured from the bottom** (calibrated against the Kinoklip source).
**Template model v2 (landed)**: a style = `layout + elements[{id,kind,to,dx,dy,...}]`, relative positions are resolved into absolute coordinates before publishing;
the dialog edits one "group position" value and the plate follows automatically. Old v1 styles keep no compatibility (no publishing baggage).
**Data conventions**: word lists/thresholds move out of code into `timing/data/*.json` (splitting, script tags and speakers),
with recursive override supported from `~/.local/share/titlefx/data/`; comments keep only rules, use cases live only in tests.
**Style source**: the block-mode base layer = the only style source (copies use `duplicate=0`). Three entry points:
① **subtitle style dialog** (writes `doc.style_override`, sent with the base layer on publish, existing blocks refresh in place);
② "Publish" takes the style file as authoritative; ③ "Rebuild from host style" (Ctrl+Alt+P) takes the host as authoritative.
New sentences do not hard-code a style (`cue.style` empty = follow the document); switching style / switching mode takes effect wholesale on the **next publish**,
and switching mode deletes the old shape first, then rebuilds.
**Self-healing publish**: publishing opens by reconciling against the host through `clip.list` + `layer_list` — clip deleted → fall back to unpublished and rebuild;
base layer deleted → rebuild the whole block; one cue's copy deleted → refresh in place; plate layer order wrong → push it back to the bottom. **`no clip` no longer occurs.**
**Template = style JSON**: `layout` + `elements` + `clips` + `animation` + `effects` (v2 flat fields); lookup order is
user templates → plugin styles → plugin templates; `cards/`, `nameplates/` subdirectories follow the same user-first rule; "Save as template" produces one directly.
**No dependency on the host template API**; **v1 (title/plate) is not migrated**.
**Animation elements (P1 done 2026-12-02)**: templates/styles declare `"animation": "fade|slide_up|pop|slide_x"`, and publishing emits keyframes per layer
(fade in / slide up / pop / slide horizontally, with an exit fade); definitions live in `timing/data/animations/*.json`; without one, output is key-for-key identical to the old version.
**News-style fixed bar**: the plate has a fixed width and height that do not change with the text, animated in and out over the whole block by `plate.animation`.
**Lower third (P3 done)**: publish menu "Sync-sound lower third"; the subtitle track is remembered from its first publish, and the lower third sits one track above it (self-created),
one line with the full string by default (can bind `cue.speaker.name`/`.title` to split into two lines), merging the same person, and can be turned off (turning it off deletes it). The rules are in `timing/data/nameplate.json`.
**Variety-show style, one plate per cue: backlog** (layers ×2, cues per block down to 10; only if there is demand).
**Template element model (landed)**: style v2 = `layout + elements`, the publisher walks elements, and the dialog is generated from
`data/fields.json`. The animated plate has moved to a **clip-level** binding (`clip.media`), and lower-third text to an
**element-level bind** (`cue.speaker.name/title`), no longer forcing a line break.
**Visual designer (assessed)**: large canvas + drag handles + text/shape tools + snapping + template library,
see [`visual-editor.md`](visual-editor.md); animation is still delegated to external software.
**Effects integration (assessed)**: the clip effect chain (`effect.*` + keyframes, including OFX/DCTL) is usable; node compositing
(Composition) is powerful but has no `comp.*` commands, so the user can only build it in the host and the desk can place it, see
[`kk-effects.md`](kk-effects.md). **P1 implemented**: `effects` + `keys` on template clips (relative to the clip head).
Upstream recheck (2026-12-03 `cd73050`, 2026-12-05 `13087de4`, 2026-12-20 `048dd43b`): still no `comp.*`;
generators (gradient/solid colour/`composition_clip`) are usable directly. 1.16.1 issue #26 landed
layer parameter read-back (`title.layer_list params/keyframes`), live `session.info` playhead/selection/undo,
`batch.run` and `undo.*` — integrated 2026-12-09 (see `upstream-1.16-assessment.md`); 1.16.2–1.17.3
(`de761d03..048dd43b`, 282 commits) added no new commands, parameters or plugin API.
Still missing: `clip.duplicate`, `comp.*`, `transport.*` control, change feed, `track.delete|move`.

## 5. Fences torn out of LibreTitle

LibreTitle's problem was not a lack of capability, but that **the goal was rewritten by one host limitation after another**, until a pile of "expedients of the time" was left standing as architecture.
Each row below marks: why it existed then, whether it still holds, and how it is handled.

| Fence | Why it existed then | Does it still hold | Disposition |
|---|---|---|---|
| **Delivery is a file** (`.ass`/`.srt` are the product) | Inside OFX you cannot get a panel or a playhead, so files had to round-trip | **Does not hold**: Kinoklip has a plugin API + Local Control; the delivery is the timeline itself | **Torn out**. Files are only a by-product (export SRT/ASS for review in Aegisub) |
| **Two windows: Designer for packages / Editor for cue timing** | An OFX plugin cannot open its own window, so the process had to be split | **Does not hold**: we are a plugin + companion app; appearance is edited with the host Inspector + presets | **Torn out**. No "designer/editor" split, no slot/template packages |
| **A package = `manifest.json` + `scene.ass`** | A product of the file-delivery era, letting the host render it | **Does not hold**: a style is `styles/*.json` + host presets | **Torn out**. No pack format, no ASS stuffed into a pack |
| **Home-grown renderer** (FreeType + HarfBuzz + FriBidi) | The host offered no text capability | **Does not hold**: Kinoklip has QPainter text, layers, keyframes | **Torn out**. Not ported, not extended; "renderer work" such as vertical/path layout is simply not done |
| **Font embedding / subsetting** | To guarantee the same typeface on someone else's machine | **Does not hold**: we burn in on the same machine | **Torn out** |
| **ASS fidelity comparison** (pixel-by-pixel vs libass) | The file was the deliverable, so it had to match pixel for pixel | **Does not hold** | **Torn out**. ASS export is convenience only, not a fidelity gate |
| **No host adaptation layer** (a separate one for Resolve/Kdenlive/MLT) | To ship inside commercial editors | **Does not hold**: we serve one open-source host | **Torn out**. No OFX, no MLT filter, no "any NLE" abstraction |
| **Do not chase the host playhead** | There was no public API, so it could not be chased | **Partially holds**: there is still no `transport.*`, but `frame.view` can supply a picture | **Reworked**: keep "our own transport", but **must see the picture** (P0 is still-frame preview) |
| **Multiple formats in parallel** (`.subx` + `.ass` + lyric text + template packages) | Each format served one scenario | **Does not hold**: multiple sources of truth are a drift tax | **Torn out**. Only the sidecar remains as the source of truth; everything else is import/export |
| **Bilingual/parallel-columns downgrade** (audience all Chinese) | A single customer's decision | **Not needed** (settled 2026-12-02: monolingual delivery) | **Torn out**: no bilingual workflow, no parallel column; layers can naturally hold two lines, but it is not made into a feature |
| **No 3D / particles / Lottie** | Capability boundary | **Holds** (and Kinoklip's compositing page already has Text3D, just point there) | **Kept** |
| **One falsifiable gate per cut** | Delivery quality | **Holds** — it is discipline, not a fence | **Kept** (see §7) |

Two more that **we ourselves** almost carried in, recorded as well:

- **"Finish the toolchain first, think about experience later"** — our first version was script-first, and the result was "no intuitive workflow". The gate now is:
  before any feature lands, there must be a "two double-clicks in a real workflow" path that goes through.
- **"Write API limitations as product features"** — "cannot follow the playhead" is a limitation, not a design. Whether other commands can make up for it has to be tried before it is said.

## 6. Where things stand now

| Asset | Status | Verification |
|---|---|---|
| Plugin `io.github.monstorix.keytitler` 0.4.0 | 4 shaders + `styles/` + `templates/` (pure render asset package, no scripts/presets) | `plugin validate` and image output **pending real machine** |
| Timing desk v1 | Unified object list (QTableView; subtitles/graphic cards/external titles) + left layers / centre canvas / right inspector + script parsing (live sound/multi-person dialogue/name recurrence) + long-sentence splitting (DP, jieba pre-warm) + re-splitting + tidying short sentences + punctuation removal on screen + rough-cut audio assembly/waveforms (including segment starts) + step cueing + publish (block/per-item, in-place update, automatic blocking, base layer as the only style source, optional plate, style fingerprint/override in-place refresh) + **subtitle style dialog + template JSON** + SRT + still-frame preview + frame check + snapping + play this cue/long preroll + merge + block-start marker/follow block/save + undo/redo + **graphic cards (static/scroll/pages)** + **rundown P0/P1 (segments/lanes/conflict preflight/block grouping/non-modal window/in-panel conflict fixes)** + timeline takeover/light reconcile + unified template library | 951 self-checks; offscreen UI; **verified on real machine**: handshake/frame capture/audio assembly/publish/snapping |
| Documents | evaluation report, timing desk spec, test checklist, this document | — |
| Packages | `dist/*.kkplugin` (24 KB, pure asset package), `dist/keytitler-timing.zip` (~260 KB) | zip verification, no pycache |

## 7. Quality discipline (kept)

1. **Rules must be falsifiable**: every assertion can be deliberately broken (line breaking, QC, lanes, pairing, blocks, occupancy).
2. **Porting must cite its source**: LibreTitle's rules are MIT, cite the source (line-breaking prohibitions / six lyric formats / QC thresholds / cueing gestures).
3. **Do not copy non-free shaders** (Shadertoy defaults to CC BY-NC-SA).
4. **Change the world outside the host**: do not modify Kinoklip's source; capabilities we need go through "upstream suggestions".

## 8. Command-layer capabilities (rechecked with upstream, 2026-12-20 HEAD `048dd43b`)

The timing desk interacts with the host only through the Local Control line-oriented JSON command layer (the protocol has only `call` + progress + image returns).
`Local Control` and `kinoklip mcp` share `executeLive` (live context, with the window's selection model), so `session.info`'s read-back fields,
`batch.run` and `undo.*` work without MCP.

- **Read-only**: `project.info`, `track.list`, `clip.list`, `media.list`, `marker.list`,
  `title.layer_list` (`params=true` reads full effective parameters per layer; `keyframes=true` adds keyframes; `at=` reads at a time),
  `keyframe.list`, `frame.view` (frame capture as PNG), `subtitle.track_list` / `subtitle.cue_list`,
  `session.info` (handshake; in live mode also `playhead{frame,timecode}`, `selection{clips,tracks,currentClip}`,
  `undo{index,count,undoText,redoText}`, `activeTimelineName`, `fps`), `undo.info`.
- **Write**: `title.add / set / layer_add / layer_set / layer_move / layer_remove`,
  `keyframe.set`, `effect.add / set / remove`, `track.add`, `clip.add / move / trim / delete / set`,
  `marker.add / delete`, `generator.add`, `transition.add`, `media.import`, `project.save`,
  `subtitle.cue_add / cue_set / cue_delete`, `batch.run` (≤200 steps = one undo step, all-or-nothing;
  a step cannot use an earlier step's returned id), `undo.undo / undo.redo` (live only, `steps` + `expect`).
- **Already integrated (2026-12-09)**: `title.layer_list params` (read-back/style inspection and explicit write-back),
  live `session.info` (`hostctx.py` polling: playhead/selection count in the status bar, locate host-selected title,
  create at host playhead), `batch.run` (updates/style write-back/marking of existing ids, ≤200 steps per batch;
  creation and retiming stay single steps), `undo.info` (undo position recorded before/after publish).
  Native subtitle commands are not used (invariant 3).

Capability boundaries (rechecked 2026-12-20, after Kinoklip 1.16.1 issue #26):

- **No `transport.*` / `playhead.*` control commands**: transport still belongs to the timing desk; live `session.info`
  can read the host `playhead{frame,timecode}` (read-only, invariant 2 still puts time in the desk).
- **`subtitle.*` commands exist**, but subtitle tracks remain an overlay: `ClipKind::Subtitle` does not join layer
  compositing and cannot carry effects; `subtitle.cue_set` only changes text/start/end/enabled, not styles.
  So subtitles/cards remain Title clips only (invariant 3), and subtitle commands are not a publish path.
- **No `comp.*`**: node compositing can only be built in the host UI, and the desk places a composition as media.
- **No `clip.duplicate` / `preset.apply`**: no command-layer entry for whole-clip duplication or preset application
  (the plugin no longer has presets/scripts, so `preset.apply` is irrelevant).
- **Still no `$last_clip` / script parameters / plugin API 2** (second input/multi-pass still `- [ ]` on the roadmap).
- **Layer parameters can now be read**: `title.layer_list params/keyframes` returns effective values in the same
  `title.layer_set set` form (font/size/colour/position/alignment/outline/shadow/background/tracking…) and
  `[{at,value,interp}]` keyframes; take-over can keep host static styles, animation needs mapping to titlefx's own model.

**Confirmed not used**: `track.bounce` (it adds an audio track + clip to the project, and there is no track-delete command), `frame.export` (writes files),
`export.edl|otio`, `import.otio`, `project.archive`, `log.export`, `media.*` in batch,
`clip.align|stabilize`, `mask.follow`, `settings.*`, `plugin.*`, `track.set`, `subtitle.*` (subtitle tracks cannot carry effects).

2026-12-20 recheck of **1.16.2 ~ 1.17.3 (`de761d03..048dd43b`, 282 commits)**: still 83 command names (none added/removed),
no new parameters, no plugin API change, **no new borrowable capability**; the only command-layer diffs are `transition.add/set`
overlap semantics (titlefx never sends `transition.*`), the `.kinoklip` output guard and `plugin.copy_builtin` CRLF handling.
`behavior-spec` 235.7 still lists change feed / `clip.duplicate` / `track.delete|move` as not done.

## 9. Next steps (ordered by the north star)

Milestone implementation records and current TODOs are governed by [`handover.md`](handover.en.md) §14; this section records only the trade-offs along the north-star direction.

| Priority | Action | Which step it makes faster / more accurate |
|---|---|---|
| **Real machine** | Walk a 2-minute rough cut once: capture the rough cut → time 20 cues → publish → export SRT and check frames | The first real measurement of the north-star metric |
| **Workflow** | Smooth the chain "build clips conveniently in the host → the timing desk pulls/edits/cues/publishes in tandem" (see §8 boundaries and the workflow assessment) | Fewer round trips between two windows, less guessing at timecode |
| **Backlog** | `copies: per_cue` for non-subtitle clips, card timeline dragging, real A/B page turns, etc. | Complete publishing and editing for generic objects |

**Explicitly not doing yet**: vertical/path layout (waiting on the host), per-character karaoke (requires splitting layers, v2), in-app rendering, multi-host adaptation,
subtitle tracks, AI transcription, **bilingual/parallel columns (settled: not doing)**, template package formats, **SRT/ASS import (the current flow has no pre-timing, see §4.1)**.

**Waiting on upstream (backlog, not actively pushed)**: `clip.duplicate` (duplicate a whole subtitle bar, for a real
"design one → duplicate N times → swap words" template), `comp.*` (node-graph commands), `transport.*` (transport control),
change feed, `track.delete|move`. Layer-parameter read-back, playhead/selection and batching/undo were provided by 1.16.1
(integrated 2026-12-09).

**Added (2026-12-02): frame check (Ctrl+K)** — measures the consistency of this batch of cues using the **speech-segment onsets** of the voice (not arbitrary energy rises):
how much the whole batch is early/late, which cues are relatively off; if the match rate is too low it says outright "not suitable for automatic checking".
**Read-only**: it does not modify the project and gives no delay-calibration advice (that would only affect future cueing and would misalign with cues already placed).

**Added (2026-12-02): snapping + play this cue + Chinese QC** — a measured spread of 2.6 frames (about 52 ms) shows that cueing itself cannot reach ±1 frame,
so in-points are snapped to speech-segment onsets and keep a fixed lead (2 frames by default); play this cue = listen to each cue once; CPS thresholds switch to the Chinese scale (9 characters/second).

**Real-machine record (2026-12-02)**: on a Kinoklip 1.15.0 dev project at 50 fps, `tools/probe.py` ran through:
handshake → `version`/`session.info` (live) → `project.info` (500 frames) → `frame.view` (640×360 PNG)
→ rough-cut audio assembly (1 segment on A1, 11 seconds, 0.3 MiB, 564 ms for the whole round); the user confirmed hands-on that both paths, "take the audio" and "publish into the project", work.
Two later self-checks found and fixed two broken windows: block mode missed style effects, and the preview did not follow the selected cue.

## 10. Settled product judgments (2026-12-02)

1. **North-star numbers**: 2-minute rough cut / 10 minutes / ±1 frame. After real-machine measurement, adjust only these three numbers, not the direction.
2. **Monolingual delivery**: no bilingual workflow. Two lines of text are just multi-line text on a layer; no "translation track/parallel column" is introduced.

The earlier ambiguity ends here. From now on, new requirements pass the three invariants in §3 first, then the north star in §2.
