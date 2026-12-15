"""Synthetic fixtures. These tests make no compatibility claim about CS2."""

import pytest
from src.demo.rounds import round_ticks_from_events

from src.connection.netcon import ConsoleLine, validate_command
from src.demo.telemetry import Observation, PlaybackTracker, parse_observation


def parse(*lines, source="demo_info"):
    return parse_observation(source, tuple(ConsoleLine(line, index / 10)
                                           for index, line in enumerate(lines)))


def test_info_parses_zero_tick_and_reported_speed_without_inventing_values():
    result = parse("[Demo] Demo contents for folder/test.dem:",
                   "[Demo] Currently playing 0 of 4096 ticks (0:00:00 / 0:00:32)",
                   "[Demo] at 0.50x speed")
    assert (result.demo, result.tick, result.total_ticks) == ("folder/test.dem", 0, 4096)
    assert result.demo_present is True
    assert result.received_at == 0.1
    assert result.time_current == "0:00:00"
    assert result.speed_reported == 0.5
    assert parse("Currently playing 24 of 4096 ticks").speed_reported is None


@pytest.mark.parametrize(
    "lines,expected",
    [
        ((), "no_direct_output"),
        (("Not playing a demo.",), "no_demo_reported"),
        (("Error - Not currently playing back a demo.",), "no_demo_reported"),
        (("Loading demo test.dem",), "loading_reported"),
        (("Unknown command: demo_info",), "unknown_command"),
        (("Usage: demo_info",), "error_or_usage"),
        (("FPS 128", "Tick 129"), "unrecognized_reply"),
        (("Currently playing 9 of 4 ticks",), "inconsistent_tick_range"),
        (("Currently playing 4 of 9 ticks", "Currently playing 5 of 9 ticks"), "ambiguous_reply"),
    ],
)
def test_invalid_or_unavailable_information_never_synthesizes_a_tick(lines, expected):
    result = parse(*lines)
    assert result.tick is None
    assert result.kind == expected


def test_marktick_keeps_its_own_coordinates_and_does_not_claim_demo_identity():
    result = parse("Marked tick 9921", source="demo_marktick")
    assert result.tick == 9921
    assert result.demo_present is None
    assert result.total_ticks is None
    assert parse("Marked tick 9921").tick is None


def test_marktick_preserves_demo_identity_when_present_in_reply():
    result = parse("Marked tick 18 in 'fixture.dem'", source="demo_marktick")
    assert result.tick == 18
    assert result.demo == "fixture.dem"
    assert result.demo_present is True
    assert result.total_ticks is None


def test_demo_info_metadata_does_not_supply_the_current_tick():
    result = parse("Demo contents for fixture.dem:",
                   "DemoFileHeader: demo_file_stamp: PBDEMS2",
                   "server_start_tick: 5216",
                   "DemoFileInfo: playback_time: 1710.625",
                   "playback_ticks: 109480",
                   "playback_frames: 109481",
                   "TrueView could not determine prediction time offset at sim tick 600. Not predicting.")
    assert result.kind == "demo_metadata_only"
    assert result.demo_present is True
    assert result.demo == "fixture.dem"
    assert result.total_ticks == 109480
    assert result.tick is None
    assert result.received_at is None
    tracker = PlaybackTracker(0.8, None)
    assert tracker.observe(result, 1)["state"] == "demo_loaded_tick_unavailable"
    assert tracker.previous is None


def test_conflicting_demo_header_and_idle_status_are_ambiguous():
    result = parse("Demo contents for fixture.dem:", "Error - Not currently playing back a demo.")
    assert result.kind == "ambiguous_reply"
    assert result.demo_present is None


def tick(value, now, *, speed=None, name="first.dem", total=9000):
    return Observation("tick", received_at=now, tick=value, total_ticks=total,
                       speed_reported=speed, demo=name, demo_present=True)


def test_pause_resume_requires_fresh_consecutive_ticks():
    tracker = PlaybackTracker(stall_seconds=0.8, tick_rate_hint=None)
    assert tracker.observe(tick(0, 0), 0)["state"] == "sampling"
    assert tracker.observe(tick(40, 0.5), 0.5)["state"] == "playing_inferred"
    assert tracker.observe(tick(40, 1), 1)["state"] == "tick_unchanged"
    assert tracker.observe(tick(40, 1.5), 1.5)["state"] == "pause_inferred"
    assert tracker.observe(tick(80, 2), 2)["events"] == ["resumed_inferred"]
    assert tracker.observe(Observation("unrecognized_reply"), 2.5)["state"] == "telemetry_unavailable"
    assert tracker.observe(tick(80, 3), 3)["state"] == "sampling"
    assert tracker.observe(tick(80, 4), 4)["state"] == "tick_stalled"


def test_loading_empty_demo_disconnect_and_new_demo_are_separate():
    tracker = PlaybackTracker(0.8, None)
    no_demo = Observation("no_demo_reported", demo_present=False)
    assert tracker.observe(no_demo, 1)["state"] == "no_demo"
    tracker.loading_hint(2)
    assert tracker.observe(no_demo, 3)["state"] == "loading_candidate"
    assert tracker.observe(tick(4, 4), 4)["state"] == "sampling"
    tracker.observe(tick(44, 4.5), 4.5)
    result = tracker.observe(tick(4, 5, name="second.dem"), 5)
    assert result["reason"] == "demo_identity_changed"
    assert result["state"] == "sampling"
    assert result["tick_delta"] is None
    tracker.disconnected()
    assert tracker.state == "disconnected"
    assert tracker.previous is None
    assert tracker.observe(tick(4, 6), 6)["state"] == "sampling"


def test_zero_tick_during_reported_loading_is_not_a_paused_sample():
    tracker = PlaybackTracker(0.8, None)
    tracker.loading_hint(1)
    result = tracker.observe(tick(0, 2), 2)
    assert result["state"] == "loading_candidate"
    assert result["reason"] == "zero_tick_during_loading"
    assert tracker.previous is None
    assert tracker.observe(tick(18, 3), 3)["state"] == "sampling"


def test_both_seek_directions_and_demo_end():
    tracker = PlaybackTracker(0.8, 80)
    tracker.observe(tick(100, 0), 0)
    assert tracker.observe(tick(2000, 0.5), 0.5)["state"] == "seek_candidate"
    assert tracker.observe(tick(200, 1), 1)["state"] == "seek_candidate"
    tracker.observe(tick(9000, 1.5), 1.5)
    assert tracker.observe(tick(9000, 2.5), 2.5)["state"] == "end_candidate"


def test_measure_speed_changes_with_a_non_default_tick_rate():
    tracker = PlaybackTracker(0.8, 80)
    tracker.observe(tick(0, 0), 0)
    for value, now in [(40, 0.5), (80, 1), (120, 1.5)]:
        result = tracker.observe(tick(value, now), now)
    assert result["speed_inferred"] == 1
    for value, now in [(200, 2), (280, 2.5), (360, 3)]:
        result = tracker.observe(tick(value, now), now)
    assert result["observed_ticks_per_second"] == 160
    assert result["speed_inferred"] == 2
    assert result["events"] == ["observed_tick_rate_changed"]
    tracker.observe(tick(400, 3.5, speed=1), 3.5)
    result = tracker.observe(tick(420, 4, speed=0.5), 4)
    assert result["events"] == ["reported_speed_changed"]


def test_no_rate_hint_yields_tick_slope_but_no_inferred_multiplier():
    tracker = PlaybackTracker(0.8, None)
    for index in range(4):
        result = tracker.observe(tick(index * 20, index / 2), index / 2)
    assert result["observed_ticks_per_second"] == 40
    assert result["speed_inferred"] is None


def test_requested_speed_change_is_not_a_seek_at_the_fourfold_boundary():
    tracker = PlaybackTracker(0.8, None)
    for index in range(4):
        tracker.observe(tick(100 + index * 16, index * 0.5), index * 0.5)
    tracker.expect_speed_change()

    for value, now in [(162, 1.9), (225, 2.39), (291, 2.9), (357, 3.396)]:
        result = tracker.observe(tick(value, now), now)
        assert result["state"] == "playing_inferred"
    assert result["events"] == ["observed_tick_rate_changed"]
    assert result["observed_ticks_per_second"] == pytest.approx(129.4, abs=2)

    tracker.expect_speed_change()
    tracker.expect_seek()
    assert tracker.observe(tick(1500, 3.9), 3.9)["state"] == "seek_candidate"


@pytest.mark.parametrize("command", [
    "playdemo bare;quit.dem", 'playdemo "test.dem"', "playdemo ../test.dem",
    r"playdemo C:\test.dem", "playdemo //host/test.dem", "demo_pause\nversion",
    "demo_info;quit", "demo_timescale nan", "demo_timescale 99",
    "demo_gototick -1", "demo_gototick 2147483648", "echo own-command",
])
def test_user_requests_cannot_send_arbitrary_console_commands(command):
    with pytest.raises(ValueError):
        validate_command(command)


@pytest.mark.parametrize("command", [
    "demo_info", "demo_pause", "demo_resume", "demo_togglepause", "demo_gototick 0",
    "demo_timescale", "demo_timescale 0.5", "playdemo demos/teamvoice_test.dem",
    "demo_marktick", "version",
])
def test_user_requests_support_all_probe_commands(command):
    assert validate_command(command) == command
def test_round_reader_filters_warmup_and_uses_the_latest_restart():
    assert round_ticks_from_events([
        {"tick": 0, "total_rounds_played": 0, "is_warmup_period": True},
        {"tick": 400, "total_rounds_played": 0, "is_warmup_period": False},
        {"tick": 800, "total_rounds_played": 0, "is_warmup_period": False},
        {"tick": 5800, "total_rounds_played": 1, "is_warmup_period": False},
        {"tick": 5800, "total_rounds_played": 1, "is_warmup_period": False},
    ]) == (800, 5800)
