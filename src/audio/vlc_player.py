"""LibVLC 3 backend for local, seekable audio."""

import importlib
import os
import time
from pathlib import Path


class AudioError(RuntimeError):
    pass


def _load_vlc(directory):
    dll_directory = None
    if directory is not None:
        if os.name != "nt":
            raise AudioError("--vlc-dir is for Windows LibVLC installations")
        directory = directory.resolve()
        if not (directory / "libvlc.dll").is_file() or not (directory / "plugins").is_dir():
            raise AudioError("--vlc-dir must contain libvlc.dll and its plugins directory")
        try:
            dll_directory = os.add_dll_directory(str(directory))
        except OSError as error:
            raise AudioError(f"could not open the VLC directory: {error}") from error
        os.environ["PYTHON_VLC_LIB_PATH"] = str(directory / "libvlc.dll")
        os.environ["PYTHON_VLC_MODULE_PATH"] = str(directory / "plugins")
    try:
        module = importlib.import_module("vlc")
        version = module.libvlc_get_version()
        if not version or not version.startswith(b"3."):
            raise AudioError(f"this backend requires LibVLC 3, found {version!r}")
        return module, dll_directory
    except (ImportError, OSError, NameError, SystemExit) as error:
        if dll_directory is not None:
            dll_directory.close()
        raise AudioError("install python-vlc and matching-bitness VLC 3, or use --vlc-dir") from error
    except AudioError:
        if dll_directory is not None:
            dll_directory.close()
        raise


class VlcPlayer:
    def __init__(self, path: Path, *, directory=None, volume=100, vlc_options=(), stop_event=None):
        self.instance = self.media = self.player = None
        self.events = None
        self.vlc, self.dll_directory = _load_vlc(directory)
        self.volume = volume
        self.muted = True
        self.background_muted = False
        self.duration = None
        self.warming_since = None
        self.clock_position = None
        self.pending_alignment = None
        self.rate = 1.0
        try:
            self.instance = self.vlc.Instance(
                "--no-video", "--no-media-library", "--no-metadata-network-access",
                "--audio-time-stretch", *vlc_options,
            )
            if self.instance is None:
                raise AudioError("LibVLC could not create an audio instance")
            self.media = self.instance.media_new_path(str(path))
            self.player = self.instance.media_player_new()
            self.player.set_media(self.media)
            self.events = self.player.event_manager()
            self.events.event_attach(self.vlc.EventType.MediaPlayerTimeChanged, self._time_changed)
            deadline = time.perf_counter() + 8.0
            while not self.ready():
                if stop_event is not None and stop_event.is_set():
                    raise AudioError("audio preparation cancelled")
                if time.perf_counter() >= deadline:
                    raise AudioError("the audio file did not become seekable within eight seconds")
                time.sleep(0.02)
            self.seek(0.0)
        except BaseException:
            self.close()
            raise

    def ready(self):
        """Prime stopped or finished media muted and report when it can seek."""
        state = self.player.get_state()
        states = self.vlc.State
        if state == states.Error:
            raise AudioError("LibVLC could not decode or play the audio file")
        if state in (states.NothingSpecial, states.Stopped, states.Ended):
            if self.warming_since is None:
                if state == states.Ended:
                    # A finished input must be torn down before VLC can prime it again.
                    self.player.stop()
                    self.clock_position = None
                self._mute(True)
                if self.player.play() != 0:
                    raise AudioError("LibVLC could not start the audio file")
                self._mute(True)
                self.warming_since = time.perf_counter()
            elif time.perf_counter() - self.warming_since >= 8.0:
                raise AudioError("the audio player failed to restart")
            return False
        if state not in (states.Playing, states.Paused):
            if self.warming_since is not None and time.perf_counter() - self.warming_since >= 8:
                raise AudioError("the audio player did not finish loading")
            return False
        length = self.player.get_length()
        if length <= 0 or not self.player.is_seekable():
            if self.warming_since is not None and time.perf_counter() - self.warming_since >= 8:
                raise AudioError("the audio file is not seekable")
            return False
        self.duration = length / 1000
        if self.warming_since is not None:
            if state != states.Paused:
                if time.perf_counter() - self.warming_since >= 8:
                    raise AudioError("the audio player could not finish muted preparation")
                self.pause()
                return False
            self.warming_since = None
        return True

    def _mute(self, muted):
        self.muted = muted
        self._apply_output_mute()

    def set_background_muted(self, muted):
        self.background_muted = muted
        self._apply_output_mute()

    def _apply_output_mute(self):
        muted = self.muted or self.background_muted
        self.player.audio_set_volume(0 if muted else self.volume)
        self.player.audio_set_mute(muted)

    def set_volume(self, volume):
        self.volume = volume
        if not (self.muted or self.background_muted):
            self.player.audio_set_volume(volume)

    def _time_changed(self, event):
        self.clock_position = (event.u.new_time / 1000, time.perf_counter())

    def ended(self):
        return self.player.get_state() == self.vlc.State.Ended

    def pause(self):
        self.pending_alignment = None
        self._mute(True)
        self.player.set_pause(1)

    def align(self, seconds, rate):
        """Start muted and request the seek while playback is enabled."""
        self._mute(True)
        self.set_rate(rate)
        self.player.set_pause(0)
        self.seek(seconds)
        self.pending_alignment = (seconds, time.perf_counter(), 0)

    def seek(self, seconds):
        self.clock_position = None
        self.player.set_time(round(seconds * 1000))

    def set_rate(self, rate):
        if self.player.set_rate(rate) != 0:
            raise AudioError(f"LibVLC rejected the audio playback rate {rate:.3f}x")
        self.rate = rate

    def position(self):
        value = self.player.get_time()
        raw = value / 1000 if value >= 0 else None
        clock = self.clock_position
        if self.pending_alignment is not None:
            target, sent, retries = self.pending_alignment
            age = time.perf_counter() - sent
            if (clock is not None and clock[1] >= sent
                    and target - 0.06 <= clock[0] <= target + age * self.rate + 0.18):
                self.pending_alignment = None
                self._mute(False)
            elif age <= 1.2:
                return None
            elif not retries:
                retry_target = min(self.duration - 0.001, target + age * self.rate)
                self.seek(retry_target)
                self.pending_alignment = (retry_target, time.perf_counter(), 1)
                return None
            else:
                raise AudioError("the audio seek did not settle; try a WAV or FLAC recording")
        if (raw is not None and clock is not None and abs(raw - clock[0]) <= 0.025
                and self.player.get_state() == self.vlc.State.Playing):
            raw = min(self.duration, clock[0] + min(0.30, time.perf_counter() - clock[1]) * self.rate)
        return raw

    def close(self):
        if self.events is not None:
            self.events.event_detach(self.vlc.EventType.MediaPlayerTimeChanged)
            self.events = None
        if self.player is not None:
            self.player.stop()
            self.player.release()
            self.player = None
        if self.media is not None:
            self.media.release()
            self.media = None
        if self.instance is not None:
            self.instance.release()
            self.instance = None
        if self.dll_directory is not None:
            self.dll_directory.close()
            self.dll_directory = None
