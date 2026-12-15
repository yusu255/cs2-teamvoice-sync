#!/usr/bin/env python3
"""Phase 1 probe for the native CS2 demo console. No audio or game launch."""

import argparse
import json
import math
import queue
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.connection.netcon import HOST, NetConsole, validate_command
from src.demo.telemetry import (
    PlaybackTracker,
    is_loading_line,
    parse_observation,
    reply_outcome,
)

DEFAULTS = {
    "port": 2121,
    "source": "demo_info",
    "interval": 0.5,
    "response_timeout": 1.5,
    "stall_seconds": 0.8,
    "tick_rate_hint": None,
}
HELP = """
:help                       show these commands
:mark LABEL                 annotate the log without contacting CS2
:quit                       stop the probe
version                     record the build output
demo_info                   show playback information
demo_pause                  request pause
demo_resume                 request resume
demo_togglepause            request pause/resume toggle
demo_gototick TICK          request an absolute tick
demo_timescale [SPEED]      query or set speed (e.g. 0.5, 1, 2)
playdemo NAME.dem           open a local demo (e.g. teamvoice_test.dem)
demo_marktick               set the game's demo mark and read the returned tick
""".strip()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def finite_number(value, low, high):
    return (
        type(value) in {int, float}
        and low <= value <= high
        and math.isfinite(value)
    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-demo", action="store_true", required=True,
                        help="confirm this run is for a local, offline CS2 demo")
    parser.add_argument("--config", type=Path, help="optional JSON settings file")
    parser.add_argument("--port", type=int, help="TCP port on 127.0.0.1 (default: 2121)")
    parser.add_argument("--source", choices=("demo_info", "demo_marktick"),
                        help="poll command (default: demo_info)")
    parser.add_argument("--interval", type=float, help="seconds between polls (default: 0.5)")
    parser.add_argument("--response-timeout", type=float, help="seconds to wait for reply (default: 1.5)")
    parser.add_argument("--stall-seconds", type=float, help="flat-tick threshold (default: 0.8)")
    parser.add_argument("--tick-rate-hint", type=float, help="independently verified nominal tick rate")
    parser.add_argument("--log-dir", type=Path, default=Path("logs"), help="parent directory for this run")
    parser.add_argument("--duration", type=float, help="stop after this many seconds")
    parser.add_argument("--interactive", action="store_true", help="enable allowlisted input commands")
    parser.add_argument("--show-raw", action="store_true", help="also print raw RX chunks")
    parser.add_argument("--raw-info", action="store_true",
                        help="one unframed demo_info capture, without parsing or polling")
    args = parser.parse_args(argv)
    if args.raw_info and (args.interactive or args.duration is not None):
        parser.error("--raw-info is a one-shot capture; omit --interactive and --duration")

    settings = DEFAULTS.copy()
    if args.config:
        try:
            config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            parser.error(f"could not load config: {error}")
        if not isinstance(config, dict) or set(config) - set(DEFAULTS):
            parser.error("config must be an object using only keys from config.example.json")
        settings.update(config)
    for key in DEFAULTS:
        value = getattr(args, key)
        if value is not None:
            settings[key] = value
        setattr(args, key, settings[key])

    if type(args.port) is not int or not 1 <= args.port <= 65535:
        parser.error("port must be an integer from 1 to 65535")
    if args.source not in ("demo_info", "demo_marktick"):
        parser.error("source must be demo_info or demo_marktick")
    for key, low, high in (
        ("interval", 0.1, 60),
        ("response_timeout", 0.1, 30),
        ("stall_seconds", 0.2, 60),
        ("tick_rate_hint", 1, 10000),
        ("duration", 0.1, 86400),
    ):
        value = getattr(args, key)
        if value is None and key in {"tick_rate_hint", "duration"}:
            continue
        if not finite_number(value, low, high):
            parser.error(f"{key} must be a finite number from {low} to {high}")
    return args


class RunLog:
    def __init__(self, parent, show_raw):
        identifier = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
        self.directory = parent / (identifier + "-" + uuid.uuid4().hex[:8])
        self.directory.mkdir(parents=True)
        self.events = None
        self.raw = None
        self.show_raw = show_raw
        self.start = time.perf_counter()
        self.session = 0

    def __enter__(self):
        self.events = (self.directory / "events.jsonl").open("x", encoding="utf-8", buffering=1)
        try:
            self.raw = (self.directory / "console.rx.bin").open("xb", buffering=0)
        except OSError:
            self.events.close()
            raise
        return self

    def __exit__(self, *exc):
        self.raw.close()
        self.events.close()

    def event(self, event, *, at=None, **fields):
        entry = {
            "event": event,
            "utc": utc_now(),
            "elapsed_s": self.elapsed(time.perf_counter() if at is None else at),
            "connection_id": self.session or None,
            **fields,
        }
        self.events.write(json.dumps(entry, ensure_ascii=True, allow_nan=False) + "\n")

    def elapsed(self, at):
        return round(at - self.start, 6)

    def received(self, data, at):
        offset = self.raw.tell()
        self.raw.write(data)
        self.event("raw_rx", at=at, offset=offset, size=len(data))
        if self.show_raw:
            print(f"RX {data.decode('utf-8', errors='replace')!r}", flush=True)


class Metrics:
    def __init__(self, start):
        self.start = start
        self.polls = 0
        self.replies_ms = []
        self.ticks_ms = []
        self.tick_times = []

    def add_tick(self, reply, at):
        self.ticks_ms.append((at - reply.sent_at) * 1000)
        self.tick_times.append(at)

    def result(self, now):
        elapsed = now - self.start
        count = len(self.tick_times)
        span = self.tick_times[-1] - self.tick_times[0] if count >= 2 else 0
        return {
            "window_seconds": round(elapsed, 3),
            "polls_attempted": self.polls,
            "poll_replies": len(self.replies_ms),
            "tick_samples": count,
            "tick_sample_hz": round(count / elapsed, 3) if elapsed else None,
            "tick_hz_first_to_last": round((count - 1) / span, 3) if span > 0 else None,
            "reply_latency_ms": self._latency(self.replies_ms),
            "tick_latency_ms": self._latency(self.ticks_ms),
        }

    @staticmethod
    def _latency(values):
        if not values:
            return None
        ordered = sorted(values)
        return {label: round(ordered[math.ceil(len(ordered) * percentile) - 1], 3)
                for label, percentile in (("p50", 0.5), ("p95", 0.95), ("max", 1))}


def input_lines():
    if sys.stdin.isatty():
        while True:
            try:
                yield input()
            except EOFError:
                return
    # A redirected stdin can remain open while the probe shuts down. FileIO
    # avoids holding the buffered standard stream's lock during that wait.
    with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as stream:
        while data := stream.readline():
            yield data.decode(sys.stdin.encoding or "utf-8", errors="replace").rstrip("\r\n")


class Probe:
    def __init__(self, args, log):
        self.args = args
        self.log = log
        self.tracker = PlaybackTracker(args.stall_seconds, args.tick_rate_hint)
        self.console = NetConsole(args.port, args.response_timeout, log.received,
                                  self.unsolicited, self.sent)
        self.actions = queue.Queue(maxsize=32)
        self.active_session = None
        self.window = Metrics(log.start)
        self.total = Metrics(log.start)
        self.next_poll = log.start
        self.retry_at = log.start
        self.retry_delay = 1.0
        self.next_report = log.start + 5.0
        self.stop_at = log.start + args.duration if args.duration is not None else math.inf

    def sent(self, commands, at):
        self.log.event("console_tx", at=at, lines=commands)

    def unsolicited(self, line):
        self.log.event("console_unsolicited", at=line.received_at, line=line.text)
        if is_loading_line(line.text):
            self.tracker.loading_hint(line.received_at)
            self.log.event("loading_hint", at=line.received_at, evidence="console")
            return True
        return False

    def read_input(self):
        # EOF ends input. Submitted commands go through validation on the main thread.
        try:
            for raw in input_lines():
                line = raw.strip(" \t")
                if line:
                    self.actions.put((self.active_session, line))
                if line == ":quit":
                    return
        except OSError:
            return

    def action(self):
        try:
            session, text = self.actions.get_nowait()
        except queue.Empty:
            return True
        if text == ":quit":
            return False
        if text == ":help":
            print(HELP, flush=True)
        elif text.startswith(":mark ") and len(text) <= 240:
            self.log.event("user_marker", label=text[6:].strip())
            print(f"Marked {text[6:].strip()!r}", flush=True)
        elif not self.local_action(session, text):
            self.execute_user_command(session, text)
        return True

    def local_action(self, session, text):
        return False

    def before_command(self, command):
        pass

    def execute_user_command(self, session, text):
        try:
            command = validate_command(text)
        except ValueError as error:
            print(f"Rejected: {error}", flush=True)
            self.log.event("input_rejected", reason=str(error))
            return
        if session is None or session != self.active_session:
            print("Command dropped: console was unavailable or connection changed.", flush=True)
            self.log.event("command_dropped", command=command, reason="connection_changed")
            return
        self.before_command(command)
        self.log.event("command_requested", command=command)
        reply = self.console.request(command)
        self.record_reply("manual_reply", command, reply)
        outcome = reply_outcome(reply.lines)
        print(f"{command}: {outcome}", flush=True)
        for line in reply.lines:
            print(f"  {line.text!r}", flush=True)
        if any(is_loading_line(line.text) for line in reply.lines):
            self.tracker.loading_hint(reply.ended_at)
            self.log.event("loading_hint", evidence="console")
        if outcome not in {"unknown_command", "error_or_usage"}:
            if command.startswith("demo_timescale "):
                self.tracker.expect_speed_change()
            elif command.startswith("demo_gototick "):
                self.tracker.expect_seek()
        # Separate manual evidence from poll-rate measurements.
        self.next_poll = time.perf_counter()
        return command, reply, outcome

    def record_reply(self, event, command, reply):
        self.log.event(
            event, at=reply.ended_at, command=command, sent_elapsed_s=self.log.elapsed(reply.sent_at),
            reply_latency_ms=round(reply.latency_ms, 3), outcome=reply_outcome(reply.lines),
            lines=[line.text for line in reply.lines],
        )

    def connect(self):
        self.log.session += 1
        self.log.event("connection_attempt", host=HOST, port=self.args.port)
        self.console.connect()
        self.log.event("tcp_connected")
        self.console.handshake()
        self.active_session = self.log.session
        self.log.event("console_ready")
        self.retry_delay = 1.0
        self.next_poll = time.perf_counter()
        print(f"TCP and echo handshake ready, connection {self.active_session}.", flush=True)

    def connection_failed(self, error):
        stage = ("request" if self.active_session else
                 "handshake" if self.console.sock is not None else "connect")
        delay = self.retry_delay
        self.active_session = None
        self.console.close()
        self.tracker.disconnected()
        self.retry_at = time.perf_counter() + delay
        self.retry_delay = min(10.0, delay * 2)
        self.log.event("disconnected", stage=stage, reason=str(error), retry_seconds=delay)
        print(f"{stage}: {error}; retry in {delay:g}s", flush=True)

    def poll(self):
        command = self.args.source
        for metrics in (self.window, self.total):
            metrics.polls += 1
        reply = self.console.request(command)
        self.record_reply("poll_reply", command, reply)
        sample = parse_observation(command, reply.lines)
        for metrics in (self.window, self.total):
            metrics.replies_ms.append(reply.latency_ms)
            if sample.tick is not None:
                metrics.add_tick(reply, sample.received_at)
        state = self.tracker.observe(sample, reply.ended_at)
        self.log.event(
            "sample", at=reply.ended_at, source=command, status=sample.kind, tick=sample.tick,
            tick_received_elapsed_s=(self.log.elapsed(sample.received_at)
                                     if sample.received_at is not None else None),
            demo_present=sample.demo_present, demo=sample.demo, total_ticks=sample.total_ticks,
            time_current=sample.time_current, time_total=sample.time_total,
            speed_reported=sample.speed_reported, **state,
        )
        if state["state"] != state["previous_state"] or state["events"]:
            print(f"{state['state']} tick={sample.tick} reported_speed={sample.speed_reported} "
                  f"evidence={sample.kind} events={state['events']}", flush=True)
        self.next_poll = max(reply.sent_at + self.args.interval, time.perf_counter())
        return sample, state, reply

    def report(self, now):
        summary = self.window.result(now)
        self.log.event("metrics_window", at=now, **summary)
        latency = summary["reply_latency_ms"]
        p95 = f"{latency['p95']:.1f}ms" if latency else "n/a"
        last = self.tracker.previous
        print(f"{self.tracker.state} tick={last.tick if last else None} | "
              f"{summary['tick_samples']}/{summary['polls_attempted']} ticks, "
              f"{summary['tick_sample_hz']:.2f}Hz, reply p95 {p95}", flush=True)
        self.window = Metrics(now)
        self.next_report = now + 5

    def run(self):
        self.log.event("run_started", schema_version=1, host=HOST, python=sys.version.split()[0],
                       mode="raw_info" if self.args.raw_info else "poll",
                       settings={key: getattr(self.args, key) for key in DEFAULTS})
        print(f"Logs: {self.log.directory.resolve()}", flush=True)
        if self.args.raw_info:
            self.run_raw_info()
            return
        if self.args.source == "demo_marktick":
            print("demo_marktick mode updates the game's demo mark on each poll.", flush=True)
        if self.args.interactive:
            print("Type :help for commands or :quit to stop.", flush=True)
            threading.Thread(target=self.read_input, daemon=True).start()
        reason = "duration_elapsed"
        try:
            while (now := time.perf_counter()) < self.stop_at:
                if now >= self.next_report:
                    self.report(now)
                try:
                    if not self.action():
                        reason = "quit"
                        break
                    if self.active_session is None:
                        if now >= self.retry_at:
                            self.connect()
                        else:
                            time.sleep(max(0, min(0.1, self.stop_at - now)))
                    elif now >= self.next_poll:
                        self.poll()
                    else:
                        self.console.idle(max(0, min(0.1, self.next_poll - now, self.stop_at - now)))
                except OSError as error:
                    self.connection_failed(error)
        except KeyboardInterrupt:
            reason = "interrupted"
        finally:
            self.console.close()
            now = time.perf_counter()
            self.log.event("run_finished", at=now, reason=reason, **self.total.result(now))
            print(f"Stopped. Logged {len(self.total.tick_times)} tick samples.", flush=True)

    def run_raw_info(self):
        self.log.session = 1
        self.log.event("connection_attempt", host=HOST, port=self.args.port)
        reason = "raw_capture_finished"
        try:
            self.console.connect()
            self.log.event("tcp_connected")
            self.console.capture_unframed_info()
        except OSError as error:
            reason = "raw_capture_socket_closed"
            self.log.event("raw_capture_error", reason=str(error))
            print(f"Raw capture ended: {error}", flush=True)
        except KeyboardInterrupt:
            reason = "interrupted"
        finally:
            self.console.close()
            self.log.event("run_finished", reason=reason, **self.total.result(time.perf_counter()))
        print("Raw capture stopped. See console.rx.bin and console_unsolicited events.", flush=True)


def main(argv=None):
    args = parse_args(argv)
    try:
        with RunLog(args.log_dir, args.show_raw) as log:
            Probe(args, log).run()
    except OSError as error:
        print(f"Could not write local logs: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
