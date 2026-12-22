# KeyTitler 键幕 Project Handover and Institutional Memory (2026-12-03)

English | [简体中文](handover.md)

> This document is the "someone else can take over even if you are gone" version: architecture, contracts, decisions, pitfalls, and to-dos are all here.
> Code repository: <https://github.com/monstorix/KeyTitler> (project name KeyTitler; **SHA-256 object format**, requires git ≥ 2.42).
> Self-test: `cd timing && python3 -B tests/selftest.py` (currently **1199** items, all green).

## 1. What the project is

Two things, one repository:

1. **KeyTitler plugin** (`io.github.monstorix.keytitler/`): a standalone subtitle rendering plugin for Kinoklip (4 GLSL shaders:
   reveal, outer glow, gradient fill, glitch), with `styles/`, `templates/` style and graphic-card template assets
   for the cueing desk to read; **does not modify Kinoklip source**.
2. **KeyTitler cueing desk** (`timing/`): a standalone PySide6 tool for keyboard cueing. It reads the audio of the rough-cut timeline, aligns the manuscript, cues,
   and then "publishes" subtitles into Kinoklip timeline clips through Local Control.

**North Star**: the editor gets "text — time — style" done in one pass inside the cueing desk, and after publishing never returns to Kinoklip to drag positions. KeyTitler plugs into Kinoklip as a standalone plugin: the plugin id is `io.github.monstorix.keytitler`, and the cueing desk is a separate program; neither modifies host source. Project effects that referenced the old `dev.kinoklip.keytitler` will break and have to be re-attached.
See `docs/goal-and-scope.en.md` for detailed goals/boundaries.

## 2. Directory map (look at these first when taking over)

```
io.github.monstorix.keytitler/         plugin: effects/*.glsl, styles/, templates/, plugin.json
timing/
  titlefx_timing/
    ui.py             main window (work modes / toolbar / unified object table / waveform / preview / takeover entry)
    doc.py            Document/Cue data model, JSON, style/field/language loading
    publish.py        publisher: block/per-cue, self-heal, keyframes, plate, effects, language application
    rundown.py        rundown derived model / lanes / preflight / block grouping (P0, no Qt)
    rundowndlg.py     non-modal rundown window (P1)
    lanetimeline.py   arrangement workspace horizontal lane timeline (ruler/segment bands/blocks/selection)
    template.py       template v2: elements/clips, resolve, override, clip_elements
    styledlg.py       template editor (layers on the left + canvas in the middle + inspector on the right; template timing bar)
    canvas.py         canvas (select/drag/scale/align/tools/undo)
    objecttable.py    unified object table model (subtitle cues + graphic cards + external titles)
    cardui.py         graphic-card edit dialog and card controller
    hostctx.py        live context parsing from session.info (playhead/selection/undo)
    timeline_sync.py  timeline sync dialog (sound/waveform/takeover)
    takeoverdlg.py    checkbox dialog for taking over titles from the timeline
    templatelib.py    unified template library (subtitles + graphic cards; thumbnails/apply/new card/derive/import-export)
    api.py            manuscript system client + paragraph→cue mapping + version parity
    manuscriptdlg.py  "Pull from manuscript system" dialog
    settings.py       local UI preferences (ui.json in the config directory)
    paths.py          user directories: XDG / Windows AppData, overridable with TITLEFX_*_DIR
    i18n.py           UI string catalog and runtime translation (T / translate_widget_tree)
    rules.py          rule loading (one JSON per language, three-level merge)
    segmentation.py   segmentation (DP, line-start prohibition, words mode)
    manuscript.py     manuscript parsing (tags/job titles/speakers/content types)
    checkup.py        frame check; media.py media; timeline.py rough cut; audio.py playback;
    kino.py           command layer (POSIX socket / Windows named pipe)
  data/
    languages/zh-Hans.json, en.json   segmentation + manuscript + content-type rules
    fields.json                       editor field table (layout/kinds/clip/extras/animation)
    insert_types.json                 "+ New" subtitle/card types and defaults
    nameplate.json                    default lower-third template (v2 + clips)
    animations/*.json                 fade / slide_up / pop / slide_x
    i18n/en.json                      English UI strings (Chinese source text as keys, fallback to Chinese)
  tests/selftest.py                   1199 headless self-tests (FakeKino)
  docs/                               all assessments and specs (see section 11)
docs/ and README.md                   repository-root docs
```

## 3. Kinoklip command-layer contract (the easiest place to trip up)

- Connection: the Local Control JSON line protocol; handshake `session.info`; read-only `project.info/track.list/
  clip.list/media.list`; writes `title.* / clip.* / effect.* / keyframe.* / track.add /
  marker.* / generator.add / transition.* / project.save`.
- **Parameter-name traps**
  - `title.layer_move` takes **`by`** (positive moves up; at the very top it reports `out_of_range`, so `layer_list` first, then move);
  - `clip.trim` takes **`delta`**;
  - `clip.set`'s `clip` is a **single integer** (`clip.delete` takes a string list); a list is rejected with
    `parameter "clip": a value of type integer is expected`, and the `titlefx:` marker cannot be written;
  - `keyframe.set`'s `at` is a **timeline frame** (converted internally to a clip-local frame); range `[start, start+duration-1]`,
    and setting a key at the `end` frame reports `the time must be inside clip N`;
  - `generator.add generator=<id>` (not `type`); `effect.add` returns `{"effect": {...}}`,
    and the instance id is used for `effect.set/keyframe.set effect=`;
  - `clip.add media= track= at= source-in= source-out=`; media ids of a composition can be placed too.
- **Tracks**: `clip.track` takes effect: `auto` / `above` by role (subtitles take the topmost, lower thirds/fixed text use
  `track_above(k)`), `V3` names an existing track; `clip.plate_track` names/shares the plate track, and with
  `auto` the subtitle track is vacated automatically on first use (`migrate_for_plate`, remembered in `doc.plate_track`). A missing explicit track is rejected before publishing,
  rather than discovered only after all the old clips have been deleted.
- Effect/node capability boundaries: see `docs/kk-effects.md` (upstream re-checked on 2026-12-20 at `048dd43b`: 1.16.1 issue #26 integrated, 1.16.2–1.17.3 added nothing new; still no `comp.*`).

## 4. Publish flow (`publish.py`)

1. `docmod.apply_language(doc.language)` rebinds the segmentation/manuscript rules;
2. resolve the first style template → `clip_spec = clip_by_role("subtitle")`; **`copies` is the single source of truth**
   (`per_block` block mode / `per_cue` per-cue; the top "mode" is only a shortcut that writes an override);
3. clear `doc.plate_clips`; if a subtitle clip has a plate and is not on a separate track → vacate a track first;
4. block mode: group by `block_max` → `plan` (patch / refresh / rebuild) → create/modify;
   per-cue mode: one cue one clip, incremental patch;
5. lower thirds (merging sync/scene sound), fixed text, non-subtitle per-cue (`copies: per_cue`), and plates
   (media/generator/node composition) are filled in order;
   finally `publish_cards()` publishes timed graphic cards (M1/M2 do static/scroll/pages; see `docs/timed-cards-design.md`);
6. self-heal: `validate_published()` checks against `clip.list`, and clips deleted in the host are returned to unpublished;
   `block_layer_state()` determines whether the base layer/copy still exists;
   before publishing the UI calls `check_host()` for a light reconcile: it compares clips recorded in the document (existence/marker/time/text/
   card fields) plus text-layer style parameters; style differences are read-only and can be written back explicitly with
   "Fix host style from document"; the UI also polls host context (playhead/selection/undo) and offers
   "locate the host-selected title" / "new cue at the host playhead";
7. update batching: block/per-cue text updates, style writeback and marker repair are collected
   into `batch.run` (≤200 steps per batch, one undo step); old hosts fall back to per-command
   execution. Creation and time changes remain single-step; a whole publish is not promised as
   one undo. The report records the undo start/end positions and delta, but offers no automatic
   "undo this publish" action.
8. report: steps/added/updated/skipped/blocks/nameplates/statics/plates/cards/errors/notes,
   plus undo_before/undo_after.

**Invariants**:
- On the canvas the plate must be drawn beneath the text, consistent with publishing's `ensure_plate_bottom`;
- One block shares one clip, and the sentences inside the block are text layers + opacity keyframes; the base layer is hidden;
- A clip keeps at least one text layer (publishing binds the subtitle through it);
- A published document forbids "replace import/incremental update" (to avoid orphan clips); prompt to unpublish first.

## 5. Template v2 and the editor

Data (`template.py`):

> Added 2026-12-06: `driver` (`sequence`/`single`/`merged`, multi-select, inferred from `usage` by default),
> `presentation` (`static`/`scroll`/`pages`, used only by `single`), element `slot`
> (`{source,fallback,prefix}`, takes precedence over `bind`). Behavior is unchanged for old templates that omit these keys.

```json
{
  "layout": {"x": 0.5, "y": 0.11},
  "elements": [
    {"id":"sub","kind":"text","role":"subtitle","to":"group","size":52,"bind":"cue.text"},
    {"id":"plate","kind":"shape","role":"plate","to":"sub","shape":"rounded","w":1500,"h":150}
  ],
  "clips": [
    {"id":"subtitle","name":"字幕","role":"subtitle","elements":["sub","plate"],
     "bind":"cue.text","copies":"per_block","track":"auto",
     "media":"", "composition":"", "generator":{},
     "effects":[{"type":"plugin:io.github.monstorix.keytitler/glow","params":{"radius":20},
                 "keys":[{"param":"radius","at":0,"value":"8"}]}]}
  ],
  "animation": "fade", "effects": []
}
```

- Element positioning: `to: frame | group | <element id>` + `dx/dy`; `resolve()` computes absolute coordinates;
- **element-level bind > clip bind**; supports `cue.text / cue.speaker / cue.speaker.name /
  cue.speaker.title / fixed:…`; lower thirds no longer force a line break;
- Overrides: `doc.style_override` is a sparse `{layout,elements{id:{}},animation,clips{id:{}}}`,
  structural changes write the full `{"template":…}`; `doc.nameplate_override` is isomorphic;
- Dialog: **three columns (layers | canvas | inspector)**, the output clip is switched with a dropdown; the layer list is in the left column,
  following the output clip; the right column holds only context properties of the current clip/selected element;
- Canvas (`canvas.py`): select/drag writes `dx/dy`, arrow keys, snapping (0.5/other element centers, ±0.4%),
  shape scaling with 8 handles, double-click to edit text, align menu (left/center/right, top/middle/bottom, center on frame), guides, Ctrl+Z/Y;
  grab radius 7px, handle order aligned with Kinoklip `TransformGesture`;
- Property bar: clip row in two columns + "Choose plate asset…" / "Node composition" dropdowns + collapsible
  "group position / animation / selected element properties" + **procedural plate** (type/color/angle/length/radius/keyframe table) +
  **effects table** (id / `k=v;…` / `param@frame=value;…`); advanced items collapsed;
- Icons: `QIcon.fromTheme` → `QStyle` standard icons as fallback (no new resources); buttons prefer icon-only + tooltip.

## 6. Animated plate (three sources, priority generator > composition > media)

- `media`: MOV/PNG sequence with alpha, `media.import` then `clip.add` by block/group/whole span;
- `generator`: `solid_color / linear_gradient / radial_gradient / four_color_gradient /
  composition_clip`, parameters can be keyframed (`clip.generator.keys`);
- `composition`: fill in the composition id or name from the media pool (kind=composition), `clip.add` by block;
- Subtitle plate: after vacating, placed on the track below the subtitle; lower thirds/fixed text: a pair of new tracks with the plate below and the text above;
- An asset shorter than the block is truncated with a note; after turning it off, the next publish clears `doc.plate_clips`.

## 7. Externalized rules (`docs/rules.md`)

`data/languages/<lang>.json`: `segmentation` (sentence ends/clause splits, prohibitions, conjunctions, punctuation, no_line_start,
`mode: chars|words`) + `manuscript` (tags, titles, not_speakers, speaker length, tag brackets,
colons, **content_types**). User overrides go in `~/.local/share/titlefx/data/languages/<lang>.json` (recursive merge).

- Line-start prohibitions are **soft prohibitions** (cost 40, worse than a hard break, lighter than unbreakable);
- Content types: **role first, kind second**; `cue` decides the on-screen category (Lead and Body are both vo).
  Adding a tag only changes JSON — import checkboxes, preview counts, filtering, and incremental guards all follow;
- `doc.language` is saved with the document; "Subtitle → Language" switches it; applied again before publishing.

## 8. Manuscript system (`docs/manuscript-api.md`)

- Client `api.Client` (manuscript system v1.5, adapted 2026-12-20): `docs_page/docs(date,status="",**filters) /
  content(id) / meta(id)`; v1.5 adds `rundowns(date,…) / rundown(id) / rundown_cols() / tags(kind)`;
  automatic pagination reads the **top-level** `meta.pages` (it previously read `data.meta`, silently losing pages past
  the first — fixed); error mapping 401/403/404 (403 includes the server's scope hint), 5xx retried once; tokens masked;
- Token read order: `TITLEFX_API_TOKEN` → repository-root `.env`/`dotenv` (`KEY=value` or **just a single line holding the token**)
  → `~/.config/titlefx/api.json`; **both `.env`/`dotenv` are gitignored**; the test library is currently
  `127.0.0.1:8402/api` (change the dotenv when switching libraries); the current test token only has docs scopes
  (`rundowns.*` returns 403, missing `rundowns.read`);
- List fields (new in v1.5): `platform{code,name,doctype_label}`, `tags[]`, `review_stage/review_outdated`;
  `DocSummary` and `platform_label()/tag_label()/review_note()` are wired in; list tooltips carry platform/tags/review,
  and the version column/preview mark "revised, re-review pending";
- Paragraph mapping: skip `role=signature`, pure tag lines, and lines duplicating the title; strip the paragraph-leading tag (marker or `【…】`);
  `kind/role → content_types`; then run local segmentation/speaker splitting;
- Dialog: date + status list ("All" no longer wrongly sends `status=1`), lazy-loaded body text, checkboxes by content type (Lead/Body/Sync/Scene, from the rules),
  append/replace/incremental; "✓ Up to date" marker; incremental is disabled when filtering or when only some types are selected;
- Incremental: rebuild cues by paragraph `index`; unchanged paragraphs and paragraphs that "changed but have the same sentence count" **keep their existing times**,
  new paragraphs get time 0, deleted paragraphs disappear; `doc.api = {id,ver,etag,fetched_at,index_map,paragraphs}`;
- Reconcile: `File → Reconcile current manuscript`; opening a document that carries `doc.api` silently compares ver/etag;
- Rundown endpoints `/v1/rundowns`, `/v1/rundowns/{id}`, `/v1/rundown-cols` are ready in the client (phase D groundwork),
  no UI yet; the tag dictionary `/v1/tags` is readable; see `docs/manuscript-api.md` (v1.5) for details.

## 9. Local configuration and data

All directories come from `timing/titlefx_timing/paths.py`: XDG on Linux, `%APPDATA%` / `%LOCALAPPDATA%` on Windows;
`TITLEFX_CONFIG_DIR` / `TITLEFX_DATA_DIR` / `TITLEFX_CACHE_DIR` override them (the old POSIX paths are unchanged).

- Config `config_dir()`: `~/.config/titlefx` on Linux, `%APPDATA%\titlefx` on Windows;
  `ui.json` keeps import content checkboxes (`contents`) and other UI preferences, merged writes, 0600;
  `api.json` holds an optional token (not recommended; prefer the env var/dotenv);
- Data `data_dir()`: `~/.local/share/titlefx` on Linux, `%LOCALAPPDATA%\titlefx` on Windows;
  `templates/` (user templates), `data/` (rule overrides, languages under `data/languages/`), `audio/` (bounced rough-cut audio);
- Cache `cache_dir()`: `~/.cache/titlefx` on Linux, `%LOCALAPPDATA%\titlefx\cache` on Windows;
  the frame-check `check.txt` and `tools/probe.py` outputs live here;
- Document files: `<project name>.titlefx.json`, alongside the Kinoklip project.

## 10. Build, test, release

```bash
cd timing
rm -rf __pycache__ tests/__pycache__ titlefx_timing/__pycache__
python3 -B tests/selftest.py           # 1199 items, all green before committing
cd .. && python3 pack.py               # dist/: plugin .kkplugin + keytitler-timing{,-linux,-windows}.zip
```

- **Offscreen tests**: `QT_QPA_PLATFORM=offscreen`; FakeKino records commands, clips, layers, markers, effects, generators;
- **Pitfalls**: stale bytecode causes false passes/false failures → delete `__pycache__` and `sleep 1` first every time;
  in the sandbox `bwrap` occasionally fails (writing `~/.ssh`) → use `required_permissions=all`;
- Commit: `git add -A` (**do not** commit `dotenv`/`.env`/`dist`); the repository is SHA-256, so old git reports
  "the receiving end does not support this hash algorithm".
- Two installers: `install/install.sh` (Linux, into `$PREFIX/share/titlefx`) and `install/install.ps1` +
  `install.cmd` (Windows, venv under `%LOCALAPPDATA%\KeyTitler`); `pack.py` puts the matching script into each
  platform zip, and the Windows shortcut icon comes from `install/keytitler.ico`;
  `install.sh` is 0755 in the repository; if extraction drops the exec bit use `chmod +x` or `bash install/install.sh`;
- The Windows branches (`paths._windows`, named pipes) are only simulated in the self-test; a real machine still
  needs one install-and-connect pass.

## 11. Document index

| File | Contents |
|---|---|
| `docs/goal-and-scope.en.md` | Goals, North Star, three invariants, fences |
| `docs/element-model.md` | The element array + relative positioning: origins and the three-step plan |
| `docs/template-editor-ux.md` | Two-column editor's A/B/C/D phases and acceptance |
| `docs/visual-editor.md` | Canvas V1–V3, property pane, template library |
| `docs/plate-media.md` | Animated plate: commands, constraints, P1 |
| `docs/kk-effects.md` | Clip effect chain/OFX/DCTL/node composition capabilities and boundaries (including upstream re-check) |
| `docs/animated-elements.md` | Assessment of entrances/lower thirds/per-cue plates |
| `docs/rules.md` | Language rules, content_types, user overrides |
| `docs/manuscript-api.md` | Manuscript API integration, mapping, incremental and reconcile |
| `docs/timed-cards-design.md` | Timed graphic cards (Card model + static/scroll/pages) design and M1–M6 progress |
| `docs/rundown-p0-p1-design.md` | Rundown P0/P1: segments, lanes, preflight, block grouping, P1 window prototype |
| `docs/timeline-sync-review.md` | Reading/taking over/light reconcile of titles already on the timeline (M5.1–M5.4) |
| `docs/workflow-migration-review.md` | Template convergence (usage) + workflow assessment (modes/unified list/host linkage) |
| `docs/performance-review.md` | Performance investigation and limits (waveform cache, ffplay exit, plugin sampling) |
| `docs/cueing-gaps-review.md` | Assessment of the last-cue gap in continuous cueing, inter-cue pauses, and precise waveform editing |
| `docs/workflow-ideal.md` | Target workflow and phases (W1–W4) for host quick clip creation → cueing desk linkage pull/edit/cue/publish |
| `docs/cue-reuse-assessment.md` | Cue snippet reuse: current state, options, snippet format, architecture assessment and landing record |
| `docs/ui-usability-audit.md` | UI usability audit after adding the snippet library (menus/toolbar/shortcuts measured and handled) |
| `docs/toolbar-menu-balance.md` | Toolbar/menu balance assessment: current state, per-candidate verdicts and P0/P1 landing plan (2026-12-20) |
| `docs/ui-copy-style.md` | UI copy style guide: principles, glossary, banned informal wording and guard test (2026-12-21) |
| `docs/new-subtitle-document-assessment.md` | New subtitle document and host-switch assessment: entry, binding metadata, naming, guards and acceptance (2026-12-21) |
| `docs/main-ui-review.md` | Assessment of "mixing graphic cards into the cueing list" in the main UI and A/B/C/D plans (A/B/C/D implemented) |
| `docs/timeline-audio-takeover-review.md` | Assessment of whether taking sound/waveform and taking over titles should merge into "Sync from timeline" (recommends a single entry, two optional stages) |
| `docs/review-2026-12-04.md` | Read-only retrospective of the previous IDE (gaps + spec deviations + fix order) |
| `docs/review-2026-12-04-fixes.md` | P0/P1/P2 fix records and M1–M6 landing records |

## 12. Key engineering decisions (why it is done this way)

- **UI language and document language are kept separate**: `ui_language` only affects menus/prompts, while `doc.language` determines segmentation and manuscript rules; English strings use the Chinese source text as keys, are centralized in `data/i18n/en.json`, dynamic widgets take their words at the creation site, and persisted fields (template names, column keys, rule labels) are not translated.

1. **Do not push upstream; maximize locally**: upstream iterates fast and cannot be waited on; the command layer matches upstream dev, the node graph has no `comp.*`,
   so we go with "generator + clip effects + keyframes + placing a composition".
2. **Templates are data, not code**: v2's elements/clips/field table/language rules are all JSON;
   old templates carry no baggage, the new model replaces them directly.
3. **Clips are first-class citizens**: copies/bind/media/generator/composition/effects all live on the clip;
   a block shares one clip, per-cue mode gives one cue one clip.
4. **UI keeps only high-frequency items**: categorized menu bar, toolbar in three groups (in → document properties → out); the status-bar connection badge is clickable to reconnect;
   no version numbers on standalone dialogs.
5. **Guardrails on dangerous operations**: replace/incremental forbidden once published; deleting the last text layer is blocked; keyframes do not go out of range;
   replace/delete always delete the previous round's generated clips first.
6. **Canvas and publishing share one source**: the same `resolve()`/drawing functions, and the plate-at-bottom rule must be consistent on both sides.
7. **Do not invent icon resources**: theme first, standard icons as fallback.
8. **Tokens never enter logs/repositories**: read from the environment or a local file only, and mask them in error messages.
9. **Upstream capabilities (re-checked 2026-12-20 at `048dd43b`)**: v1.16.1 issue #26 landed and **was integrated on 2026-12-09**
   (`title.layer_list params/keyframes` read-back/style inspection/write-back, live `session.info` `hostctx` polling and
   "locate host-selected / create at host playhead", `batch.run` updates of existing ids, `undo.info` recorded before/after publish;
   see `upstream-1.16-assessment.md`). 1.16.2–1.17.3 (`de761d03..048dd43b`, 282 commits) added no commands, parameters or
   plugin API, so **nothing new to borrow**. Still missing: `clip.duplicate`, `comp.*`, `transport.*`, change feed,
   `track.delete|move`, plugin API 2 (`behavior-spec` 235.7 still lists them as not done). The plugin has no presets/scripts,
   so `preset.apply`/script arguments no longer matter; native `subtitle.*` is not integrated (incompatible with invariant 3).
   Remaining gaps stay deferred and are not simulated locally.

## 13. Pitfall list (by problem that has occurred)

| Symptom | Root cause | Fix |
|---|---|---|
| After maximizing the window the content is squeezed into the bottom 1/3 | `QSplitter.maximumHeight` is capped by the preview's minimum height, and the layout centers vertically | Remove the QSplitter, use QHBoxLayout/QGridLayout + row stretch; call `layout().activate()` in `resizeEvent` |
| Switching "lower third" leaves the right column unchanged | The stack holds a container QWidget but the switch targets the inner ClipPage (`not contained in stack`) | Keep `np_container` and call `setCurrentWidget` with the container |
| A newly created shape on the canvas does not appear in the layer list | `ClipPage.add_element_dict` mistakenly calls the host dialog's `_warn_clip`, and the exception swallows `_rebuild` | Call the page's own `_warn` instead |
| The canvas plate covers the text | The canvas draws in array order, while publishing pushes the plate to the bottom | Draw and hit-test `role=plate` first; reverse the hit order |
| Publishing reports `The time must be inside clip` | Setting a keyframe at the `end` frame | Change all to `end-1` and add a guard test |
| `title.layer_move` reports unknown parameter delta | The parameter name is `by`, and being at the very top gives `out_of_range` | Use `by`, and check with `layer_list` first |
| Published clips lack the `titlefx:` marker | `clip.set` received a list for `clip`; 1.16.1 accepts only an integer | `mark_clip`/`remark_titles`/per-cue text updates pass `int`; FakeKino rejects lists |
| Re-publishing after deleting a host clip gives no clip | No reconcile/self-heal | `validate_published` checks; if the base layer was deleted, rebuild the whole block; if the copy was deleted, refresh in place |
| Changing the style has no effect | The style is hard-coded when the cue is created | `Document.insert` does not write it back; import/paste pass `""`; switching style clears old cues back to `""` |
| Mode switching has no effect | No whole-batch rebuild | `_representation_mismatch` + `reset_representation(force)` |
| Tests falsely pass/fail | Stale `__pycache__` bytecode | Delete caches + `sleep 1` every time |
| "的/地/和" appears at the start of a Chinese sentence | No line-start prohibition | `no_line_start` soft prohibition (cost 40) |
| "【新媒用稿】/title lines" appear in the manuscript body | The API stripped only part of the titles; tag lines are separate paragraphs | Skip pure tag lines, strip the paragraph-leading `【…】`, and skip lines matching the (tag-stripped) title |
| Lead shows as "Body" in the type column | Only kind, no content | `Cue.content` + table/dropdown/filter from one source |
| Subtitles generated by batch scripts lack font size/position/animation | The style was upgraded to v2 (`elements/clips/animation`), while the scripts still read v1's `title/motion` | `titlefx_lib` parses `layout+elements+clips`, `animation`, and the plate layer per v2; ASS export from the same source (fixed: v2 path and clip.effects) |
| `dotenv.bak` (containing an API token) appeared in the repository | `.gitignore` only blocked `.env` and `dotenv` | Add `dotenv.*` / `*.bak`; the commit was amended, removed from history, and force-pushed; the token needs rotating |
| A track filled in the template does not take effect | `clip.track` is display only, while the publisher hard-selects by role | A3: `track`/`plate_track` are resolved and validated before publishing; a missing track is rejected outright, and the plate can share one track |

## 14. To-dos / Backlog

- **D: rundown single entry** (`GET /v1/rundowns/{id}`; v1.2 has no list endpoint and there is currently no data, deferred).
- Canvas multi-select, rotation handle, more snap targets.
- An explicit warning for "Lead only, 0 cues"; mark the filter state in the list's version column.
- Segmentation for English abbreviations (Mr.), word-level line-start prohibitions.
- Portable OFX/DCTL paths (absolute path → project-relative).
- One composition per block duplicates node graphs; consider a sharing scheme.
- Rundown P0/P1 (2026-12-09): Segment / Card lane fields / conflict preflight / block grouping are in place (910 green); the P1 rundown window, in-panel fix time / change lane / confirm cover, filters and collapse persistence, and publish blocking on segment overlap are implemented. See `docs/rundown-p0-p1-design.md`.
- Rundown P2-A1 (2026-12-09): row-level retime (whole cue runs shift together, cards get start/end), per-segment cue/card/conflict/unpublished stats, and toolbar/context-menu entries are in place; `set_entry_time` centralizes mutation and snapshot timing.
- Rundown P2-A2 (2026-12-09): segment publishing is in place (`publish(..., segment=id)` and the rundown's "Publish segment"); it updates only that segment's subtitles and graphic cards, refuses when the mode/anchor/tracks require a full publish, and does not handle nameplates, fixed text, per-cue auxiliary clips, animated plates or orphan clips of deleted cards. Verified on a real machine that two segments do not affect each other.
- Rundown P2-A3 (2026-12-09): drag a rundown row onto another row or segment to retime it; with "Ripple after move" enabled, the rest of the same segment shifts together, and the move is refused if anything would leave the segment.
- Rundown P2-A4 (2026-12-09): card lane class now affects host track order (`aux` bottom, `overlay` middle, `fullscreen` top); same-lane cards are ordered by `priority`, higher on top. Fixed lane→track pools and `suppress` remain open.
- Rundown P2-A5 (2026-12-09): rundown can export a CSV (segments repeated per item, empty segments included) and import segments from CSV; importing replaces segment definitions only and never moves subtitles or cards.
- Timed graphic cards: M1 (model + static/scroll), M2 (pages paging + transitions), M3 (the "Graphic cards" tab,
  edit dialog, four template sets), M4 (card bound to cue, save template as, `title_scroll` preset, card-level
  position override) are done; remaining: timeline dragging, real A/B paging. Template convergence and workflow assessment: see
  `docs/workflow-migration-review.md` (see `docs/timed-cards-design.md`).
- M5 convergence: M5.1 (unified list of cues/graphic cards), M5.2 (template `usage` + user directory priority),
  M5.3 (publish writes `titlefx:` clip names, scan external titles, read-only rows, take over as subtitle/card),
  M5.4 (light reconcile: readable fields and styles before publish/menu check, prompt on differences first, optional write-back) are done;
  remaining M5.5 deep project-JSON reading (optional, off by default). Boundaries: see
  `docs/timeline-sync-review.md`.
- **W1 batch takeover** (done 2026-12-05): `File → Take over from timeline…` scans V2+ unrecorded titles
  (including unmarked host-created Titles), batch-takes the checked ones over as subtitles/graphic cards, with times automatically backfilled;
  a single Title with no keyframes is treated as one whole cue. See `docs/workflow-ideal.md`.
- **W2 current-frame semi-linking** (done 2026-12-05): `Subtitle → New subtitle cue at current frame / New graphic card at current frame…`;
  the card dialog starts from the current playhead, and `frame.view` shows the start frame. See `docs/workflow-ideal.md`.
- **W3 unified title designer** (done 2026-12-05): `StyleDialog` unified as the "Title Designer", shared by subtitles/graphic cards;
  graphic-card templates can edit card metadata directly (mode/character count/transition); the template library filters and labels by "procedural/composition reference";
  `CardDialog` gains "Edit template…"; the host Inspector is preview only. See `docs/workflow-ideal.md`.
- **W3.1 boundary fill-in** (2026-12-05): independent lower-third templates (`templates/nameplates/`, `default` built in),
  `Document.nameplate_template` saved with the document, rules exposed in the designer; the template library's "Change usage…" supports
  copying subtitles/graphic cards/lower thirds across usages. See `docs/workflow-ideal.md`.
- **Plugin slimmed to a pure rendering asset pack** (2026-12-05): all 13 clip presets, 6 batch scripts,
  config and samples (`titlefx.config.json`, `samples/`) were removed from the plugin, leaving only the 4 shaders + `styles/` +
  `templates/`; `plugin.json` permissions cleared; bumped to 0.4.0 after the 2026-12-06 rename to KeyTitler. Editing/cueing/publishing all happen in the cueing desk.
  Built-in templates can be edited directly and saved as a user override version; the template library gains "New…". See `docs/goal-and-scope.en.md`.
- **Main UI A/B** (2026-12-05): the list gains "View: All/Subtitles/Graphic cards" (display filtering only, it does not change publish scope),
  and selection/creation switches the view automatically; the card range band is drawn below the waveform, and clicking the band selects the card.
- **Main UI C/D1** (2026-12-05): toolbar "Cueing / Graphic" modes and publish by type
  (`publish.publish(..., scope=subtitle|card|all)`); left column unified inspector: subtitles edit cue properties,
  cards edit template/time/track/binding/transition/fields; paging and advanced items still go through `CardDialog`.
- **D2 unified object table** (2026-12-05): `objecttable.py`'s `ObjectTableModel` + `QTableView`
  replace `QTableWidget`; row construction/display/colors/editable flags/setData all live in the model, and the UI only does selection/context menu/restore selection;
  inline table editing still injects `_snapshot` through `before_edit` and is undoable. No custom delegate was written.
- **Sync from timeline** (2026-12-05): the toolbar's main entry becomes the "Sync from timeline" split button;
  the dialog pre-reads `timeline.read()` once (audio spans + V2+ title candidates), syncs only sound by default,
  and taking over titles is an explicit checkbox; the dropdown retains "Sync sound only / Take over titles only". `take_timeline(cut=…)`
  reuses the pre-read result, and `scan_titles(candidates=…)` no longer re-reads track/clip.
  See `docs/timeline-audio-takeover-review.md`.
- **Toolbar rearrangement** (2026-12-05): input (sync button / pull manuscript) → cueing/graphic tasks → current context
  (one "Subtitle template" menu for cueing; one "New card" split button for graphic) → publish → more;
  the sync button shows the count of unrecorded titles, and subtitle-only tools are hidden in graphic mode. See `docs/main-ui-review.md` §10.
- Template convergence (T1/T3): the template library already lists subtitles and graphic cards together, supports usage filtering, graphic-card thumbnails,
  a "New card" entry, and "derive as graphic card" from a subtitle style (inheriting layout/color scheme/plate);
  user card templates live in `~/.local/share/titlefx/templates/cards/`.
- Direct template editing: "Edit…" in the library opens the template file with the same `StyleDialog` (`template_mode`),
  without writing a document override; built-in templates can also be edited directly and saved as a same-name user override (delete to fall back to built-in);
  "New…" in the library copies a built-in default template before editing, writing subtitles/graphic cards/lower thirds back to
  `templates/`, `templates/cards/`, `templates/nameplates/` respectively. Suites/groups not done.
- Co-display track avoidance: lower thirds, fixed text, and graphic cards are all allocated "empty track first, topmost extra track";
  when subtitles → lower thirds → graphic cards come first, cards yield automatically, and when cards come first and lower thirds are added later, lower thirds move up;
  the three object types can coexist on the same frame. Whether display areas overlap is still determined by template coordinates.

## 15. First steps when taking over

1. `git clone https://github.com/monstorix/KeyTitler` (git ≥ 2.42);
2. `cd timing && python3 -B tests/selftest.py` to confirm 1199 all green;
3. start the cueing desk: `python3 -m titlefx_timing` (requires PySide6/numpy/ffmpeg; the host must have Local Control enabled);
4. before changing any publish logic, read the conventions at the top of `publish.py` and section 4 of this file;
5. before changing the UI, read `docs/visual-editor.md` and keep the two rules "icon theme first" and "layers in the left column";
6. to change rules, only touch `data/languages/*.json`; do not write word lists into code;
7. before committing: delete caches and run the self-test → `pack.py` → confirm `dotenv`/`.env`/`dist` are not staged.

## 16. Latest session handover (2026-12-10 · Phase 5/6/7 shell, timeline canvas and bottom overlay)

- Status: rundown P1/P2, "insert by type" Phase 1, the main-window segment bar Phase 2, the rundown dock Phase 3, Phase 3.5 (dock relief + lane pools/suppress foundation), Phase 4b (arrangement workspace skeleton), Phase 4c (real lane timeline), Phase 4d (timeline interactions), Phase 4e (snapping and boundaries), Phase 5a (single-shell four lenses), Phase 5b (shared waveform axis and focus mode), Phase 5c (publish review and capacity summary), Phase 6a (timeline canvas), Phase 6b (inline cue editing), Phase 6c (panel polish), Phase 7a (bottom panel overlay), Phase 7b (resizable bottom drawer), host compatibility preflight (1.16.8), U1 (three-task consolidation), U2 (state visibility), U3 (publish review workspace), U4 (editing consistency), U5 (visual and shortcut consolidation), the graphic lane slot settings, the UI consistency pass, the Qt widget consistency refactor, the continuous cueing entry, the default-cue-length/timeline-drag work, the continuous-cueing list height, and the light/dark theme with icon adaptation are complete; `cd timing && python3 -B tests/selftest.py` passes 1199 checks; the publish path is verified on a real Kinoklip 1.16.1 instance.
- Changes in this session (HEAD commit "节目单：补齐 P1 冲突面板与过滤"):
  - The conflict panel now fixes time / changes lane / confirms cover in place; every write snapshots first and re-runs preflight, closing automatically once conflicts clear;
  - Rundown filters (all / conflicts only / unpublished only) and per-segment collapse state persists across refreshes; the insert menu gains "corner bug";
  - Segment range overlaps are marked red in the rundown and block subtitle/all publishes in `do_publish`; saving is not blocked so legacy documents stay writable;
  - Inserting a card immediately shows the related conflict summary;
  - New strings added to `en.json`; 10 checks added, documented count 857→867.
- Same-day follow-up (this round): fixed overlapping cues being merged and thus missed by `preflight`; added `scope` filtering to `preflight` (same-lane errors require both items in the publish scope, cross-layer warnings require one), and `do_publish` plus the publish report now check by scope; added `test_rundown_scope`, self-tests 867→878.
- Same-day real-machine verification (Kinoklip 1.16.1 dev `b0edba9`, blank project): subtitle block publish, per-cue text batch (`batch.run`, one undo step), card publish, publish after confirming a fullscreen cover, and `inspect_host` reconciliation all passed; `title.layer_list --params` read text/size back with 0 diffs. Found and fixed `clip.set` requiring an integer `clip` (a list was rejected, so `titlefx:` markers were missing); FakeKino now rejects lists, self-tests 878→879. All test clips were rolled back with `undo.undo`; the test project was not saved.
- Same-day P2-A1 (operable rundown): added row-level "change time" (whole cue runs shift together, cards get start/end), per-segment cue/card/conflict/unpublished stats, and toolbar/context-menu entries; `set_entry_time` centralizes mutation and snapshot timing, self-tests 879→884.
- Same-day P2-A2 (segment publishing): `publish(..., segment=id)` handles only the segment's subtitles and graphic cards; `preflight` gained `segment_id`; the rundown toolbar/context menu gained "Publish segment"; mode/anchor/track changes are refused with a full-publish hint. Verified on a real 1.16.1 blank project that two segments do not affect each other and were rolled back, self-tests 884→894.
- Same-day P2-A3 (drag/ripple): `RundownTree` handles internal drops, `move_entry_with_ripple` shifts the rest of the segment, and the toolbar has "Ripple after move"; self-tests 894→897.
- Same-day P2-A4 (lane-aware tracks): the earlier `_card_lane_index` assigned card tracks by lane class and priority instead of pure interval coloring (now replaced by `lane_track_plan`); self-tests 897→899.
- Same-day P2-A5 (rundown CSV): `rundown_csv_rows` exports segments/items and `segments_from_csv` imports segment definitions with dedupe and overlap checks; self-tests 899→902.
- New architecture Phase 1 (2026-12-09): `data/insert_types.json` + `MainWindow.insert_type` + "+ New" toolbar menu. Cue types create a 0-frame placeholder cue; card types open `CardDialog` immediately with template/lane/default duration; items inserted outside segments stay unassigned. Rundown shows empty/zero-length cues as "To be cued". Self-tests 902→907.
- New architecture Phase 2 (2026-12-09): main window shows the current segment (follows playhead), a segment jump combo, "Publish segment", and a segment column in the unified table. Self-tests 907→910.
- New architecture Phase 3 (2026-12-09): `RundownPanel` and `RundownDialog` are split; the rundown lives in a bottom `QDockWidget` of the main window, toggled from the View menu, while the standalone window remains. The unified table sorts by segment (unassigned last) and merges the segment column across consecutive rows. Self-tests 910→915.
- Phase 3.5 (2026-12-09): the rundown dock now starts collapsed and is opened on demand from the View menu. `Document.lane_slots` plus `rundown.lane_slots / lane_pool_tracks / lane_track_plan` allocate cards into fixed aux→overlay→fullscreen track pools; `rundown.suppression_map` and the publisher implement suppress v1 (fully covered cues become transparent, fully covered cards are skipped); the conflict panel gains "Set to suppress". Self-tests 915→930.
- Phase 4b (2026-12-09): the toolbar switches to "Cueing / Arrange"; the graphics entry becomes an Arrange filter. The centre is a `QStackedWidget` (cue table page / arrangement page); the arrangement page has "Timeline / List" tabs, a four-lane placeholder, and a read-only list sharing the same `ObjectTableModel`. Self-tests 930→934.
- Phase 4c (2026-12-09): new `lanetimeline.py` paints segment bands, a time ruler, four lane rows with item blocks, and the playhead; click selects and syncs the object table, double-click on a cue returns to cueing, double-click on a card opens the editor; wheel zooms and Shift+wheel pans. Self-tests 934→940.
- Phase 4d (2026-12-09): drag a block to move it in time (optional ripple), drag a card edge to trim, and drag a card across overlay/fullscreen/aux lanes. The left type palette can be dropped onto the timeline: cue types create a 0-frame marker, card types open the card dialog at the drop point. Self-tests 940→946.
- Phase 4e (2026-12-09): dragging snaps to cue/card edges, segment boundaries, the playhead, and speech starts, with a dashed snap guide; a single cue can be trimmed by dragging its edge, while a multi-cue run still moves as a whole. Self-tests 946→949.
- Suppress boundary fix: `preflight` skips a cover warning only for **full coverage**; a partial overlap still warns and the conflict panel refuses "Set to suppress", so the UI never claims a hide that the publisher will not perform. Self-tests 949→951.
- Phase 5a (2026-12-09, single-shell four lenses): the main window is now one persistent workbench. The four lenses "Cueing / Graphics / Bars / Publish" are presentation filters; the lane timeline stays in the centre, and `List / Rundown / Conflicts` move into a collapsible bottom tab area. The `QStackedWidget` and the second `arrange_table` are gone; the object table is `self.table` only. Switching lenses keeps playhead, zoom, and selection; `set_workspace_mode` remains as a compatibility alias. `LaneTimeline.set_emphasis` dims non-active lanes and `InsertPalette.set_filter` filters types per lens. Self-tests 951→955.
- Phase 5b (2026-12-10, shared waveform axis and focus mode): the waveform moves from the right column to above the timeline, with a 56px lane-header gutter and a 6px right margin so it shares the exact horizontal axis with the four lanes. `Waveform.viewChanged` and `LaneTimeline.viewChanged` sync the view window both ways, including playhead auto-scroll; `set_media_duration` makes the timeline span the whole media so both widgets agree on total length. A new Focus mode (`Ctrl+Shift+F`) hides the left/right panels, and the bottom tab remembers the last choice per lens. Self-tests 955→960.
- Phase 5c (2026-12-10, publish review and capacity summary): the bottom "Conflicts" tab becomes a "Publish" page showing subtitle/card publish counts, per-segment summaries (cues/cards/conflicts/warnings/unpublished), per-lane concurrency peaks vs slots, and conflict details. New pure helpers `rundown.published_map / segment_summary / lane_capacity`; the page gains "Publish all", lenses gain `Alt+1..4`, and bottom tabs gain `Ctrl+1..3`. Empty documents show an explicit empty state. Self-tests 960→968.
- Phase 6a (2026-12-10, timeline canvas): the three-column layout becomes "56px tool rail + timeline canvas + right inspector drawer + floating preview + bottom drawer". Lens buttons move to the rail; the inspector starts collapsed and slides out when an object is selected. The right column is removed: timecode/playback join a transport bar, params move to a bottom "Params" tab, and the insert palette starts collapsed. Focus mode now collapses the inspector and bottom drawer. Timeline width is about 96% by default and about 72% with the inspector open. Self-tests 968→980.
- Phase 6b (2026-12-10, inline cue editing): double-clicking a single-cue subtitle block floats a `QLineEdit` over the block; Enter commits with a snapshot, Esc cancels, and focus-out commits. Multi-cue runs still go to the bottom list and cards still open the card dialog; switching objects commits the previous edit first. Self-tests 980→985.
- Phase 6c (2026-12-10, panel polish): the floating preview can be dragged, resized from its bottom-right grip, snapped to edges, and reset to its default position; the inspector gains a "Pin" and a close button, and auto-closes on empty selection or Esc when unpinned; the type palette becomes an overlay so opening it no longer shrinks the timeline; an empty timeline shows a "no content" hint; `Ctrl+Shift+L` toggles the palette. Self-tests 985→988.
- Phase 7a (2026-12-10, bottom panel overlay): the bottom panel starts collapsed; switching lenses and inline cue editing no longer open it automatically; List / Rundown / Publish / Params become an overlay inside the timeline page, so opening it does not change the timeline height and only covers the empty area below the lanes; a × in the top-right collapses it; double-clicking a multi-cue run still opens the list explicitly. Self-tests 988→992.
- Phase 7b (2026-12-10, resizable bottom drawer): a drag handle is added at the top; the height can be dragged between about 200px and "timeline page height − 140px" and snaps to 1/3, 1/2, or 4/5 on release; explicit opens default to half height; double-clicking the handle or the Expand / Restore corner button toggles compact/full; when the drawer passes half height the floating preview moves above it, and is temporarily hidden if there is no room, then restored when the drawer closes or returns to compact. Self-tests 992→999.
- Phase 7c (2026-12-11, host compatibility preflight, Kinoklip 1.16.8): Single File (`.kinoklip`) projects and offline media are detected before "Get Timeline Audio" and blocked with a message to save as Linked or relink; `session.info`'s `unsaved` joins the host context and an unsaved project asks for confirmation before publishing; the sync dialog disables its audio option when the timeline audio is unavailable. Self-tests 999→1005.
- U1 (2026-12-11, three-task consolidation): the rail goes from four lens buttons (Cueing / Graphic / Bar / Publish) to three tasks (Cueing / Cards / Publish); the Cards button keeps a submenu for Full-screen graphic / Overlay bar. The bottom drawer goes from List / Rundown / Publish / Params to Rundown (Objects / Segments) and Publish; document parameters move to a "Document Settings" dialog (`Ctrl+4`). The publish page gains an explicit scope (Subtitles / Cards / All); a lens only sets the default and publishing uses the scope control. The File menu keeps one "Sync from Timeline…" entry. Self-tests 1005→1007.
- U2 (2026-12-11, state visibility): a context strip above the timeline shows the task, document/unsaved state, host Live/file mode/unsaved state, timeline/fps, segment, selection, view and publish scope. While the drawer is closed, a lens switch only records the tab it will open next; it no longer changes a hidden tab, and opening the drawer goes to that tab. Self-tests 1007→1009.
- U3 (2026-12-13, publish review workspace): the publish page changes from read-only text to an expandable review tree with Overview / Segments / Track capacity / Segment issues / Conflicts. Segment and conflict rows carry locate data: a click jumps to the timeline and selects the object, a double-click opens the rundown segment or the card's advanced editor. Preflight follows the publish scope and the tree refreshes when Subtitles / Cards / All changes. Self-tests 1009→1011.
- U4 (2026-12-13, editing consistency): the toolbar keeps one visible creation entry, "+ New"; card templates move into its "Card templates" submenu and the old "New card" button is hidden. The subtitle menu drops its duplicate "New graphic card" item. The inspector keeps high-frequency properties; "Advanced editing (pages / fields)…" is the single entry to the full card editor, whose edit title is now "Advanced Card Editor". Self-tests 1011→1012.
- U5 (2026-12-13, visual and shortcut consolidation): the Help menu gains "Keyboard shortcuts…" (`Ctrl+/`), opening a non-modal sheet that merges manual keys with existing QAction shortcuts. The rundown Objects / Segments switch and the context strip get light emphasis. When the document is empty, the object list shows a next-step hint in the center and hides it once content exists. Self-tests 1012→1015. A command palette is left as an optional follow-up.
- 2026-12-13, graphic lane slot settings: Document Settings gains "Graphic lane slots" to configure how many host graphic tracks the aux / overlay / full-screen lanes get, with peak concurrency, slot counts and overflow hints per lane. Slots are written to `lane_slots` and saved with the document; "Restore defaults" clears the explicit values and derives them from the lane count again. Self-tests 1015→1020.
- 2026-12-13, UI consistency pass: all remaining untranslated strings were added (including English fallbacks and the rundown merged-line hint); the shortcut sheet now uses the same light standard dialog style as the others and is read-only; Document Settings and the shortcut sheet share the standard close button; the card dialog's primary action is "Save", and timeline sync / takeover use explicit "Start sync" / "Take over" labels; the list's "current-frame card" label becomes "current-frame graphic card"; empty states share the "Nothing here yet: …" pattern, and the empty-list hint now shows the correct Ctrl+N shortcut. Self-tests 1020→1022.
- 2026-12-13, Qt widget consistency refactor: the "parameter widgets overlapping the menu bar" issue was caused by the Document Settings params page being created but never hidden, so it floated at (0,0) as a direct MainWindow child. It is now hidden by default, moved into the settings dialog on first open, and shown explicitly. The left rail gains a dark background, divider and menu-button styling; the menu bar, toolbar, status bar, transport strip, inspector, rundown/publish pages and object table now share `DARK_CHROME_QSS / DARK_PAGE_QSS`, context menus use `DARK_MENU_QSS`, and dialogs stay light. 3 layout regression checks were added. Self-tests 1022→1025.
- 2026-12-13, continuous cueing entry: double-clicking a subtitle row or timeline block no longer edits text directly; it selects and locates the cue, expands "Rundown · Objects" to one-third height on demand, gives focus to the object table and enters I/O/Enter continuous cueing. Text editing moves to `F2` or the context menu "Edit text…". The object table no longer starts cell editing on double-click. Card and external rows keep their existing double-click behavior. Self-tests 1025→1029.
- 2026-12-13, default cue length and timeline dragging: new blank cues (including Enter stepping) default to 3 s instead of roughly 1 s (`Document.cue_default_seconds`, saved with the document). Document Settings gains "New cue length" (0.5–10 s, converted to frames by the current fps), and the inspector gains start/end frame spinners for direct timing edits. Timeline hit areas extend horizontally and prefer the selected block; blocks narrower than 18 px split into left/right halves for in/out trimming, `Alt+drag` moves the whole block, and selected/hovered blocks draw resize handles with an operation hint. `F` zooms the timeline to the current block so long-video trims are precise. Self-tests 1029→1045.
- 2026-12-13, continuous-cueing list height: double-clicking into continuous cueing opens "Rundown · Objects" at 45% or at least 320 px, and grows an already-open but too-short drawer. Self-tests 1044→1045.
- 2026-12-14, light/dark theme and icon adaptation: new `theme.py` follows the system scheme by default (Qt `colorScheme`, falling back to the system palette lightness) with a manual Follow system / Dark / Light choice in Document Settings. The main window, bottom drawer, inspector, timeline, waveform and every Qt dialog share one QSS and QPalette; file pickers stay native. Monochrome theme icons are tinted to the current foreground, missing icons fall back to `-symbolic` names and standard icons, `/usr/share/icons` is added to the search paths with Adwaita/breeze/Papirus/Mint-Y fallbacks, and GTK platform styles switch to Fusion. Toolbar menu buttons now use a dedicated arrow with right padding instead of covering the icon or text. Self-tests 1045→1062.
- The same-day playback-engine experiment was reverted: audition was briefly switched to PySide6 QtMultimedia but played silently on this machine, so `ffplay` plus the monotonic clock is back. The `ffplay/ffmpeg` startup failure is a system dependency issue the user will fix; do not change the playback engine again because of it.
- UI direction: moved from the "Cueing / Arrangement" page switch to "one timeline + four lens filters"; Graphics and Bars are still Card objects (grouped by lane/template), with no new data model.
- 2026-12-15, Windows compatibility and dual-platform install: now that the Kinoklip compatibility build ships, the timing app serves both platforms. New `timing/titlefx_timing/paths.py` resolves config/data/cache (Linux keeps the XDG paths; Windows uses `%APPDATA%\titlefx` and `%LOCALAPPDATA%\titlefx`, with `TITLEFX_*_DIR` overrides), and `settings/api/doc/rules/ui/tools/probe` no longer hard-code user directories or `/tmp`. `kino.py` drops the `os.getuid()` dependency (Windows uses 0, matching LiveProtocol) and its Windows branch speaks named pipes through a self-contained line buffer (`_PipeFile`), probing `\\.\pipe\` candidates in the order `KK_CONTROL_SOCKET` → temp full path → bare name and listing every address it tried on failure. New `install/install.ps1` (UTF-8 BOM so PowerShell 5.1 reads it) plus `install/install.cmd` find Python 3.10+, build a venv at `%LOCALAPPDATA%\KeyTitler\venv` with PySide6/numpy, copy the program and plugin, write launchers, create the Start menu shortcut (icon `install/keytitler.ico`), copy the plugin into `%APPDATA%\kinoklip\Kinoklip\plugins`, suggest winget when FFmpeg is missing, and `-Uninstall` removes only the program. `pack.py` now also emits `keytitler-timing-linux.zip` and `keytitler-timing-windows.zip` (the generic zip carries both scripts), and the READMEs document installation, the Windows plugin directory and the user directories. Self-tests 1062→1105.
- 2026-12-16, fixes from testing on Linux Mint: the Linux install instructions now include
  `chmod +x install/install.sh` (archives often drop the exec bit, so `./install/install.sh` fails with
  Permission denied) and uninstall uses `bash install/install.sh --uninstall`; `install.sh` is committed as
  0755. Cueing flow: new `_cue_running` (a continuous cue run is active) and `_inspector_auto` (after the
  user closes the inspector with × or Esc it stays closed across selection and Enter; reopening it restores
  auto-show); focus mode now only hides the inspector during a cue run, keeps the Objects list and hints the
  exit shortcut; list following pins the current cue near the middle so the next line shows ahead; stepping
  with the list hidden still reports `Ctrl+Shift+B` in the status bar; switching to a non-timing lens ends
  the cue run. Self-tests 1105→1116.
- 2026-12-20 manuscript API v1.5 adaptation: re-checked and adapted against `http://127.0.0.1:8402/api`
  (Open API 1.5.0): the list envelope puts `meta` at the top level (fixes lost pages past the first;
  `docs_page` returns `(items, meta)`); new filters `platform/reporter/tag/updated_since/include_deleted`
  with empty params omitted ("All" no longer wrongly sends `status=1`); new client methods
  `rundowns / rundown / rundown_cols / tags` (rundowns need `rundowns.read`; the current token gets 403);
  `DocSummary` and the dialog use `platform` / `tags` / `review_stage` / `review_outdated` (marked
  "revised, re-review pending" in the list and preview); 403/404 errors carry the server's scope/visibility hint.
  `docs/manuscript-api.md` updated to v1.5; self-tests 1116→1133.
- 2026-12-20 cue reuse assessment (`docs/cue-reuse-assessment.md`): the per-project sidecar only covers the
  single-project source of truth; recurring blocks such as fixed greetings need a separate **snippet library**
  (user-level `<data_dir>/snippets/*.json` plus optional read-only built-ins), where a snippet is text +
  relative timing (`offset/duration` + `fps`) without `pub/clip/uid/paragraph`. Phase 1 adds "Save as snippet…"
  (current cue for N cues / current segment / whole document) and "Insert snippet…" (search picker; insert at
  playhead or replace N cues from the current one; fps scaling by seconds; one undo). Multi-select, timing-only
  apply and fit-to-duration are phase 2. Architecture check (§8): the thin snippet library is one-way
  `ui → snippet → doc`, touches no sidecar/publish/template code (~+500 lines); if zero new concepts is
  preferred, start with "Import cue range from document…".
- 2026-12-20 thin snippet library shipped (`snippet.py` / `snippetdlg.py` + two Edit menu entries, `Ctrl+Shift+P`):
  `from_cues` zeroes to the first cue and can keep gaps; `cues_for` rescales across fps and anchors; no
  style/motion/pub/clip stored; insert uses `style=""` / `motion="fade"`, one `_snapshot()` undo; replace retires
  unused clips like `delete_cue` (shared clips kept); picker has search/preview/rename/delete/import/export;
  "Save as Snippet…" is disabled when the document has no cues. Self-tests 1133→1186 (+53). UI audit in
  `docs/ui-usability-audit.md`: only +2 Edit-menu entries, toolbar/top-level/other menus unchanged, `Ctrl+Shift+P`
  is unique; shortcut sheet now lists paste/merge/resegment/snap/tidy/host-rebuild/R.
- 2026-12-20 toolbar/menu balance assessment (`docs/toolbar-menu-balance.md`, docs only): measured toolbar
  `sizeHint` 770 px (zh) / 936 px (en), leaving only ~88 px at 1024 en; recommends fewer standalone buttons,
  more dropdowns/hubs: split Publish (Publish All / Export SRT / Check host changes), add Paste Lines /
  Insert snippet / New cue at current frame to the `New` menu, restore the template-library icon, and make
  **Check timing (对帧体检)** the only new standalone button (left of Publish, timing/publish lenses only;
  text vs icon TBD). Snap/resegment/tidy/rebuild/undo/open-save/language/settings stay in menus.
- 2026-12-20 toolbar/menu balance landed (`docs/toolbar-menu-balance.md §8`): Publish button is now a split
  button (primary publishes current lens; dropdown = Publish All / Export SRT / Check Host Changes); `New` menu
  adds New cue at current frame / Paste Lines / Insert Snippet; template-library icon restored; Check timing
  becomes an icon button left of Publish (timing/publish lenses); `More` moved left, loses Export and is grouped;
  Edit menu split into three groups. Measured toolbar sizeHint 842 px (zh) / 1008 px (en), no overflow at
  1280 or 1024; new `test_toolbar_balance`; self-tests 1186→1196.
- 2026-12-21 UI copy cleanup (`docs/ui-copy-style.md`): rewrote **261 unique UI source strings** (~280 literals)
  across 18 modules into neutral professional software wording: removed colloquial/prompt-like phrasing
  ("Use your ears", "reuse the track", "could not be created", "use another track", "no need to re-segment/tidy",
  "check if the position looks right", etc.), unified terminology (dialogue→subtitle cue/text, voice→speech,
  assembling sound→compositing timeline audio, orphan clip→residual old clip, Paste Lines→Paste Text,
  Bind Cue→Bind Subtitle Cue); errors use Unable/Cannot, mouse actions use click/double-click/drag.
  `en.json` migrated 258 keys, polished 164 English values, removed stale keys; added `test_copy_style`
  (zh/en banned-term lists + coverage guard); self-tests 1196→**1199** all green.
- 2026-12-21 new subtitle document / host switch assessment (`docs/new-subtitle-document-assessment.md`, docs only):
  no "New subtitle document" entry exists (`_new_document` is dead code), documents have no host binding, and `_poll_host`
  only refreshes labels. After a host project/timeline switch, `take_timeline` / `open_document` / `do_publish` have no
  binding guard: new host audio is written into the old document and saved back into the old sidecar, and the audio cache
  shares `path or "untitled"`. Recommend: bind each document to `(host project path, active timeline)` (optional `host`
  block in the sidecar; single-timeline keeps `<project>.titlefx.json`, multi-timeline uses
  `<project>.<timeline>.titlefx.json`); add `File → New Subtitle Document…` (`Ctrl+Shift+N`) with a unified
  `_adopt_document` workspace reset; when live, bind and sync audio only (never auto take over titles); add a non-modal
  host-switch bar (Open existing / New / Later) plus sync/open/publish/save guards and a pure `projectbind.py` module
  (~+500 lines; publish/templates/snippets untouched).
- 2026-12-22 new subtitle document and host-switch implementation (`docs/new-subtitle-document-assessment.md §7`, P0+P1):
  added `projectbind.py` (binding normalization, single/multi-timeline sidecar naming/sanitizing/unique suffix,
  moved-directory sibling fallback, sibling candidate scan); optional `Document.host` block (omitted when empty,
  legacy documents load unbound); `timeline.Timeline.name / active_timeline`. File menu top now has
  "New Subtitle Document…" (`Ctrl+Shift+N`, listed in shortcut sheet, no toolbar button), with a unified
  `_adopt_document` resetting document/undo/selection/inline edit/preview/view while carrying preference whitelist;
  when live it binds the current host, syncs audio only and saves (never auto take over titles), and prompts
  open/copy/cancel if the timeline already has a document. `_poll_host` detects project/timeline switches after two
  consecutive polls and shows a non-modal bar (Open Existing / New Copy / Not Now); `take_timeline`,
  `sync_timeline`, `open_document` and `do_publish` guard binding mismatches and stale cuts, and
  `_audio_cache_path` keys by document/binding. Legacy unbound documents with multi-timeline hosts prompt to bind,
  save as timeline document or stay unbound. Publish/templates/snippets/plugin contracts untouched; new
  `test_projectbind / test_new_subtitle_document / test_host_switch_guards` (+46 assertions), self-tests
  1199→**1245** all green; `en.json` gains 39 new entries (original key order preserved, new keys appended).
- 2026-12-22 crash fix + P2 (document management and migration): fixed the crash when switching between two
  timelines that both have content — `Waveform.set_media` now resets `playhead_s / cursor_s` and normalizes duration
  on document/media swap, `_s_to_x` returns 0 for zero-duration/invalid values, and `paintEvent` only draws
  playhead/cursor lines inside the canvas and ends the painter in `finally` (a stale playhead at zero duration used to
  blow up into an astronomical coordinate → `libshiboken Overflow` → SIGSEGV). P2 adds File menu submenus
  "Recent Subtitle Documents / Subtitle Documents in This Project" (settings keeps the last 10, missing entries are
  greyed out, current project docs list sidecars with `●` for the active one), "Duplicate Current Subtitles as New
  Project…" (deep-copies content, clears publish/host state, binds current host and syncs audio only, or Save As when
  offline), and a "Migrate Current Document" banner button for project/timeline renames (conservative single-timeline
  or same-directory + old project file gone heuristic; rewrites binding and moves the sidecar filename on project
  rename). Added `test_p2_document_management` and extended `test_projectbind / test_waveform_view /
  test_new_subtitle_document`; self-tests 1245→**1264** all green (+19); `en.json` gains 20 more entries.
- Key entry points:
  - `timing/titlefx_timing/timeline.py`: `Timeline.single_file / offline`, `compat_problem`;
  - `timing/titlefx_timing/ui.py`: `TASK_ORDER / task_buttons / card_task_button`, `DARK_PAGE_QSS / DARK_CHROME_QSS / DARK_MENU_QSS`, `rail / inspector_panel / timeline_page`, `params_page` (hidden by default, shown with Document Settings), `begin_cue_run / _show_cue_list_compact / edit_current_text`, `cue_len_spin / _cue_len_changed / cue_start_spin / cue_end_spin / _meta_changed`, `zoom_to_selection`, `_assign_icon / _refresh_icons / _refresh_theme / _theme_changed / theme_box`, `_inspector_toggled / _hide_inspector_by_user / _inspector_auto / _cue_running`, `program_page / program_stack / _set_program_mode / _program_view_changed`, `publish_scope_box / _set_publish_scope / _publish_scope_all`, `context_label / _update_context_strip / _pending_bottom`, `review_tree / _refresh_conflict_tab / _review_section / _review_child / _review_focus`, `insert_type_menu / _fill_card_template_menu / card_fields_button`, `show_shortcuts / _fill_shortcuts / empty_hint / _sync_empty_hint`, `slot_aux_spin / slot_overlay_spin / slot_fullscreen_spin / _slot_changed / _reset_slot_defaults / _update_slot_summary`, `open_document_settings / act_document_settings`;
  - `timing/titlefx_timing/hostctx.py`: `parse` and its `unsaved` field;
  - `timing/titlefx_timing/theme.py`: `apply / ensure / resolve / qss / icon / adapt_icon`, `_ensure_icon_theme / _ensure_style`;
  - `timing/titlefx_timing/paths.py`: `config_dir / data_dir / cache_dir / ensure`;
  - `timing/titlefx_timing/kino.py`: `socket_path / socket_candidates / _PipeFile`;
  - `install/install.sh` (Linux) and `install/install.ps1 / install.cmd` (Windows);
  - `timing/titlefx_timing/timeline_sync.py`: `_update_summary` audio availability gate;
  - `timing/titlefx_timing/rundowndlg.py`: `FramesDialog`, `set_entry_time`, `RundownPanel.apply_time / edit_time / publish_segment / _context_menu`, `RundownDialog` (standalone window shell), `ConflictDialog.move_entry / change_lane / confirm_override / _reload`, `RundownPanel._apply_filter / _expanded_changed`;
  - `timing/titlefx_timing/publish.py`: `publish(..., segment=)`, `_resolve_segment`, `_Session.cue_selected / card_selected`;
  - `timing/titlefx_timing/rundown.py`: `preflight(..., segment_id=)`, `lane_slots / lane_pool_tracks / lane_track_plan`, `suppression_map`, and `published_map / segment_summary / lane_capacity`;
  - `timing/titlefx_timing/lanetimeline.py`: `LaneTimeline.selected / activated / seeked`, `refresh / set_playhead / set_selected / set_view / set_media_duration`, `set_emphasis`, `zoom_to / _item_at / _drag_mode / _can_trim / _paint_handles`;
  - `timing/titlefx_timing/ui.py`: `MainWindow.set_lens / set_workspace_mode`, `bottom_tabs / _show_bottom_tab / _refresh_conflict_tab / _select_bottom_tab / _place_bottom_panel / _set_bottom_visible`, `BottomDrawer / DrawerHandle`, `_bottom_limits / _bottom_drag_to / _bottom_drag_finished / _toggle_bottom_height`, `_wave_view_changed / _timeline_view_changed / _set_focus_mode`, `_build_rail / _set_inspector_visible / _set_palette_visible`, `_set_preview_pip_visible / _place_preview_pip / _reset_preview_pip / FloatingPreview`, `_timeline_inline_edit / _commit_inline_cue / _close_inline_edit / InlineCueEdit`, `_place_palette`, `tab_actions`, `_update_segment_spans`, `_timeline_selected / _timeline_activated`, and the `rundown.segment_issues` gate in `do_publish`;
  - `timing/tests/selftest.py::test_rundown_dialog / test_rundown_tab`.
- Suggested next steps:
  1. Manual UI re-check: click fix time / change lane / confirm cover in the rundown conflict panel, then publish and check host clips, track occupancy, and undo step count; this round already covered the main path with equivalent document actions plus real publishes;
  2. Optional: add ID/lane columns to the conflict panel and warn about segment overlaps on save (currently only publishing is blocked);
  3. U5 and the graphic lane slot settings are complete (shortcut sheet, empty-state hint, light visual consolidation, graphic lane slots); next: re-check the advanced card editor, unified creation and slot assignment on a real host, then add a command palette or conflict-panel ID/lane columns as needed.
- Note: do not trust this file for commit status; check `git status` and `git log` first.
