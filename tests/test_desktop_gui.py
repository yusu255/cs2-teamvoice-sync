"""Exercise the desktop window against a synthetic CS2 loopback console."""

from dataclasses import replace
import os
import sys
import time

import pytest

from src.connection.netcon import FLASH_OPACITY_SETTING, validate_command
from src.sync.project import Project
from src.sync.timeline import Anchor
from test_mock_netcon import MockConsole, echo
from test_voice_sync import FakeAudio

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QFileDialog, QPushButton

from src.ui import foreground
from src.ui.audio_preview import AudioPreviewThread
from src.ui.hotkey import windows_hotkey
from src.ui.panels import AnchorDialog, NumericStepper, TimelineSlider, offset_input, parse_recording_time
from src.ui.window import ReviewHeader, ReviewWindow, demo_command
from src.ui.worker import SessionThread, Snapshot


@pytest.fixture(scope="module")
def qt():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


class DesktopAudio(FakeAudio):
    latest = None

    def __init__(self, *args, **kwargs):
        super().__init__(2000)
        self.closed = False
        type(self).latest = self

    def set_volume(self, value):
        self.commands.append(("volume", value))

    def set_background_muted(self, muted):
        self.commands.append(("background_mute", muted))

    def close(self):
        self.closed = True


class FixtureThread(SessionThread):
    player_class = DesktopAudio


class PreviewAudio(DesktopAudio):
    pass


class FixturePreview(AudioPreviewThread):
    player_class = PreviewAudio
    foreground_check = staticmethod(lambda: foreground.ReviewFocus.COMPANION)


def wait_until(predicate, timeout=5):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    assert predicate()


def test_quoted_local_demo_paths_are_safe_and_preserve_existing_names():
    expected = 'playdemo "E:/回放目录/first map.dem"'
    assert demo_command(r"E:\回放目录\first map.dem") == expected
    assert demo_command(r"replays\sample.dem") == "playdemo replays/sample.dem"
    for command in (
        'playdemo "E:/sample;quit.dem"',
        'playdemo "E:/first/../sample.dem"',
        'playdemo "//host/shared/sample.dem"',
        'playdemo "E:/first.dem"\nversion',
    ):
        with pytest.raises(ValueError):
            validate_command(command)


def test_demo_display_commands_accept_only_the_switch_values():
    for setting, on in (
        ("spec_show_xray", 1), ("sv_showimpacts", 2), ("sv_grenade_trajectory_time_spectator", 3),
    ):
        for command in (setting, f"{setting} 0", f"{setting} {on}"):
            assert validate_command(command) == command
        for command in (f"{setting} 4", f"{setting} {on};quit", f"{setting} {on}\nversion"):
            with pytest.raises(ValueError):
                validate_command(command)


def test_spectator_flash_opacity_accepts_only_the_supported_range():
    assert validate_command(FLASH_OPACITY_SETTING) == FLASH_OPACITY_SETTING
    for value in ("0.2", "0.61", "1", "1.000"):
        command = f"{FLASH_OPACITY_SETTING} {value}"
        assert validate_command(command) == command
    for value in ("0", "0.199", "1.001", "2", "NaN", "1;quit"):
        with pytest.raises(ValueError):
            validate_command(f"{FLASH_OPACITY_SETTING} {value}")


def test_global_hotkey_maps_keys_and_rejects_reserved_f12():
    assert windows_hotkey(QKeySequence("Ctrl+Alt+T")) == (0x0003, ord("T"))
    assert windows_hotkey(QKeySequence("F8")) == (0, 0x77)
    with pytest.raises(ValueError, match="F12"):
        windows_hotkey(QKeySequence("Ctrl+F12"))
    with pytest.raises(ValueError):
        windows_hotkey(QKeySequence("A"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows foreground lookup")
def test_review_audio_allows_own_window_and_cs2_only(monkeypatch):
    from ctypes import cast, wintypes

    active_pid = foreground.getpid()
    executable = "cs2.exe"

    def get_pid(window, pid):
        cast(pid, wintypes.LPDWORD).contents.value = active_pid
        return 1

    def get_image(process, flags, buffer, size):
        buffer.value = executable
        return True

    monkeypatch.setattr(foreground._user32, "GetForegroundWindow", lambda: 1)
    monkeypatch.setattr(foreground._user32, "GetWindowThreadProcessId", get_pid)
    monkeypatch.setattr(foreground._kernel32, "OpenProcess", lambda *_: 1)
    monkeypatch.setattr(foreground._kernel32, "QueryFullProcessImageNameW", get_image)
    monkeypatch.setattr(foreground._kernel32, "CloseHandle", lambda _: True)
    monkeypatch.setattr(foreground, "_covers_monitor", lambda _: False)
    executable = "pythonw.exe"
    assert foreground.review_focus() is foreground.ReviewFocus.COMPANION
    active_pid += 1
    executable = r"C:\Games\Counter-Strike 2\cs2.exe"
    assert foreground.review_focus() is foreground.ReviewFocus.CS2
    monkeypatch.setattr(foreground, "_covers_monitor", lambda _: True)
    assert foreground.review_focus() is foreground.ReviewFocus.CS2_FULLSCREEN
    executable = "notepad.exe"
    assert foreground.review_focus() is foreground.ReviewFocus.OTHER


@pytest.mark.skipif(sys.platform != "win32", reason="Windows monitor geometry")
def test_fullscreen_detection_uses_the_window_monitor_and_excludes_captions(monkeypatch):
    from ctypes import POINTER, cast, wintypes

    bounds = (-1920, 0, 0, 1080)
    style = 0

    def get_monitor(monitor, info):
        cast(info, POINTER(foreground.MonitorInfo)).contents.monitor = wintypes.RECT(-1920, 0, 0, 1080)
        return True

    def get_window(window, rect):
        target = cast(rect, wintypes.LPRECT).contents
        target.left, target.top, target.right, target.bottom = bounds
        return True

    monkeypatch.setattr(foreground._user32, "GetWindowLongW", lambda *_: style)
    monkeypatch.setattr(foreground._user32, "MonitorFromWindow", lambda *_: 1)
    monkeypatch.setattr(foreground._user32, "GetWindowRect", get_window)
    monkeypatch.setattr(foreground._user32, "GetMonitorInfoW", get_monitor)
    assert foreground._covers_monitor(1)
    style = foreground.WS_CAPTION
    assert not foreground._covers_monitor(1)
    style = 0
    bounds = (-1920, 0, 0, 1040)
    assert not foreground._covers_monitor(1)


def test_timeline_clicks_and_drags_commit_only_when_released(qt):
    slider = TimelineSlider()
    slider.resize(320, 26)
    slider.setRange(0, 10000)
    slider.show()
    qt.processEvents()
    committed = []
    slider.sliderReleased.connect(lambda: committed.append(slider.value()))
    y = slider.height() // 2
    left = Qt.MouseButton.LeftButton
    try:
        QTest.mouseClick(slider, left, pos=QPoint(270, y))
        assert len(committed) == 1 and 8000 < committed[-1] < 9000

        QTest.mousePress(slider, left, pos=QPoint(270, y))
        QTest.mouseMove(slider, QPoint(200, y))
        QTest.mouseMove(slider, QPoint(90, y))
        assert len(committed) == 1
        QTest.mouseRelease(slider, left, pos=QPoint(90, y))
        assert len(committed) == 2 and 2400 < committed[-1] < 3300
    finally:
        slider.close()


def test_clear_step_buttons_keep_the_original_numeric_rules(qt):
    offset = offset_input()
    offset.setRange(-25, 25)
    stepper = NumericStepper(offset, "全局音频偏移")
    assert (stepper.down.text(), stepper.up.text()) == ("−", "+")
    stepper.up.click()
    assert offset.value() == 25 and not stepper.up.isEnabled()
    stepper.down.click()
    assert offset.value() == 0
    offset.setEnabled(False)
    assert not stepper.down.isEnabled() and not stepper.up.isEnabled()
    offset.setEnabled(True)
    assert stepper.down.isEnabled() and stepper.up.isEnabled()
    offset.setReadOnly(True)
    assert not stepper.down.isEnabled() and not stepper.up.isEnabled()

    seconds = QDoubleSpinBox()
    seconds.setDecimals(3)
    seconds.setSingleStep(.125)
    time_stepper = NumericStepper(seconds, "录音秒数")
    time_stepper.up.click()
    assert seconds.value() == .125
    time_stepper.down.click()
    assert seconds.value() == 0 and not time_stepper.down.isEnabled()


@pytest.mark.parametrize(("timecode", "seconds"), [
    ("18.250", 18.25), ("04:12.350", 252.35), ("01：02：03.250", 3723.25),
])
def test_recording_timecode_conversion(timecode, seconds):
    assert parse_recording_time(timecode) == pytest.approx(seconds)


def test_invalid_recording_timecode_does_not_change_anchor_position():
    with pytest.raises(ValueError):
        parse_recording_time("04:72.350")


def test_connection_button_points_to_the_unchecked_offline_confirmation(qt, tmp_path):
    window = ReviewWindow(logs=tmp_path, offline=False)
    window.show()
    try:
        window.top_link.click()
        assert window.worker is None
        assert window.tabs.currentIndex() == 1
        assert window.files.connect_hint.isVisible()
        assert "勾选上方的离线确认" in window.files.connect_hint.text()
        window.files.offline.setChecked(True)
        assert not window.files.connect_hint.isVisible()
        window.files.connect.click()
        assert "选择 Demo 和录音" in window.files.connect_hint.text()
    finally:
        window.close()


def test_frameless_window_keeps_maximize_resize_and_hotkey_controls(qt):
    window = ReviewWindow()
    window.show()
    qt.processEvents()
    left = Qt.MouseButton.LeftButton
    try:
        normal_geometry = window.geometry()
        header = window.findChild(ReviewHeader)
        close = next(control for control in header.findChildren(QPushButton) if control.property("role") == "windowClose")
        assert close.mapTo(window, close.rect().topRight()) == window.rect().topRight()
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        QTest.mouseDClick(header, left, pos=QPoint(120, 12))
        qt.processEvents()
        assert window.isMaximized() and not window.resize_grip.isVisible()
        window.maximize_button.click()
        qt.processEvents()
        assert not window.isMaximized() and window.geometry() == normal_geometry

        grip = window.resize_grip
        assert grip.isVisible()
        start = grip.rect().bottomRight()
        assert grip.mapTo(window, start) == window.rect().bottomRight()
        QTest.mousePress(grip, left, pos=start)
        QTest.mouseMove(grip, start + QPoint(25, 15))
        QTest.mouseRelease(grip, left)
        qt.processEvents()
        assert window.width() == normal_geometry.width() + 25
        assert window.height() == normal_geometry.height() + 15
        assert grip.mapTo(window, grip.rect().bottomRight()) == window.rect().bottomRight()

        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert close.mapTo(window, close.rect().topRight()) == window.rect().topRight()
        window.hotkey.activate()
        assert window.isMinimized()
        window.hotkey.activate()
        assert window.isVisible() and not window.isMinimized()
        QTest.mouseClick(close, left, pos=close.rect().topRight())
        assert not window.isVisible()
    finally:
        window.close()


@pytest.mark.parametrize("fullscreen", [False, True])
def test_hotkey_applies_fullscreen_layer_and_keeps_game_focus(qt, monkeypatch, fullscreen):
    window = ReviewWindow()
    window.snapshot = Snapshot(connection=1, tick=6300)
    window.showMinimized()
    focus = foreground.ReviewFocus.CS2_FULLSCREEN if fullscreen else foreground.ReviewFocus.CS2
    monkeypatch.setattr("src.ui.window.review_focus", lambda: focus)
    activations = []
    layers = []
    monkeypatch.setattr(window, "activateWindow", lambda: activations.append(True))
    monkeypatch.setattr(window, "_apply_review_layer", layers.append)
    try:
        window.hotkey.activate()
        assert window.isVisible() and not window.isMinimized()
        assert activations == ([] if fullscreen else [True])
        assert layers[-1] is fullscreen
        assert not window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        window.hotkey.activate()
        assert window.isMinimized()
        monkeypatch.setattr("src.ui.window.review_focus", lambda: foreground.ReviewFocus.OTHER)
        activations.clear()
        window.hotkey.activate()
        assert activations == [True]
        assert layers[-1] is False
    finally:
        window.close()


def test_add_anchor_keeps_existing_mark_and_validates_before_saving(qt, tmp_path):
    recording = tmp_path / "test.wav"
    recording.touch()
    first = Anchor(1000, 5.0)
    second = Anchor(2280, 25.0)
    project = Project(tmp_path / "review.teamvoice.json", "teamvoice_test.dem", recording, 64,
                      anchors=(first,))
    project.save(create=True)
    window = ReviewWindow(initial_path=project.path, logs=tmp_path / "logs")
    window.tabs.setCurrentIndex(2)
    window.show()
    issues = []

    def enter_mark():
        dialog = window.findChild(AnchorDialog)
        if dialog is None:
            return
        try:
            dialog.tick.setValue(second.tick)
            dialog.seconds.setValue(first.audio_seconds)
            dialog.accept()
            issues.append(dialog.validation_message.text())
            dialog.seconds.setValue(second.audio_seconds)
            dialog.accept()
        finally:
            if dialog.isVisible():
                dialog.reject()

    try:
        QTimer.singleShot(0, enter_mark)
        window.calibration.add_anchor.click()
        assert issues == ["同一分段内，Tick 越大，录音位置也应越晚。请检查录音秒数。"]
        assert window.project.anchors == (first, second)
        assert window.calibration.anchors.rowCount() == 2
        window.files.save.click()
        assert Project.load(project.path).anchors == (first, second)
        window._load_project(project.path)
        assert window.calibration.anchors.rowCount() == 2
    finally:
        window.dirty = False
        window.close()


def test_preview_seeks_and_saves_an_anchor_without_entering_a_timecode(qt, tmp_path):
    audio = tmp_path / "voice.wav"
    audio.touch()
    project = Project(tmp_path / "review.teamvoice.json", "sample.dem", audio, 64)
    project.save(create=True)
    window = ReviewWindow(initial_path=project.path, logs=tmp_path / "logs", offline=True)
    window.preview_class = FixturePreview
    window.tabs.setCurrentIndex(2)
    window.show()
    cal = window.calibration
    try:
        cal.preview_audio.click()
        wait_until(cal.preview_play.isEnabled)
        assert not cal.preview_anchor.isEnabled()
        assert window.preview_snapshot.duration == 2000
        window.snapshot = Snapshot(connection=1, mode="paused", tick=5587)
        window._refresh()
        cal.preview_timeline.setValue(12345)
        wait_until(lambda: window.preview_snapshot.position == 12.345 and cal.preview_anchor.isEnabled())
        cal.preview_play.click()
        wait_until(lambda: window.preview_snapshot.playing and cal.preview_anchor.isEnabled())
        cal.preview_anchor.click()
        wait_until(lambda: not window.preview_snapshot.playing)
        assert window.project.anchors == (Anchor(5587, 12.345),)
        assert cal.anchors.rowCount() == 1
        cal.preview_anchor.click()
        assert "已有锚点" in window.notice.text() and cal.anchors.rowCount() == 1
        window.files.save.click()
        assert Project.load(project.path).anchors == (Anchor(5587, 12.345),)
        window.tabs.setCurrentIndex(0)
        wait_until(lambda: window.preview_worker is None)
        assert PreviewAudio.latest.closed
    finally:
        window.dirty = False
        window.close()
        wait_until(lambda: window.preview_worker is None)


def test_offline_connection_disables_trueview_once_and_handles_rejection_on_reconnect(qt, tmp_path):
    audio = tmp_path / "voice.wav"
    audio.touch()
    project = Project(tmp_path / "review.teamvoice.json", "sample.dem", audio, 64)
    project.save(create=True)
    requests = [[], []]

    def handler(peer, stream, index):
        disconnect = False
        for packet in stream:
            command = packet.decode("ascii").strip()
            if command.startswith("echo "):
                echo(peer, command)
                if disconnect:
                    return
                continue
            requests[index].append(command)
            if command == "cl_demo_predict" and index == 0:
                peer.sendall(b"cl_demo_predict = 0\r\n")
            elif command == "cl_demo_predict 0" and index == 1:
                peer.sendall(b"Unknown command: cl_demo_predict\r\n")
            elif command == "demo_marktick":
                peer.sendall(b"Error - Not currently playing back a demo.\r\n")
                disconnect = index == 0

    with MockConsole(handler, connections=2) as console:
        window = ReviewWindow(initial_path=project.path, logs=tmp_path / "logs", offline=True)
        window.worker_class = FixtureThread
        window.files.port.setValue(console.port)
        try:
            window.files.connect.click()
            wait_until(lambda: window.snapshot.connection == 2 and "demo_marktick" in requests[1])
            assert requests[0] == ["cl_demo_predict 0", "cl_demo_predict", "demo_marktick"]
            assert requests[1][0] == "cl_demo_predict 0" and requests[1].count("cl_demo_predict 0") == 1
            assert "未能确认 TrueView 已关闭" in window.notice.text()
        finally:
            if window.worker is not None:
                window.worker.request_stop()
                wait_until(lambda: window.worker is None)
            window.close()


def test_resume_remembers_each_project_and_loads_the_demo_before_seeking(qt, tmp_path):
    audio = tmp_path / "voice.wav"
    audio.touch()
    project = Project(tmp_path / "first.teamvoice.json", "sample.dem", audio, 64)
    other = replace(project, path=tmp_path / "second.teamvoice.json")
    project.save(create=True)
    other.save(create=True)
    requests = [[], []]

    def handler(peer, stream, index):
        tick = None
        for packet in stream:
            command = packet.decode("ascii").strip()
            if command.startswith("echo "):
                echo(peer, command)
                continue
            requests[index].append(command)
            line = None
            if command == "cl_demo_predict":
                line = "cl_demo_predict = 0"
            elif command == "playdemo sample.dem":
                tick = 6200 if index == 0 else 256
                line = "Playing demo from sample.dem"
            elif command == "demo_marktick":
                line = (f"Marked tick {tick} in 'sample.dem'" if tick is not None
                        else "Error - Not currently playing back a demo.")
            elif command == "demo_info":
                line = "Demo contents for sample.dem:\nplayback_ticks: 64000\nDemoFileInfo: playback_time: 1000"
            elif command.startswith("demo_gototick "):
                tick = int(command.split()[1])
                line = f"Demo Skipping: skipping to demo tick {tick}"
            if line:
                peer.sendall((line + "\n").encode("ascii"))

    def open_window(path):
        settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
        window = ReviewWindow(initial_path=path, logs=tmp_path / "logs", offline=True, settings=settings)
        window.worker_class = FixtureThread
        window.files.port.setValue(console.port)
        window.show()
        window.files.connect.click()
        wait_until(lambda: window.snapshot.connection == 1)
        return window

    with MockConsole(handler, connections=2) as console:
        first = open_window(project.path)
        try:
            assert first.resume_tick is None
            assert first.replay.resume_review.isVisible() and not first.replay.resume_review.isEnabled()
            assert first.replay.resume_position.text() == "暂无续播记录"
            first.files.open_demo.click()
            wait_until(lambda: first.observed_tick == 6200)
            on_disk = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
            assert on_disk.value(first._resume_setting(), -1, type=int) == 6200
            assert first.replay.resume_position.text() == "已记录 Tick 6,200"
        finally:
            first.close()
            wait_until(lambda: first.worker is None)

        settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
        second = ReviewWindow(initial_path=other.path, settings=settings)
        try:
            assert second.resume_tick is None
        finally:
            second.close()

        reopened = open_window(project.path)
        try:
            assert reopened.resume_tick == 6200
            assert reopened.replay.resume_review.isEnabled()
            assert not any(command.startswith("playdemo ") for command in requests[1])
            reopened.replay.resume_review.click()
            wait_until(lambda: "demo_gototick 6200" in requests[1])
            assert requests[1].index("playdemo sample.dem") < requests[1].index("demo_gototick 6200")
            wait_until(lambda: reopened.snapshot.tick == 6200)
        finally:
            reopened.close()
            wait_until(lambda: reopened.worker is None)


@pytest.mark.parametrize("move_demo,move_audio", [(True, True), (True, False), (False, True)])
def test_open_project_relocates_missing_media_and_keeps_calibration(qt, tmp_path, monkeypatch, move_demo, move_audio):
    demo = tmp_path / "match.dem"
    audio = tmp_path / "voice.wav"
    demo.touch()
    audio.touch()
    project = Project(tmp_path / "review.teamvoice.json", str(demo), audio, 64, 125,
                      (Anchor(200, 3),), ((400, 550),), (64, 800))
    project.save(create=True)
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    window = ReviewWindow(settings=settings)
    settings.setValue(window._resume_setting(project), 6200)
    folder = tmp_path / "moved"
    folder.mkdir()
    new_demo = demo.rename(folder / demo.name) if move_demo else demo
    new_audio = audio.rename(folder / audio.name) if move_audio else audio
    selections = [path for moved, path in ((move_demo, new_demo), (move_audio, new_audio)) if moved]
    titles = []

    def choose(*args):
        titles.append(args[1])
        return str(selections.pop(0)), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    try:
        window._load_project(project.path)
        assert len(titles) == int(move_demo) + int(move_audio) and not selections
        assert all("同一份文件" in title for title in titles)
        repaired = replace(project, demo=str(new_demo), audio=new_audio)
        assert window.project == Project.load(project.path) == repaired
        assert window.resume_tick == 6200
        assert settings.value(window._resume_setting(repaired), -1, type=int) == 6200
        assert not window.dirty
    finally:
        window.close()


def test_canceling_missing_audio_after_choosing_demo_leaves_project_file_intact(qt, tmp_path, monkeypatch):
    project = Project(tmp_path / "review.teamvoice.json", str(tmp_path / "old.dem"),
                      tmp_path / "old.wav", 64, anchors=(Anchor(200, 3),))
    project.save(create=True)
    original = project.path.read_bytes()
    demo = tmp_path / "found.dem"
    demo.touch()
    choices = iter([(str(demo), ""), ("", "")])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: next(choices))
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    window = ReviewWindow(settings=settings)
    settings.setValue(window._resume_setting(project), 6200)
    try:
        window._load_project(project.path)
        assert window.project is None
        assert project.path.read_bytes() == original
        assert settings.value(window._resume_setting(project), -1, type=int) == 6200
    finally:
        window.close()


def test_desktop_opens_pauses_seeks_edits_and_disconnects(qt, tmp_path, monkeypatch):
    demo = tmp_path / "回放 文件.dem"
    recording = tmp_path / "队伍语音.wav"
    demo.touch()
    recording.touch()
    project = Project(tmp_path / "review.teamvoice.json", str(demo), recording, 64,
                      anchors=(Anchor(0, 1),), round_ticks=(0, 800, 1600))
    project.save(create=True)
    focus = foreground.ReviewFocus.CS2
    monkeypatch.setattr(FixtureThread, "foreground_check", staticmethod(lambda: focus))
    commands = []
    display_values = {"spec_show_xray": 1, "sv_showimpacts": 0, "sv_grenade_trajectory_time_spectator": 0,
                      FLASH_OPACITY_SETTING: 0.6,
                      "snd_mute_losefocus": 1, "cl_demo_predict": 1}
    rejected_settings = set()

    def handler(peer, stream, index):
        tick = 128
        paused = False
        playing = False
        rate = 1.0
        last = time.perf_counter()
        for packet in stream:
            command = packet.decode("utf-8").strip()
            now = time.perf_counter()
            if playing and not paused:
                tick += (now - last) * 64 * rate
            last = now
            if command.startswith("echo "):
                echo(peer, command)
                continue
            commands.append(command)
            line = None
            if command == "demo_marktick":
                line = (f"Marked tick {int(tick)} in '{demo.name}'" if playing
                        else "Error - Not currently playing back a demo.")
            elif command.startswith("playdemo "):
                playing = True
                line = f"Playing demo from {demo.name}"
            elif command == "demo_info":
                line = f"Demo contents for {demo.name}:\nplayback_ticks: 64000\nDemoFileInfo: playback_time: 1000"
            elif command == "demo_pause":
                paused = True
                line = "CGameRules - paused on tick 190"
            elif command == "demo_resume":
                paused = False
            elif command.startswith("demo_gototick "):
                tick = int(command.split()[1])
                line = f"Demo Skipping: skipping to demo tick {tick}"
            elif command.startswith("demo_timescale "):
                rate = float(command.split()[1])
            elif command == "snd_mute_losefocus":
                value = "true" if display_values[command] else "false"
                line = f'[Console] "{command}" = "{value}" ( def. "true" ) archive'
            elif command in display_values:
                line = f'[Console] "{command}" = "{display_values[command]}"'
            elif (setting := command.partition(" ")[0]) in display_values:
                if setting in rejected_settings:
                    line = f"Can't change replicated ConVar {setting}"
                else:
                    display_values[setting] = float(command.split()[1])
            if line:
                peer.sendall((line + "\n").encode("utf-8"))

    with MockConsole(handler) as console:
        window = ReviewWindow(initial_path=project.path, logs=tmp_path / "logs", offline=True)
        window.worker_class = FixtureThread
        window.files.port.setValue(console.port)
        window.show()
        try:
            assert window.project == project
            xray, impacts, trails = window.replay.display_toggles.values()
            flash = window.replay.flash_opacity
            assert all(not toggle.isEnabled() for toggle in (xray, impacts, trails))
            assert not flash.isEnabled()
            window.files.connect.click()
            wait_until(lambda: window.snapshot.connection == 1)
            assert display_values["cl_demo_predict"] == 0
            assert commands[:2] == ["cl_demo_predict 0", "cl_demo_predict"]
            assert all(not toggle.isEnabled() for toggle in (xray, impacts, trails))
            window.files.open_demo.click()
            wait_until(lambda: window.snapshot.mode == "playing" and window.snapshot.total_ticks == 64000)
            assert f'playdemo "{demo.as_posix()}"' in commands
            assert window.replay.timeline.maximum() == 64000
            assert window.notice.text().startswith("Demo 已打开")

            assert not window.snapshot.fullscreen_review
            focus = foreground.ReviewFocus.CS2_FULLSCREEN
            wait_until(lambda: window.snapshot.fullscreen_review)
            focus = foreground.ReviewFocus.COMPANION
            wait_until(lambda: display_values["snd_mute_losefocus"] == 0)
            assert window.snapshot.fullscreen_review and not window.snapshot.background_muted
            focus = foreground.ReviewFocus.OTHER
            wait_until(lambda: window.replay.sync_status.text() == "后台静音")
            assert not window.snapshot.fullscreen_review
            wait_until(lambda: display_values["snd_mute_losefocus"] == 1)
            muted_tick = window.snapshot.tick
            muted_target = window.snapshot.target_audio
            wait_until(lambda: window.snapshot.tick > muted_tick and window.snapshot.target_audio > muted_target)
            assert DesktopAudio.latest.playing and "demo_pause" not in commands
            focus = foreground.ReviewFocus.CS2
            wait_until(lambda: not window.snapshot.background_muted)
            mute_changes = [entry[1] for entry in DesktopAudio.latest.commands if entry[0] == "background_mute"]
            assert mute_changes == [False, True, False]

            wait_until(lambda: flash.isEnabled())
            assert (flash.minimum(), flash.maximum(), flash.value()) == (0, 100, 60)
            flash.setSliderDown(True)
            flash.setSliderPosition(50)
            assert window.replay.flash_value.text() == "50%"
            assert not any(command.startswith(f"{FLASH_OPACITY_SETTING} ") for command in commands)
            flash.setSliderDown(False)
            wait_until(lambda: window.snapshot.display_options[FLASH_OPACITY_SETTING] == 0.5 and flash.isEnabled())
            assert commands.count(f"{FLASH_OPACITY_SETTING} 0.5") == 1
            flash.setSliderDown(True)
            flash.setSliderPosition(5)
            assert flash.sliderPosition() == 20 and window.replay.flash_value.text() == "20%"
            flash.setSliderDown(False)
            wait_until(lambda: window.snapshot.display_options[FLASH_OPACITY_SETTING] == 0.2 and flash.isEnabled())
            assert commands.count(f"{FLASH_OPACITY_SETTING} 0.2") == 1
            flash.setValue(100)
            wait_until(lambda: window.snapshot.display_options[FLASH_OPACITY_SETTING] == 1 and flash.isEnabled())
            assert commands.count(f"{FLASH_OPACITY_SETTING} 1") == 1
            rejected_settings.add(FLASH_OPACITY_SETTING)
            flash.setValue(20)
            wait_until(lambda: "Can't change replicated ConVar" in window.notice.text() and flash.isEnabled())
            assert flash.value() == 100

            assert xray.checkState() == Qt.CheckState.Checked
            assert impacts.checkState() == trails.checkState() == Qt.CheckState.Unchecked
            xray.click()
            wait_until(lambda: xray.checkState() == Qt.CheckState.Unchecked)
            xray.click()
            wait_until(lambda: xray.checkState() == Qt.CheckState.Checked)
            for setting, on in (("sv_showimpacts", 2), ("sv_grenade_trajectory_time_spectator", 3)):
                toggle = window.replay.display_toggles[setting]
                toggle.click()
                wait_until(lambda: toggle.checkState() == Qt.CheckState.Checked)
                assert f"{setting} {on}" in commands
                toggle.click()
                wait_until(lambda: toggle.checkState() == Qt.CheckState.Unchecked)
                assert f"{setting} 0" in commands
            assert "spec_show_xray 0" in commands and "spec_show_xray 1" in commands
            rejected_settings.add("sv_showimpacts")
            impacts.click()
            wait_until(lambda: "Can't change replicated ConVar" in window.notice.text())
            assert impacts.checkState() == Qt.CheckState.Unchecked
            assert xray.checkState() == Qt.CheckState.Checked

            window.replay.play.click()
            wait_until(lambda: window.snapshot.mode == "paused")
            assert "demo_pause" in commands
            window.replay.timeline.setSliderDown(True)
            window.replay.timeline.setValue(960)
            window.replay.timeline.setValue(1024)
            assert not any(cmd.startswith("demo_gototick ") for cmd in commands)
            window.replay.timeline.setSliderDown(False)
            wait_until(lambda: window.snapshot.tick == 1024 and window.snapshot.mode == "paused")
            assert [cmd for cmd in commands if cmd.startswith("demo_gototick ")] == ["demo_gototick 1024"]
            window.replay.play.click()
            wait_until(lambda: window.snapshot.mode == "playing" and window.snapshot.tick > 1024)
            assert "demo_resume" in commands

            window.replay.next_round.click()
            wait_until(lambda: "demo_gototick 1600" in commands and (window.snapshot.tick or 0) >= 1600)
            speed_index = window.replay.speed.findData(.5)
            window.replay.speed.setCurrentIndex(speed_index)
            window.replay.speed.activated.emit(speed_index)
            wait_until(lambda: "demo_timescale 0.5" in commands and window.snapshot.speed == .5)
            window.replay.volume.setValue(42)
            wait_until(lambda: ("volume", 42) in DesktopAudio.latest.commands)

            window.preview_class = FixturePreview
            window.tabs.setCurrentIndex(2)
            window.calibration.preview_audio.click()
            wait_until(lambda: window.snapshot.preview_muted and window.snapshot.mode == "paused"
                       and window.calibration.preview_play.isEnabled())
            assert not window.snapshot.background_muted
            window.calibration.preview_play.click()
            wait_until(lambda: window.preview_snapshot.playing)
            window.tabs.setCurrentIndex(0)
            wait_until(lambda: window.preview_worker is None and not window.snapshot.preview_muted)
            assert PreviewAudio.latest.closed

            window.replay.offset_up.click()
            assert window.project.offset_ms == 25
            window.files.save.click()
            assert Project.load(project.path) == replace(project, offset_ms=25)
            focus = foreground.ReviewFocus.COMPANION
            wait_until(lambda: display_values["snd_mute_losefocus"] == 0)
            window.files.connect.click()
            wait_until(lambda: window.worker is None)
            assert commands.count("cl_demo_predict 0") == 1
            assert display_values["snd_mute_losefocus"] == 1
            assert window.snapshot.connection is None
            assert all(not toggle.isEnabled() for toggle in (xray, impacts, trails))
            assert DesktopAudio.latest.closed
        finally:
            if window.worker is not None:
                window.worker.request_stop()
                wait_until(lambda: window.worker is None)
            window.dirty = False
            window.close()
