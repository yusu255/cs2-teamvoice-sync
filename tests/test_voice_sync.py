"""Deterministic audio and session tests. No live game or audio device is used."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from probe import RunLog
from src.audio.vlc_player import VlcPlayer
from src.connection.netcon import ConsoleLine, Reply
from src.sync.controller import DemoFrame, Synchronizer
from src.sync.metrics import summarize
from src.sync.project import Project
from src.sync.session import SyncSession
from src.sync.timeline import Anchor, Timeline


class FakeAudio:
    def __init__(self, duration=200):
        self.duration = duration
        self.time = 0.0
        self.commands = []
        self.playing = False
        self.finished = False

    def ready(self):
        return True

    def position(self):
        return self.time

    def ended(self):
        return self.finished

    def seek(self, seconds):
        self.time = seconds
        self.commands.append(("seek", seconds))

    def set_rate(self, rate):
        self.commands.append(("rate", rate))

    def play(self):
        self.playing = True
        self.commands.append(("play",))

    def align(self, seconds, rate):
        self.finished = False
        self.seek(seconds)
        self.set_rate(rate)
        self.play()

    def pause(self):
        self.playing = False
        self.commands.append(("pause",))


def controller(duration=200):
    audio = FakeAudio(duration)
    events = []
    sync = Synchronizer(audio, lambda name, **fields: events.append((name, fields)))
    return sync, audio, events


def test_piecewise_anchors_support_clock_drift_offsets_and_boundaries():
    mapping = Timeline(
        (Anchor(100, 5), Anchor(200, 6.1), Anchor(300, 8, True), Anchor(400, 9.2)),
        100, ((230, 250),), -0.1,
    )
    assert mapping.target(50).seconds == pytest.approx(4.35)
    assert mapping.target(150).seconds == pytest.approx(5.45)
    assert mapping.target(150).seconds_per_tick == pytest.approx(.011)
    assert mapping.target(229).segment == 0
    assert mapping.target(230) is None
    assert mapping.target(250).seconds == pytest.approx(6.55)
    assert mapping.target(300).seconds == pytest.approx(7.9)
    assert mapping.target(300).segment == 1
    assert mapping.target(450).seconds == pytest.approx(9.7)
    assert Timeline((Anchor(40, 20),), 80).target(120).seconds == 21


def test_pause_resume_out_of_range_and_speed_change():
    sync, audio, _ = controller()
    mapping = Timeline((Anchor(100, 2), Anchor(200, 3.05)), 100)
    sync.update(DemoFrame(0, 100, 1, "playing"), mapping, 0)
    assert audio.commands == [("seek", 2), ("rate", pytest.approx(1.05)), ("play",)]
    audio.time = 2.26
    sync.update(DemoFrame(.25, 125, 1, "playing"), mapping, .25)
    assert len(audio.commands) == 3

    sync.update(DemoFrame(.50, 125, 1, "paused"), mapping, .50)
    assert not audio.playing
    assert ("pause",) in audio.commands
    paused_commands = len(audio.commands)
    sync.update(DemoFrame(.75, 125, 1, "paused"), mapping, .75)
    assert len(audio.commands) == paused_commands

    sync.update(DemoFrame(1, 135, .5, "playing"), mapping, 1)
    assert audio.commands[-2] == ("rate", pytest.approx(.525))
    assert audio.playing
    sync.update(DemoFrame(1.25, 150, 2, "playing"), mapping, 1.25)
    assert audio.commands[-1] == ("rate", pytest.approx(2.1))
    sync.update(DemoFrame(1.5, 25_000, 2, "playing"), mapping, 1.5)
    assert sync.state == "outside_audio"
    assert not audio.playing


def test_controller_soft_drift_then_repeated_hard_drift_and_stale_tick():
    sync, audio, _ = controller()
    mapping = Timeline((Anchor(0, 0),), 100)
    sync.update(DemoFrame(0, 100, 1, "playing"), mapping, 0)
    audio.time = 1.88
    sync.update(DemoFrame(1, 200, 1, "playing"), mapping, 1)
    assert audio.commands[-1] == ("rate", pytest.approx(1.04))

    audio.time = 2.10
    sync.update(DemoFrame(1.25, 250, 1, "playing"), mapping, 1.25)
    assert len([c for c in audio.commands if c[0] == "seek"]) == 1
    audio.time = 2.25
    sync.update(DemoFrame(1.5, 275, 1, "playing"), mapping, 1.5)
    assert audio.commands[-3] == ("seek", 2.75)

    sync.update(DemoFrame(1.5, 275, 1, "playing"), mapping, 2.25)
    assert sync.state == "stale_tick"
    assert not audio.playing


def test_gap_and_segment_changes_align_without_continual_seeks():
    sync, audio, _ = controller(50)
    mapping = Timeline((Anchor(0, 0), Anchor(100, 4, True)), 100, ((50, 80),))
    sync.update(DemoFrame(0, 25, 1, "playing"), mapping, 0)
    sync.update(DemoFrame(.25, 50, 1, "playing"), mapping, .25)
    assert sync.state == "timeline_gap"
    assert not audio.playing
    sync.update(DemoFrame(.5, 80, 1, "playing"), mapping, .5)
    sync.update(DemoFrame(.75, 104, 1, "playing"), mapping, .75)
    assert [c[1] for c in audio.commands if c[0] == "seek"] == pytest.approx([.25, .8, 4.04])


def test_decoder_end_does_not_restart_until_demo_rewinds():
    sync, audio, _ = controller()
    mapping = Timeline((Anchor(0, 0),), 100)
    sync.update(DemoFrame(0, 100, 1, "playing"), mapping, 0)
    audio.finished = True
    sync.update(DemoFrame(.25, 125, 1, "playing"), mapping, .25)
    sync.update(DemoFrame(.5, 150, 1, "playing"), mapping, .5)
    assert not audio.playing
    assert sync.state == "audio_ended"
    assert len([c for c in audio.commands if c[0] == "seek"]) == 1
    sync.update(DemoFrame(.75, 90, 1, "playing"), mapping, .75)
    assert audio.playing and audio.commands[-3] == ("seek", .9)


def test_old_decoder_eof_does_not_silence_reentry_from_before_the_recording():
    sync, audio, _ = controller(45)
    mapping = Timeline((Anchor(1000, 5),), 64)
    sync.update(DemoFrame(0, 3500, 1, "playing"), mapping, 0)
    audio.finished = True
    sync.update(DemoFrame(.25, 3574, 1, "playing"), mapping, .25)
    sync.update(DemoFrame(.5, 130, 1, "playing"), mapping, .5)
    assert sync.state == "outside_audio"
    sync.update(DemoFrame(.75, 692, 1, "playing"), mapping, .75)
    assert audio.playing
    assert audio.commands[-3] == ("seek", .1875)


def test_explicit_seek_rearms_audio_after_a_premature_decoder_eof():
    sync, audio, _ = controller(45)
    mapping = Timeline((Anchor(1000, 5),), 64)
    sync.update(DemoFrame(0, 690, 1, "playing"), mapping, 0)
    audio.finished = True
    sync.update(DemoFrame(.25, 692, 1, "playing"), mapping, .25)
    assert sync.state == "audio_ended"
    sync.reset_alignment("seeking", .5)
    sync.update(DemoFrame(.75, 801, 1, "playing"), mapping, .75)
    assert audio.playing
    assert audio.commands[-3] == ("seek", 1.890625)


def test_vlc_restarts_a_finished_input_before_preparing_it():
    backend = VlcPlayer.__new__(VlcPlayer)
    backend.vlc = SimpleNamespace(State=SimpleNamespace(
        NothingSpecial="idle", Stopped="stopped", Ended="ended", Error="error",
    ))
    backend.player = Mock()
    backend.player.get_state.return_value = "ended"
    backend.player.play.return_value = 0
    backend.warming_since = None
    backend.clock_position = (45, 45)
    backend.background_muted = False

    assert backend.ready() is False
    assert backend.player.method_calls.index(call.stop()) < backend.player.method_calls.index(call.play())
    assert backend.clock_position is None


def test_background_mute_preserves_volume_and_respects_alignment_mute():
    backend = VlcPlayer.__new__(VlcPlayer)
    backend.player = Mock()
    backend.volume = 75
    backend.muted = False
    backend.background_muted = False
    backend.pending_alignment = None

    backend.set_background_muted(True)
    assert backend.player.method_calls == [call.audio_set_volume(0), call.audio_set_mute(True)]
    backend.player.reset_mock()
    backend.set_volume(42)
    assert backend.player.method_calls == []

    backend._mute(False)  # Alignment can finish while the game is still in the background.
    backend.player.audio_set_volume.assert_called_with(0)
    backend.player.audio_set_mute.assert_called_with(True)
    backend.set_background_muted(False)
    backend.player.audio_set_volume.assert_called_with(42)
    backend.player.audio_set_mute.assert_called_with(False)

    backend.set_background_muted(True)
    backend.pause()
    backend.set_background_muted(False)
    backend.player.audio_set_volume.assert_called_with(0)
    backend.player.audio_set_mute.assert_called_with(True)


def test_metrics_exclude_pause_and_settling_and_report_seek_requests(tmp_path):
    path = tmp_path / "events.jsonl"
    rows = [
        dict(event="sync_seek_requested", elapsed_s=1.0),
        dict(event="sync_seek_landed", elapsed_s=1.4, target_tick=100, landing_ms=400),
        dict(event="audio_sync", elapsed_s=1.5, action="align", state="playing", settling=True,
             wall_error_ms=2000),
        dict(event="audio_sync", elapsed_s=2.2, action="none", state="playing", settling=False,
             wall_error_ms=-35),
        dict(event="audio_sync", elapsed_s=2.5, action="none", state="paused", settling=False,
             wall_error_ms=150),
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    report = summarize(path)
    assert report["internal_wall_error_samples"] == 1
    assert report["internal_wall_error_ms"]["p95"] == 35
    assert report["seek_alignment_requests"] == [
        dict(target_tick=100, tick_reply_ms=400, audio_alignment_requested_ms=500),
    ]


def test_project_roundtrip_and_invalid_anchor_order(tmp_path):
    recording = tmp_path / "车队.flac"
    recording.touch()
    path = tmp_path / "review.json"
    p = Project(path, "sample.dem", recording, 80, 125, (Anchor(10, 1), Anchor(100, 3)),
                ((30, 40),), (10, 50))
    p.save(create=True)
    assert json.loads(path.read_text(encoding="utf-8"))["audio"] == recording.name
    assert Project.load(path) == p
    assert Project.load(path).with_anchor(Anchor(100, 4)).anchors[-1].audio_seconds == 4
    with pytest.raises(ValueError, match="must increase"):
        p.with_anchor(Anchor(100, 0.5))
    p.with_anchor(Anchor(100, 0.5, True)).save()
    assert Project.load(path).anchors[-1].new_segment
    with pytest.raises(FileExistsError):
        p.save(create=True)


@pytest.mark.parametrize("seek_source", ("console_command", "native_forward"))
def test_session_uses_verified_metadata_and_waits_for_seek_destination(tmp_path, monkeypatch, seek_source):
    class Clock:
        now = 0.0

        def read(self):
            return self.now

    class FakeConsole:
        sock = object()
        tick = 100

        def request(self, command):
            sent = clock.now - 0.01
            if command == "demo_info":
                lines = ["Demo contents for sample.dem:", "playback_ticks: 60000",
                         "DemoFileInfo: playback_time: 600.000"]
            elif command == "demo_marktick":
                lines = [f"Marked tick {self.tick} in 'sample.dem'"]
            else:
                lines = []
            return Reply(tuple(ConsoleLine(line, clock.now) for line in lines), sent, clock.now)

        def close(self):
            pass

    clock = Clock()
    monkeypatch.setattr("time.perf_counter", clock.read)
    args = SimpleNamespace(port=2121, source="demo_marktick", interval=.25, response_timeout=.85,
                           stall_seconds=.8, tick_rate_hint=None, duration=None)
    audio = FakeAudio(duration=1000)
    project = Project(tmp_path / "project.json", "sample.dem", Path("voice.wav"),
                      anchors=(Anchor(0, 0),))
    with RunLog(tmp_path, False) as log:
        run = SyncSession(args, log, project, audio)
        run.console = FakeConsole()
        run.active_session = 1
        for index in range(5):
            clock.now += .25
            run.console.tick = 100 + 25 * index
            run.poll()
        assert run.tick_rate == 100
        assert audio.playing

        if seek_source == "console_command":
            run.execute_user_command(1, "demo_gototick 30000")
        else:
            run.unsolicited(ConsoleLine(
                "Demo Skipping: skipping forward to demo tick 30000 (game tick 35216) from current 200 (5416)",
                clock.now,
            ))
        assert not audio.playing
        clock.now += .25
        run.console.tick = 29379
        run.poll()
        assert run.pending_seek is not None and not audio.playing
        clock.now += .25
        run.console.tick = 30000
        run.poll()
        clock.now += .25
        run.console.tick = 30025
        run.poll()
        assert run.pending_seek is None and audio.playing
        seeks = [c[1] for c in audio.commands if c[0] == "seek"]
        assert seeks[-1] == pytest.approx(300.25, abs=.02)
        assert all(s < 10 or s >= 300 for s in seeks)
        run.connection_failed(OSError("test disconnect"))
        assert not audio.playing and run.sync.state == "disconnected"
