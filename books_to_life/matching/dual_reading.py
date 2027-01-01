"""Coordinate two independent reading positions and one stream of effects."""
from copy import deepcopy
from dataclasses import replace

from books_to_life.context.book_context import BookContext
from books_to_life.matching.alignment_matcher import AlignmentUpdate
from books_to_life.matching.checkpoint_matcher import normalize_text
from books_to_life.matching.dual_confirmation import DualConfirmation, short_hints


class _Opening:
    """One attempt per session, on the audio clock of the paired decoder."""

    def __init__(self, index, words):
        self.index = index
        self.words = words
        self.prefix_at = None
        self.complete_at = None
        self.closed = False

    def _keeps_prefix(self, words):
        # ASR may stream the final word in pieces, e.g. "ten" then "tennis".
        return (words == self.words[:-1] or
                (words[:-1] == self.words[:-1] and self.words[-1].startswith(words[-1])))

    def check(self, full, short, changed):
        t = full['end']
        activity = full.get('opening_activity')
        if not activity:
            self.closed = True
            return False
        left = normalize_text(full['text']).split()
        right = normalize_text(short['text']).split()
        if left != self.words or right != self.words:
            if self.complete_at is not None or max(len(left), len(right)) > len(self.words):
                self.closed = True
            elif changed and left == right == self.words[:-1]:
                self.prefix_at = t
            elif changed and not (self._keeps_prefix(left) and self._keeps_prefix(right)):
                # A revision can retract the prefix. A pause or one decoder
                # getting to the ending first still preserves that evidence.
                self.prefix_at = None
            return False
        if self.complete_at is None:
            # A clock tick cannot supply missing words or refresh late guesses.
            if (not changed or self.prefix_at is None or round(t - self.prefix_at, 5) < .08
                    or not activity['recent']):
                self.closed = True
                return False
            self.complete_at = t
        elapsed = round(t - self.complete_at, 5)
        self.closed = elapsed >= .32
        return elapsed in (0., .16, .32) and activity['quiet']


class DualReading:
    def __init__(self, matcher, context=None, *, hotwords=None, short_opening=True):
        # Clone once, after any manual page selection and before the first word.
        # The two trackers must never advance each other's hint windows.
        self.full = matcher
        self.short = deepcopy(matcher)
        self.context = context
        if context is not None:
            self.short_context = BookContext(
                self.short, lookahead=context.lookahead, prompt_words=context.prompt_words,
                initial_prompt=context.manual_prompt, hotwords=context.manual_hotwords, phrase_only=True)
            hotwords = self.short_context.hints.hotwords
        self.short_hotwords = short_hints(hotwords)
        self.ids = [str(c['id']) for c in matcher.checkpoints]
        self.ordinals = {ident: i for i, ident in enumerate(self.ids, 1)}
        self.gate = DualConfirmation([c['checkpoint_text'] for c in matcher.checkpoints],
                                     require_ending=True, recover=True)
        self.gate.position = self.current_index = matcher.current_index
        self.tracked_page = matcher.tracked_page
        self._candidate = None
        self._withheld = set()
        words = matcher.short_opening_words() if short_opening else None
        self.short_opening = bool(words)
        self._opening = _Opening(self.current_index, words) if words else None

    @property
    def current_checkpoint(self):
        if self.current_index < len(self.ids):
            return self.full.checkpoints[self.current_index]
        return None

    def refresh(self):
        """Send both hint windows atomically, even when only one moved."""
        if self.context is None:
            return None
        full = self.context.refresh()
        short = self.short_context.refresh()
        words = short_hints(short.hotwords) if short else self.short_hotwords
        if full is None and words == self.short_hotwords:
            return None
        self.short_hotwords = words
        return self.context.hints, words

    def _hit(self, update):
        return self.ordinals[update.checkpoint_id] if update and update.triggered else 0

    def process(self, segments, short_segments, changed):
        """Only the returned decision can play a sound or start a projection."""
        if segments[0]['completed']:
            # EOF may revise the transcript, but cannot confirm an effect.
            return AlignmentUpdate(None, 0, 0, 0, False, self.current_checkpoint is None)
        t = segments[0]['end']
        full_text = segments[0]['text'] if changed[0] else None
        short_text = short_segments[0]['text'] if changed[1] else None
        full = self.full.process(full_text, segments) if changed[0] else None
        short = self.short.process(short_text, short_segments) if changed[1] else None
        full_hit, short_hit = self._hit(full), self._hit(short)
        old = self._candidate
        if full_hit > self.gate.position:
            self._candidate = full
        # Audio-only ticks are for the quiet check. They must never advance a
        # tracker, expire an ordinary pending cue or add an alignment vote.
        decision = self.gate.step(t, (full_text, short_text), (full_hit, short_hit)) if any(changed) else None
        opening = self._opening
        if opening is not None:
            if (decision or self.gate.pending or self.full.current_index != opening.index
                    or self.short.current_index != opening.index):
                self._opening = None
            elif opening.check(segments[0], short_segments[0], any(changed)):
                # Move both hint windows as well as the once-only effect gate.
                full = self.full.confirm_short_opening()
                short = self.short.confirm_short_opening()
                self._opening = None
                if full.triggered and short.triggered:
                    self.gate.position = opening.index + 1
                    self._candidate = full
                    decision = self.gate.position, t, 'opening'
            elif opening.closed:
                self._opening = None
        source = decision[2] if decision else None
        if decision:
            update = short if source == 'short' else self._candidate
        else:
            update = self._candidate or full or short
        if not self.gate.pending:
            self._candidate = None

        # Progress shown to the operator follows released decisions and skips
        # agreed by both trackers. A pending full hit remains the next cue.
        previous = self.current_index
        progress = min(self.full.hint_checkpoint_index, self.short.hint_checkpoint_index)
        if self.gate.pending:
            progress = min(progress, self.gate.pending[0] - 1)
        self.current_index = max(previous, self.gate.position, progress)
        page = min(self.full.tracked_page, self.short.tracked_page)
        if self.gate.pending:
            pending_end = self.full.checkpoint_ranges[self.gate.pending[0] - 1][1]
            page = min(page, self.full._page_at(pending_end))
        self.tracked_page = max(self.tracked_page, page)
        if decision:
            end = self.full.checkpoint_ranges[decision[0] - 1][1]
            self.tracked_page = max(self.tracked_page, self.full._page_at(end))
        # Closing a pending window must not mark a cue withheld if the
        # short decoder just confirmed the very same cue.
        released = update.checkpoint_id if decision else None
        advanced = [ident for ident in self.ids[previous:self.current_index]
                    if ident != released and ident not in self._withheld]
        suppressed = [ident for ident in advanced if ident in self.full.suppressed_checkpoint_ids
                      or ident in self.short.suppressed_checkpoint_ids]
        reason = None
        if old and old is not self._candidate and old.checkpoint_id != released:
            if old.checkpoint_id not in suppressed:
                suppressed.append(old.checkpoint_id)
            if old is update:
                reason = 'The short-hint decoder did not confirm the ending within 1.28 seconds.'
        elif not decision and update and update.checkpoint_id in suppressed:
            reason = update.effect_suppression_reason
        self._withheld.update(suppressed)
        skipped = tuple(ident for ident in advanced if ident not in self._withheld)
        pending = self._candidate.checkpoint_id if self._candidate else None
        if update is None or (not decision and self.ordinals.get(update.checkpoint_id, 0) <= self.gate.position):
            update = AlignmentUpdate(None, 0, 0, 0, False, False)
        return replace(
            update, triggered=bool(decision), effect=update.effect if decision else None,
            completed=self.current_checkpoint is None, confirmation_source=source,
            # Only the current full snapshot has offsets into the visible text.
            partial_words=update.partial_words if update is full else (),
            skipped_checkpoint_ids=skipped, additional_suppressed_checkpoint_ids=tuple(suppressed),
            effect_suppressed=False, effect_suppression_reason=reason,
            effect_pending_checkpoint_id=pending or update.effect_pending_checkpoint_id)
