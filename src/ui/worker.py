"""Qt bridge for the existing offline synchronization session."""

from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
import re
from threading import Event
import time
from typing import Optional

from PySide6.QtCore import QThread, Signal

from probe import RunLog
from src.audio.prepare import playable_audio
from src.audio.vlc_player import AudioError, VlcPlayer
from src.connection.netcon import DEMO_DISPLAY_SETTINGS, FLASH_OPACITY_SETTING, message_text
from src.sync.controller import Synchronizer
from src.sync.session import SyncSession, sync_settings
from src.ui.foreground import ReviewFocus, review_focus


GAME_MUTE_SETTING = "snd_mute_losefocus"
DEMO_PREDICT_SETTING = "cl_demo_predict"


@dataclass(frozen=True)
class Snapshot:
    connection: Optional[int] = None
    trying: bool = False
    state: str = "waiting"
    mode: Optional[str] = None
    tick: Optional[int] = None
    total_ticks: Optional[int] = None
    tick_rate: Optional[float] = None
    speed: Optional[float] = None
    target_audio: Optional[float] = None
    player_audio: Optional[float] = None
    error_ms: Optional[float] = None
    audio_duration: Optional[float] = None
    display_options: dict[str, Optional[float]] = field(default_factory=dict)
    background_muted: bool = False
    fullscreen_review: bool = False
    preview_muted: bool = False


class DesktopSession(SyncSession):
    needs_demo_length = True

    def __init__(self, worker, log, player):
        self.worker = worker
        self.readout = {}
        self.display_options = {}
        self.background_muted = None
        self.preview_muted = False
        self.fullscreen_review = False
        self.game_audio_override = False
        self.game_mute_restore_pending = False
        super().__init__(sync_settings(worker.port, worker.initial_project.tick_rate),
                         log, worker.initial_project, player)

    def audio_event(self, event, **fields):
        super().audio_event(event, **fields)
        if event == "audio_sync":
            self.readout = fields
        elif event == "sync_state":
            self.readout = {}

    def publish(self):
        latest = self.latest
        fresh = latest is not None and time.perf_counter() - latest.at <= Synchronizer.MAX_SAMPLE_AGE
        data = self.readout if fresh else {}
        self.worker.snapshot.emit(Snapshot(
            connection=self.active_session, trying=self.active_session is None,
            state=self.sync.state, mode=latest.mode if fresh else None,
            tick=latest.tick if fresh else None, total_ticks=self.demo_total_ticks,
            tick_rate=self.tick_rate, speed=self.speed,
            target_audio=data.get("target_audio_s"), player_audio=data.get("player_audio_s"),
            error_ms=None if data.get("settling") else data.get("wall_error_ms"),
            audio_duration=self.sync.audio.duration,
            display_options=self.display_options.copy(),
            background_muted=self.background_muted is True,
            fullscreen_review=self.fullscreen_review,
            preview_muted=self.preview_muted,
        ))

    def connect(self):
        super().connect()
        self._restore_game_mute()
        result = self.execute_user_command(self.active_session, f"{DEMO_PREDICT_SETTING} 0")
        applied = (result is not None and result[2] in {"output", "no_direct_output"}
                   and self._read_console_value(DEMO_PREDICT_SETTING, "trueview_setting_reply") == 0)
        if applied:
            self.worker.notice.emit("已连接本机 CS2，TrueView 已关闭。")
        else:
            self.worker.notice.emit("已连接本机 CS2，未能确认 TrueView 已关闭。")
        self.publish()

    def connection_failed(self, error):
        was_connected = self.active_session is not None
        self.game_audio_override = False
        self.fullscreen_review = False
        super().connection_failed(error)
        prefix = "CS2 已断开，正在重连" if was_connected else "等待本机 CS2"
        self.worker.notice.emit(f"{prefix}（{error}）")
        self.publish()

    def poll(self):
        super().poll()
        if self.latest is not None:
            # Read one setting per poll when a Demo becomes available.
            name = next((name for name in DEMO_DISPLAY_SETTINGS if name not in self.display_options), None)
            if name is not None:
                self.display_options[name] = self._read_console_value(name)
        self.publish()

    def _reset_demo(self, now, reason):
        self.display_options.clear()
        super()._reset_demo(now, reason)

    def _read_console_value(self, name, event="display_setting_reply"):
        reply = self.console.request(name)
        self.record_reply(event, name, reply)
        pattern = re.compile(
            rf'^"?{re.escape(name)}"?(?:\s*=\s*|\s+)"?(true|false|[0-9]+(?:\.[0-9]+)?)"?(?=\s|$)',
            re.I,
        )
        for line in reply.lines:
            if match := pattern.match(message_text(line.text)):
                value = match[1].casefold()
                if value in {"true", "false"}:
                    return float(value == "true")
                return float(value)
        return None

    def _write_game_mute(self, value):
        command = f"{GAME_MUTE_SETTING} {value}"
        reply = self.console.request(command)
        self.record_reply("game_mute_reply", command, reply)
        actual = self._read_console_value(GAME_MUTE_SETTING, "game_mute_setting_reply")
        if actual != value:
            self.worker.notice.emit(f"无法确认 CS2 已应用 {command}。")
            return False
        return True

    def _restore_game_mute(self):
        if self.active_session is not None and self.game_mute_restore_pending:
            self.game_mute_restore_pending = not self._write_game_mute(1)

    def _follow_game_audio(self, focus):
        keep_audible = focus is ReviewFocus.COMPANION and self.confirmed_demo == self.expected_demo
        if self.active_session is None or keep_audible == self.game_audio_override:
            return
        self.game_audio_override = keep_audible
        if not keep_audible:
            self._restore_game_mute()
        elif self._read_console_value(GAME_MUTE_SETTING, "game_mute_setting_reply") == 1:
            self.game_mute_restore_pending = True
            self._write_game_mute(0)

    def action(self):
        if self.worker.cancelled.is_set():
            self.sync.hold("disconnected", time.perf_counter())
            self._restore_game_mute()
            return False
        focus = self.worker.foreground_check()
        muted = focus is ReviewFocus.OTHER
        fullscreen = self.active_session is not None and self.confirmed_demo == self.expected_demo and (
            focus is ReviewFocus.CS2_FULLSCREEN or (focus is ReviewFocus.COMPANION and self.fullscreen_review)
        )
        changed = fullscreen != self.fullscreen_review
        self.fullscreen_review = fullscreen
        preview_muted = self.worker.preview_active.is_set()
        if (muted, preview_muted) != (self.background_muted, self.preview_muted):
            self.sync.audio.set_background_muted(muted or preview_muted)
            if muted != self.background_muted:
                self.log.event("audio_focus", background_muted=muted)
            self.background_muted = muted
            self.preview_muted = preview_muted
            changed = True
        if changed:
            self.publish()
        self._follow_game_audio(focus)
        try:
            kind, value, connection = self.worker.inbox.get_nowait()
        except Empty:
            return True

        if kind == "command":
            self._game_command(value, connection)
        elif kind == "project":
            try:
                self.update_project(value)
            except ValueError as error:
                self.worker.notice.emit(f"无法应用同步设置：{error}")
        elif kind == "volume":
            self.sync.audio.set_volume(value)
        self.publish()
        if kind == "command" and value.startswith(f"{FLASH_OPACITY_SETTING} "):
            self.worker.flash_finished.emit()
        return True

    def _game_command(self, command, connection):
        if connection is None or connection != self.active_session:
            self.worker.notice.emit("连接已变化，本次控制请求已丢弃。")
            return
        setting, _, value = command.partition(" ")
        is_display_change = setting in DEMO_DISPLAY_SETTINGS and bool(value)
        if is_display_change and (
            self.latest is None or time.perf_counter() - self.latest.at > Synchronizer.MAX_SAMPLE_AGE
        ):
            self.worker.notice.emit("请等当前离线 Demo 返回 Tick 后再切换显示。")
            return
        result = self.execute_user_command(connection, command)
        if result is None:
            self.worker.notice.emit("这条控制请求未发送，请检查 Demo 文件名或路径。")
            return
        name, reply, outcome = result
        trouble = outcome in {"unknown_command", "error_or_usage"}
        if name.startswith("playdemo "):
            errors = ("failed", "error", "could not", "not found", "unable", "couldn't")
            trouble = trouble or any(any(word in line.text.casefold() for word in errors) for line in reply.lines)
        if trouble:
            detail = next((line.text.strip() for line in reply.lines if line.text.strip()), outcome)
            self.worker.notice.emit(f"CS2 返回：{detail[:200]}")
        elif name.startswith("playdemo "):
            self.worker.notice.emit("已请求打开 Demo，等待游戏返回播放 Tick。")
        elif is_display_change:
            actual = self._read_console_value(setting)
            requested = float(value)
            self.display_options[setting] = (requested if actual is None and setting != FLASH_OPACITY_SETTING
                                             else actual)
            if actual is None:
                self.worker.notice.emit(f"已发送 {command}，请在游戏画面中确认。")
            elif abs(actual - requested) > 0.00001:
                self.worker.notice.emit(f"CS2 当前值为 {actual:g}，未应用 {command}。")


class SessionThread(QThread):
    snapshot = Signal(object)
    notice = Signal(str)
    failure = Signal(str)
    log_path = Signal(str)
    flash_finished = Signal()

    player_class = VlcPlayer
    session_class = DesktopSession
    foreground_check = staticmethod(review_focus)

    def __init__(self, project, *, port, volume, vlc_dir, log_dir, parent=None):
        super().__init__(parent)
        self.initial_project = project
        self.port = port
        self.volume = volume
        self.vlc_dir = vlc_dir
        self.log_dir = Path(log_dir)
        self.inbox = Queue(maxsize=32)
        self.cancelled = Event()
        self.preview_active = Event()

    def submit(self, kind, value, connection=None):
        if not self.cancelled.is_set():
            self.inbox.put_nowait((kind, value, connection))

    def request_stop(self):
        self.cancelled.set()

    def run(self):
        self.notice.emit("正在准备本地录音。")
        try:
            with playable_audio(self.initial_project.audio, self.cancelled) as path:
                player = self.player_class(path, directory=self.vlc_dir, volume=self.volume,
                                           stop_event=self.cancelled)
                try:
                    if self.cancelled.is_set():
                        return
                    if any(anchor.audio_seconds >= player.duration for anchor in self.initial_project.anchors):
                        raise ValueError("项目中的锚点超出录音时长。")
                    with RunLog(self.log_dir, False) as log:
                        self.log_path.emit(str(log.directory.resolve()))
                        self.notice.emit("正在连接 127.0.0.1:%d。" % self.port)
                        self.session_class(self, log, player).run()
                finally:
                    player.close()
        except (AudioError, OSError, ValueError) as error:
            if not self.cancelled.is_set():
                self.failure.emit(str(error))
