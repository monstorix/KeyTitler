## Your idea

**What would you like Kinoklip to do?**

Add MCP access to title, subtitle, and timeline context:

- Return each title layer's full effective parameters — font, size, color, position, alignment, outline, shadow, background, scroll, spacing — optionally with keyframes. The values should be usable with the existing layer edit command.
- Return the current playhead frame/timecode, selected clips and tracks, and active timeline; a lightweight change feed would also let clients stop polling.
- List subtitle tracks and read or write their cues (start, end, text) through the existing subtitle objects.

The same gap appears on the write side:

- Batch execution with one undo step, so a client can update many objects as a single transaction.
- Undo/redo that a client can inspect and invoke, so it can tell whether that transaction is still reversible and step back if not.
- Clip duplication and track delete/move, so it can reorganize existing work instead of rebuilding it.

## What would it help you with?

I'm building a plugin that brings external subtitle packaging into Kinoklip and reduces the effort of entering subtitles by hand. Our footage often includes dialect speech, so automatic transcription is not dependable and the work stays manual.

The plugin can already create titles over MCP, but it cannot read back their styles, follow the playhead, or use native subtitle tracks. So it has to parse the project file, poll the timeline, and rebuild titles. These reads would let it adopt existing titles, place new ones at the playhead, and write native subtitle cues — keeping a manual, dialect-friendly workflow fast while Kinoklip remains the finishing host.
