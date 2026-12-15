"""Connect the phase-one console loop to the audio controller."""

import re
import time
from bisect import bisect_right
from dataclasses import replace
from types import SimpleNamespace

from probe import Probe
from src.connection.netcon import message_text
from src.demo.telemetry import parse_observation
from src.sync.controller import DemoFrame, Synchronizer
from src.sync.project import demo_name
from src.sync.timeline import Anchor, Timeline

SEEK = re.compile(r"^Demo Skipping:\s+skipping(?: forward)? to demo tick\s+([0-9]+)\b", re.I)
PAUSED = re.compile(r"^CGameRules\s*-\s*paused on tick\b", re.I)
SPEEDS = (0.05, 0.1, 0.125, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4, 8, 16)
SYNC_HELP = """
:anchor TICK SECONDS        set a synchronization point
:anchor here SECONDS        use the current tick while the demo is paused
:cut TICK SECONDS           start a new segment at this tick
:remove-anchor TICK         remove one anchor
:offset MILLISECONDS        set the offset (positive plays later in the recording)
:nudge MILLISECONDS         add to the offset
:rounds TICK TICK ...       set round starts using demo-relative ticks
:round N                    seek to the numbered round (1-based)
:next-round / :prev-round   seek to the next or previous configured round
:status                     show calibration and current sync state
:save                       save anchors, offset and round starts to the project
""".strip()


class SyncSession(Probe):
    needs_demo_length = False

    def __init__(self, args, log, project, player):
        super().__init__(args, log)
        self.project = project
        self.sync = Synchronizer(player, self.audio_event)
        self.expected_demo = demo_name(project.demo)
        self.timeline = None
        self.latest = None
        self.pending_seek = None
        self.metadata_attempted = False
        self.confirmed_demo = None
        self.demo_total_ticks = None
        self.metadata_tick_rate = None
        self.speed = None
        self.pause_hint_until = float("-inf")
        self._set_tick_rate(project.tick_rate, "project")
        self.log.event("sync_project", project=str(project.path), demo=project.demo,
                       audio=str(project.audio), duration_s=player.duration,
                       anchors=len(project.anchors), offset_ms=project.offset_ms)
        print(f"Audio: {project.audio} ({player.duration:.3f}s)", flush=True)

    def audio_event(self, event, **fields):
        self.log.event(event, **fields)
        if event == "sync_state":
            print(f"[sync] {fields['state']}", flush=True)

    def _set_tick_rate(self, tick_rate, origin):
        self.tick_rate = tick_rate
        self.tracker.tick_rate_hint = tick_rate
        self._rebuild_timeline()
        if tick_rate is not None:
            self.log.event("sync_tick_rate", tick_rate=tick_rate, origin=origin)
            print(f"[sync] tick rate {tick_rate:.6g} ({origin})", flush=True)

    def _rebuild_timeline(self):
        self.timeline = (
            Timeline(self.project.anchors, self.tick_rate, self.project.gaps, self.project.offset_ms / 1000)
            if self.tick_rate is not None else None
        )

    def _reset_demo(self, now, reason):
        self.latest = None
        self.pending_seek = None
        self.metadata_attempted = False
        self.confirmed_demo = None
        self.demo_total_ticks = None
        self.metadata_tick_rate = None
        self.speed = None
        self.pause_hint_until = float("-inf")
        self.tick_rate = self.project.tick_rate
        self.tracker.tick_rate_hint = self.tick_rate
        self._rebuild_timeline()
        self.sync.reset_alignment(reason, now)

    def _seek_notice(self, text, at):
        match = SEEK.match(message_text(text))
        if match:
            self._start_seek(int(match[1]), at)

    def _start_seek(self, target, at):
        if self.pending_seek is None or self.pending_seek[0] != target:
            self.pending_seek = (target, at)
            self.latest = None
            self.sync.reset_alignment("seeking", time.perf_counter())
            self.log.event("sync_seek_requested", at=at, target_tick=target)

    def _metadata(self):
        self.metadata_attempted = True
        reply = self.console.request("demo_info")
        self.record_reply("sync_metadata_reply", "demo_info", reply)
        metadata = parse_observation("demo_info", reply.lines)
        if metadata.demo is None or demo_name(metadata.demo) != self.expected_demo:
            return
        self.confirmed_demo = self.expected_demo
        self.demo_total_ticks = metadata.total_ticks or None
        if metadata.total_ticks and metadata.duration_seconds:
            rate = metadata.total_ticks / metadata.duration_seconds
            if 1 <= rate <= 10000:
                self.metadata_tick_rate = rate
                if self.tick_rate is None:
                    self._set_tick_rate(rate, "demo_info_ticks_over_duration")

    def unsolicited(self, line):
        if super().unsolicited(line):
            self._reset_demo(line.received_at, "loading")
        self._seek_notice(line.text, line.received_at)
        if PAUSED.match(message_text(line.text)):
            self.pause_hint_until = line.received_at + 0.65
            self.sync.hold("paused", time.perf_counter())

    def before_command(self, command):
        name, _, value = command.partition(" ")
        now = time.perf_counter()
        if name == "playdemo":
            self._reset_demo(now, "loading")
        elif name == "demo_gototick":
            self._start_seek(int(value), now)
        elif name in {"demo_pause", "demo_resume", "demo_togglepause"}:
            self.pause_hint_until = float("-inf")
            self.sync.hold("playback_transition", now)
        elif name == "demo_timescale" and value:
            self.speed = None
            self.sync.hold("measuring_speed", now)

    def execute_user_command(self, session, text):
        result = super().execute_user_command(session, text)
        if result is None:
            return
        command, reply, outcome = result
        if outcome in {"unknown_command", "error_or_usage"} and command.startswith("demo_gototick "):
            self.pending_seek = None
        for line in reply.lines:
            self._seek_notice(line.text, line.received_at)
            if PAUSED.match(message_text(line.text)):
                self.pause_hint_until = line.received_at + 0.65
        return result

    def connection_failed(self, error):
        self._reset_demo(time.perf_counter(), "disconnected")
        super().connection_failed(error)

    def _seek_landed(self, sample, now):
        if self.pending_seek is None:
            return True
        target, sent = self.pending_seek
        # The engine may return intermediate fast-forward ticks while seeking.
        # A nearby tick at or after the requested destination is landing evidence.
        allowance = max(3, round((self.tick_rate or 1) * (self.speed or 1) * self.args.interval * 2))
        if 0 <= sample.tick - target <= allowance:
            self.log.event("sync_seek_landed", at=now, target_tick=target,
                           demo_tick=sample.tick, landing_ms=round((sample.received_at - sent) * 1000, 1))
            self.pending_seek = None
            return True
        if now - sent >= 5.0:
            self.log.event("sync_seek_timeout", at=now, target_tick=target, observed_tick=sample.tick)
            self.pending_seek = None
            self.speed = None
            self.tracker.reset_samples()
        return False

    def _follow_speed(self, state):
        measured = state["observed_ticks_per_second"]
        if measured is None or self.tick_rate is None:
            return
        speed = measured / self.tick_rate
        if not 0.035 <= speed <= 17:
            self.speed = None
            return
        nearby = min(SPEEDS, key=lambda option: abs(speed / option - 1))
        candidate = nearby if abs(speed / nearby - 1) <= 0.06 else round(speed, 2)
        if self.speed is None or abs(candidate / self.speed - 1) >= 0.09:
            self.speed = candidate

    def poll(self):
        sample, state, reply = super().poll()
        now = time.perf_counter()
        for line in reply.lines:
            self._seek_notice(line.text, line.received_at)
        if sample.tick is None:
            self.latest = None
            if sample.kind in {"no_demo_reported", "loading_reported"}:
                self._reset_demo(now, "loading" if state["state"] == "loading_candidate" else "waiting_for_demo")
            else:
                self.speed = None
                self.sync.hold("tick_unavailable", now)
            return
        marked_demo = demo_name(sample.demo) if sample.demo else None
        if marked_demo is not None and marked_demo != self.expected_demo:
            self._reset_demo(now, "different_demo")
            return
        if marked_demo == self.expected_demo:
            self.confirmed_demo = marked_demo
        if not self.metadata_attempted and sample.tick > 0 and (
            self.tick_rate is None or self.confirmed_demo is None or self.needs_demo_length
        ):
            self._metadata()
            return  # Use a fresh tick on the next poll after this additional command.
        if self.confirmed_demo is None:
            self.sync.hold("unverified_demo", now)
            return
        if self.timeline is None:
            self.sync.hold("waiting_for_tick_rate", now)
            return
        known_seek = self.pending_seek is not None
        if not self._seek_landed(sample, now):
            return

        play_state = state["state"]
        if play_state == "seek_candidate":
            self.sync.reset_alignment("seeking", now)
            self.latest = None
            if not known_seek:
                self.speed = None
            return
        if play_state in {"loading_candidate", "end_candidate"}:
            self.latest = None
            self.sync.hold(play_state, now)
            return
        self._follow_speed(state)
        if (now < self.pause_hint_until or play_state in {"pause_inferred", "tick_stalled"}
                or (play_state == "tick_unchanged" and self.speed is not None
                    and self.speed * self.tick_rate * self.args.interval >= 2)):
            mode = "paused"
        elif play_state == "playing_inferred":
            mode = "playing"
        elif play_state == "tick_unchanged" and self.latest is not None and self.latest.mode == "playing":
            mode = "playing"
        else:
            self.latest = None
            self.sync.hold("waiting_for_motion", now)
            return
        sample_time = (reply.sent_at + sample.received_at) / 2
        self.latest = DemoFrame(sample_time, sample.tick, self.speed, mode)
        self.sync.update(self.latest, self.timeline, now)

    def local_action(self, session, text):
        if not text.startswith(":"):
            return False
        name, *args = text.split()
        if name not in {
            ":anchor", ":cut", ":remove-anchor", ":offset", ":nudge", ":rounds",
            ":round", ":next-round", ":prev-round", ":status", ":save",
        }:
            if name == ":help":
                print(SYNC_HELP, flush=True)
            return False
        try:
            self._local_action(session, name, args)
        except (ValueError, IndexError, OSError) as error:
            print(f"[sync] {error}", flush=True)
        return True

    def _local_action(self, session, name, args):
        if name == ":status" and not args:
            print(f"[sync] {self.sync.state}, tick_rate={self.tick_rate}, "
                  f"latest_tick={self.latest.tick if self.latest else None}, "
                  f"offset_ms={self.project.offset_ms}, anchors={self.project.anchors}, "
                  f"rounds={self.project.round_ticks}", flush=True)
            return
        if name == ":save" and not args:
            self.project.save()
            print(f"[sync] Saved {self.project.path}", flush=True)
            return
        if name in {":round", ":next-round", ":prev-round"}:
            self._round_action(session, name, args)
            return

        if name in {":anchor", ":cut"} and len(args) == 2:
            tick = self._paused_tick() if args[0] == "here" else int(args[0])
            updated = self.project.with_anchor(Anchor(tick, float(args[1]), name == ":cut"))
        elif name == ":remove-anchor" and len(args) == 1:
            tick = int(args[0])
            updated = replace(self.project, anchors=tuple(a for a in self.project.anchors if a.tick != tick))
        elif name in {":offset", ":nudge"} and len(args) == 1:
            offset = float(args[0]) + (self.project.offset_ms if name == ":nudge" else 0)
            updated = replace(self.project, offset_ms=offset)
        elif name == ":rounds" and args:
            self.update_project(replace(self.project, round_ticks=tuple(int(arg) for arg in args)))
            print(f"[sync] Round starts: {self.project.round_ticks}. Use :save to persist.", flush=True)
            return
        else:
            raise ValueError("invalid arguments; see :help")

        self.update_project(updated)
        print(f"[sync] {len(updated.anchors)} anchors, offset {updated.offset_ms:+g} ms. Use :save to persist.",
              flush=True)

    def update_project(self, updated):
        """Apply calibration edits without changing the media owned by this session."""
        current = self.project
        if (updated.demo, updated.audio) != (current.demo, current.audio):
            raise ValueError("reopen the session to change the demo or recording")
        if any(a.audio_seconds >= self.sync.audio.duration for a in updated.anchors):
            raise ValueError("an anchor must be inside the recording duration")
        self.project = updated
        rate_changed = updated.tick_rate != current.tick_rate
        if rate_changed:
            self.speed = None
            rate = updated.tick_rate or self.metadata_tick_rate
            origin = "project" if updated.tick_rate else "demo_info_ticks_over_duration"
            self._set_tick_rate(rate, origin)
            if rate is None:
                self.metadata_attempted = False
        if rate_changed or any(getattr(updated, key) != getattr(current, key)
                               for key in ("anchors", "offset_ms", "gaps")):
            if not rate_changed:
                self._rebuild_timeline()
            self.sync.reset_alignment("calibration_changed", time.perf_counter())
            self.log.event("sync_calibration", anchors=len(updated.anchors), offset_ms=updated.offset_ms)

    def _paused_tick(self):
        if (self.latest is None or self.latest.mode != "paused"
                or time.perf_counter() - self.latest.at > Synchronizer.MAX_SAMPLE_AGE):
            raise ValueError("pause the verified demo and wait for a fresh paused tick before using here")
        return self.latest.tick

    def _round_action(self, session, name, args):
        rounds = self.project.round_ticks
        if not rounds:
            raise ValueError("set demo-relative round starts using :rounds or the project JSON")
        if name == ":round" and len(args) == 1:
            index = int(args[0]) - 1
        elif name in {":next-round", ":prev-round"} and not args and self.latest is not None:
            tick = self.latest.tick
            index = bisect_right(rounds, tick) - (2 if name == ":prev-round" else 0)
        else:
            raise ValueError("invalid round command or no current tick; see :help")
        if not 0 <= index < len(rounds):
            raise ValueError("round is outside the configured starts")
        self.execute_user_command(session, f"demo_gototick {rounds[index]}")


def sync_settings(port=2121, tick_rate=None, *, interactive=False, duration=None):
    return SimpleNamespace(
        port=port, source="demo_marktick", interval=0.25, response_timeout=0.85,
        stall_seconds=0.8, tick_rate_hint=tick_rate, duration=duration,
        interactive=interactive, raw_info=False,
    )
