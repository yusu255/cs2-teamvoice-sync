"""Prepare compressed local recordings for repeatable seeking."""

from contextlib import contextmanager
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from src.audio.vlc_player import AudioError


@contextmanager
def playable_audio(path, stop_event=None):
    if stop_event is not None and stop_event.is_set():
        raise AudioError("audio preparation cancelled")
    if path.suffix.casefold() == ".wav":
        yield path
        return
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        executable = get_ffmpeg_exe()
    except (ImportError, RuntimeError) as error:
        raise AudioError("install the FFmpeg dependency from requirements.txt to import MP3 or FLAC") from error

    with TemporaryDirectory(prefix="teamvoice-pcm-") as directory:
        pcm = Path(directory) / "recording.wav"
        print(f"[sync] Preparing local PCM audio from {path.name}", flush=True)
        command = [
            executable, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file", "-i", str(path), "-map", "0:a:0",
            "-vn", "-sn", "-dn", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
            "-rf64", "auto", str(pcm),
        ]
        try:
            with subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                try:
                    while True:
                        if stop_event is not None and stop_event.is_set():
                            raise AudioError("audio preparation cancelled")
                        try:
                            _, stderr = process.communicate(timeout=0.2)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
        except OSError as error:
            raise AudioError(f"could not start FFmpeg: {error}") from error
        if process.returncode or not pcm.is_file():
            detail = stderr.strip()[-500:] or "the file has no decodable audio"
            raise AudioError(f"could not import {path.name}: {detail}")
        yield pcm
