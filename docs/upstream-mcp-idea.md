## Your idea

**What would you like Kinoklip to do?**

Add MCP access to title, subtitle, and timeline context:

- Return each title layer's full effective parameters — font, size, color, position, alignment, outline, shadow, background, scroll, spacing — optionally with keyframes. The values should be usable with the existing layer edit command.
- Return the current playhead frame/timecode, selected clips and tracks, and active timeline; a lightweight change feed would also let clients stop polling.
- List subtitle tracks and read or write their cues (start, end, text) through the existing subtitle objects.

## What would it help you with?

External cueing and title-design tools currently parse the project file, poll the timeline, and rebuild titles because they cannot read what Kinoklip already has. With these reads they can adopt and edit existing titles, create at the current playhead and selection, and write native subtitles instead of simulating them with title clips — making Kinoklip a reliable host for automated production workflows.
