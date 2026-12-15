#!/usr/bin/env python3
"""Run local CS2 demo voice synchronization from a Windows terminal."""

import argparse
import json
import math
from pathlib import Path
import sys

from probe import RunLog, finite_number
from src.audio.prepare import playable_audio
from src.audio.vlc_player import AudioError, VlcPlayer
from src.sync.project import Project, local_audio
from src.sync.metrics import summarize
from src.sync.session import SyncSession, sync_settings
from src.sync.timeline import Anchor


def anchor_value(text):
    tick, separator, seconds = text.partition(":")
    if not separator:
        raise argparse.ArgumentTypeError("use TICK:AUDIO_SECONDS, for example 1000:18.250")
    try:
        return Anchor(int(tick), float(seconds))
    except ValueError as error:
        raise argparse.ArgumentTypeError("use TICK:AUDIO_SECONDS, for example 1000:18.250") from error


def parser_for_cli():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="mode", required=True)
    init = subcommands.add_parser("init", help="create a sync project for a local audio file")
    init.add_argument("project", type=Path)
    init.add_argument("--demo", required=True, help="demo name shown by the CS2 console")
    init.add_argument("--audio", required=True, type=Path, help="local WAV, MP3, or FLAC file")
    init.add_argument("--tick-rate", type=float, help="verified rate override; default uses demo_info metadata")
    init.add_argument("--anchor", action="append", type=anchor_value, default=[], metavar="TICK:AUDIO_SECONDS")
    init.add_argument("--offset-ms", type=float, default=0.0)

    run = subcommands.add_parser("run", help="follow a running offline CS2 demo")
    run.add_argument("project", type=Path)
    run.add_argument("--offline-demo", required=True, action="store_true",
                     help="confirm CS2 is in a local offline demo session")
    run.add_argument("--vlc-dir", type=Path, help="directory containing Windows VLC 3 libvlc.dll and plugins")
    run.add_argument("--port", type=int, default=2121)
    run.add_argument("--volume", type=int, default=100, help="voice playback volume, 1–100")
    run.add_argument("--log-dir", type=Path, default=Path("logs"))
    run.add_argument("--duration", type=float, help="optional limits for a test run in seconds")
    metrics = subcommands.add_parser("metrics", help="report software timing from a sync log")
    metrics.add_argument("log", type=Path, help="an events.jsonl from a sync run")
    metrics.add_argument("--from-seconds", type=float, default=0)
    metrics.add_argument("--to-seconds", type=float)
    return parser


def run_session(args, project):
    settings = sync_settings(args.port, project.tick_rate, interactive=True, duration=args.duration)
    with playable_audio(project.audio) as audio_path:
        player = VlcPlayer(audio_path, directory=args.vlc_dir, volume=args.volume)
        try:
            if any(anchor.audio_seconds >= player.duration for anchor in project.anchors):
                raise ValueError("an anchor is outside the recording duration")
            with RunLog(args.log_dir, False) as log:
                SyncSession(settings, log, project, player).run()
        finally:
            player.close()


def main(argv=None):
    parser = parser_for_cli()
    args = parser.parse_args(argv)
    try:
        if args.mode == "init":
            project = Project(
                args.project.resolve(), args.demo, local_audio(args.audio),
                args.tick_rate, args.offset_ms, tuple(sorted(args.anchor, key=lambda a: a.tick)),
            )
            project.save(create=True)
            print(f"Created {project.path}", flush=True)
        elif args.mode == "run":
            if not 1 <= args.port <= 65535:
                parser.error("--port must be between 1 and 65535")
            if not 1 <= args.volume <= 100:
                parser.error("--volume must be between 1 and 100")
            if args.duration is not None and not finite_number(args.duration, 0.1, 86400):
                parser.error("--duration must be from 0.1 to 86400 seconds")
            run_session(args, Project.load(args.project))
        else:
            end = math.inf if args.to_seconds is None else args.to_seconds
            if not math.isfinite(args.from_seconds) or not 0 <= args.from_seconds <= end:
                parser.error("select a valid elapsed-time interval")
            print(json.dumps(summarize(args.log, args.from_seconds, end), indent=2))
    except (AudioError, OSError, ValueError) as error:
        print(f"[sync] {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
