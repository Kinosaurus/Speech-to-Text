"""Bounded next-anchor recovery without lowering global match requirements."""
from collections import Counter, defaultdict
from dataclasses import replace
from difflib import SequenceMatcher

from books_to_life.matching.alignment_matcher import AlignmentSpan, AlignmentUpdate, align_words
from books_to_life.matching.boundary_matcher import BoundaryEvidenceMatcher
from books_to_life.matching.checkpoint_matcher import fuzz, normalize_text
from books_to_life.matching.effect_permission import (
    ARTICLES, EffectPermission, anchor_word_evidence, similar,
)
from books_to_life.matching.phonetic_endpoint import pronunciations
from books_to_life.matching.word_boundaries import NEGATIONS, contiguous_boundary_match, cue_ends


def _word_updates(previous, updates, current, revision):
    """Preserve token ages across cumulative rewrites and a sliding transcript."""
    if not previous or len(updates) != len(previous):
        return [revision] * len(current)
    if current[:len(previous)] == previous:
        return updates + [revision] * (len(current) - len(previous))
    result = [revision] * len(current)
    # Only compare the bounded recognition buffers, never the whole story.
    for old, new, size in SequenceMatcher(None, previous, current, autojunk=False).get_matching_blocks():
        result[new:new+size] = updates[old:old+size]
    return result


def _eligible_ends(buffer, updates, since, anchor):
    """An update can also complete a cue by correcting its middle word."""
    ends = []
    for end in range(len(buffer), 0, -1):
        start = end - len(anchor)
        if (updates[end-1] >= since
                or (start >= 0 and buffer[start:end] == anchor and max(updates[start:end]) >= since)):
            ends.append(end)
    return tuple(ends)


class TimelyEvidenceMatcher(BoundaryEvidenceMatcher):
    mode = 'experimental contextual alignment with timely anchor recovery'
    expand_default_window = False
    _permission_grace_seconds = 2.0
    _permission_grace_updates = 4
    _landmark_words = 5
    # Ten exact words out of twelve clear the default score and coverage
    # without assigning any credit to the two missing positions.
    _gap_context = 12
    _gap_seconds = 4.0
    _unsafe_omissions = NEGATIONS | {
        'cannot', 'without', 'neither', 'nor', 'nobody', 'nothing', 'none', 'unless',
        'hardly', 'scarcely', 'aint', 'neednt', 'cant', 'wont', 'isnt', 'arent',
        'wasnt', 'werent', 'didnt', 'doesnt', 'couldnt', 'wouldnt', 'shouldnt',
        'mustnt', 'havent', 'hasnt', 'hadnt',
    }

    @staticmethod
    def _default_window_words(book_word_count):
        six_percent_rounded = (6 * book_word_count + 50) // 100
        return max(12, min(60, six_percent_rounded))

    def __init__(self, *args, **kwargs):
        self._pending_effect = None
        self._checkpoint_prefix = None
        self._slow_completion = False
        self._aside_prefix = None
        self._retry = None
        self._jump_candidate = None
        self._word_updates = []
        self._confirming = None
        self._interrupted_exact = None
        self._last_aligned_segment = None
        self._gap_prefix = None
        self._gap_match = None
        self.start_word = None
        super().__init__(*args, **kwargs)
        self._landmarks = defaultdict(list)
        for end in range(self._landmark_words, len(self.words) + 1):
            self._landmarks[tuple(self.words[end - self._landmark_words:end])].append(end)
        self._effect_permissions = {
            str(cp['id']): EffectPermission(cp, self.default_min_coverage, self.words[max(0, start-3):start])
            for cp, (start, end) in zip(self.checkpoints, self.checkpoint_ranges)}
        # The book is immutable. Avoid three full-book scans per audio update.
        starts = defaultdict(list)
        for i, word in enumerate(self.words):
            starts[word].append(i)
        self._unique_cues = [
            not any(i != start and self.words[i:i + end - start] == self.words[start:end]
                    for i in starts[self.words[start]])
            for start, end in self.checkpoint_ranges
        ]
        # Six words leave two on each side of the gap. From ten words
        # onward the normal coverage rule already permits two omissions.
        # Different cues may become identical after the same deletion.
        shortened = Counter(
            tuple(self.words[start:gap] + self.words[gap+2:end])
            for start, end in self.checkpoint_ranges if 6 <= end-start <= 9
            for gap in range(start + 2, end - 3)
        )
        self._unique_shortened = {
            text for text, count in shortened.items()
            if count == 1 and len(set(text)) >= 4 and text[-1] not in text[:-1]
            and not any(tuple(self.words[i:i+len(text)]) == text for i in starts[text[0]])
        }
        self.suppressed_checkpoint_ids = set()

    def start_at_page(self, page):
        """Position a fresh recognition stream without manufacturing speech evidence."""
        if type(page) is not int or page not in self.page_ranges:
            raise ValueError('Choose a page in this book.')
        if self._fresh_updates or self.start_word is not None:
            raise ValueError('A page start requires a new recognition stream.')
        start, _ = self.page_ranges[page]
        self.start_word = start
        self.tracked_word_position = start
        self.current_index = next((i for i, (left, _) in enumerate(self.checkpoint_ranges)
                                   if left >= start), len(self.checkpoints))
        self.skipped_checkpoint_ids.update(str(cp['id']) for cp in self.checkpoints[:self.current_index])

    @property
    def completed(self):
        return super().completed and self._pending_effect is None

    @property
    def current_checkpoint(self):
        # Reading can finish while its last one-shot decision is still pending.
        return self.checkpoints[self.current_index] if self.current_index < len(self.checkpoints) else None

    @property
    def hint_checkpoint_index(self):
        # Reading progress can advance before an unfinished checkpoint's permission resolves.
        return self.current_index - 1 if self._pending_effect is not None else self.current_index

    def _start_retry(self, update, segments, time):
        prefixes = {float(segment['start']): normalize_text(segment['text']).split()
                    for segment in segments if float(segment['end']) == time}
        self._retry = dict(update=update, time=time, prefixes=prefixes, confirmations=0,
                           evidence=(time, [], False))

    def _read_update(self, transcript, segments):
        # An older callback cannot revise the current hypothesis or finalize
        # it. Finalization at the same audio time is still valid.
        if segments and self._audio_time and max(float(s['end']) for s in segments) < self._audio_time:
            self._gap_prefix = None
            return False
        previous = self._buffer[:]
        if not super()._ingest(transcript, segments):
            return False
        if self._confirming is not None and self._confirming[0] != self._pending_scene:
            self._confirming = None
        self._word_updates = _word_updates(previous, self._word_updates, self._buffer, self._fresh_updates)
        return True

    def _cue_ends(self, scene, *, since=None, confirming=False):
        """New words can finish a cue. A second vote may confirm that same occurrence."""
        if not self._word_updates:
            return cue_ends(self._buffer, None)
        if since is None:
            since = self._fresh_updates
            if (self._confirming is not None and self._confirming[0] == scene
                    and (confirming or (self._pending_scene == scene and tuple(self._buffer) == self._evidence_text))):
                since = self._confirming[1]
        start, end = self.checkpoint_ranges[scene]
        return _eligible_ends(self._buffer, self._word_updates, since, self.words[start:end])

    def _reject_candidate(self, ambiguous):
        super()._reject_candidate(ambiguous)
        self._interrupted_exact = None
        if not ambiguous and self._one_word_after_exact_cue():
            # Save the occurrence, not a vote. Only the next overlapping
            # alignment can confirm it, never the unrecognised word itself.
            self._interrupted_exact = self._confirming
        if ambiguous or tuple(self._buffer) != self._evidence_text:
            self._confirming = None

    def _one_word_after_exact_cue(self):
        scene = self._pending_scene
        if (self._confirming is None or scene is None
                or not self.current_index <= scene <= self.current_index + 1
                or not self._unique_cues[scene] or self.confirmations != 1
                or self._fresh_updates != self._evidence_update + 1
                or self._evidence_completed):
            return False
        if self._segments and not self._segments[-1]['start'] < self._evidence_time < self._audio_time:
            return False
        start, end = self.checkpoint_ranges[scene]
        cue = self.words[start:end]
        # A full buffer drops one word on the left when ASR appends a word.
        return (self._evidence_end == end and len(cue) >= self.minimum_words
                and self._evidence_text[-len(cue):] == tuple(cue)
                and tuple(self._buffer[:-1]) == self._evidence_text[1-self.transcript_words:]
                and self._word_updates[-2] == self._evidence_update)

    def _resume_exact_confirmation(self, scene, best):
        interrupted, self._interrupted_exact = self._interrupted_exact, None
        if (not interrupted or scene != self._pending_scene or scene != interrupted[0]
                or self._fresh_updates != self._evidence_update + 2
                or not best.start < self._evidence_end < best.end
                or self._buffer[-1] != self.words[best.end - 1]):
            return
        if self._segments and (self._segments[-1]['start'] >= self._evidence_time
                               or self._audio_time - self._evidence_time > self._permission_grace_seconds):
            return
        # An ASR revision must not borrow the old endpoint. Require the same
        # occurrence, with its original word ages, even as the buffer rolls.
        start, end = self.checkpoint_ranges[scene]
        cue = self.words[start:end]
        for stop in range(len(cue), len(self._buffer)):
            if (self._word_updates[stop - 1] == self._evidence_update
                    and self._buffer[stop-len(cue):stop] == cue
                    and max(self._word_updates[stop-len(cue):stop]) == self._evidence_update):
                self._confirming = interrupted
                return

    def process(self, transcript, segments=None):
        self._jump_handled = False
        self._gap_match = None
        previous_index = self.current_index
        previous_position = self.tracked_word_position
        update = self._process_progress(transcript, segments)
        if not update.duplicate:
            # A timestamp change alone cannot renew old prefix evidence.
            advanced = previous_position < self.tracked_word_position == update.alignment_end
            self._last_aligned_segment = self._segments[-1] if segments and advanced else None
            if (self._jump_handled or self.current_index != previous_index or not segments
                    or update.ambiguous or update.recovering):
                self._gap_prefix = None
            elif advanced and self.current_checkpoint is not None:
                self._remember_gap_prefix()
        if self._jump_handled:
            return update
        if self.current_index != previous_index:
            self._retry = None
        if segments and (update.effect_suppressed or self._retry):
            end = max(float(segment['end']) for segment in segments)
            if update.effect_suppressed:
                self._start_retry(update, segments, end)
            else:
                return self._process_retry(update, segments, end)
        return update

    def _page_at(self, end):
        return next(page for page, (start, stop) in self.page_ranges.items() if start < max(1, end) <= stop)

    @property
    def tracked_page(self):
        # Positions usually mark the end of a spoken word. A manual start is
        # just before the first word, on the other side of the page boundary.
        position = self.tracked_word_position
        return self._page_at(position + 1 if position == self.start_word else position)

    def _is_page_jump(self, start, end):
        position = self.tracked_word_position
        if end <= position - self.minimum_words:
            return end < position - self.backtrack_words or self._page_at(end) != self.tracked_page
        if start >= position and self._page_at(start + 1) != self.tracked_page:
            return True
        return start >= position + self.minimum_words and end > position + self.window_words

    def _matching_landmarks(self, heard):
        size = self._landmark_words
        candidates = []
        for end in self._landmarks.get(tuple(heard[-size:]), ()):
            start = end - size
            while start and end - start < len(heard) and heard[start - end - 1] == self.words[start - 1]:
                start -= 1
            if len(set(self.words[start:end])) >= 5:
                candidates.append((start, end))
        longest = max((end - start for start, end in candidates), default=0)
        # One extra matching word can come from an ASR split or rewrite at
        # the start of a repeated line. Wait for stronger separation.
        return [(start, end) for start, end in candidates if end - start >= longest - 1]

    def _unfinished_landmark(self, heard, previous):
        if previous is None or len(heard) <= self._landmark_words:
            return False
        _, end, observed_at, observed_on = previous
        if (end == len(self.words) or self._audio_time - observed_at > 12
                or self._fresh_updates - observed_on > 12):
            return False
        fragment, expected = heard[-1], self.words[end]
        return (len(fragment) < len(expected) and expected.startswith(fragment)
                and heard[-self._landmark_words - 1:-1] == self.words[end - self._landmark_words:end])

    def _reacquire_position(self):
        heard = self._buffer
        best = self._matching_landmarks(heard)
        if not best:
            # Ignore adjacent decoder repeats for position lookup. They cannot
            # extend a match, and effect permission still sees the raw words.
            heard = [word for i, word in enumerate(heard) if not i or word != heard[i - 1]]
            best = self._matching_landmarks(heard)
        previous, self._jump_candidate = self._jump_candidate, None
        unfinished = not best and self._unfinished_landmark(heard, previous)
        if not unfinished and not any(self._is_page_jump(start, end) for start, end in best):
            return None

        self._jump_handled = True
        waiting = AlignmentUpdate(None, 0, 0, 0, False, self.completed,
                                  tracked_word_position=self.tracked_word_position, ambiguous=len(best) > 1)
        if unfinished:
            # Hold the exact landmark across a partial ASR word. Only the
            # complete matching word in later audio can confirm the move.
            self._jump_candidate = previous
            return waiting
        if len(best) > 1:
            self._reject_candidate(True)
            return waiting
        start, end = best[0]
        # Old matches still count for ambiguity, but only an operator can rewind.
        if end <= self.tracked_word_position:
            return waiting
        self._jump_candidate = (start, end, self._audio_time, self._fresh_updates)
        if previous is None:
            return waiting
        prior_start, prior_end, prior_time, prior_update = previous
        if (start >= prior_end or end <= prior_start or self._audio_time - prior_time > 12
                or self._fresh_updates - prior_update > 12):
            return waiting
        if end <= prior_end:
            self._jump_candidate = previous
            return waiting
        if self._segments and self._audio_time <= prior_time:
            # Remember a longer revision as already seen. Repeating it with
            # a newer timestamp cannot make it a second observation.
            return waiting
        if end - start == prior_end - prior_start == self._landmark_words:
            # Two sliding minimum-length matches do not establish that the
            # recognizer retained the first landmark while extending it.
            return waiting
        return self._commit_page_jump(start, end, prior_update, raw_landmark=heard is self._buffer)

    def _commit_page_jump(self, start, end, prior_update, *, raw_landmark):
        self._jump_candidate = None
        self._confirming = None
        # A confirmed forward jump supersedes the manual starting position.
        self.start_word = None
        scene = self._scene(end)
        # Keep a withheld cue eligible until leaving its page or reaching a later cue.
        if scene >= self.current_index or (self._retry is not None and
                self._page_at(end) != self._page_at(self._checkpoint_ends[self.current_index - 1])):
            self._retry = None
        self._checkpoint_prefix = self._aside_prefix = self._boundary_prefix = self._last_split = None
        self._clear_evidence()
        self._misses = 0
        suppressed = (self._close_pending(),) if self._pending_effect is not None else ()
        self.tracked_word_position = end
        skipped = ()
        checkpoint = None
        evidence = []
        required = 2
        if scene >= self.current_index:
            checkpoint_start, checkpoint_end = self.checkpoint_ranges[scene]
            candidate = self.checkpoints[scene]
            permission = self._effect_permissions[str(candidate['id'])]
            required = candidate.get('stability', self.default_stability)
            ends = self._cue_ends(scene, since=prior_update)
            if raw_landmark:
                # Use exactly the landing cue's position in this matched passage.
                landing = len(self._buffer) - (end - checkpoint_end)
                ends = (landing,) if landing in ends else ()
            # Position alone cannot catch up even an ambience checkpoint after a jump.
            heard_checkpoint = start <= checkpoint_start and permission.supports_anchor(
                self._buffer, word_evidence=evidence, ends=ends)[0]
            if heard_checkpoint and required <= 2:
                checkpoint = candidate
            stop = scene if heard_checkpoint else scene + 1
            skipped = tuple(str(item['id']) for item in self.checkpoints[self.current_index:stop])
            self.skipped_checkpoint_ids.update(skipped)
            self.current_index = scene + 1 if checkpoint else stop
            if heard_checkpoint and checkpoint is None:
                # Carry the two independent landmark observations into the normal
                # checkpoint matcher when this checkpoint requires a higher confirmation count.
                self._pending_scene = scene
                self.confirmations = 2
                self._evidence_end = end
                self._evidence_time = self._audio_time
                self._evidence_update = self._fresh_updates
                self._evidence_text = tuple(self._buffer)
                self._evidence_completed = bool(self._segments and self._segments[-1]['completed'])
                self._confirming = (scene, prior_update)
        ident = str(checkpoint['id']) if checkpoint else None
        if ident is not None:
            self.triggered_checkpoint_ids.add(ident)
        return AlignmentUpdate(ident, 100, 2, required, checkpoint is not None, self.completed,
                               checkpoint_position=checkpoint['checkpoint_position'] if checkpoint else None,
                               effect=checkpoint['effect'] if checkpoint else None,
                               effect_policy=permission.policy if checkpoint else None,
                               tracked_word_position=end, page=self._page_at(end), alignment_start=start,
                               alignment_end=end, skipped_checkpoint_ids=skipped, recovering=True,
                               additional_suppressed_checkpoint_ids=suppressed,
                               cue_word_evidence=tuple(evidence) if self.explain_matches else ())

    def _process_retry(self, update, segments, end):
        retry = self._retry
        prior_end, prior_words, prior_completed = retry['evidence']
        if end <= retry['time'] or end < prior_end or end < self._audio_time:
            return update
        heard = []
        completed = False
        for segment in sorted(segments, key=lambda item: float(item['start'])):
            if float(segment['end']) <= retry['time']:
                continue
            start = float(segment['start'])
            words = normalize_text(segment['text']).split()
            if start in retry['prefixes']:
                # Cumulative ASR can revise earlier speech. Only count additions
                # to a prefix that still matches the transcript at suppression.
                prefix = retry['prefixes'][start]
                if words[:len(prefix)] != prefix:
                    # A rewrite invalidates the boundary. Use this snapshot as
                    # the new baseline and wait for a subsequent append.
                    self._start_retry(retry['update'], segments, end)
                    return update
                words = words[len(prefix):]
            elif start < retry['time']:
                continue
            if words:
                heard.extend(words)
                completed = bool(segment.get('completed', False))
        heard = heard[-self.transcript_words:]
        if heard == prior_words and completed == prior_completed:
            return update
        retry['evidence'] = (end, heard, completed)
        if end - prior_end > 12:
            retry['confirmations'] = 0
        ages = _word_updates(prior_words, retry.get('ages', []), heard, self._fresh_updates)
        retry['ages'] = ages
        since = retry['since'] if retry['confirmations'] else self._fresh_updates
        saved = retry['update']
        permission = self._effect_permissions[saved.checkpoint_id]
        ends = _eligible_ends(heard, ages, since, permission.anchor)
        evidence = []
        allowed, _ = permission.permits(heard, allow_word_boundaries=True,
                                         allow_phonetic_endpoint=True, allow_article_omissions=True,
                                         word_evidence=evidence, ends=ends)
        if not allowed or any(word.kind == 'omitted' and word.expected not in ARTICLES for word in evidence):
            retry['confirmations'] = 0
            return update
        retry['since'] = since
        if end > prior_end and len(evidence) == len(permission.anchor) and all(
                word.kind == 'exact' for word in evidence):
            # Native ASR may send a short, exact reread in one update.
            retry['confirmations'] = saved.confirmations_required
        elif end > prior_end or (completed and not prior_completed and heard == prior_words):
            retry['confirmations'] += 1
        if retry['confirmations'] < saved.confirmations_required:
            return update
        self._retry = None
        self.suppressed_checkpoint_ids.discard(saved.checkpoint_id)
        self.triggered_checkpoint_ids.add(saved.checkpoint_id)
        return replace(saved, triggered=True, effect=self.checkpoints[self.current_index - 1]['effect'],
                       effect_suppressed=False, effect_suppression_reason=None,
                       confirmations=retry['confirmations'],
                       cue_word_evidence=tuple(evidence) if self.explain_matches else (),
                       word_evidence=(), partial_words=(), additional_suppressed_checkpoint_ids=(),
                       skipped_checkpoint_ids=(), tracked_word_position=self.tracked_word_position,
                       completed=self.completed)

    def _process_progress(self, transcript, segments):
        self._resumed_checkpoint = False
        self._aside_completed = False
        previous_index = self.current_index
        previous_position = self.tracked_word_position
        if previous_index >= len(self.checkpoints):
            # Allow a fresh retry of a withheld final cue.
            fresh = self._read_update(transcript, segments)
            recovery = self._reacquire_position() if fresh else None
            if recovery is not None:
                return recovery
            if self._pending_effect is None:
                return AlignmentUpdate(None, 0, 0, 0, False, True, tracked_word_position=self.tracked_word_position)
            update = replace(self._pending_effect['update'], triggered=False, effect=None,
                             completed=False, duplicate=not fresh, skipped_checkpoint_ids=())
        else:
            update = super().process(transcript, segments)
        if self._jump_handled:
            return update
        if self.current_index != previous_index:
            self._checkpoint_prefix = None
            self._aside_prefix = None
        extra_suppressed = ()
        if self._pending_effect is not None:
            pending = self._pending_effect
            if update.triggered:
                # A later checkpoint takes priority. Never replay an old effect
                # after that new scene, and do not lose the new scene's event.
                extra_suppressed = (self._close_pending(),)
            else:
                return self._resolve_pending(update)
        if not update.triggered:
            return update
        permission = self._effect_permissions[update.checkpoint_id]
        checkpoint_start, checkpoint_end = self.checkpoint_ranges[self.current_index - 1]
        # A later alignment starting beyond the cue cannot confirm an old
        # occurrence just because the recognizer still includes its text.
        ends = self._cue_ends(self.current_index - 1, confirming=update.alignment_start < checkpoint_end)
        if (previous_position <= checkpoint_start and update.alignment_start >= checkpoint_end
                and (permission.policy == 'ambience' or update.skipped_checkpoint_ids
                     or self._page_at(update.alignment_start + 1) != self._page_at(previous_position))
                and not permission.supports_anchor(self._buffer, ends=ends)[0]):
            self.triggered_checkpoint_ids.discard(update.checkpoint_id)
            self.skipped_checkpoint_ids.add(update.checkpoint_id)
            return replace(update, triggered=False, effect=None, completed=self.completed,
                           skipped_checkpoint_ids=(*update.skipped_checkpoint_ids, update.checkpoint_id),
                           additional_suppressed_checkpoint_ids=extra_suppressed)
        # Extra permission routes belong to the acquired NEXT checkpoint;
        # a cold-start match or a jump to a later scene cannot use this aid.
        locally_acquired = (previous_position > 0
                            and update.checkpoint_id == str(self.checkpoints[previous_index]['id'])
                            and previous_position >= self.checkpoint_ranges[previous_index][0])
        words = [] if self.explain_matches else None
        allowed, reason = permission.permits(self._buffer, allow_phonetic_endpoint=locally_acquired,
                                             allow_word_boundaries=locally_acquired,
                                             allow_endpoint_fragment=(previous_position > 0
                                                 and not update.skipped_checkpoint_ids and not update.recovering),
                                             allow_article_omissions=(previous_position > 0
                                                 and not update.skipped_checkpoint_ids
                                                 and self.checkpoint_ranges[previous_index][1] <= previous_position + self.window_words
                                                 and update.checkpoint_id == str(self.checkpoints[previous_index]['id'])),
                                             word_evidence=words, ends=ends)
        if (not allowed and self._gap_match is not None and locally_acquired
                and update.alignment_end == checkpoint_end and not update.recovering):
            allowed = True
            if self.explain_matches:
                words[:] = [word for _, word in self._gap_match.word_evidence]
        if not allowed and not update.skipped_checkpoint_ids:
            evidence = self._phonetic_phrase_support(previous_index, previous_position, update.recovering,
                                                     ends=ends,
                                                     aligned_context=(update.alignment_start <= checkpoint_start - 2
                                                                      and update.alignment_end == checkpoint_end),
                                                     word_evidence=words)
            if evidence:
                allowed = True
                update = replace(update, partial_words=evidence[3])
        if not allowed and self._resumed_checkpoint:
            # Both pieces were verified against this exact anchor in order.
            allowed, reason = permission.permits(permission.anchor, word_evidence=words,
                                                 ends=(len(permission.anchor),))
        if allowed:
            if words:
                update = replace(update, cue_word_evidence=tuple(words))
            return replace(update, effect_policy=permission.policy, completed=self.completed,
                           additional_suppressed_checkpoint_ids=extra_suppressed)
        # Reading progress advances independently of this effect decision.
        self.triggered_checkpoint_ids.discard(update.checkpoint_id)
        if self._can_defer(permission, locally_acquired, update):
            self._pending_effect = dict(update=update, time=self._audio_time,
                fresh_update=self._fresh_updates, text=tuple(self._buffer),
                segment_start=self._segments[-1]['start'] if self._segments else None)
            return replace(update, triggered=False, effect=None, completed=False,
                           effect_policy=permission.policy, effect_pending_checkpoint_id=update.checkpoint_id,
                           additional_suppressed_checkpoint_ids=extra_suppressed)
        self.suppressed_checkpoint_ids.add(update.checkpoint_id)
        return replace(update, triggered=False, effect=None, effect_suppressed=True,
                       effect_suppression_reason=reason, effect_policy=permission.policy,
                       completed=self.completed, additional_suppressed_checkpoint_ids=extra_suppressed)

    def _can_defer(self, permission, acquired, update):
        if (not acquired or update.ambiguous or update.recovering or update.skipped_checkpoint_ids
                or (self._segments and self._segments[-1]['completed'])
                or any(similar(permission.anchor[-1], self._buffer[i-1])
                       for i in self._cue_ends(self.current_index - 1))):
            return False
        # An exact, recent prefix and at most one unfinished/restarted token
        # distinguish an unfolding endpoint from a reader who has moved on.
        prefix = permission.anchor[:-1]
        if len(prefix) < 2 or len(set(prefix)) < 2:
            return False
        end = self.checkpoint_ranges[self.current_index-1][1]
        at_tail = (self._buffer[-len(prefix):] == prefix
                   or self._buffer[-len(prefix)-1:-1] == prefix)
        return self.tracked_word_position <= end+1 and at_tail

    def _close_pending(self):
        ident = self._pending_effect['update'].checkpoint_id
        self.suppressed_checkpoint_ids.add(ident)
        self._pending_effect = None
        return ident

    def _resolve_pending(self, update):
        pending = self._pending_effect
        saved = pending['update']
        permission = self._effect_permissions[saved.checkpoint_id]
        expired = (self._audio_time-pending['time'] > self._permission_grace_seconds
                   or self._fresh_updates-pending['fresh_update'] > self._permission_grace_updates
                   or update.ambiguous or update.recovering)
        buffer = self._buffer
        completed = bool(self._segments and self._segments[-1]['completed'])
        changed_segment = False
        if pending['segment_start'] is not None and self._segments:
            changed_segment = self._segments[-1]['start'] > pending['segment_start']
            if changed_segment:
                # A new utterance cannot borrow the old prefix to fill an
                # omitted word. A revised completion of the old one still can.
                prior = [s for s in self._segments if s['start'] <= pending['segment_start']]
                buffer = ' '.join(s['text'] for s in prior).split()[-self.transcript_words:]
        fresh = (not update.duplicate and self._fresh_updates > pending['fresh_update']
                 and tuple(buffer) != pending['text']
                 and (not self._segments or self._audio_time > pending['time'] or completed))
        words = [] if self.explain_matches else None
        allowed = False
        if not expired and fresh:
            previous = list(pending['text'])
            changed = _word_updates(previous, [0]*len(previous), buffer, 1)
            ends = _eligible_ends(buffer, changed, 1, permission.anchor)
            allowed, _ = permission.permits(
                buffer, allow_phonetic_endpoint=True, allow_word_boundaries=True,
                allow_endpoint_fragment=not changed_segment, word_evidence=words, ends=ends,
            )
            if not allowed and not changed_segment:
                threshold = self._threshold(self.current_index - 1, False)
                allowed = permission.phonetic_split_support(
                    buffer, threshold, word_evidence=words, ends=ends) is not None
        if allowed:
            self._pending_effect = None
            self.triggered_checkpoint_ids.add(saved.checkpoint_id)
            return replace(saved, triggered=True, effect_policy=permission.policy,
                           tracked_word_position=self.tracked_word_position, completed=self.completed,
                           partial_words=(), cue_word_evidence=tuple(words or ()))
        if expired or completed or changed_segment:
            self._close_pending()
            return replace(saved, triggered=False, effect=None, effect_suppressed=True,
                           effect_policy=permission.policy, tracked_word_position=self.tracked_word_position,
                           effect_suppression_reason='one-shot endpoint remained unsupported before its pending window closed',
                           completed=self.completed, partial_words=())
        return replace(update, completed=False, effect_pending_checkpoint_id=saved.checkpoint_id)

    def _select_candidate(self, candidates):
        best = super()._select_candidate(candidates)
        if best is None:
            return None
        checkpoint = self.checkpoints[self.current_index]
        start, end = self.checkpoint_ranges[self.current_index]
        # A long page can outweigh a mismatched last word. Crossing just
        # one word into another page needs the spoken pair at the boundary,
        # otherwise a reread ending in the same common word can turn a page.
        if (best.end == self.tracked_word_position + 1 and best.end < end
                and self._page_at(best.end) != self.tracked_page
                and not all(similar(a, b) for a, b in zip(self._buffer[-2:], self.words[best.end-2:best.end]))):
            return None
        # A long alignment can stop in the prefix and treat the spoken
        # suffix as extra words. Prefer the verified local completion only
        # over an overlapping unfinished match, never a later scene.
        if (self._gap_match is not None and start <= best.end < end
                and best.start <= self._gap_prefix[0]):
            return next((span for span in candidates if span.end == end), best)
        # A single provisional syllable must not commit a one-confirmation
        # cue. Keep the preceding alignment available through a pause or
        # restart. Multi-confirmation cues still need their first observation.
        if (best.end == end and self.tracked_word_position >= max(1, start)
                and self._segments and not self._segments[-1]['completed']
                and (best.required_confirmations or checkpoint.get('stability', self.default_stability)) == 1
                and self._effect_permissions[str(checkpoint['id'])].unfinished_endpoint(
                    self._buffer, ends=self._cue_ends(self.current_index))):
            return next((span for span in candidates if span.end == end - 1), None)
        # Only resolve a near tie one word before the acquired NEXT endpoint.
        # Never reward a global jump, distant checkpoint, or unsupported anchor.
        if best.end != end-1 or self.tracked_word_position < start:
            return best
        supported, _ = self._effect_permissions[str(checkpoint['id'])].supports_anchor(
            self._buffer, ends=self._cue_ends(self.current_index))
        if not supported:
            return best
        alternatives = [span for span in candidates if span.end == end
                        and span.start <= best.end and best.start < span.end
                        and best.score-span.score <= .5]
        return max(alternatives, key=lambda span: (span.score, span.matched_words)) if alternatives else best

    def _ingest(self, transcript, segments):
        previous = self._segments[-1] if self._gap_prefix and self._segments else None
        fresh = self._read_update(transcript, segments)
        if fresh and previous is not None:
            # Every part of the suffix must come from newer audio. A
            # revision or a repeated timestamp cannot finish a skipped cue.
            latest = self._segments[-1]
            if (not segments or previous['completed'] or latest['start'] != previous['start']
                    or latest['end'] <= previous['end'] or not latest['text'].startswith(previous['text'] + ' ')):
                self._gap_prefix = None
        if fresh:
            self._remember_aside_prefix()
        if fresh and self._checkpoint_prefix is not None:
            prefix = self._checkpoint_prefix
            start, _ = self.checkpoint_ranges[self.current_index]
            for segment in self._segments:
                if segment['start'] == prefix['segment_start']:
                    offset = prefix['offset']
                    length = prefix['end'] - start
                    if segment['text'].split()[offset:offset+length] != self.words[start:prefix['end']]:
                        self._checkpoint_prefix = None
                    break
        if not fresh or self._ending_supported():
            return fresh
        start,end = self.checkpoint_ranges[self.current_index]
        tail = self._buffer[-12:]
        # ASR may append fillers/repetitions in the same update as a clean
        # prefix. Recognize a unique exact five-word book run followed by at
        # most two tokens. Save it for a FUTURE callback, never count it twice
        # as prefix and ending from one hypothesis.
        for stop in range(end-1,max(start+4,end-4),-1):
            phrase = self.words[stop-5:stop]
            if stop-5 < start or len(set(phrase)) < 3:
                continue
            if len(self._landmarks.get(tuple(phrase), ())) != 1:
                continue
            if any(tail[-(5+extra):-extra] == phrase for extra in (1,2)):
                self._boundary_prefix = dict(scene=self.current_index,end=stop,time=self._audio_time,
                                             update=self._fresh_updates,text=tuple(self._buffer))
                break
        return fresh

    def _remember_aside_prefix(self):
        """Keep exact, locally acquired checkpoint words while ASR adds an aside."""
        start, end = self.checkpoint_ranges[self.current_index]
        permission = self._effect_permissions[str(self.current_checkpoint['id'])]
        if (not self._segments or permission.policy != 'one_shot'
                or not 0 < start <= self.tracked_word_position < end):
            self._aside_prefix = None
            return
        segment = self._segments[-1]
        words = segment['text'].split()
        for stop in range(end - 1, max(start + 2, end - 4), -1):
            head = self.words[start:stop]
            if words[-len(head):] != head or len(set(head)) < 3:
                continue
            if sum(self.words[i:i+len(head)] == head for i in range(len(self.words)-len(head)+1)) != 1:
                return
            prior = self._aside_prefix
            offset = len(words) - len(head)
            if prior is None or (segment['start'], offset, stop) != prior[:3]:
                self._aside_prefix = (segment['start'], offset, stop, segment['end'])
            return

    def _aside_continuation(self, start, end):
        """Return whether an aside is underway and whether its checkpoint has resumed."""
        if self._aside_prefix is None:
            return False, False
        segment_start, offset, stop, observed_at = self._aside_prefix
        if not 0 < self._audio_time - observed_at <= 12:
            return False, False
        owner = next((i for i, segment in enumerate(self._segments)
                      if segment['start'] == segment_start), None)
        if owner is None:
            return False, False
        first = self._segments[owner]['text'].split()
        tail_start = offset + stop - start
        if first[offset:tail_start] != self.words[start:stop]:
            return False, False
        continuation = first[tail_start:]
        tail = continuation + [word for segment in self._segments[owner+1:]
                               for word in segment['text'].split()]
        suffix = self.words[stop:end]
        if (len(tail) < 2 or similar(suffix[0], tail[0])
                or len(tail) > self.transcript_words):
            return False, False
        # Apply the normal word credits to a contiguous split or join directly
        # after the saved prefix in this segment. The ordinary matcher still
        # decides whether it has enough evidence to advance or fire the cue.
        permission = self._effect_permissions[str(self.current_checkpoint['id'])]
        if any(contiguous_boundary_match(suffix, continuation[:width], permission.boundary_word_credit)
               for width in range(max(1, len(suffix) - 1), min(len(suffix) + 1, len(continuation)) + 1)):
            return False, False
        # Require the entire missing suffix, including its exact last word.
        # Two exact following book words corroborate the resumed reading.
        # A homophone in the surrounding text can supply the third word.
        context = self.words[end:end+3]
        for i in range(self.minimum_words, len(tail) - len(suffix) - 2):
            after = i + len(suffix)
            heard = tail[after:after+3]
            if tail[i:after] != suffix or len(context) != 3:
                continue
            exact = sum(a == b for a, b in zip(context, heard))
            if exact >= 2 and all(a == b or set(pronunciations(a)).intersection(pronunciations(b))
                                  for a, b in zip(context, heard)):
                return True, True
        # A reader can skip the missing words and continue into the next
        # passage. Once that text uniquely places them beyond this cue, let
        # normal alignment advance without treating it as a resumed cue.
        landmark = tuple(tail[-self._landmark_words:])
        locations = self._landmarks.get(landmark, ())
        if (len(locations) == 1 and locations[0] - self._landmark_words >= end
                and len(set(landmark)) == self._landmark_words):
            self._aside_prefix = None
            return False, False
        return True, False

    def _live_prefix(self, scene):
        prefix = self._boundary_prefix
        return (prefix is not None and scene == self.current_index == prefix['scene']
                and 0 < self._fresh_updates-prefix['update'] <= 12
                and (not self._segments or 0 < self._audio_time-prefix['time'] <= 12)
                and tuple(self._buffer) != prefix['text'])

    def _ending_supported(self):
        end = self.checkpoint_ranges[self.current_index][1]
        start = self.checkpoint_ranges[self.current_index][0]
        acquired = self.tracked_word_position > 0 and self.tracked_word_position >= start
        return bool(self._buffer and (fuzz.ratio(self._buffer[-1], self.words[end-1]) >= 75
                    or (acquired and self._effect_permissions[str(self.current_checkpoint['id'])]
                        .supports_phonetic_anchor(self._buffer, ends=self._cue_ends(self.current_index)))))

    def _threshold(self, scene, recovering):
        # A recent prefix of THIS next anchor is local acquisition, not a
        # book-wide recovery guess. Restore the configured threshold only for
        # a fresh, recognizably similar ending; unrelated scenes keep 92.
        if self._live_prefix(scene) and self._ending_supported():
            recovering = False
        if recovering and scene == self.current_index and self._article_omission_support():
            recovering = False
        return super()._threshold(scene, recovering)

    def _article_omission_support(self, *, include_partial=False, word_evidence=None):
        if self.tracked_word_position <= 0:
            return None
        _, end = self.checkpoint_ranges[self.current_index]
        if end > self.tracked_word_position + self.window_words:
            return None
        return self._effect_permissions[str(self.current_checkpoint['id'])].article_omission_support(
            self._buffer, include_partial=include_partial, word_evidence=word_evidence,
            ends=self._cue_ends(self.current_index),
        )

    def _phonetic_phrase_support(self, index, position, recovering, *, aligned_context=False,
                                 word_evidence=None, ends=None):
        start, end = self.checkpoint_ranges[index]
        if position <= 0 or end > position + self.window_words:
            return None
        anchor = self.words[start:end]
        if not self._unique_cues[index]:
            return None
        permission = self._effect_permissions[str(self.checkpoints[index]['id'])]
        threshold = self._threshold(index, recovering)
        if ends is None:
            ends = self._cue_ends(index)
        if position >= start and not recovering and self._segments and len(self._buffer) in ends:
            dialect_words = [] if word_evidence is not None else None
            evidence = permission.singapore_phrase_support(
                self._buffer, threshold, len(self._segments[-1]['text'].split()), word_evidence=dialect_words,
            )
            # A short cue can only grant permission after the ordinary alignment
            # has already confirmed the larger span. Never create a short candidate.
            short = aligned_context and len(anchor) == 4 and self.minimum_words <= 6
            if evidence and (len(anchor) >= self.minimum_words or short):
                spoken = self._buffer[-len(anchor):]
                # An exact reading elsewhere in the book takes precedence over
                # treating that same wording as a pronunciation variant here.
                if not any(self.words[i:i + len(anchor)] == spoken
                           for i in range(len(self.words) - len(anchor) + 1)):
                    if word_evidence is not None:
                        word_evidence[:] = dialect_words
                    return evidence
        evidence = permission.phonetic_phrase_support(
            self._buffer, threshold, include_partial=True, word_evidence=word_evidence, ends=ends,
        )
        if evidence and evidence[1] >= min(self.minimum_words, len(anchor)):
            return evidence
        return None

    def _remember_gap_prefix(self):
        """Save confirmed speech before a possible two-word gap in a short cue."""
        start, end = self.checkpoint_ranges[self.current_index]
        gap = self.tracked_word_position
        left = end - self._gap_context
        if (not 6 <= end - start <= 9 or not start + 2 <= gap <= end - 4 or left < 0
                or self.minimum_words > self._gap_context - 2
                or not self._unique_cues[self.current_index] or self._pending_effect):
            return
        checkpoint = self.current_checkpoint
        permission = self._effect_permissions[str(checkpoint['id'])]
        segment = self._last_aligned_segment
        prefix = self.words[left:gap]
        missing = self.words[gap:gap+2]
        if (segment['completed'] or segment['end'] < self._audio_time or permission.policy != 'one_shot'
                or checkpoint.get('stability', self.default_stability) > 2
                or set(permission.required).intersection(missing)
                # A curly apostrophe can split a negation into two tokens.
                or any(w in self._unsafe_omissions or w.endswith("n't") or w == 't' for w in missing)
                or tuple(self.words[start:gap] + self.words[gap+2:end]) not in self._unique_shortened
                or len(self._landmarks.get(tuple(prefix[-self._landmark_words:]), ())) != 1
                or segment['text'].rsplit(' ', len(prefix))[-len(prefix):] != prefix):
            return
        self._gap_prefix = gap, segment

    def _internal_gap_match(self, low, high):
        """Match ten exact words in a twelve-word passage, with one internal pair omitted."""
        if self._gap_prefix is None or self._recovering or not self._segments:
            return None
        gap, previous = self._gap_prefix
        start, end = self.checkpoint_ranges[self.current_index]
        left = end - self._gap_context
        matched = self._gap_context - 2
        segment = self._segments[-1]
        suffix = self.words[gap+2:end]
        prior = previous['text']
        text = segment['text']
        appended = text[len(prior)+1:].split()
        if (not 0 < segment['end'] - previous['end'] <= self._gap_seconds
                or appended != suffix[:len(appended)]):
            self._gap_prefix = None
            return None
        if (appended != suffix or not low <= left < end <= high or self.tracked_word_position >= end
                or self._buffer[-matched:] != self.words[left:gap] + suffix):
            return None
        checkpoint = self.current_checkpoint
        score = 100 * matched / self._gap_context
        if (score < self._threshold(self.current_index, False)
                or matched / self._gap_context < float(checkpoint.get('min_coverage', self.default_min_coverage))):
            return None
        evidence = ()
        if self.explain_matches:
            anchor = self.words[start:end]
            heard = self.words[start:gap] + suffix
            pairs = [(i, i if i < gap-start else i-2) for i in range(len(anchor))
                     if not gap <= start+i < gap+2]
            evidence = tuple(enumerate(anchor_word_evidence(anchor, heard, pairs), start))
        return AlignmentSpan(left, end, score, matched, self._gap_context, word_evidence=evidence)

    def _exact_cue_candidates(self, start, end):
        """Match a newly completed unique cue even if the batch ends in conversation."""
        anchor = self.words[start:end]
        for stop in self._cue_ends(self.current_index):
            left = stop - len(anchor)
            if left >= 0 and self._buffer[left:stop] == anchor:
                return align_words(self._buffer[left:stop], anchor, start, len(anchor), 1.0,
                                   range(left, stop), explain=self.explain_matches)
        return []

    def _alignment_candidates(self, low, high):
        candidates = self._checkpoint_alignment_candidates(low, high)
        self._gap_match = self._internal_gap_match(low, high)
        if self._gap_match is not None:
            candidates.append(self._gap_match)
        start, end = self.checkpoint_ranges[self.current_index]
        # A four-word page cannot supply the usual fifth word of context
        # when it is the very first page selected. Only accept the whole
        # unique page verbatim, with normal stability and permission checks.
        if self.start_word == start == self.tracked_word_position and end - start < self.minimum_words:
            # The operator's page choice alone is not spoken context for a
            # short pronunciation variant or a partial phrase.
            if (self.minimum_words == 5 and end - start == 4 and end <= high
                    and self._unique_cues[self.current_index] and self.page_ranges[self.tracked_page] == (start, end)):
                exact = self._exact_cue_candidates(start, end)
                if exact:
                    return exact
            if len(self._buffer) < self.minimum_words:
                return []
        waiting, self._aside_completed = ((False, False) if self._slow_completion
                                         else self._aside_continuation(start, end))
        if self._aside_completed and low <= start < end <= high:
            candidates.append(AlignmentSpan(start, end, 100.0, end-start, end-start))
        elif waiting and not self._effect_permissions[str(self.current_checkpoint['id'])].supports_anchor(
                self._buffer, ends=self._cue_ends(self.current_index))[0]:
            candidates = [span for span in candidates if self._scene(span.end) != self.current_index]
        # A short match can establish nearby progress. For a large jump,
        # require either more matching words or evidence inside the target checkpoint.
        return [span for span in candidates if self._supports_forward_jump(span)]

    def _supports_forward_jump(self, span):
        scene = self._scene(span.end)
        if (span.matched_words >= 2 * self.minimum_words
                or (scene <= self.current_index + 1
                    and span.start <= self.tracked_word_position + self.window_words)):
            return True
        if scene < self.current_index:
            return False
        _, checkpoint_end = self.checkpoint_ranges[scene]
        return span.start <= checkpoint_end - self.minimum_words

    def _checkpoint_alignment_candidates(self, low, high):
        candidates = super()._alignment_candidates(low, high)
        start, end = self.checkpoint_ranges[self.current_index]
        anchor = self.words[start:end]
        if low <= start < end <= high:
            # The regular aligner ends at the last spoken word. A batch may
            # contain the whole next cue followed by unrelated conversation.
            # Only a newly heard exact cue can supply this extra candidate.
            if (len(anchor) >= self.minimum_words and self._unique_cues[self.current_index]
                    and not any(span.end >= end
                                and span.score >= self._threshold(self._scene(span.end), self._recovering)
                                for span in candidates)):
                candidates.extend(self._exact_cue_candidates(start, end))
            article_words = [] if self.explain_matches else None
            phonetic_words = [] if self.explain_matches else None
            support = self._article_omission_support(include_partial=True, word_evidence=article_words)
            phonetic = self._phonetic_phrase_support(
                self.current_index, self.tracked_word_position, self._recovering,
                word_evidence=phonetic_words,
            )
            if phonetic:
                candidates.append(AlignmentSpan(
                    start, end, *phonetic[:3], required_confirmations=1 if support else None,
                    partial_words=phonetic[3], word_evidence=tuple(enumerate(phonetic_words or (), start)),
                ))
            elif support:
                matched, total, partial = support
                candidates.append(AlignmentSpan(
                    start, end, 100 * matched / total, matched, total, required_confirmations=1,
                    partial_words=partial, word_evidence=tuple(enumerate(article_words or (), start)),
                ))
        self._slow_completion = low <= start < end <= high and self._slow_reading_completion(start, end)
        if self._continues_checkpoint() and low <= self._checkpoint_prefix['end'] < end <= high:
            candidates.append(AlignmentSpan(start, end, 100.0, len(anchor), len(anchor)))
        # Reading progress and effect permission share contextual phonetic
        # endpoint evidence. Otherwise a valid endpoint can age out while the
        # spelling-only alignment waits for following sentence words.
        endpoint_words = [] if self.explain_matches else None
        if (self.tracked_word_position > 0 and self.tracked_word_position >= start
                and low <= start < end <= high and len(anchor) >= self.minimum_words
                and self._unique_cues[self.current_index]
                and (partial := self._effect_permissions[str(self.current_checkpoint['id'])]
                    .supports_phonetic_anchor(self._buffer, include_partial=True, word_evidence=endpoint_words,
                                              ends=self._cue_ends(self.current_index)))):
            # Give the uncertain endpoint 0.75 word credit. Normal thresholds,
            # ambiguity checks and independent confirmations still apply.
            if endpoint_words:
                endpoint_words[-1] = replace(endpoint_words[-1], credit=partial[0][2])
            candidates.append(AlignmentSpan(start, end, 100*(len(anchor)-.25)/len(anchor),
                                            len(anchor), len(anchor), partial_words=partial,
                                            word_evidence=tuple(enumerate(endpoint_words or (), start))))
        # A complete anchor with different spacing can reach its endpoint without waiting
        # for the next sentence. Only the acquired NEXT region is eligible,
        # and repeated anchors cannot manufacture a unique position.
        split_words = [] if self.explain_matches else None
        if (self.tracked_word_position > 0 and self.tracked_word_position >= start
                and low <= start < end <= high
                and self._unique_cues[self.current_index]):
            permission = self._effect_permissions[str(self.current_checkpoint['id'])]
            score = permission.word_boundary_score(
                self._buffer, word_evidence=split_words, ends=self._cue_ends(self.current_index))
            if score is not None:
                # Count book words after grouping and preserve the original ASR tokens.
                candidates.append(AlignmentSpan(start, end, score, len(anchor), len(anchor),
                                                word_evidence=tuple(enumerate(split_words or (), start))))
        if not self._live_prefix(self.current_index) or not self._ending_supported():
            return candidates
        # Only add a next-endpoint candidate. Preserve the original ASR buffer;
        # collapsing adjacent repeats cannot create global progress elsewhere.
        indices = [i for i, word in enumerate(self._buffer) if i == 0 or word != self._buffer[i - 1]]
        words = [self._buffer[i] for i in indices]
        if len(words) == len(self._buffer):
            return candidates
        end = self.checkpoint_ranges[self.current_index][1]
        for length in {len(words), max(self.minimum_words,len(words)//2),
                       self.minimum_words, min(len(words),self.minimum_words+3)}:
            candidates.extend(s for s in align_words(words[-length:],self.words[low:high],low,
                                                     self.minimum_words,self._minimum_coverage, indices[-length:],
                                                     explain=self.explain_matches)
                              if s.end == end)
        return candidates

    def _slow_reading_completion(self, start, end):
        """Recover an exact suffix read in pieces after a verified, still-visible prefix."""
        prefix = self._checkpoint_prefix
        if (not prefix or not self._segments or not self._buffer or self._buffer[-1] != self.words[end-1]
                or not self._unique_cues[self.current_index] or not 0 < self.tracked_word_position < end
                or self.tracked_word_position < start
                or not 0 < self._audio_time - prefix['audio_end'] <= 45
                or not 0 < self._fresh_updates - prefix['update'] <= 12):
            return False
        suffix = self.words[prefix['end']:end]
        if len(set(suffix) - ARTICLES) < 2:
            return False
        owner = next((i for i, s in enumerate(self._segments) if s['start'] == prefix['segment_start']), None)
        if owner is None:
            return False
        segments = self._segments[owner:]
        if any(not 0 <= b['start'] - a['end'] <= 12 for a, b in zip(segments, segments[1:])):
            return False
        offset = prefix['offset']
        heard = ' '.join(s['text'] for s in segments).split()
        boundary = offset + prefix['end'] - start
        if heard[offset:boundary] != self.words[start:prefix['end']]:
            return False
        tail = heard[boundary:]
        if not len(suffix) <= len(tail) <= len(suffix) + 3:
            return False
        # No substitutions, dropped book words or arbitrary intervening speech.
        # A restart must be followed by the full word. Never assemble the endpoint.
        j = 0
        previous = heard[boundary-1]
        for i, word in enumerate(suffix):
            if j >= len(tail):
                return False
            token = tail[j]
            if token != word and (token in {'um', 'uh', previous}
                                  or (len(token) >= 2 and word.startswith(token))):
                if j + 1 < len(tail) and tail[j+1] == word:
                    j += 1
            if tail[j] == word:
                j += 1
            elif (i < len(suffix)-1 and j + 1 < len(tail)
                  and min(len(tail[j]), len(tail[j+1])) >= 2 and tail[j] + tail[j+1] == word):
                j += 2
            else:
                return False
            previous = word
        return j == len(tail)

    def _continues_checkpoint(self):
        prefix = self._checkpoint_prefix
        if prefix is None or not self._segments:
            return False
        if self._slow_completion:
            return True
        _, end = self.checkpoint_ranges[self.current_index]
        suffix = self.words[prefix['end']:end]
        if len(set(suffix)) < 2:
            return False
        segment = self._segments[-1]
        heard = segment['text'].split()
        if segment['start'] > prefix['segment_start']:
            return segment['start'] >= prefix['audio_end'] and heard[:len(suffix)] == suffix
        if segment['start'] != prefix['segment_start'] or segment['end'] <= prefix['audio_end']:
            return False
        # Cumulative snapshots retain the verified prefix in the same segment.
        # Only words appended after that prefix can supply the continuation.
        start, _ = self.checkpoint_ranges[self.current_index]
        appended = heard[prefix['offset'] + prefix['end'] - start:]
        return appended[-len(suffix):] == suffix

    def _grouped_completion(self, best, start, end):
        """A newer verbatim batch can extend a confirmed prefix past the cue."""
        previous = self._last_aligned_segment
        position = self.tracked_word_position
        if (not previous or previous['completed'] or self._recovering
                or self.current_checkpoint.get('stability', self.default_stability) != 2
                or not self._unique_cues[self.current_index]
                or not start + 2 <= position < end <= best.end or best.end - position < 2):
            return False
        segment = self._segments[-1]
        if (segment['start'] != previous['start']
                or not 0 < segment['end'] - previous['end'] <= self._permission_grace_seconds):
            return False
        # Short prefixes need book context. A unique five-word run must
        # already have been spoken, and the new audio must extend it verbatim.
        left = position - self._landmark_words
        begin = min(start, left)
        if left < 0 or best.start > begin:
            return False
        context = tuple(self.words[left:position])
        prefix = self.words[begin:position]
        return (len(set(context)) >= 4 and len(self._landmarks.get(context, ())) == 1
                and previous['text'].split()[-len(prefix):] == prefix
                and segment['text'] == previous['text'] + ' ' + ' '.join(self.words[position:best.end])
                and self._effect_permissions[str(self.current_checkpoint['id'])].supports_anchor(
                    self._buffer, ends=self._cue_ends(self.current_index))[0])

    def _confirm_candidate(self, scene, best):
        self._resume_exact_confirmation(scene, best)
        target = self.current_index
        start,end = self.checkpoint_ranges[target]
        self._resumed_checkpoint = scene == target and (
            (best.end == end and self._continues_checkpoint()) or self._aside_completed)
        if self._resumed_checkpoint and self._pending_scene != scene:
            prefix_end, evidence_time = (self._aside_prefix[2:] if self._aside_completed
                                         else (self._checkpoint_prefix['end'], self._checkpoint_prefix['audio_end']))
            self._pending_scene = scene
            self.confirmations = 1
            self._evidence_end = prefix_end
            self._evidence_time = evidence_time
        if best.end <= start or best.end > end:
            self._checkpoint_prefix = None
        elif self._segments and best.start <= start and start+3 <= best.end < end:
            segment = self._segments[-1]
            heard = segment['text'].split()
            partial = self.words[start:best.end]
            offset = len(heard) - len(partial)
            if heard[offset:] == partial and len(set(partial)) >= 3:
                self._checkpoint_prefix = dict(end=best.end, segment_start=segment['start'],
                                        audio_end=segment['end'], offset=offset, update=self._fresh_updates)
        live = self._live_prefix(scene)
        prefix = self._boundary_prefix
        if (live and scene == target and best.end == end and self._ending_supported()
                and best.start <= prefix['end']-2 and self._pending_scene != scene):
            self._pending_scene = scene
            self.confirmations = 1
            self._evidence_end = prefix['end']
            self._evidence_time = prefix['time']
            self._evidence_update = prefix['update']
            self._evidence_text = prefix['text']
            self._evidence_completed = False
        if (scene == target and best.end == end and self._pending_scene != scene
                and self._gap_match is not None
                and self.current_checkpoint.get('stability', self.default_stability) == 2):
            # The already confirmed pre-gap reading and its exact suffix
            # came from separate audio updates.
            self._pending_scene = scene
            self.confirmations = 1
            self._evidence_end, segment = self._gap_prefix
            self._evidence_time = segment['end']
        if scene == target and self._pending_scene != scene and self._grouped_completion(best, start, end):
            self._pending_scene = scene
            self.confirmations = 1
            self._evidence_end = self.tracked_word_position
            self._evidence_time = self._last_aligned_segment['end']
        count = super()._confirm_candidate(scene,best)
        if count == 1 or self._confirming is None or self._confirming[0] != scene:
            self._confirming = (scene, self._evidence_update)
        # Keep one extra prefix word of context for an ending like "lots of
        # steps". It still needs three distinct anchor words and an accepted
        # alignment; all time, ambiguity and independence bounds stay intact.
        if (end-3 <= best.end < end and best.end-start >= 3
                and best.start <= best.end-3
                and len(set(self.words[start:best.end]) & set(self._buffer[-16:])) >= 3):
            self._boundary_prefix = dict(scene=target,end=best.end,time=self._audio_time,
                                         update=self._fresh_updates,text=tuple(self._buffer))
        elif (end-start <= 6 and start+2 <= best.end < end
                and self.tracked_word_position >= start):
            # A short, function-word-heavy anchor may first arrive as only
            # "a bit". Count its PREVIOUS callback only with an acquired local
            # position and a unique exact five-word run including book context
            # (e.g. "it gets is a bit"). The reached endpoint must still supply
            # a different, newer callback; same-audio revisions cannot confirm.
            context = self.words[best.end-5:best.end]
            if (len(context) == 5 and best.end-5 < start and len(set(context)) >= 4
                    and self._buffer[-5:] == context
                    and len(self._landmarks.get(tuple(context), ())) == 1):
                self._boundary_prefix = dict(scene=target,end=best.end,time=self._audio_time,
                                             update=self._fresh_updates,text=tuple(self._buffer))
        return count
