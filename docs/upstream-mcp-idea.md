## Your idea

**What would you like Kinoklip to do?**

Expose the title, subtitle, and playhead state that Kinoklip already keeps internally over MCP:

- **Read title layers fully.** `title.layer_list` returns layer id, kind, name, visibility, and text/shape, but not font, size, color, position, alignment, outline, shadow, background, scroll, tracking, or line spacing. Add a read-only way to get these effective values, optionally with keyframes, so they can be passed back to the existing layer edit command.
- **Read the playhead and selection.** Add a read-only query for the current frame/timecode, selected clips and tracks, and active timeline. Return nulls outside live mode.
- **Address subtitle tracks.** List subtitle tracks and read their cues; then allow creating or updating subtitle clips with start, end, and text. Expose the existing subtitle objects, not a new subtitle editor or auto-transcription.
- **Observe changes if cheap.** A lightweight long-poll for project, selection, and playhead changes would remove the need to poll listings.

Please keep this MCP-only: no new UI, renderer, plugin API, or preset system. The external tool owns its templates and cueing workflow; Kinoklip should only expose what it already has.

## What would it help you with?

An external keyboard-first cueing and title-design tool currently has to save and parse the project file to recover title styles, poll the timeline to notice changes, and recreate titles instead of adopting the ones the user already made.

With these reads it could adopt and edit existing titles without flattening them, create at the user's current playhead and selection, write native subtitles instead of simulating them with title clips, and stop reverse-engineering Kinoklip's project format.

That makes Kinoklip usable as a host in professional automated workflows without adding editor features or changing its product scope.
