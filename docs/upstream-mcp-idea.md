# MCP idea: expose title, subtitle, and playhead state

## Context

Kinoklip is the finishing host; an external, keyboard-first cueing and title-design tool connects over MCP.
It can already create titles, add layers, set keyframes, and place media, but it cannot read back what it
created, inspect native subtitle tracks, or follow the user's playhead.

That forces three fragile workarounds: saving and parsing the project file to recover title styles, polling
the timeline to notice changes, and recreating titles instead of adopting the ones the user already made.

## What works today

- Titles can be created, edited, layered, keyframed, and moved through MCP.
- `title.layer_list` returns layer ids, kinds, names, visibility, and text or shape.
- Video/audio tracks and clips are listable; `keyframe.list` and `effect.stack` expose animation and effect data.
- `project.info` and `session.info` describe the project and the control mode.

## Gaps

### 1. Title parameters cannot be read back

`title.layer_list` does not include typography, color, position, alignment, outline, shadow, background,
scroll, tracking, or line spacing. There is no `title.get`-style command.

An external tool therefore cannot tell whether the user changed a title's style, cannot adopt an existing
title without flattening it, and has to parse the project file to recover values that the host already has.

**Need:** a read-only way to return the effective parameters of every layer, regardless of which preset
produced them, with optional keyframes. The values should be accepted by the existing layer-editing command,
so an external tool can round-trip a title without knowing the project file format.

### 2. Playhead and selection are not readable

No command returns the current frame/timecode, the selected clips and tracks, or the active timeline.

An external tool can only guess where the user is. "Create at the current position" becomes a manual
round-trip, and adopting a selected title is not possible without the user re-identifying it.

**Need:** a cheap, read-only session state query for playhead, selection, and active timeline. It should
match the UI, have no side effects, and return nulls in file mode.

### 3. Native subtitle tracks are not addressable

Kinoklip has subtitle tracks, subtitle clips, SRT/WebVTT parsing, and a subtitle UI, but MCP only addresses
video and audio tracks. Subtitle tracks are invisible to track listing, and clips cannot be placed on them.

An external cueing tool is therefore forced to simulate subtitles with title clips, duplicating the data
model and losing interoperability with the host's subtitle workflow.

**Need:** first, list and read subtitle tracks and their cues; second, create or update subtitle clips with
start, end, and text. This should expose the existing subtitle objects, not add an auto-transcription
feature or a second subtitle editor.

### 4. Changes cannot be observed

MCP has request/response and progress notifications, but no way to observe changes to the project,
selection, or playhead. External tools must poll track and clip listings.

**Need:** a lightweight way to observe changes, for example a long-poll event query returning ids and frames.
Full project snapshots are not required, and this should not require a new transport.

## Why the current workarounds are not enough

- Parsing the project file couples every external tool to Kinoklip's serialization; a format change silently
  breaks them, and large projects make it expensive.
- Polling adds latency and repeated listing load, and still cannot tell what changed.
- Recreating a title loses the user's edits and style; simulating subtitles with title clips duplicates data
  and prevents the host's subtitle tools from seeing the captions.

## Scope and non-goals

This is a request for MCP read/control surface only. It does not ask for new UI, renderer changes, a plugin
API, a template or preset system, automatic transcription, or a new subtitle editor.

The external tool should continue to own its templates and cueing workflow. Kinoklip should only expose the
objects and state it already has.

## Acceptance

- Title read-back returns effective layer parameters that can be fed back into the existing layer edit
  command with identical rendering; it is read-only and produces no undo step.
- Session state matches the UI and can be polled a few times per second without side effects.
- Subtitle tracks and cues can be listed and read; creating a cue with start/end/text round-trips through
  the existing subtitle objects.
- Change observation, if added, returns only ids/frames and can be ignored by clients that prefer polling.

## Why this matters beyond the roadmap

The roadmap describes what the editor can do; MCP describes whether external tools can reliably do the same
thing. These gaps do not add editor features, but they decide whether Kinoklip can be part of professional
automated workflows instead of a closed host that every tool must reverse-engineer.
