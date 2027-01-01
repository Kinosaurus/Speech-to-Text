"""Short opening cues use audio evidence without relaxing ordinary matching."""
import unittest

import numpy as np

from books_to_life.context.book_context import BookContext
from books_to_life.matching.dual_reading import DualReading
from books_to_life.matching.opening_activity import OpeningActivity
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher
from books_to_life.matching.transcript_display import TranscriptEvidence


CUE = 'the rabbit went in'
NEXT = 'the dragon flew across the mountains'


def book(cue=CUE, stability=2, lead=''):
    return dict(
        book_id='storybook', stability=stability,
        pages=[dict(page=page, text=text) for page, text in [(6, lead + cue), (7, NEXT)]],
        checkpoints=[
            dict(id=ident, page=page, book_id='storybook', checkpoint_text=text,
                 checkpoint_position=10 * page, effect={'scene': ident})
            for page, text, ident in [(6, cue, 'rabbit'), (7, NEXT, 'dragon')]])


def start(manifest=None, enabled=True, page=None):
    m = TimelyEvidenceMatcher(manifest or book())
    m.explain_matches = True
    if page is not None:
        m.start_at_page(page)
    return DualReading(m, BookContext(m, lookahead=0, phrase_only=True), short_opening=enabled)


def packet(d, t, full, short=None, *, recent=True, quiet=True, tick=False, final=False):
    def part(text):
        return [dict(start=0, end=t, text=text, completed=final)]

    a = part(full)
    if recent is not None:
        a[0]['opening_activity'] = dict(recent=recent, quiet=quiet)
    return d.process(a, part(short if short is not None else full), [not tick, not tick])


class ActivityTests(unittest.TestCase):
    def test_frames_span_packets_and_only_use_completed_audio(self):
        samples = np.r_[np.ones(960, np.float32) * .03, np.zeros(2560, np.float32)]
        activity = OpeningActivity()
        for chunk in np.array_split(samples[:-1], 7):
            activity.feed(chunk)
        self.assertEqual(activity.snapshot(), dict(recent=True, quiet=False))
        activity.feed(samples[-1:])
        self.assertEqual(activity.snapshot(), dict(recent=True, quiet=True))
        contiguous = OpeningActivity()
        contiguous.feed(samples)
        self.assertEqual(activity.snapshot(), contiguous.snapshot())

    def test_recent_window_includes_three_consecutive_frames_and_expires(self):
        activity = OpeningActivity()
        activity.feed(np.r_[np.ones(960) * .01, np.zeros(11840)])
        self.assertEqual(activity.snapshot(), dict(recent=True, quiet=True))
        activity.feed(np.zeros(320))
        self.assertEqual(activity.snapshot(), dict(recent=False, quiet=True))
        for audio in [np.tile(np.r_[np.ones(640), np.zeros(320)], 4), np.full(12800, .0001)]:
            activity = OpeningActivity()
            activity.feed(audio)
            self.assertFalse(activity.snapshot()['recent'])


class ShortOpeningTests(unittest.TestCase):
    def test_four_and_five_word_starts_advance_once_and_move_both_hint_windows(self):
        for cue in (CUE, 'the little rabbit went in'):
            d = start(book(cue))
            self.assertTrue(d.short_opening)
            self.assertFalse(packet(d, 1., cue.rsplit(' ', 1)[0]).triggered)
            up = packet(d, 1.16, cue.upper(), cue + '.')
            self.assertTrue(up.triggered)
            self.assertEqual(up.effect, {'scene': 'rabbit'})
            self.assertEqual(up.confirmation_source, 'opening')
            self.assertEqual(up.skipped_checkpoint_ids, ())
            self.assertEqual(d.current_checkpoint['id'], 'dragon')
            self.assertEqual(d.full.current_index, d.short.current_index)
            self.assertEqual(d.full.triggered_checkpoint_ids, {'rabbit'})
            hints, short = d.refresh()
            self.assertEqual(hints.hotwords, NEXT)
            self.assertIn('mountains', short)
            evidence = TranscriptEvidence().update(cue, d.full._buffer, up)['evidence']
            self.assertEqual(evidence['confirmation_source'], 'opening')
            self.assertFalse(packet(d, 1.32, cue, tick=True).triggered)
            self.assertFalse(packet(d, 2., cue).triggered)

    def test_quiet_after_complete_line_never_counts_as_more_speech(self):
        for delay in (.16, .32):
            d = start()
            packet(d, .8, 'the rabbit went')
            self.assertFalse(packet(d, 1., CUE, quiet=False).triggered)
            counts = d.full._fresh_updates, d.short._fresh_updates
            if delay == .32:
                self.assertFalse(packet(d, 1.16, CUE, tick=True, quiet=False).triggered)
            u = packet(d, 1. + delay, CUE, tick=True, recent=False)
            self.assertEqual(u.confirmation_source, 'opening')
            self.assertEqual(counts, (d.full._fresh_updates, d.short._fresh_updates))

    def test_no_delayed_guess_or_revival_from_closing_audio(self):
        for variant in ('late', 'unavailable', 'beyond', 'changed', 'end', 'no_prefix', 'prefix_disagrees'):
            with self.subTest(variant=variant):
                d = start()
                if variant != 'no_prefix':
                    packet(d, .8, 'the rabbit went', 'the rabbit' if variant == 'prefix_disagrees' else None)
                recent = {'late': False, 'unavailable': None}.get(variant, True)
                self.assertFalse(packet(d, 1., CUE, quiet=False, recent=recent).triggered)
                if variant == 'changed':
                    self.assertFalse(packet(d, 1.16, CUE, 'the rabbit was').triggered)
                at = 1.48 if variant == 'beyond' else 1.32
                self.assertFalse(packet(d, at, CUE, tick=True, final=variant == 'end').triggered)
                self.assertFalse(d.full.triggered_checkpoint_ids)

    def test_prefix_must_precede_completion_on_new_audio(self):
        d = start()
        packet(d, 1., 'the rabbit went')
        self.assertFalse(packet(d, 1., CUE).triggered)
        self.assertFalse(packet(d, 1.16, CUE, tick=True).triggered)

    def test_revised_prefix_cannot_confirm_a_later_guess(self):
        for replacement in ('down the creek', 'the rabbit'):
            d = start()
            packet(d, .8, 'the rabbit went')
            packet(d, 1., 'the rabbit went', replacement)
            self.assertFalse(packet(d, 20., CUE).triggered)
        d = start()
        packet(d, .8, 'the rabbit went')
        self.assertFalse(packet(d, 20., CUE, 'the rabbit went').triggered)
        self.assertEqual(packet(d, 20.16, CUE).confirmation_source, 'opening')

    def test_no_override_for_repeated_cues_or_truncated_transcripts(self):
        duplicate = book()
        duplicate['pages'][1]['text'] = CUE + ' ' + NEXT
        self.assertFalse(start(duplicate).short_opening)
        limited = book('oh no no no')
        limited['alignment'] = dict(minimum_words=3, transcript_words=3)
        d = start(limited)
        self.assertFalse(d.short_opening)
        packet(d, .8, 'oh no no')
        self.assertNotEqual(packet(d, 1., 'oh no no no').confirmation_source, 'opening')

    def test_partial_ending_preserves_prefix_but_cannot_trigger(self):
        for word, expected in [('ten', 'opening'), ('ball', None)]:
            d = start(book('we play table tennis'))
            packet(d, .8, 'we play table')
            self.assertFalse(packet(d, 1., 'we play table ' + word).triggered)
            self.assertFalse(packet(d, 1.16, 'we play table ' + word, tick=True).triggered)
            self.assertEqual(packet(d, 1.32, 'we play table tennis').confirmation_source, expected)

    def test_no_rule_for_nonopening_longer_or_high_stability_cues(self):
        for d in [start(enabled=False), start(book(lead='a different line first ')),
                  start(book(stability=3)), start(book(cue=NEXT)), start(book(cue='a red dragon'))]:
            self.assertFalse(d.short_opening)
        d = start(enabled=False)
        packet(d, .8, 'the rabbit went')
        self.assertFalse(packet(d, 1., CUE).triggered)

    def test_later_short_cue_is_only_eligible_after_manual_start(self):
        manifest = book()
        manifest['pages'][1]['text'] = 'the dragon came home'
        manifest['checkpoints'][1]['checkpoint_text'] = 'the dragon came home'
        d = start(manifest, page=7)
        self.assertTrue(d.short_opening)
        packet(d, .8, 'the dragon came')
        up = packet(d, 1., 'the dragon came home')
        self.assertEqual(up.checkpoint_id, 'dragon')
        self.assertTrue(up.triggered)
        self.assertEqual(d.gate.position, 2)
        self.assertEqual(d.full.skipped_checkpoint_ids, {'rabbit'})
        self.assertFalse(packet(d, 2., CUE).triggered)

    def test_ordinary_match_has_priority_and_cannot_replay(self):
        d = start(book('the little rabbit went in', stability=1))
        packet(d, .8, 'the little rabbit went')
        up = packet(d, 1., 'the little rabbit went in', quiet=False)
        self.assertTrue(up.triggered)
        self.assertEqual(up.confirmation_source, 'short')
        self.assertFalse(packet(d, 1.16, 'the little rabbit went in', tick=True).triggered)
