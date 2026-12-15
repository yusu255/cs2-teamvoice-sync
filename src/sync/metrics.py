"""Summarize internal clock tracking without claiming an audible measurement."""

import json
import math


def summarize(path, start=0, end=math.inf):
    errors = []
    actions = {}
    pending, landed = None, None
    seeks = []
    with path.open(encoding="utf-8-sig") as stream:
        for raw in stream:
            try:
                row = json.loads(raw)
                at, event = row["elapsed_s"], row["event"]
            except (ValueError, KeyError, TypeError):
                continue
            if not start <= at <= end:
                continue
            if event == "sync_seek_requested":
                pending = row
                landed = None
            elif event == "sync_seek_landed" and pending is not None:
                landed = row
            elif event == "sync_seek_timeout":
                pending = landed = None
            elif event == "audio_sync":
                action = row["action"]
                actions[action] = actions.get(action, 0) + 1
                if (row.get("state") == "playing" and not row["settling"]
                        and row.get("wall_error_ms") is not None):
                    errors.append(abs(row["wall_error_ms"]))
                if landed is not None and action in {"align", "align_paused"}:
                    seeks.append({
                        "target_tick": landed["target_tick"],
                        "tick_reply_ms": landed["landing_ms"],
                        "audio_alignment_requested_ms": round((at - pending["elapsed_s"]) * 1000, 1),
                    })
                    pending = landed = None
    errors.sort()
    return {
        "internal_wall_error_samples": len(errors),
        "internal_wall_error_ms": (
            {"p50": errors[math.ceil(len(errors) * .50) - 1],
             "p95": errors[math.ceil(len(errors) * .95) - 1], "max": errors[-1]} if errors else None
        ),
        "actions": actions,
        "seek_alignment_requests": seeks,
        "note": "Software clocks and alignment request timestamps; excludes audio device output latency.",
    }
