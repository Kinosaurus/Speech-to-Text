"""Experimental forward-only book matching on cumulative KeenASR callbacks.

The caller supplies text and the live PCM tail, never reading timestamps.
A book can have many progress cues but only some need to play a scene.
"""

from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import combinations

from books_to_life.matching.keen_acoustic import HISTORY, audio_end, preload_audio_processing
from books_to_life.matching.keen_tracker import RATE, KeenTracker, _hypothesis, _words, ordered_span


# C only removes a single grammatical word between intact anchors.
_CONNECTORS = frozenset("am is are was were be a an the".split())
_WEAK = _CONNECTORS | frozenset("he she it we they i you this that to at in of on and".split())


@dataclass(frozen=True)
class BookDecision:
    index: int  # one-based cue number
    sample: int
    candidate_sample: int
    match: str
    start: int  # inclusive token position in the current cumulative hypothesis
    end: int    # exclusive


@dataclass(frozen=True)
class BlockedRecovery:
    proposal: BookDecision
    completed_at: int
    source: str


class _AttemptHistory:
    """E guards only B. An old completion must postdate the reused opening.

    Record exact observations even if the recognizer later withdraws them or
    the waveform check rejects playback. They are boundaries, never releases.
    """

    def __init__(self):
        self.first_seen = []
        self.completed = {}
        self.blocked = []

    def revise(self, old, tokens, sample):
        # Only an unchanged prefix is guaranteed to be the same speech.
        common = 0
        for prev, cur in zip(old, tokens):
            if prev != cur:
                break
            common += 1
        self.first_seen[common:] = [sample] * (len(tokens) - common)

    def mark(self, index, sample, source):
        self.completed.setdefault(index, []).append((sample, source))

    def stale(self, p):
        if p.match not in ("restart", "interruption"):
            return False
        opening = self.first_seen[p.start]
        for tick, source in self.completed.get(p.index, ()):
            if opening <= tick and p.sample - tick > 2 * RATE:
                self.blocked.append(BlockedRecovery(p, tick, source))
                return True
        return False


def _contrasts(cues):
    """Protect the differing positions of cues sharing a common frame."""
    required = [set() for _ in cues]
    for i, j in combinations(range(len(cues)), 2):
        left, right = cues[i], cues[j]
        if left == right or abs(len(left) - len(right)) > 2:
            continue
        diff = SequenceMatcher(None, left, right, autojunk=False)
        shared = sum(n for _, _, n in diff.get_matching_blocks())
        if shared < 2 or max(len(left), len(right)) - shared > 2:
            continue
        if 5 * shared < 3 * max(len(left), len(right)):
            continue
        for op, a, b, c, d in diff.get_opcodes():
            if op != "equal":
                required[i].update(range(a, b))
                required[j].update(range(c, d))
    return required


def _recover(cue, tokens, end, required, rules):
    """Match two uninterrupted runs within one snapshot. No cross-update splicing."""
    n = len(cue)
    if tokens[end] != (cue[-1], True):
        return None
    words = tuple(w for w, _ in tokens)
    if n in (3, 4) and "C" in rules and cue[0] not in _WEAK and cue[-1] not in _WEAK:
        for gap in range(1, n - 1):
            if gap in required or cue[gap] not in _CONNECTORS:
                continue
            anchors = cue[:gap] + cue[gap + 1:]
            first = end + 1 - len(anchors)
            if (first >= 0 and words[first:end + 1] == anchors
                    and all(ok for _, ok in tokens[first:end + 1])):
                return first, "connector"
    if n < 4:
        return None
    # B: all words survive, but a single interruption exceeds the two
    # insertions handled by ordered_span. Shorter cues need an actual restart.
    for extra in (range(3, 7) if "B" in rules else ()):
        start = end + 1 - n - extra
        if start < 0:
            break
        for split in range(2, n - 1):
            middle = start + split
            if (words[start:middle] != cue[:split]
                    or words[middle + extra:end + 1] != cue[split:]):
                continue
            restart = cue[split] in words[middle:middle + extra]
            if not restart and min(split, n - split) < 3:
                continue
            matched = tokens[start:middle] + tokens[middle + extra:end + 1]
            if (matched[0][1] and sum(not ok for _, ok in matched) <= n // 4
                    and all(matched[k][1] for k in required)):
                return start, "restart" if restart else "interruption"

    # A: one internal gap of up to two words, with three words on
    # either side and at least 75% coverage of the reference.
    if "A" not in rules:
        return None
    for missing in (1, 2):
        if n - missing < 6 or missing * 4 > n:
            continue
        for extra in range(3):
            start = end + 1 - (n - missing) - extra
            if start < 0:
                continue
            for split in range(3, n - missing - 2):
                middle = start + split
                if (words[start:middle] != cue[:split]
                        or words[middle + extra:end + 1] != cue[split + missing:]
                        or required.intersection(range(split, split + missing))):
                    continue
                matched = tokens[start:middle] + tokens[middle + extra:end + 1]
                if all(ok for _, ok in matched):
                    return start, "phrase-gap"
    return None


def _remap_used(old, new, used):
    """An insertion before consumed speech must not expose that speech again."""
    if not used or old[:used] == new[:used] or len(old) < used:
        return used
    for op, i, j, k, l in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if i < used <= j:
            return max(used, k + used - i if op == "equal" else l)
    return used


def _overlap(a, b):
    return a.start < b.end and b.start < a.end


class KeenBookTracker:
    """D owns evidence spans. DAB adds gaps/restarts. DABC adds short connectors.

    Supply one full hypothesis per change and call observe at due_sample
    between changes. A revision at the deadline takes priority. Return a tuple
    because one SDK callback can contain multiple distinct spoken phrases.
    """

    def __init__(self, sentences, *, version="D", recovery_guard="off"):
        # Offline comparisons can select any subset, including the empty
        # baseline. The live panel selects DABC with the full guard.
        if (not isinstance(version, str) or not set(version) <= set("ABCD")
                or len(set(version)) != len(version)):
            raise ValueError("Unknown book tracker variant")
        if recovery_guard not in ("off", "keen", "full"):
            raise ValueError("Unknown recovery guard")
        self._history = None if recovery_guard == "off" else _AttemptHistory()
        self._use_shadow = recovery_guard == "full"
        self.cues = tuple(_words(text) for text in sentences)
        if not self.cues or not all(self.cues):
            raise ValueError("Provide at least one nonempty cue")
        preload_audio_processing()
        self.version = version
        self._exclusive = "D" in version
        self._recoveries = frozenset(version) - {"D"}
        self._required = _contrasts(self.cues) if self._exclusive else [set() for _ in self.cues]
        self._clock = -1
        self._tokens = ()
        self._pending = {}
        self._used = 0
        self._next = 1
        self._closed = False

    @property
    def due_sample(self):
        return min((p.sample for p in self._pending.values()), default=None)

    @property
    def blocked_recoveries(self):
        return tuple(self._history.blocked) if self._history else ()

    def advance(self, completed):
        """Honor progress made by another recognizer, including skipped cues."""
        if completed >= self._next:
            self._next = completed + 1
            self._pending = {i: p for i, p in self._pending.items() if i >= self._next}

    def restart_stream(self, completed):
        """Forget the old hypothesis but keep the book and its contrast words."""
        self.advance(completed)
        self._clock = -1
        self._tokens = ()
        self._pending.clear()
        self._used = 0
        if self._history:
            self._history = _AttemptHistory()

    def close(self):
        self._pending.clear()
        self._tokens = ()
        if self._history:
            self._history.first_seen.clear()
            self._history.completed.clear()
        self._closed = True

    def _propose(self, sample, text):
        tokens = tuple(_hypothesis(text))
        old = self._tokens
        if tokens == old:
            return
        if self._history:
            self._history.revise(old, tokens, sample)
        self._used = _remap_used(old, tokens, self._used)
        self._tokens = tokens
        for index in range(self._next, len(self.cues) + 1):
            current = self._pending.get(index)
            if current is not None and old[:current.end] == tokens[:current.end]:
                continue
            self._pending.pop(index, None)
            cue = self.cues[index - 1]
            required = self._required[index - 1]
            for end in range(len(tokens) - 1, max(self._used - 1, len(tokens) - 4), -1):
                if tokens[end] != (cue[-1], True) or old[:end + 1] == tokens[:end + 1]:
                    continue
                match = ordered_span(cue, tokens, end, required)
                # Only extend recognition at the current or following cue.
                # The original ordered matcher can still make forward jumps.
                if not match and self._recoveries and index <= self._next + 1:
                    match = _recover(cue, tokens, end, required, self._recoveries)
                if not match or match[0] < self._used:
                    continue
                start, kind = match
                if self._history and kind == "exact":
                    self._history.mark(index, sample, "keen")
                self._pending[index] = BookDecision(
                    index, sample + KeenTracker.SETTLE, sample, kind, start, end + 1)
                break

    def _wins(self, proposed):
        # A suffix of a longer exact cue is weaker. Equal non-identical
        # alternatives abstain. Identical repeated lines follow book order.
        def rank(p):
            return (p.match == "exact", p.match == "ordered", len(self.cues[p.index - 1]))
        for other in self._pending.values():
            if other is proposed or not _overlap(other, proposed):
                continue
            if rank(other) > rank(proposed):
                return False
            if rank(other) == rank(proposed):
                if (self.cues[other.index - 1] != self.cues[proposed.index - 1]
                        or other.index < proposed.index):
                    return False
        return True

    def observe(self, sample, *, pcm, keen=None, shadow_completed=()):
        """Process this tick only. Shadow input is a sequence of one-based cue
        indices completed by the other tracker now, never future timestamps.
        A full guard with no shadow input works like the Keen-only guard.
        """
        if self._closed:
            return ()
        if type(sample) is not int or sample <= self._clock:
            raise ValueError("Expected increasing non-negative sample positions")
        tail = memoryview(pcm).cast("B")
        if len(tail) != 2 * min(sample, HISTORY):
            raise ValueError("Expected the PCM tail through this sample only")
        if self._use_shadow:
            for index in shadow_completed:
                if type(index) is not int or not 1 <= index <= len(self.cues):
                    raise ValueError("Invalid shadow cue index")
                if index >= self._next:
                    self._history.mark(index, sample, "shadow")
        self._clock = sample
        if keen is not None:
            self._propose(sample, keen)
        due = [p for p in self._pending.values() if p.sample <= sample]
        if not due:
            return ()
        chosen = [p for p in due if not self._exclusive or self._wins(p)]
        for p in due:
            self._pending.pop(p.index)
        if not chosen or audio_end(tail, sample)[0] != "clear":
            return ()
        released = []
        # Independent cue detectors release simultaneous matches in book order.
        for p in sorted(chosen, key=lambda p: (p.end if self._exclusive else 0, p.index)):
            if (p.index < self._next or p.start < self._used
                    or sample - p.candidate_sample > KeenTracker.ENDING_SKEW):
                continue
            if self._history and self._history.stale(p):
                continue
            if self._exclusive:
                self._used = p.end
            self._next = p.index + 1
            released.append(BookDecision(p.index, sample, p.candidate_sample, p.match, p.start, p.end))
        self._pending = {i: p for i, p in self._pending.items()
                         if i >= self._next and p.start >= self._used}
        return tuple(released)
