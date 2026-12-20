# KeyTitler 键幕 Cueing Desk

English | [简体中文](README.md)

The keyboard is the main input for cueing, the table is the editing surface, the waveform is the ruler, and Kinoklip is only the renderer. When cueing is done, press Publish once: a passage becomes **one** Title clip
(block mode), and the time points land exactly where you marked them.

## Graphic cards (lower third / news bar / end credits / announcement)

The main area is a single list ordered by time: subtitle cues and graphic cards are mixed together, and card rows start with "Card N".
The list is rendered by `ObjectTableModel` (`QAbstractTableModel`) + `QTableView` from `objecttable.py`;
display, color, and editable columns all live in the model, and the UI only handles selection, the context menu, and restoring the selection.
Above the list, "View" switches between "All / Subtitles / Graphic cards"; it only filters the display and does not change the publish scope;
in the lower part of the waveform an orange band marks card ranges — click the band to select that card. See `docs/main-ui-review.md` for the detailed evaluation.
The toolbar's "Cueing / Graphic" entries are task modes: cueing mode publishes subtitles (including lower thirds / fixed text), graphic mode publishes only cards;
"Publish → Publish all" can still publish both kinds at once. The left inspector switches with the selected object:
with a card selected you can directly change the template, start/end, track, bound cue text, transitions, and fields; for paging/advanced items open "Paging/Advanced fields…".
A graphic card is a timed object independent of cue text:

- **New card** defaults to the cueing desk's current playhead as its start (3 s, editable); choose a template and fill in the fields; lower third, news headline bar,
  end-credit roll, and announcement paging all have built-in templates (`io.github.monstorix.keytitler/templates/cards/`);
- **New at current frame**: `Subtitles → New cue at current frame / New graphic card at current frame…`, or the graphic-card toolbar's "Current-frame card";
  in the card dialog you can use "View start frame" (`frame.view`, read-only) to confirm the picture, or "Use current playhead" to reset the start while keeping the duration;
- A paging card has one page per row in the field table, transitions between pages are added automatically, and page numbers are generated automatically;
- Graphic cards are included automatically at publish time, go on their own video track, and do not occupy the subtitle track; a broken card only goes into the report and does not affect subtitles.
- Clips published by this tool carry the `titlefx:` name. If the project contains subtitles/cards whose names carry `titlefx:` but which the current document
  does not record (for example, you switched desks or lost the document), the list shows them as read-only "external" rows;
  right-click or double-click to **take them over as subtitles/graphic cards**.
- **Batch takeover**: `File → Take over from timeline…` scans all unrecorded titles on V2 and above (including plain Titles you
  just created in Kinoklip with a Titles preset), and takes the checked ones over as subtitles/graphic cards in one go;
  start and end times are read back directly from the host clips. A single Title without keyframes is treated as "one cue for the whole clip".
- Takeover deletes the original clips on the host and **cannot be undone**; the next publish redraws according to the current template.

## Cue against the rough cut, not the source files

What the editor receives is the **rough cut** delivered by the reporter, with dialogue and sync sound already cut on the timeline. So the desk does not listen to source files; instead:

- When you click **Get timeline audio…**, it uses read-only commands (`project.info` / `track.list` / `clip.list` / `media.list`)
  to read each audio segment's position on the timeline, source in-point, volume, and fades, and assembles them into one temporary audio track with ffmpeg;
- The waveform, playback, and marking all work against **this rough cut**; time is timeline frames, and publishing needs no repositioning;
- **Not a single line of the project is modified.** (Kinoklip's `track.bounce` would add an audio track + a clip to the project, and there is no delete-track command,
  so it is not used.)

Source-file mode (Open file…) remains for offline scenarios: mark against the material first, then export SRT.

## Running it

```sh
cd KeyTitler/timing    # if you unzipped keytitler-timing.zip, this is cd timing
python3 -m titlefx_timing
```

On Windows do not type commands by hand: unzip and double-click `install\install.cmd`; it creates the virtual
environment, installs the dependencies and adds a "KeyTitler 键幕" Start menu entry (see "Installing as a desktop app"
in the parent `README.md`).

Dependencies: Python 3.10+, PySide6, numpy, FFmpeg (`ffmpeg` / `ffprobe` / `ffplay` on PATH).
Getting timeline audio and publishing both require a Kinoklip window to be open, with **Local Control** enabled in Preferences > System.

## First use

1. **Open the rough cut in Kinoklip** (dialogue already cut in), enable Local Control, and leave the window open.
2. In the desk click **Get timeline audio…**. The toolbar shows "Connected · Kinoklip version · project · fps", and the status bar reports "N audio segments / M seconds".
   If the project frame rate differs from the document's, it asks whether to rescale the cues already marked.
   A **still-frame preview** also appears above the panel: on pause / waveform click / cue change it grabs one frame with `frame.view` (the toolbar's "Preview" can turn this off).
3. **Save**: after getting timeline audio the document is saved automatically as `<project name>.titlefx.json` (next to the project); afterwards just press Ctrl+S whenever.
4. **Paste the script in** (optional): copy the whole script (one line per cue), select the first cue in the table, and press **Ctrl+Shift+V**:
   it fills row by row starting from the current row; extra lines become new **un-cued** cues (duration 0, skipped automatically at publish).
5. **Space** plays; at each cue boundary press **Enter** (step): the previous cue ends here, the next starts here.
   When there is a pause/music between cues, first press **Shift+Enter** to close the cue with a hold, play to the next cue's start of speech and press **Enter**; after the last cue, Enter does not
   create an empty cue automatically — press **Ctrl+N** when you need a new one.
6. Text is edited directly in the last column of the table; `⏎` denotes a line break.
7. When the waveform is too dense, zoom with the **wheel** (Shift+wheel pans, double-click returns to the overview); the left and right edges of a subtitle bar can be dragged to set in/out points.
8. **Publish to Kinoklip**: one Title clip per passage, landing on the frame where you marked.

If the whole subtitle needs to shift later (e.g. the opening is 10 frames longer), just change "Global offset" and publish again.

## Keys

| Key | Action |
|---|---|
| Space | Play / pause (starts from the current cursor position) |
| Enter | **Step**: at the playback position, close the previous cue and open the next one (one key per cue; the previous cue ends early by "hold between cues"; no automatic new cue after the last one) |
| Shift+Enter | **Close cue with hold**: ends the current cue only, creates no new one; press Enter when playback reaches the next cue's start of speech |
| Wheel | Waveform zoom (centered on the mouse); Shift+wheel pans; double-click the waveform to return to the overview |
| Drag subtitle bar edge | Dragging within 6 px of a subtitle bar's left/right edge changes the in/out point, snapping to speech onsets and adjacent cue boundaries |
| Ctrl+N | Create a cue at the current frame (does not interrupt playback) |
| I / O | Explicitly set in-point / out-point |
| R | Re-mark the current cue (in-point = current position, length = default) |
| ← / → | Shift the current cue by ±1 frame; Shift+←/→ ±1 second |
| Delete | Delete the current cue |
| Ctrl+Z / Ctrl+Shift+Z (or Ctrl+Y) | Undo / redo (marking, editing, re-segmentation, short-cue cleanup, and snapping are all undoable, up to 50 steps) |
| Ctrl+Shift+V | Paste script: a **manuscript** with 【】 is parsed automatically into body/sync sound, otherwise it is filled line by line |
| Alt+← / Alt+→ | Jump to the previous / next **sync sound** cue (whole body paragraphs can be skipped) |
| Click a cue in the table | Seek to that cue's in-point (does not interrupt playback), and the preview follows with a picture |
| P | Play this cue: from 0.3 s before the in-point to 0.2 s after the out-point (cue-by-cue inspection) |
| Shift+P | Same, with a 2-second pre-roll (to hear the cue start accurately) |
| Ctrl+J | Merge with the next cue (text joined with a line break, end taken as the later one) |
| Ctrl+Shift+D / Ctrl+Alt+D | Re-segment (this cue / all), splitting by "characters per cue" |
| Ctrl+Shift+T | **Clean up short cues**: merge cues shorter than 6 characters back into their neighbors; if they do not fit, merge and split evenly |
| Ctrl+Shift+K / Ctrl+Alt+K | Snap this cue / snap all (in-point snapped to the start of a speech segment) |
| Typing in the table | Only the text, in-point, and out-point columns are editable; the rest are results |
| Ctrl+S / Ctrl+P / Ctrl+E | Save / publish / export SRT |
| Ctrl+K | **Frame check**: measure how much the whole batch is early/late and which cues are relatively off (read-only, changes no settings) |
| Ctrl+Alt+P | **Rebuild from host style**: keep clips and the base layer, redo only the text copies (use after changing font/position) |
| Ctrl+Shift+B | Show / hide the bottom panel (objects list and publish page); with it hidden, Enter reminds you of this key in the status bar |
| Ctrl+Shift+I | Show / hide the inspector (once closed with × or Esc, selection and Enter no longer pop it back) |
| Ctrl+Shift+F | **Focus**: hides the inspector; during a continuous cue run it keeps the Objects list so progress stays visible |

Clicking the waveform = seek (and pause). When the human ear is generally early/late, adjust the **delay calibration** (milliseconds) in the lower right.

Lower-right parameters: **Global offset** (shift the whole batch) / **Follow block** / **Cues per block** (≤20) / **Hold between cues** (default 2) / **Characters per cue** (default 18) / **Per-cue lanes** / **Delay calibration**.
Snapping parameters (`snap_lead` / `snap_window_ms`) and QC thresholds (`qc_cps` etc.) live in the document JSON.
**Right-click** on the table: play this cue / re-segment / merge with next / delete.

## Preview and diagnostics

- **Preview panel**: grabs one frame on pause, waveform click, or cue change (640 px wide, `frame.view`). It does not grab during playback, to avoid queueing publish commands.
  The toolbar's "Preview" can turn it off.
- **Thin green dashed lines on the waveform**: speech-segment onsets (the basis for the frame check and snapping). Only when you can see them do you know where you can snap to.
- **Diagnostic tools** (cannot connect / no sound / want to confirm the picture):

```sh
python3 tools/probe.py            # handshake + version + project info + grab one frame into the cache directory
python3 tools/probe.py --mix      # also assemble the rough cut into titlefx-probe-cut.wav, report segment count/duration
python3 tools/probe.py --onsets   # also add the number of onsets and the first few positions (the basis for the frame check)
```

Cache directory: `~/.cache/titlefx` on Linux, `%LOCALAPPDATA%\titlefx\cache` on Windows.

### Frame check (Ctrl+K)

It uses the assembled rough-cut audio track to find **onsets** (where speech/breathing starts), finds the nearest onset for each cue's in-point, and computes the deviation distribution.
The report appears in a dialog and is also written to `check.txt` in the cache directory:

```
Frame check: 7 cues, 25 speech-segment onsets found
In-point matched 7/7 cues: the whole batch leads speech onsets by 10.0 frames (+200 ms), relative spread 3.4 frames
No relatively deviating cues: the rhythm of this batch is consistent.
Note: a consistent lead/lag across the batch is common with the habit of "subtitle before speech"; the check changes no settings.
```

- **Read-only**: it changes neither the project nor the document, and it does **not touch delay calibration** (that only affects future marking and would misalign cues already marked).
- It matches **speech-segment onsets** (the start of speech), not arbitrary energy rises; a pause of ≥120 ms between cues counts as a new segment.
- Below a 70% match rate it says outright "this material is not suitable for automatic checking" (continuous speech without pauses, or too much noise floor) and gives no numbers.
- Out-points are for reference only: speech does not necessarily stop right at the end of a cue.

### Manuscript import (Ctrl+Shift+V, auto-detected with 【】)

Reporters hand over **un-cued** manuscripts; both forms are recognized:

```
【正文】今天，领导召开了 XX 会议……，XXX 参加了会议。
【同期声 XXXX 公司经理：我们打算扩建，这样就可以增收。将来还会扩大。】
```

- Square brackets containing "同期声 / 采访 / 同期 / 访谈" → **sync sound**; everything else (body, lead, subtitles…) → **body**;
- **Live sound** (containing "现场声 / 现场音 / 环境声") is classified separately as **live sound**: it often carries a little sync sound;
  a "name/title:" occurrence inside a segment **splits it by person** (multi-person dialogue each gets its speaker marked); with no name it is not forced:
  `【现场声 村民甲：…。某村村民 乙：…。】` → 2 speakers;
  `【现场声 鞭炮声响起。】` → speaker left empty. The decision relies on "contains a title word, or 2–4 Han characters";
- **Name recurrence is recognized too**: names that appeared in live sound are remembered; if they reappear later in sync sound ("village name + name",
  or name/title in reverse order) they are treated as the same person, and **the name is not left in the dialogue**;
- "name/title:" is taken as the **speaker** (only in sync sound/live sound) and **does not go into the subtitles**, appearing only as a hint in the "Type" column;
- Sentences are split on `。！？!?` (ellipsis does not split); both kinds produce cues with duration 0 (un-cued);
- **Long-sentence splitting**: sentences longer than `cue_max_chars` (default **18 characters**) use **dynamic programming** for break points, with the priority
  "after a clause marker > before a conjunction > at a word start > hard cut", while equalizing the lengths — so you do not get trailing fragments like "18 chars + 值,";
  besides the whole sentence, every piece has at least `MIN_TAIL` (6) characters; numbers/English are not split, punctuation is not placed at line start; joining the pieces back gives the original text;
- **Word segmentation**: if `jieba` is installed, word starts are used as candidates (words are not split); if not, it degrades automatically to prohibition rules + balancing (still usable).
  Arch/CachyOS: `sudo pacman -S python-jieba`; other systems: `pip install --user jieba`;
- **Strip punctuation (on screen)**: the toolbar's "Strip punctuation" is on by default — **the document keeps punctuation** (useful for reading structure while cueing),
  and it is removed when publishing to Kinoklip (broadcast habit); SRT export still has punctuation. Decimals and year ranges (`3.5`, `2019-2024`) are not removed by mistake;
- With an empty table it replaces everything, otherwise it appends at the end; the import can be undone with Ctrl+Z;
- While cueing, `Alt+→` jumps straight to the next sync-sound cue: whole body paragraphs are skipped, and **cues without time are skipped automatically at publish**.
- **After changing text you can re-segment**: select cues and press `Ctrl+Shift+D` (or `Ctrl+Alt+D` for all). Cues that already have time get their spans split
  **in proportion to character count**, keeping the head and tail; cues without time stay un-cued after re-segmentation. The first piece inherits the original clip id,
  so after re-segmenting an already-published cue, the next publish can delete the old clip/old block cleanly without leaving orphans.
- The first paste does not stall: a background thread has already warmed up the jieba dictionary at startup.

### Clean up short cues (Ctrl+Shift+T, or the context menu)

After segmentation or re-segmentation there may still be orphan cues of two or three characters (like "好。" "不是。" at the end of a cue). One press cleans up:

- Cues shorter than **6 characters** are first **merged back into the previous cue** (not exceeding the limit + 2 characters); when merging, a final period is downgraded to a comma:
  `……生产线，` + `好。` → `……生产线，好。` (undoable in one step);
- If merging would make it too long, **merge and split evenly** ("18 chars + 好呀。" → 11/10), with neither piece shorter than 6 characters;
- If there is no solution it is skipped, never forced; **total duration is unchanged** and segments stay contiguous;
- Merged-away old clips are recorded in the document's `retired` and **deleted first at the next publish**, so no orphans are left on the timeline;
- If short cues appear during manuscript import, the status bar points them out directly.

### Snapping (Ctrl+Shift+K / Ctrl+Alt+K)

Snaps the in-point to a **speech-segment onset**, then adds a `snap_lead` frame lead (default 2 frames, preserving the habit of "subtitle before speech").

- Only the in-point moves; the end shifts with it and **the duration is unchanged**;
- It only searches within ±`snap_window_ms` (default 200 ms) and skips beyond that — it will not snap to the neighbor's characters;
- Already-published cues are snapped too, and the report states that "the next publish will rebuild the blocks they are in";
- Undoable with Ctrl+Z.

Reference data: in one measurement the whole batch had a spread of 2.6 frames (about 52 ms at 50 fps); after snapping it is "onset + fixed lead", with zero spread.

### Inline QC (table coloring)

- The **CPS column** above `qc_cps` (default 9 chars/second, Chinese standard) → dark red background;
- The **text column** above a single line's `qc_line_chars` (20 characters) or above `qc_max_lines` (2 lines) → ochre background.

The three thresholds live in the document JSON (`qc_cps` / `qc_line_chars` / `qc_max_lines`) and can be changed per project.

## Two publish modes

| Mode | Result | Suits |
|---|---|---|
| **Block** (default) | Every ≤20 cues = **one** Title clip, each cue is a text layer, and `layerOpacity` switches at cue boundaries with hold keyframes | The "drag one subtitle bar" workflow; one clip per passage |
| Per-cue | One Title clip per cue (with style, motion, effects), overlapping cues are automatically split onto different video tracks | When you need to hand-tune each one, or add effects to individual cues |

- ≤20 cues per block is an **empirical constraint**: Kinoklip's Title texture cache holds 24 states, and a block that is too large re-rasterizes every frame.
- In block mode cue boundaries are **hard cuts** (subtitles should be hard cuts anyway); for fades, switch to "Per-cue" mode.
- **In-place updates** (P1): in block mode, a text-only change refreshes that text layer alone; only when the structure (timing/cue count/style) changes is **that block** rebuilt.
  In per-cue mode, a text change refreshes that cue's title, a timing change moves or trims the clip, and only a style or motion change rebuilds the cue.
  Benefit: effects, layers, and keyframes you added by hand in Kinoklip survive a one-character edit; the undo steps also drop from "delete + create + keyframes" to 1–3.
- **Automatic multi-block splitting**: when there are more cues than "Cues per block" (≤20) it splits into several blocks automatically, and the report states how many blocks; the status bar reports block progress during publish.
- **Block markers do not pile up**: each publish first deletes its own previous "Subtitle block N" markers and then recreates them, so repeated publishes do not accumulate a string of them.
- Both modes **only touch clips they have recorded**: other Titles on the timeline are neither deleted nor modified.
- Before publishing it checks the target range: if someone else's clip is already on the track it **refuses to publish** (reported as a track conflict) — better not to publish than to overwrite material.
- A block gets a clip name ("Subtitle block 1"…), and its base layer is hidden and only used as a placeholder.

## After publishing

- **Block start markers** (toolbar, on by default): each block leaves a marker "Subtitle block N" on the timeline, so cue boundaries are also visible on the timeline.
- **Follow block**: after dragging a block in Kinoklip, click this to set "Global offset" to the block's current position — otherwise the next publish moves the block back.
- **Save after publish** (toolbar, off by default): saves the project after a successful publish, so the subtitles do not just sit in memory.
- **Multiple timelines**: if the project has more than one timeline it warns — both reading and publishing target only the currently active one.

## Interface

The window has three columns: **left (current cue properties) / middle (cue table) / right (still-frame preview + waveform)**. They can be dragged, all three have minimum widths,
and none can be squeezed away. When no waveform is loaded, the right column says outright "Waveform not loaded: get timeline audio or open a file first".

- **Left "Current cue" panel**: type / speaker / style / motion + timing and metrics (characters · chars per second · lines);
  editing here is editing the current cue, undoable with Ctrl+Z.
- The table shows only **Index / In / Out / Text** by default; type, duration, character count, and CPS are hidden by default (**right-click the header** to check them; the choice is stored in the document).
- CPS is expressed with **color**: dark red in the text column = too fast, ochre = line length/line count over limit; hover to see "characters · chars per second · lines".
- The toolbar is grouped by the new workflow: **Input** (**Sync from timeline** / Pull manuscript) → **Task** (Cueing / Graphic) →
  **Current context** (cueing: a "Subtitle template" menu; graphic: a "New card" button) →
  **Publish** (the "Publish subtitles (N)" / "Publish graphic cards (N)" entries) → **More** (subtitle-only tools, hidden in graphic mode).
  "Sync from timeline" pre-reads audio segments and V2+ title candidates in one pass; by default it syncs only sound, and taking over titles requires an explicit check.
  The dropdown keeps "Sync sound only / Take over titles only" for experienced users to go straight there.
  Publish is always on the right; "Publish all" stays in the publish menu to avoid accidental publishing.
- **The menu bar** handles categories: File (open/save/quit), Edit (undo/merge/re-segment/clean up/paste script),
  View (preview picture / block start markers / all columns / reconnect), Subtitles (subtitle style…/rebuild from host style/check/snap),
  Publish (publish/export/strip punctuation/save after publish), Help (about). Shortcuts are visible in the menus.
- **Connection status** is at the bottom right of the status bar: `● Connected · version · project · fps`; **click it to reconnect**; it no longer occupies the toolbar.
- Preview / block start markers / strip punctuation / save after publish are **settings** that have moved from the toolbar into the menus (checkable).
- Tool icons and the play button at the bottom left use the **system icon theme** (KDE/Breeze, Mint, etc.); names missing from the theme fall back to text automatically instead of showing an empty icon.
- Table context menu: undo / redo / play this cue / re-segment / clean up / merge / delete.

**Buttons and menus**: the toolbar keeps only high-frequency items (read on the left, publish on the right), the rest are in the menu bar; **connection status** is at the bottom right of the status bar, and one click reconnects.

## Data and rules (maintainability)

```
timing/data/languages/zh-Hans.json   segmentation/punctuation/prohibitions/conjunctions/character limit + labels/title words/speakers (Chinese, split by character)
timing/data/languages/en.json        English example (split by word) + English word list
io.github.monstorix.keytitler/styles/       three built-in styles (broadcast control / variety / film)
io.github.monstorix.keytitler/templates/    built-in templates (newsbar…)
~/.local/share/titlefx/templates/  user templates produced by "Save as template"
~/.local/share/titlefx/data/       local rule overrides (same-key wins, not committed to the repo)
```

On Windows those two are `%LOCALAPPDATA%\titlefx\templates` and `%LOCALAPPDATA%\titlefx\data` (config lives in
`%APPDATA%\titlefx`); `TITLEFX_DATA_DIR` / `TITLEFX_CONFIG_DIR` / `TITLEFX_CACHE_DIR` move them anywhere.

- The code contains only algorithms; **one config per language**: the `segmentation`
  and `manuscript` sections in `data/languages/<language>.json`; user overrides go in `<user data dir>/data/languages/<language>.json` (recursive merge);
- Adding/changing a language: copy a JSON file and rename it (`mode: chars` splits by character, `mode: words` by word);
  after switching in "Subtitles → Language" it is written to `doc.language` and takes effect at publish;
- **Line-start prohibitions**: characters in `no_line_start` (的/地/得/和/但/被/把/很/最…) are never placed at the start of a line,
  following the line-start/line-end prohibition rules in W3C "Requirements for Chinese Text Layout" and subtitle conventions; add or remove them by editing the JSON;
- Overrides are **recursively merged**: write only the keys you want to change (e.g. `{"cue":{"max_chars":12}}`), the rest keep their defaults;
- Source comments state only the rule itself; concrete cases live only in `tests/selftest.py`, not scattered through the code.

## Styles and subtitle bars

In block mode, **the base layer (layer 1) is the single source of style**: it is created with the style and then hidden;
every cue is a **copy** of it (a new layer inherits the style, replaces the text, and is explicitly made visible). Therefore:

- To change the font size/color/position/outline/shadow of the whole passage: select the block clip in Kinoklip and change the Title group (layer 1) in the Inspector,
  then press "Publish" in the desk — all cues follow;
- To change only one cue: select the layer corresponding to that cue on the Title page (shown by its first line of text) and change only it;
- The default style for the first publish comes from `styles/*.json`.

**Plate (subtitle bar background)**: add `plate` to the style and a shape layer (`builtin.title_shape`) is laid down at publish:

```json
"plate": {
  "enabled": true, "shape": "rect", "width": 1240, "height": 168,
  "radius": 28, "posX": 0.5, "posY": 0.86,
  "fill": "#10131a", "fillOpacity": 58, "outlineWidth": 0
}
```

Width/height/radius are pixels (relative to the project resolution), position is a canvas ratio (**Y is measured from the bottom of the frame**, consistent with Kinoklip).
The plate sits below the text layer and above the hidden base layer, and does not interfere with the layout of each cue.

**News-style fixed bar**: fixed width/height that does not change with cue length; write `"animation": "fade"` in `plate`
(`slide_up` / `slide_x` also work) and it performs its entrance at the **whole block's** head and tail, while the bar stays still between cues — exactly how news looks.
The bar is a layer shared within the block, so keyframes are computed per block, not per cue.

**Variety-style "one bar per cue"** (the plate appearing/disappearing with each cue) is **not implemented** and is on the backlog: it would double the layer count
and force the block cue limit down to 10; it will be done when there is a real variety requirement.

**Self-healing at publish** (each publish starts by reconciling the host; the menu can also check manually):

| Situation in the host | Handling at publish |
|---|---|
| A block/per-cue clip was deleted | The corresponding cues in the document go back to "unpublished" and are rebuilt this time (the number of cues is reported) |
| The base layer was deleted | Incremental update is impossible; fall back to rebuilding the whole block |
| A cue's copy (layer) was deleted | Refresh in place: do not delete the clip, just redo the copy |
| The plate was pushed above the text | Push it back to the bottom automatically |
| A lower third was deleted | Filter out the old id and regenerate |

So there are no more `no clip` errors, and no commands are sent to layers that do not exist.
When a block has been deleted you cannot rebuild "from host style" (there is no reference left in the host), only from the style file; the status bar says so.

**Two buttons, two "sources of truth"**:

- **"Publish" (Ctrl+P) = the style file is the source of truth**. If the content of `styles/*.json` changes (even with the same id),
  the block is deleted wholesale and rebuilt: the base layer is rewritten from the file style and the copies are recreated. The cost is that drag positions and manual base-layer edits
  in the host are lost (time returns to the document frames).

**Switching document style / switching mode** (the two dropdowns at the top): both "take effect at the next publish".

- **Switch style**: new cues do not hard-code a style and all "follow the document", so publishing right after switching restyles everything;
  if the two styles have different effect stacks the whole block is rebuilt (time returns to document frames). Cues in old documents that hard-coded the old style automatically return to "follow the document".
- **Switch mode** (block ↔ per-cue): at publish the previous clips (block or per-cue) are deleted wholesale first, then rebuilt in the new mode,
  so there is never a state where "the old block remains and the new clips were not created".
- **"Rebuild from host style" (Ctrl+Alt+P) = the host is the source of truth**. Clips, base layer, and plate are **all kept**;
  only the text copies are deleted and redone from the current base layer. So after changing font/color/position in Kinoklip (or changing the plate layer),
  pressing it takes effect, with timing, drags, and other manual edits unaffected.
- When neither is needed, do not press them: text/timing changes still go incrementally (no rebuild).
- Old documents are rebuilt once on their first publish (no fingerprint was recorded before), after which the fingerprint decides.
- Per-cue mode: one clip per cue, the style is on the clip, there is no "copy" to rebuild, and this button is not needed.

**Style check** (Kinoklip 1.16.1 and later): `title.layer_list --params` reads the effective font, size, color, position,
outline, shadow, and background. The desk's "Check host" compares text-layer styles against the current template:
text/timing differences can be taken from the document or the host; style differences are read-only and have a separate
"Fix host style from document" action (layers with animation keyframes are skipped).
This is still not "push layer 1's style to all other layers": copying styles in bulk needs `clip.duplicate` (on the backlog),
so copies are still recreated from the base layer at publish.

**Host context**

When connected in live mode, the status bar refreshes the host playhead and selection count once a second
(read-only `session.info`; nothing is written). The Subtitle menu has two explicit actions:

- **Locate the title selected in the host**: selects the list row only; it does not move the host playhead.
- **New subtitle cue at the host playhead**: starts a cue at the host playhead and inserts it in time order.

The actions are disabled outside live mode or while disconnected; three consecutive poll failures stop the timer
without disturbing publish.

## Subtitle styles (dialog) and templates

**The main interface** is the main entry point for switching templates:

- The toolbar's "Style" dropdown shows the **template name** (not the id); selecting one switches; the two icon buttons on its right are
  **Edit current template** (canvas) and **Template library**;
- The top of the "Subtitles" menu has a fixed line **Current template: name (built-in/user)**, followed by "Edit current template…" and "Template library…";
  the current-template line is a read-only display, and switching still goes through the dropdown or the template library, so the two entry points do not fight.

The brush button on the toolbar or the menu item "Edit current template…" opens the template editor (**two columns: properties | canvas**):

- **Output clip**: a dropdown in the top right (subtitle / lower third / newly added fixed text…) plus
  "＋", "Duplicate", "Delete"; one clip = one thing that will be published to the timeline. **The left column's list has been removed**,
  because the canvas directly carries position, dragging, and binding; adding/removing/applying templates goes through "Subtitles → Template library…";
- **The canvas is the main editor**: click and drag layers directly on the 16:9 frame; a selected element is drawn with a blue box + 8 handles
  (grab radius 7 px; handle order matches Kinoklip's Transform widget);
- **Tools**: select / text / rectangle / rounded rectangle / ellipse: text lands where you click, shapes are **dragged out into a box** on empty space;
- **Dragging** writes back to the element's own `dx/dy` (relative to its anchor), so when you drag text the plate follows automatically because of `to: sub`;
- **Arrow keys nudge** by 1 px, Shift by 10 px; **snapping** to the center / another element's center within ±0.4%;
- **Shapes**: drag the 8 handles to change width/height (opposite corner fixed, minimum 2%); **double-click text** to edit its content in place;
- The right side of the toolbar toggles **guides** (center cross + safe area);
- **Ctrl+Z / Ctrl+Y** inside the canvas undo/redo (up to 40 steps); deleting the last text layer is still blocked;
- The field table in the right column remains for precise parameter tuning, synchronized both ways with the canvas.

- **Canvas toolbar**: tools, undo/redo, guides, and the **align menu** (left/center/right, top/middle/bottom, center on frame);
- **Property column = selected clip/element**: from top to bottom, ① the clip row (name/binding/fixed text/duplicate/plate, compact in two columns),
  ② "Choose plate media…" with an icon and a "Node composition" dropdown (compositions in the media pool),
  ③ collapsible "Group position", "Motion", "Selected element properties",
  ④ **procedural plate** (type solid/linear/radial/four-color + color + angle/length/radius + keyframe table),
  ⑤ **effects** (one per line: effect id / `k=v;…` / `param@frame=value;…`),
  ⑥ the **pinned bottom** "Layers" list (text/shape/delete/move up/move down, with icons) — no longer pushed away by long forms;
- **Icons**: prefer the desktop theme (`QIcon.fromTheme`), fall back to Qt standard icons when missing, and do not create extra images;
- **The preview is the canvas**: the current output's layers are shown together, and the plate is always below the text (matching the publish layer order);
- **Constraint**: a clip must keep at least one text layer (publishing binds subtitles through it); deleting the last one is blocked with a message;
- **Saving**: value-only changes → write a sparse override (so switching style files can still follow); adding/removing layers, changing order, or renaming →
  the whole template is written as `{"template": …}` (the final form of this document), and the status bar says so.

Press "Apply" when done:

- It is written into the document's `style_override` (subtitles) and `nameplate_override` (lower third) — plugin style files are not touched,
  and no host cooperation is needed; the lower-third switch is written into `doc.nameplate`.
- At publish it is sent with the base layer: a new block creates a title from the base layer; **existing blocks are refreshed in place** (the base layer is rewritten and the copies redone),
  with neither timing nor dragging touched;
- "Restore defaults" clears the override; "Save as template…" in the editor and "Subtitles → Template library…" can both save the result as a user template.

## Template library

"Subtitles → Template library / Title designer…": the **unified entry point** for subtitle styles and graphic card templates;
both types edit in the same "Title designer", and thumbnails are rendered by the same drawing code.

- Top filters "All/Subtitles/Graphic cards/Lower thirds", plus filtering by asset "Procedural templates / Composition references"; entries carry usage/asset badges;
- Subtitle templates: double-click/"Apply" = switch the current document style; graphic card templates: double-click/"New card" = create a card from that template;
  lower-third templates: double-click/"Preview…" = read-only canvas showing an example, apply after confirming; "Apply lower third" = write straight into the current document and clear the old override;
- "Change usage…": copies the template and rewrites `usage/copies/bind/track`, converting between subtitles/graphic cards/lower thirds without touching the original file;
- **Edit…**: opens the template itself (does not apply it to the document); built-in templates can be edited directly too, saved as a user override with the same name
  (deleting it reverts to the built-in). Graphic card user templates show "Card metadata" (mode/characters per line/page transition),
  where you can change the visuals; the host Inspector is only a preview;
- The graphic card edit dialog also has "Edit template…", which enters the title designer too;
- **Preview…** (lower thirds): a read-only canvas shows the example "张三 · 记者" at 16:9; apply after confirming;
- **New…**: one entry point to choose a source — built-in default, copy the current template, or derive a graphic card from the current subtitle
  (inheriting the layout, elements, colors, plate, and effects), then enter the designer;
- **Rename/delete** (user templates only), **export/import JSON**;
- Built-in templates can be edited directly (saved as a user override; deleting it reverts to the built-in); user templates live in `~/.local/share/titlefx/templates`
  (subtitles in the root directory, graphic cards in the `cards/` subdirectory, so plugin styles are not polluted).

### Template JSON: element array + relative positioning (v2)

```json
{
  "id": "newsbar", "version": 2, "name": "播控·底板条", "template": true,
  "layout": { "x": 0.5, "y": 0.87 },
  "elements": [
    { "id": "sub", "kind": "text", "role": "subtitle", "to": "group",
      "size": 50, "color": "#ffffff", "align": "center", "anchor": "center" },
    { "id": "plate", "kind": "shape", "role": "plate", "to": "sub", "dy": 0,
      "enabled": true, "shape": "rounded", "w": 1500, "h": 150, "radius": 18,
      "fill": "#10131a", "fillOpacity": 62, "animation": "fade" }
  ],
  "clips": [
    { "id": "subtitle", "name": "字幕", "role": "subtitle",
      "elements": ["sub", "plate"],
      "bind": "cue.text", "copies": "per_block", "track": "auto", "plate_track": "auto" }
  ],
  "animation": "fade", "effects": []
}
```

- Each **element** is one Kinoklip layer, and the fields are flat (directly corresponding to command parameters);
- **Clips** describe "how many things to publish": `bind` (where the text comes from), `copies` (per cue/whole block/merge by person),
  `track` (track), `plate_track` (plate track), `when` (under what condition it is generated), and `elements` are its layers (order = bottom→top);
- **Tracks**: `track` takes `auto` / `above` (both by role) or a concrete track name `V3` (which must already exist); `plate_track`
  only takes effect when the clip has an animated/composition plate, and filling `V2` lets several clips share one plate track. A missing explicit track is refused before publishing,
  never after deleting the old clips; when the subtitle track is locked, a plate left as `auto` prompts "a plate track must be specified" rather than stealing a track.
- `to` can be `frame` / `group` / another element id, and `dx/dy` are relative offsets;
  **they are resolved into absolute coordinates before publishing**, so the plate follows the subtitle — to change position you only change one `layout` value;
- Element array order = layers from bottom to top; layers with `role: "plate"` are automatically pushed to the bottom;
- Subtitle copies are copied from the "first text element" (a host limitation); multi-line text uses `\n`.

Lookup order: plugin `styles/` → plugin `templates/` → `~/.local/share/titlefx/templates/` (for the same name, the first found wins).
The plugin ships one example, `templates/newsbar.json`; copy it and change it into your own.

### Field table (`data/fields.json`)

```json
"kinds": {
  "text":  [ {"key":"size","label":"字号","type":"int","min":8,"max":300},
             {"key":"color","label":"颜色","type":"color"} … ],
  "shape": [ {"key":"w","label":"宽","type":"int"},
             {"key":"dy","label":"相对 Y","type":"float","step":0.005,"decimals":3} … ]
},
"layout":  [ x, y ],
"extras":  { "nameplate": [ lead_frames, lag_frames, merge_gap_frames ] },
"animation": { "type": "animation" }
```

- Supported `type`s: `int` / `float` / `color` / `font` / `bool` / `combo` / `animation` (the last one automatically lists the names in `data/animations/`);
- Adding a property = adding one line to the corresponding `kind`; a new element type = giving it a `kind` and writing a field group;
- Users can override `~/.local/share/titlefx/data/fields.json` with the same name.

**Why this counts as a "template system"**: templates are pure data; the desk parses and sends them. No host template API is needed up front.
If the host later gains more complex template capabilities (background plate animation, people-bar presets, etc.), the same JSON can be mapped again.

### Animation entrance (`animation` in templates)

Write `"animation": "fade"` in a style/template (`slide_up` / `pop` also work, or a dictionary directly), and keyframes are sent per layer at publish:

| Name | Effect |
|---|---|
| `fade` | opacity goes 0 → 100 six frames before the cue start (easeOut), fades out 4 frames before the cue end |
| `slide_up` | same as above + `textPosY` rises back from -0.06 to its original position (slide up) |
| `pop` | same as above + font size grows back from 12 px smaller to the original value (a pop) |

- Animations are defined in `timing/data/animations/*.json` (`in_frames` / `in_interp` / `in_shift_y` / `in_scale` / `out_*`),
  can be created by yourself, and overridden by the same name in the user directory;
- **Without `animation` the output is key-for-key identical to the old version** (all hold hard cuts), so nothing changes on upgrade;
- The first cue, which starts at the block head and has no lead space, degrades to a hard cut automatically.

## Lower thirds (sync sound / live sound)

Check **Sync-sound lower thirds** in the publish menu, and the next publish generates name bars for cues that have a speaker:

- **Position**: by default one track **above the subtitle track** (if there is none, `V3`… is created automatically); the subtitle track is remembered at the first publish and does not drift onto a picture track later;
  you can also fill `V4` in the "Track" field of "Subtitle style → Lower third", or fill `above` to stay automatic; to share a plate, fill `V2` in "Plate track";
- **Content**: `cue.speaker` goes on screen as-is (e.g. "某村村民 李四"), and **the code no longer forces line breaks**;
  to put name/title on separate lines, add two text layers in the template and bind them to `cue.speaker.name` and
  `cue.speaker.title` (element-level `bind`), and place them yourself;
- **Merging**: consecutive cues by the same person (gap ≤ `merge_gap_frames`) produce only one bar, avoiding flicker;
- **Timing**: `lead_frames` earlier than the first cue, `lag_frames` later than the last cue;
- **Style**: `timing/data/nameplate.json` is the global default, and **a single document can override it on the "Subtitle style → Lower third" page**
  (font size/color/position/plate/entrance/timing), stored in the document's `nameplate_override`;
- **Republishing**: each publish first deletes the lower thirds generated last time (ids stored in the document's `nameplate_clips`), so no orphans are left after a revision;
- **Trade-off**: unchecking deletes all lower thirds; if the specified track does not exist it only warns and does not affect subtitles.

## Animated plate (bound per clip)

Animated plates are **clip-level** (no longer shared): fill the "Animated plate" path for the corresponding clip in the template editor, and at publish:

- **Subtitle clips**: placed one track below the subtitles per block (a track is made free automatically the first time and remembered in the document);
- **Lower thirds / fixed text**: occupy a pair of new tracks (plate below, text above), each following its own time range;
- Media is imported into the host media pool (reused for the same path); if it is shorter than the clip it is truncated with a warning; when turned off, the old plate is cleared at the next publish.
- (The former shared "Subtitles → Animated plate…" window has been removed: the media is an attribute of **each clip**.)
- **A clip's own effect chain**: write `effects` for the clip in the template JSON, and at publish `effect.add` is issued for that clip:

```json
"effects": [
  { "type": "ofx:com.example.glow", "set": ["radius=20"],
    "keys": [ { "param": "radius", "at": 0, "value": "8", "interp": "easeIn" },
              { "param": "radius", "at": 12, "value": "28", "interp": "easeOut" } ] }
]
```

The `at` in `keys` is a frame offset **relative to the clip head**; any video effect that `effect.list` can list is supported, such as `ofx:…`, `dctl`, `plugin:…`.
Node compositions (Composition) can still only be created in the host UI; see `docs/kk-effects.md`.

- **Procedural plate (needs no media)**: write `generator` for the clip and a plate is created at publish with `generator.add`:

```json
"generator": {
  "type": "linear_gradient",
  "set": ["color1=#102a43", "color2=#000000", "angle=90"],
  "keys": [ { "param": "angle", "at": 0,  "value": "0" },
            { "param": "angle", "at": 24, "value": "180" } ]
}
```

Available: `solid_color`, `linear_gradient`, `radial_gradient`, `four_color_gradient`,
`composition_clip` (a transparent clip with its own empty node graph; the node graph still has to be built in the host UI);
the generator takes precedence over `media`, and when both are written `generator` wins.

- **Node composition plate** (created beforehand on Kinoklip's composition page):

```json
"composition": "LowerThird"
```

Fill in the composition's **id or name** in the media pool; at publish the block references that composition as its media.
Priority: `generator` > `composition` > `media`; if it is not found it only warns and does not interrupt publishing.

## Manuscript system (pulling reviewed scripts)

`File → Pull from manuscript system…`:

- The token is read from `TITLEFX_API_TOKEN`, the repository root `.env`/`dotenv` (either `KEY=value` or **just one line with the token**),
  or `~/.config/titlefx/api.json`; error messages only show a masked form like `oa_…x4`;
- Date + status (default approved) → list (title/reporter/update time/version); selecting one pulls the body and previews
  "paragraphs / cues generated / sync sound / live sound / signature (not imported)";
- **Imported content**: check by type — **lead / body / sync sound / live sound** (all selected by default); the type list comes from
  the rule file `manuscript.content_types`, so adding a label (e.g. "commentary") only needs a rule change and the dialog gains an item automatically;
  unchecking a type means no cues of that kind are generated, and the preview says "Imported content: …";
  **the choices are remembered** (`~/.config/titlefx/ui.json`, merged writes, no token stored);
  incremental update is disabled while filtering;
- Import: append or replace (**replace is forbidden for published documents**, to avoid orphan clips);
- **Incremental update (same article)**: the same id is selected by default; cues are rebuilt by paragraph `index`, paragraphs that are unchanged/of the same length
  **keep the times already marked**, new paragraphs have time 0, and deleted paragraphs simply disappear; also disabled when published;
- Shortcuts are not spread through the menus: the toolbar's "Pull manuscript…" and the `File` menu are the same entry point;
- **Version reconcile**: for the same article with the same `ver`/`etag` the list marks "✓ up to date" and appending is blocked;
  "File → Reconcile current manuscript" checks once manually (opening a document with `doc.api` also reconciles silently);
- Signatures (`role=signature`), pure label lines (e.g. `【新媒用稿】`), and lines duplicating the title never become subtitles;
- `doc.api` remembers `{id, ver, etag, fetched_at, index_map}` (paragraph → cue positions); timecodes are still all marked locally.
- **The type column and the dropdown share one source**: at import the cue carries `content` (lead/vo/sync/live…), and both the table's "Type" column and
  the left type dropdown show the label from the rules (lead/body/sync sound/live sound); changing the dropdown updates both
  the displayed type and the on-screen kind (leads still go on screen as body).

- **Manuscript system v1.5 (2026-12-20)**: pagination reads the top-level `meta` (fixes lost pages past the first);
  `platform`/`tags`/`review_outdated` show in the list tooltip and preview, with `review_outdated` marked "revised, re-review pending";
  "All" no longer wrongly sends `status=1`; the client exposes `rundowns/rundown_cols/tags` and the new filters
  (rundowns need `rundowns.read`; the current test token lacks that scope).

See `docs/manuscript-api.md` for interface and mapping details.

## Contract with Kinoklip

- Read commands it uses: `project.info` (fps/name/duration), `track.list` (mute/solo), `clip.list` (position/source in-point/volume/fade/speed), `media.list` (media paths)
- Write commands it issues: `track.add`, `title.add`, `title.set`, `title.layer_add`, `title.layer_set`, `keyframe.set`,
  `effect.add`, `clip.delete`, `clip.move`, `clip.trim`, `marker.add`, `project.save` (the last two are off by default)
- **Two parameter names that are easy to get wrong**: `title.layer_move` uses **`by`** (a positive number moves up, not `delta`);
  only `clip.trim` uses `delta`. Getting it wrong yields `unknown parameter`, and the rest of the block's commands are aborted.
- **The legal keyframe range is `[clip start, clip start + duration - 1]`**: `at` equal to the "end frame" is rejected
  (`The time must inside clip N`). All out animations land on the last frame, not the next one.
- Transport: `$XDG_RUNTIME_DIR/kinoklip-control-<uid>.sock` (`KK_CONTROL_SOCKET` can override)
- One command is one undo step by default; on publish, updates/style/marking of existing ids go through `batch.run`
  (≤200 steps per batch), while creation and retiming stay single steps, so one publish leaves several steps on the undo
  stack (the publish report records `undo_before/undo_after`).

## Limitations (v1)

- **Does not follow Kinoklip's playhead/transport**: in live mode it only reads `session.info`'s playhead/selection
  (status bar, locate host-selected title, create at host playhead); there is no `transport.*`, and transport belongs to the desk itself.
- Preview is **on-demand single frames**: no picture refresh during playback (each one is a round trip, and the live service is serial per connection); for continuous pictures use the Kinoklip timeline.
- The check relies on **energy onsets**: with continuous background music or lots of ambient sound the match rate drops; it gives statistical advice and does not replace your ears.
- The assembled audio is not the final mix: clip effects (noise reduction/EQ) and track faders are ignored, only **clip volume + fades** are applied, 16 kHz mono.
  Good enough for hearing dialogue, but not a master.
- Assembling audio for a large project takes a few seconds (one ffmpeg call per segment), and the status bar reports progress; currently it does not use threads.
- Styles cannot be read back: to change a style you can only edit `io.github.monstorix.keytitler/styles/*.json` and republish (block mode rebuilds).
- **Text** edited by hand in Kinoklip is overwritten by the document at the next publish (no per-cue conflict warning before publishing; a v1 simplification).
- Per-character/Karaoke is not done (it needs layer splitting; left for v2).

## Self-test

```sh
python3 tests/selftest.py
```

Covers: timecode, document round-trip, SRT, per-cue publishing (incremental/idempotent/deleting old), block mode (layer count, hold keyframes, 20-cue blocking),
lane allocation, control protocol handshake and error codes. Everything uses a fake Kinoklip, so no real application needs to be running.
