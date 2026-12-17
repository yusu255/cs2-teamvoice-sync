"""Read and persist a local sync project without moving the audio file."""

import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import Optional

from src.sync.timeline import Anchor, validate_anchors

AUDIO_SUFFIXES = {".wav", ".mp3", ".flac"}
MAX_TICK = 2_147_483_647
FIELDS = {"schema", "demo", "audio", "tick_rate", "offset_ms", "anchors", "gaps", "round_ticks"}


def demo_name(value):
    return PureWindowsPath(value.strip().replace("/", "\\")).name.casefold()


def local_audio(value, *, missing_ok=False):
    path = Path(value).expanduser().resolve(strict=not missing_ok)
    if (str(path).startswith("\\\\") or path.suffix.casefold() not in AUDIO_SUFFIXES
            or (not path.is_file() and (not missing_ok or path.exists()))):
        raise ValueError("audio must be a local WAV, MP3, or FLAC file")
    return path


def number(value, minimum, maximum):
    return type(value) in (int, float) and minimum <= value <= maximum


def valid_tick(value):
    return type(value) is int and 0 <= value <= MAX_TICK


@dataclass(frozen=True)
class Project:
    path: Path
    demo: str
    audio: Path
    tick_rate: Optional[float] = None
    offset_ms: float = 0.0
    anchors: tuple[Anchor, ...] = ()
    gaps: tuple[tuple[int, int], ...] = ()
    round_ticks: tuple[int, ...] = ()

    def __post_init__(self):
        if (not isinstance(self.demo, str) or not demo_name(self.demo).endswith(".dem")
                or self.demo != self.demo.strip() or any(ord(ch) < 32 for ch in self.demo)):
            raise ValueError("demo must be a .dem name or path")
        if self.tick_rate is not None and not number(self.tick_rate, 1, 10000):
            raise ValueError("tick_rate must be null or a verified value from 1 to 10000")
        if not number(self.offset_ms, -604800000, 604800000):
            raise ValueError("offset_ms must be a finite number within ±7 days")
        validate_anchors(self.anchors)
        previous_end = -1
        for start, end in self.gaps:
            if not (valid_tick(start) and valid_tick(end) and previous_end <= start < end):
                raise ValueError("gaps must be sorted, non-overlapping [start_tick, end_tick) ranges")
            previous_end = end
        if (not all(valid_tick(tick) for tick in self.round_ticks)
                or tuple(sorted(set(self.round_ticks))) != self.round_ticks):
            raise ValueError("round_ticks must be distinct, increasing Demo ticks")

    def with_anchor(self, anchor):
        anchors = {item.tick: item for item in self.anchors}
        anchors[anchor.tick] = anchor
        return replace(self, anchors=tuple(anchors[tick] for tick in sorted(anchors)))

    def save(self, *, create=False):
        try:
            audio = os.path.relpath(self.audio, self.path.parent)
        except ValueError:  # Windows paths may be on different drives.
            audio = str(self.audio)
        data = {
            "schema": 1,
            "demo": self.demo,
            "audio": audio,
            "tick_rate": self.tick_rate,
            "offset_ms": self.offset_ms,
            "anchors": [asdict(anchor) for anchor in self.anchors],
            "gaps": self.gaps,
            "round_ticks": self.round_ticks,
        }
        text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if create:
            with self.path.open("x", encoding="utf-8") as stream:
                stream.write(text)
            return
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(text)
            except BaseException:
                stream.close()
                temporary.unlink()
                raise
        try:
            temporary.replace(self.path)
        finally:
            if temporary.exists():
                temporary.unlink()

    @classmethod
    def load(cls, path, *, allow_missing_audio=False):
        path = Path(path).resolve()
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("schema") != 1 or data.keys() - FIELDS:
            raise ValueError("invalid sync project schema")
        try:
            audio = local_audio(path.parent / data["audio"], missing_ok=allow_missing_audio)
            return cls(path, data["demo"], audio,
                       data.get("tick_rate"), data.get("offset_ms", 0.0),
                       tuple(Anchor(**anchor) for anchor in data.get("anchors", [])),
                       tuple(tuple(pair) for pair in data.get("gaps", [])),
                       tuple(data.get("round_ticks", [])))
        except (KeyError, TypeError) as error:
            raise ValueError(f"invalid sync project fields: {error}") from error
