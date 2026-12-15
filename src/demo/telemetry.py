"""Parse observed console replies and classify consecutive tick samples."""

import re
from collections import deque
from dataclasses import dataclass
from statistics import median
from typing import Optional

from src.connection.netcon import message_text

INFO_TICK = re.compile(r"^Currently playing\s+([0-9]+)\s+of\s+([0-9]+)\s+ticks\b", re.I)
MARK_TICK = re.compile(
    r"""^Marked tick\s+([0-9]+)\b(?:\s+in\s+(?P<quote>['"])(?P<demo>.+)(?P=quote)\.?\s*$)?""",
    re.I,
)
NAME = re.compile(r"^Demo contents for\s+(.+):\s*$", re.I)
METADATA_TOTAL = re.compile(r"^playback_ticks:\s*([0-9]+)\s*$", re.I)
METADATA_DURATION = re.compile(r"^(?:DemoFileInfo:\s*)?playback_time:\s*([0-9]+(?:\.[0-9]+)?)\s*$", re.I)
TIME = re.compile(r"\(([0-9]+:[0-9:]+(?:\.[0-9]+)?)\s*/\s*([0-9]+:[0-9:]+(?:\.[0-9]+)?)\)")
SPEED = re.compile(r"\bat\s+([0-9]+(?:\.[0-9]+)?)x\s+speed\b", re.I)
IDLE = re.compile(
    r"^(?:Error\s*-\s*)?(?:not (?:currently )?playing(?: back)? (?:a |any )?demo"
    r"|no demo (?:is )?(?:currently )?playing)[.!]?$",
    re.I,
)
LOADING = re.compile(r"^(?:Playing demo from\b|Loading demo\b)", re.I)
REJECTED = re.compile(r"^(?:unknown command\b|unrecognized command\b|command not found\b)", re.I)
FAILURE = re.compile(r"^(?:usage:|(?:cannot|can't|couldn't|failed to|unable to)\s)", re.I)


def is_loading_line(line):
    return bool(LOADING.match(message_text(line)))


def reply_outcome(lines):
    messages = [message_text(line.text) for line in lines]
    if any(REJECTED.match(line) for line in messages):
        return "unknown_command"
    if any(FAILURE.match(line) for line in messages):
        return "error_or_usage"
    return "output" if any(messages) else "no_direct_output"


@dataclass(frozen=True)
class Observation:
    kind: str
    received_at: Optional[float] = None
    tick: Optional[int] = None
    total_ticks: Optional[int] = None
    demo: Optional[str] = None
    speed_reported: Optional[float] = None
    time_current: Optional[str] = None
    time_total: Optional[str] = None
    demo_present: Optional[bool] = None
    duration_seconds: Optional[float] = None


def parse_observation(source, lines):
    text_lines = [message_text(line.text) for line in lines]
    outcome = reply_outcome(lines)
    if outcome in {"unknown_command", "error_or_usage", "no_direct_output"}:
        return Observation(outcome)

    pattern = INFO_TICK if source == "demo_info" else MARK_TICK
    matches = [(i, match) for i, text in enumerate(text_lines) if (match := pattern.match(text))]
    names = set()
    if source == "demo_info":
        names = {match[1] for line in text_lines if (match := NAME.fullmatch(line))}
    demo = next(iter(names)) if len(names) == 1 else None
    idle = any(IDLE.fullmatch(line) for line in text_lines)
    if len(matches) > 1 or len(names) > 1 or (idle and (matches or names)):
        return Observation("ambiguous_reply")
    if any(LOADING.match(line) for line in text_lines):
        return Observation("loading_reported")
    if idle:
        return Observation("no_demo_reported", demo_present=False)
    durations = {float(match[1]) for line in text_lines
                 if (match := METADATA_DURATION.fullmatch(line)) and 0 < float(match[1]) <= 604800}
    duration = next(iter(durations)) if len(durations) == 1 else None
    if not matches:
        if demo is not None:
            totals = {int(match[1]) for line in text_lines if (match := METADATA_TOTAL.fullmatch(line))}
            return Observation("demo_metadata_only", demo=demo, demo_present=True,
                               total_ticks=next(iter(totals)) if len(totals) == 1 else None,
                               duration_seconds=duration)
        return Observation("unrecognized_reply")

    index, match = matches[0]
    tick = int(match[1])
    if source == "demo_marktick":
        marked_demo = match["demo"]
        return Observation("tick", received_at=lines[index].received_at, tick=tick,
                           demo=marked_demo, demo_present=True if marked_demo else None)

    total = int(match[2])
    if total and tick > total:
        return Observation("inconsistent_tick_range")
    # Speed can appear on its own line. Time must belong to the tick line.
    times = TIME.search(text_lines[index])
    speeds = {float(match[1]) for line in text_lines if (match := SPEED.search(line))}
    return Observation(
        "tick", received_at=lines[index].received_at, tick=tick, total_ticks=total,
        demo=demo,
        speed_reported=next(iter(speeds)) if len(speeds) == 1 else None,
        time_current=times[1] if times else None, time_total=times[2] if times else None,
        demo_present=True, duration_seconds=duration,
    )


class PlaybackTracker:
    def __init__(self, stall_seconds, tick_rate_hint):
        self.stall_seconds = stall_seconds
        self.tick_rate_hint = tick_rate_hint
        self.state = "no_sample"
        self.loading_until = float("-inf")
        self.reset_samples()

    def reset_samples(self):
        self.previous = None
        self.flat_from = None
        self.had_motion = False
        self.rates = deque(maxlen=3)
        self.stable_rate = None
        self.demo = None
        self.total_ticks = None
        self.source_speed = None
        self.speed_transition_samples = 0

    def expect_speed_change(self):
        # A commanded rate change can change the slope as sharply as a forward seek.
        # Keep the old baseline for comparison and allow a fresh window to settle.
        self.rates.clear()
        self.speed_transition_samples = self.rates.maxlen + 1

    def expect_seek(self):
        self.speed_transition_samples = 0

    def loading_hint(self, now):
        self.reset_samples()
        self.loading_until = now + 5

    def disconnected(self):
        self.reset_samples()
        self.loading_until = float("-inf")
        self.state = "disconnected"

    def observe(self, sample, now):
        old_state = self.state
        delta = None
        sample_gap = None
        speed_events = []
        observed_rate = None
        reason = sample.kind

        if sample.kind == "loading_reported":
            self.loading_hint(now)
        loading = now < self.loading_until
        if sample.tick is None or (sample.tick == 0 and loading):
            self.reset_samples()
            if sample.kind == "no_demo_reported" and not loading:
                self.state = "no_demo"
            elif loading:
                self.state = "loading_candidate"
                if sample.tick == 0:
                    reason = "zero_tick_during_loading"
            elif sample.kind == "demo_metadata_only":
                self.state = "demo_loaded_tick_unavailable"
            else:
                self.state = "telemetry_unavailable"
        else:
            if self._different_demo(sample):
                self.reset_samples()
                reason = "demo_identity_changed"
            self.loading_until = float("-inf")
            self.demo = sample.demo or self.demo
            self.total_ticks = sample.total_ticks if sample.total_ticks is not None else self.total_ticks
            old_speed = self.source_speed
            if sample.speed_reported is not None:
                if old_speed is not None and sample.speed_reported != old_speed:
                    speed_events.append("reported_speed_changed")
                    self.rates.clear()
                    self.stable_rate = None
                self.source_speed = sample.speed_reported

            if self.previous is None:
                self.state = "sampling"
            else:
                delta = sample.tick - self.previous.tick
                sample_gap = sample.received_at - self.previous.received_at
                if sample_gap <= 0:
                    self.reset_samples()
                    self.state = "sampling"
                    reason = "non_increasing_sample_time"
                elif self._looks_like_seek(delta, sample_gap, old_speed):
                    self.state = "seek_candidate"
                    # One jump is not evidence of normal playback on the other side.
                    self.reset_samples()
                    self.demo = sample.demo
                    self.total_ticks = sample.total_ticks
                    self.source_speed = sample.speed_reported
                elif delta > 0:
                    self.state = "playing_inferred"
                    self.had_motion = True
                    observed_rate = self._estimate_rate(delta, sample.received_at, sample_gap, speed_events)
                    self.flat_from = None
                else:
                    if self.flat_from is None:
                        self.flat_from = self.previous.received_at
                    if sample.received_at - self.flat_from >= self.stall_seconds:
                        self.rates.clear()
                        if sample.total_ticks and sample.tick >= sample.total_ticks:
                            self.state = "end_candidate"
                        elif self.had_motion:
                            self.state = "pause_inferred"
                        else:
                            self.state = "tick_stalled"
                    else:
                        self.state = "tick_unchanged"

            self.previous = sample
            if self.speed_transition_samples:
                self.speed_transition_samples -= 1

        return {
            "state": self.state,
            "previous_state": old_state,
            "reason": reason,
            "tick_delta": delta,
            "sample_gap_ms": sample_gap * 1000 if sample_gap is not None else None,
            "observed_ticks_per_second": observed_rate,
            "speed_inferred": (observed_rate / self.tick_rate_hint
                               if observed_rate is not None and self.tick_rate_hint else None),
            "events": speed_events + self._state_events(old_state),
        }

    def _different_demo(self, sample):
        return (
            (sample.demo is not None and self.demo is not None and sample.demo != self.demo)
            or (sample.total_ticks is not None and self.total_ticks is not None
                and sample.total_ticks != self.total_ticks)
        )

    def _looks_like_seek(self, delta, gap, old_speed):
        if delta < 0:
            return True
        if self.speed_transition_samples:
            return False
        rate = self.stable_rate
        if self.tick_rate_hint:
            speed = max(self.source_speed or 1, old_speed or 1)
            rate = max(rate or 0, self.tick_rate_hint * speed)
        # With no reference rate, leave positive jumps unresolved until we learn one.
        return rate is not None and delta > rate * max(0.8, 4 * gap)

    def _estimate_rate(self, delta, now, gap, events):
        # After a pause, the interval starting at the last flat sample straddles a transition.
        if self.flat_from is not None:
            if self.previous.received_at - self.flat_from >= self.stall_seconds:
                self.rates.clear()
                return None
            gap = now - self.flat_from
        self.rates.append(delta / gap)
        if len(self.rates) < self.rates.maxlen:
            return None
        rate = median(self.rates)
        if any(abs(value - rate) > rate * 0.3 for value in self.rates):
            return None
        if self.stable_rate is not None and abs(rate - self.stable_rate) > self.stable_rate * 0.25:
            events.append("observed_tick_rate_changed")
            self.stable_rate = rate
        elif self.stable_rate is None:
            self.stable_rate = rate
        return rate

    def _state_events(self, old_state):
        if old_state == self.state:
            return []
        if old_state == "pause_inferred" and self.state == "playing_inferred":
            return ["resumed_inferred"]
        if self.state in {"pause_inferred", "seek_candidate", "loading_candidate", "end_candidate"}:
            return [self.state]
        return []
