# SPDX-License-Identifier: GPL-3.0-or-later
"""Live host context: playhead, selection and undo state from `session.info`.

The host only exposes this in live mode; file mode has no window and no undo
history.  Nothing here writes to the host or to the document.
"""

from __future__ import annotations


def parse(data) -> dict:
    """Turn a `session.info` answer into a small, stable context dict."""
    if not isinstance(data, dict):
        return {}
    mode = str(data.get("mode") or "")
    context = {"mode": mode}
    if mode != "live":
        return context
    playhead = data.get("playhead") or {}
    if not isinstance(playhead, dict):
        playhead = {}
    selection = data.get("selection") or {}
    if not isinstance(selection, dict):
        selection = {}
    clips = []
    for item in selection.get("clips") or []:
        if not isinstance(item, dict):
            continue
        clip_id = int(item.get("id") or 0)
        if clip_id <= 0:
            continue
        clips.append({
            "id": clip_id,
            "name": str(item.get("name") or ""),
            "track": str(item.get("track") or ""),
            "start": int(item.get("start") or 0),
            "end": int(item.get("end") or 0),
        })
    undo = data.get("undo") or {}
    if not isinstance(undo, dict):
        undo = {}
    return {
        "mode": "live",
        "project": str(data.get("name") or ""),
        "timeline": str(data.get("activeTimelineName") or ""),
        "fps": float(data.get("fps") or 0.0),
        "unsaved": bool(data.get("unsaved")),
        "frame": int(playhead.get("frame") or 0),
        "timecode": str(playhead.get("timecode") or ""),
        "selection": clips,
        "current": int(selection.get("currentClip") or 0),
        "tracks": [str(value) for value in selection.get("tracks") or []],
        "undo_index": int(undo.get("index") or 0),
        "undo_count": int(undo.get("count") or 0),
        "undo_text": str(undo.get("undoText") or ""),
    }


def selected_ids(context: dict) -> list:
    return [int(item["id"]) for item in (context or {}).get("selection") or []]


def is_live(context: dict) -> bool:
    return str((context or {}).get("mode") or "") == "live"
