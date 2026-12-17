"""Play and seek a local recording independently of Demo synchronization."""

from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event
from typing import Optional

from PySide6.QtCore import QThread, Signal

from src.audio.prepare import playable_audio
from src.audio.vlc_player import AudioError, VlcPlayer
from src.ui.foreground import ReviewFocus, review_focus


@dataclass(frozen=True)
class PreviewSnapshot:
    duration: Optional[float] = None
    position: float = 0.0
    playing: bool = False
    revision: int = 0


class AudioPreviewThread(QThread):
    snapshot = Signal(object)
    failure = Signal(str)
    player_class = VlcPlayer
    foreground_check = staticmethod(review_focus)

    def __init__(self, audio, *, vlc_dir, volume, position, parent=None):
        super().__init__(parent)
        self.audio = audio
        self.vlc_dir = vlc_dir
        self.volume = volume
        self.initial_position = position
        self.cancelled = Event()
        self.actions = Queue()

    def request_stop(self):
        self.cancelled.set()

    def submit(self, action, value, revision):
        self.actions.put_nowait((action, value, revision))

    def run(self):
        try:
            with playable_audio(self.audio, self.cancelled) as pcm:
                player = self.player_class(pcm, directory=self.vlc_dir, volume=self.volume,
                                           stop_event=self.cancelled)
                try:
                    self._preview(player)
                finally:
                    player.close()
        except (AudioError, OSError, ValueError) as error:
            if not self.cancelled.is_set():
                self.failure.emit(str(error))

    def _preview(self, player):
        duration = player.duration
        last_position = min(duration, max(0.0, self.initial_position))
        playing = False
        revision = 0
        muted = None
        previous = None
        while not self.cancelled.is_set():
            if playing:
                should_mute = self.foreground_check() is ReviewFocus.OTHER
                if should_mute != muted:
                    player.set_background_muted(should_mute)
                    muted = should_mute
                if player.ended():
                    playing, last_position = False, duration
                else:
                    position = player.position()
                    if position is not None:
                        last_position = max(0.0, min(duration, position))
            state = PreviewSnapshot(duration, last_position, playing, revision)
            if state != previous:
                self.snapshot.emit(state)
                previous = state
            try:
                action, value, revision = self.actions.get(timeout=0.05)
            except Empty:
                continue
            if action == "pause":
                if value is not None:
                    last_position = value
                elif playing:
                    position = player.position()
                    if position is not None:
                        last_position = max(0.0, min(duration, position))
                player.pause()
                playing = False
            elif action == "seek":
                last_position = max(0.0, min(duration, value))
                if playing:
                    playing = self._play_from(player, min(last_position, duration - 0.001))
            elif action == "play":
                if last_position >= duration:
                    last_position = 0.0
                muted = self.foreground_check() is ReviewFocus.OTHER
                player.set_background_muted(muted)
                playing = self._play_from(player, last_position)

    def _play_from(self, player, position):
        while not self.cancelled.is_set():
            if player.ready():
                player.align(position, 1.0)
                return True
            self.cancelled.wait(0.02)
        return False
