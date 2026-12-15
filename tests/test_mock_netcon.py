"""Loopback-only integration tests with a synthetic TCP console."""

import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from probe import DEFAULTS, Probe, RunLog, parse_args
from src.connection.netcon import NetConsole, ProtocolError
from src.demo.telemetry import parse_observation


class MockConsole:
    def __init__(self, handler, connections=1):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()
        self.server.settimeout(4)
        self.port = self.server.getsockname()[1]
        self.errors = []
        self.thread = threading.Thread(target=self.serve, args=(handler, connections), daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.thread.join(6)
        self.server.close()
        assert not self.thread.is_alive()
        assert not self.errors, self.errors

    def serve(self, handler, connections):
        try:
            for index in range(connections):
                peer, _ = self.server.accept()
                with peer, peer.makefile("rb") as commands:
                    peer.settimeout(5)
                    handler(peer, commands, index)
        except Exception as error:
            self.errors.append(error)


def echo(peer, command):
    assert command.startswith("echo ")
    peer.sendall(("[Console] " + command.split(" ", 1)[1] + "\r\n").encode("ascii"))


def test_framing_ignores_unsolicited_tick_and_handles_split_packets():
    def handler(peer, commands, _):
        requests = (line.decode("ascii").strip() for line in commands)
        peer.sendall(b"Currently playing 994 of 999 ticks\r\n")
        echo(peer, next(requests))
        echo(peer, next(requests))
        echo(peer, next(requests))
        assert next(requests) == "demo_info"
        peer.sendall(b"[Demo] Demo contents for fixture.dem:\r\nCurrently pla")
        time.sleep(0.02)
        peer.sendall(b"ying 12 of 999 ticks\r\n")
        echo(peer, next(requests))

    raw, unsolicited = [], []
    with MockConsole(handler) as mock:
        console = NetConsole(mock.port, 0.8, lambda data, at: raw.append(data),
                             unsolicited.append, lambda *_: None)
        console.connect()
        try:
            console.handshake()
            reply = console.request("demo_info")
        finally:
            console.close()

    sample = parse_observation("demo_info", reply.lines)
    assert sample.tick == 12
    assert sample.demo == "fixture.dem"
    assert 0 <= (sample.received_at - reply.sent_at) * 1000 <= reply.latency_ms
    assert unsolicited[0].text == "Currently playing 994 of 999 ticks"
    assert b"Currently playing 12 of 999 ticks\r\n" in b"".join(raw)


def test_timely_tick_without_end_echo_is_not_a_completed_sample():
    def handler(peer, commands, _):
        requests = (line.decode("ascii").strip() for line in commands)
        echo(peer, next(requests))
        echo(peer, next(requests))
        echo(peer, next(requests))
        assert next(requests) == "demo_info"
        peer.sendall(b"Currently playing 321 of 999 ticks\r\n")
        assert next(requests).startswith("echo ")
        time.sleep(0.3)

    with MockConsole(handler) as mock:
        console = NetConsole(mock.port, 0.15, lambda *_: None, lambda _: None, lambda *_: None)
        console.connect()
        try:
            console.handshake()
            with pytest.raises(ProtocolError, match="end echo"):
                console.request("demo_info")
        finally:
            console.close()


def test_probe_logs_reply_metrics_raw_bytes_and_reconnects_without_prior_tick(tmp_path):
    def handler(peer, commands, connection):
        count = 0
        for line in commands:
            command = line.decode("ascii").strip()
            if command.startswith("echo "):
                echo(peer, command)
                if count == 2 and connection == 0:
                    return
            elif command == "demo_info":
                count += 1
                tick = connection * 300 + count * 40
                peer.sendall(f"[Demo] Currently playing {tick} of 999 ticks\r\n".encode("ascii"))

    with MockConsole(handler, connections=2) as mock:
        args = parse_args(["--offline-demo", "--port", str(mock.port), "--interval", "0.15",
                           "--duration", "2.1", "--response-timeout", "0.5"])
        with RunLog(tmp_path, False) as log:
            Probe(args, log).run()
            directory = log.directory

    rows = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    assert [row["connection_id"] for row in rows if row["event"] == "console_ready"] == [1, 2]
    assert any(row["event"] == "disconnected" and row["stage"] == "request" for row in rows)
    samples = [row for row in rows if row["event"] == "sample"]
    first = next(row for row in samples if row["connection_id"] == 2)
    assert first["tick"] == 340
    assert first["state"] == "sampling"
    assert first["tick_delta"] is None
    summary = rows[-1]
    assert summary["event"] == "run_finished"
    assert summary["tick_samples"] == len(samples)
    assert summary["tick_sample_hz"] > 0
    assert 0 <= summary["tick_latency_ms"]["p95"] <= summary["reply_latency_ms"]["p95"]
    raw = (directory / "console.rx.bin").read_bytes()
    chunks = [row for row in rows if row["event"] == "raw_rx"]
    assert chunks[0]["offset"] == 0
    assert chunks[-1]["offset"] + chunks[-1]["size"] == len(raw)
    assert b"Currently playing 340 of 999 ticks\r\n" in raw


def test_config_uses_cli_overrides_and_has_no_remote_host_setting(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**DEFAULTS, "interval": 0.25}), encoding="utf-8")
    args = parse_args(["--offline-demo", "--config", str(path), "--interval", "0.2"])
    assert args.interval == 0.2
    path.write_text('{"host": "192.0.2.1"}', encoding="utf-8")
    with pytest.raises(SystemExit) as rejected:
        parse_args(["--offline-demo", "--config", str(path)])
    assert rejected.value.code == 2


def test_cli_exits_with_interactive_stdin_still_open(tmp_path):
    project = Path(__file__).resolve().parents[1]
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = str(reserved.getsockname()[1])
        command = [sys.executable, "-B", str(project / "probe.py"), "--offline-demo",
                   "--interactive", "--port", port, "--response-timeout", "0.5",
                   "--duration", "0.8", "--log-dir", str(tmp_path)]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                assert process.wait(timeout=6) == 0
            finally:
                if process.poll() is None:
                    process.kill()
            stdout, stderr = process.communicate(timeout=2)
        assert "Stopped." in stdout
        assert not stderr


def test_raw_info_keeps_bytes_without_emitting_a_tick_sample(tmp_path):
    def handler(peer, commands, _):
        assert commands.readline() == b"demo_info\n"
        peer.sendall(b"Currently playing 22 of 100 ticks\r\n")
        assert commands.read() == b""

    with MockConsole(handler) as mock:
        args = parse_args(["--offline-demo", "--port", str(mock.port), "--raw-info",
                           "--response-timeout", "0.2"])
        with RunLog(tmp_path, False) as log:
            Probe(args, log).run()
            directory = log.directory

    rows = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    assert (directory / "console.rx.bin").read_bytes() == b"Currently playing 22 of 100 ticks\r\n"
    assert not any(row["event"] in {"sample", "console_ready"} for row in rows)
    assert rows[-1]["tick_samples"] == 0
