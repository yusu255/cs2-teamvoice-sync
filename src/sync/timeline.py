"""Map demo ticks to positions on a local recording."""

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite
from typing import Optional


@dataclass(frozen=True)
class Anchor:
    tick: int
    audio_seconds: float
    new_segment: bool = False


@dataclass(frozen=True)
class AudioTarget:
    seconds: float
    seconds_per_tick: float
    segment: int


def validate_anchors(anchors):
    previous = None
    for anchor in anchors:
        if type(anchor.tick) is not int or not 0 <= anchor.tick <= 2_147_483_647:
            raise ValueError("an anchor tick must be an integer from 0 to 2147483647")
        if (type(anchor.audio_seconds) not in (int, float)
                or not 0 <= anchor.audio_seconds <= 604800
                or not isfinite(anchor.audio_seconds)):
            raise ValueError("an anchor position must be a finite recording time in seconds")
        if type(anchor.new_segment) is not bool:
            raise ValueError("new_segment must be true or false")
        if previous is not None:
            if anchor.tick <= previous.tick:
                raise ValueError("anchors must have distinct ticks in increasing order")
            if not anchor.new_segment and anchor.audio_seconds <= previous.audio_seconds:
                raise ValueError("audio time must increase within each segment; use :cut for a discontinuity")
        previous = anchor


@dataclass(frozen=True)
class Timeline:
    anchors: tuple[Anchor, ...]
    tick_rate: float
    gaps: tuple[tuple[int, int], ...] = ()
    offset_seconds: float = 0.0

    def target(self, tick: float) -> Optional[AudioTarget]:
        if not self.anchors or any(start <= tick < end for start, end in self.gaps):
            return None

        index = max(0, bisect_right([anchor.tick for anchor in self.anchors], tick) - 1)
        # Work with the segment containing the selected anchor. A break starts at
        # the new anchor's tick and never interpolates across a recording gap.
        a = self.anchors[index]
        following = self.anchors[index + 1] if index + 1 < len(self.anchors) else None
        if following is not None and not following.new_segment:
            b = following
        elif index and not a.new_segment:
            b = self.anchors[index - 1]
        else:
            b = None
        slope = 1 / self.tick_rate if b is None else (b.audio_seconds - a.audio_seconds) / (b.tick - a.tick)
        segment = sum(anchor.new_segment for anchor in self.anchors[1:index + 1])
        return AudioTarget(a.audio_seconds + (tick - a.tick) * slope + self.offset_seconds,
                           slope, segment)
