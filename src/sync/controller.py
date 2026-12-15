"""Follow observed demo playback while keeping audio seeks infrequent."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class DemoFrame:
    at: float
    tick: int
    speed: Optional[float]
    mode: str


class Synchronizer:
    SOFT_ERROR = 0.085
    HARD_ERROR = 0.300
    SETTLE_SECONDS = 0.55
    SEEK_COOLDOWN = 1.25
    MAX_SAMPLE_AGE = 0.60

    def __init__(self, audio, emit):
        self.audio = audio
        self.emit = emit
        self.state = "waiting"
        self.playing = False
        self.aligned = False
        self.segment = None
        self.base_rate = None
        self.rate = None
        self.last_seek = float("-inf")
        self.last_rate_at = float("-inf")
        self.last_paused_target = None
        self.hard_error_sign = 0
        self.ended_target = None

    def hold(self, reason, now):
        if self.playing:
            self.audio.pause()
        self.playing = False
        self.aligned = False
        self.hard_error_sign = 0
        if self.state != reason:
            self.last_paused_target = None
            self._status(reason, now)

    def reset_alignment(self, reason, now):
        self.ended_target = None
        self.hold(reason, now)

    def _status(self, state, now):
        if state != self.state:
            self.state = state
            self.emit("sync_state", at=now, state=state)
            return True
        return False

    def update(self, frame, timeline, now):
        if now - frame.at > self.MAX_SAMPLE_AGE:
            self.hold("stale_tick", now)
            return
        if frame.mode == "playing" and frame.speed is None:
            self.hold("measuring_speed", now)
            return
        tick = frame.tick
        if frame.mode == "playing":
            age = max(0.0, min(now - frame.at, 0.25))
            tick += age * timeline.tick_rate * frame.speed
        target = timeline.target(tick)
        if target is None:
            self.hold("timeline_gap" if timeline.anchors else "waiting_for_anchor", now)
            return
        if not 0 <= target.seconds < self.audio.duration:
            self.hold("outside_audio", now)
            return
        if self.segment != target.segment:
            self.ended_target = None
        elif self.playing and self.audio.ended():
            # An EOF from this playback can end the current pass. An EOF left
            # over from a prior pass cannot describe the new target position.
            self.ended_target = target.seconds
        if self.ended_target is not None and target.seconds >= self.ended_target:
            self.hold("audio_ended", now)
            return
        if not self.audio.ready():
            self.hold("audio_buffering", now)
            return
        self.ended_target = None

        actual = self.audio.position()
        error = target.seconds - actual if actual is not None else None
        wall_error = None
        action = "none"
        if frame.mode == "paused":
            self.hold("paused", now)
            if (self.last_paused_target is None
                    or abs(target.seconds - self.last_paused_target) >= 0.025):
                self.audio.seek(target.seconds)
                self.last_paused_target = target.seconds
                action = "align_paused"
        else:
            base_rate = frame.speed * timeline.tick_rate * target.seconds_per_tick
            if not 0.05 <= base_rate <= 16:
                self.hold("audio_rate_out_of_range", now)
                return
            wall_error = error / base_rate if error is not None else None
            if not self.aligned or self.segment != target.segment:
                self._align(target.seconds, base_rate, now)
                action = "align"
            else:
                action = self._follow(target.seconds, wall_error, base_rate, now)
            self.segment = target.segment
            self._status("playing", now)

        self.emit(
            "audio_sync", at=now, state=self.state, demo_tick=frame.tick,
            projected_tick=round(tick, 4), demo_speed=frame.speed,
            target_audio_s=round(target.seconds, 6), player_audio_s=actual,
            error_ms=round(error * 1000, 2) if error is not None else None,
            wall_error_ms=round(wall_error * 1000, 2) if wall_error is not None else None,
            audio_rate=self.rate, action=action, segment=target.segment,
            settling=(now - self.last_seek < self.SETTLE_SECONDS),
        )

    def _align(self, seconds, rate, now):
        self.audio.align(seconds, rate)
        self.rate = rate
        self.last_rate_at = now
        self.playing = self.aligned = True
        self.base_rate = rate
        self.last_seek = now
        self.hard_error_sign = 0

    def _follow(self, target, error, base_rate, now):
        if abs(base_rate - self.base_rate) > self.base_rate * 0.02:
            self.base_rate = base_rate
            self.hard_error_sign = 0
            self._set_rate(base_rate, now, force=True)
            return "rate"
        if error is None or now - self.last_seek < self.SETTLE_SECONDS:
            return "none"

        hard_sign = (1 if error > 0 else -1) if abs(error) >= self.HARD_ERROR else 0
        if hard_sign and hard_sign == self.hard_error_sign and now - self.last_seek >= self.SEEK_COOLDOWN:
            self._align(target, base_rate, now)
            return "drift_seek"

        self.hard_error_sign = hard_sign
        correction = max(-0.04, min(0.04, error * 0.5)) if abs(error) >= self.SOFT_ERROR else 0.0
        adjusted = max(0.05, min(16.0, base_rate * (1 + correction)))
        if self._set_rate(adjusted, now):
            return "drift_rate"
        return "none"

    def _set_rate(self, rate, now, *, force=False):
        if self.rate == rate and not force:
            return False
        if not force and (now - self.last_rate_at < 0.45 or abs(self.rate - rate) < rate * 0.012):
            return False
        self.audio.set_rate(rate)
        self.rate = rate
        self.last_rate_at = now
        return True
