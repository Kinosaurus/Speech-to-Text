"""Internal replay of a Keen-first session with a warm Nemotron standby.

The parent owns the clock and the one-shot effect gate. Feed both engines
the same recording. Each gets its own tracker. Only the selected engine
may move the shared cursor or request an effect. No SDK is started here.
"""
import math


class TrialSession:
    # Retire the evaluation recognizer ahead of the SDK's 15-minute exit.
    HANDOFF_SECONDS = 14 * 60

    def __init__(self):
        self.run = 0
        self.generation = 0
        self.engine = None
        self._clock = -math.inf

    @property
    def token(self):
        return self.run, self.generation

    def start(self, now, *, keen_ready=True):
        """Explicit start of a new evaluation. Count from Keen page startup."""
        if self.engine is not None:
            raise RuntimeError("End the current reading before starting another")
        if not math.isfinite(now) or now < self._clock:
            raise ValueError("Expected a monotonic start time")
        self.run += 1
        self.generation = 0
        self.engine = "keen" if keen_ready else "nemotron"
        self.deadline = now + self.HANDOFF_SECONDS
        self._clock = self._since = now
        self.next_cue = 1
        self.played = set()
        return self.token

    def advance(self, now):
        """The parent calls this independently of any SDK callbacks."""
        if not math.isfinite(now) or now < self._clock:
            raise ValueError("Expected a monotonic clock")
        self._clock = now
        if self.engine == "keen" and now >= self.deadline:
            self._since = self.deadline
            self.engine = "nemotron"
        return self.engine

    def failed(self, run, now):
        """A worker exit affects its own run, even across a manual jump."""
        if run == self.run and self.engine == "keen":
            self.advance(now)
            if self.engine == "keen":
                self.engine = "nemotron"
                self._since = now

    def reposition(self, now, next_cue, *, reset=False):
        if self.engine is None or next_cue < 1:
            raise ValueError("Expected an active reading and a one-based cue")
        self.advance(now)
        self.generation += 1
        self.next_cue = next_cue
        self._since = now
        if reset:
            self.played.clear()
        return self.token

    def observe(self, token, engine, now, evidence_at, *, trigger=None, next_cue=None):
        """Return the cue to play. Times share the parent's monotonic clock."""
        if token != self.token or self.engine is None:
            return None
        if engine != self.advance(now) or not self._since <= evidence_at <= now:
            return None
        play = None
        if trigger is not None and trigger >= self.next_cue:
            if trigger not in self.played:
                self.played.add(trigger)
                play = trigger
            self.next_cue = trigger + 1
        if next_cue is not None:
            self.next_cue = max(self.next_cue, next_cue)
        return play

    def end(self):
        self.engine = None
