"""Streaming tests for entry partway through a story and the very next sentence."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


FOREST = (
    'a fox', 'a log', 'a hen', 'a fat fox', 'a fat fox on a log',
    'a fat fox sat on a log', 'a fat fox and a hen',
    'a fat fox and a hen sat on a log', 'a fat fox and a hen and a bat',
    'a fat fox and a hen and a bat sat on a log',
)
OPENING = 'flat fox a and a hen set on a log'
# Include a stray article in the reference to exercise an imperfect transcript.
SONG = ('music filled the sunny yard', 'birds felt sleepy', 'we a sang a little')
LEAD = ' '.join(SONG[:2])
READING = LEAD + ' we sent a whittle'


def tracker(lines, target, *, explain=True, **options):
    checkpoints = []
    start = 0
    for i, text in enumerate(lines, 1):
        end = start + len(text.split())
        checkpoints.append(dict(id=str(i), page=1, book_id='reading', checkpoint_position=i,
                                word_start=start, word_end=end, checkpoint_text=text, effect={}))
        start = end
    checkpoints[target - 1].update(options)
    m = TimelyEvidenceMatcher(dict(
        book_id='reading', threshold=82, min_coverage=.8, stability=2,
        pages=[dict(page=1, text=' '.join(lines))], checkpoints=checkpoints))
    m.explain_matches = explain
    return m


def send(m, text, time, start=0, final=False):
    return m.process(text, [dict(start=start, end=time, text=text, completed=final)])


def stream(m, text):
    tokens = text.split()
    return [send(m, ' '.join(tokens[:n]), n * .25) for n in range(1, len(tokens) + 1)]


def hits(updates):
    return [u.checkpoint_id for u in updates if u.triggered]


class OpeningPositionTests(unittest.TestCase):
    def test_locates_only_the_full_line_and_leaves_skipped_scenes_silent(self):
        for explain in (False, True):
            m = tracker(FOREST, 8, explain=explain)
            updates = stream(m, OPENING + ' ' + FOREST[8])
            self.assertEqual(hits(updates), ['8', '9'])
            opening = updates[len(OPENING.split()) - 1]
            self.assertTrue(opening.triggered)
            self.assertEqual(opening.skipped_checkpoint_ids, tuple(map(str, range(1, 8))))
            self.assertEqual((opening.alignment_start, opening.alignment_end), (28, 38))
            self.assertAlmostEqual(opening.score, 100 * 8.5 / 9)
            self.assertEqual(opening.confirmations, 2)
            if explain:
                self.assertEqual([(w.expected, w.heard) for w in opening.cue_word_evidence
                                  if w.kind != 'exact'], [('a', None), ('fat', 'flat'), ('sat', 'set')])
            self.assertFalse(send(m, OPENING + ' ' + FOREST[8] + ' ' + OPENING, 6).triggered)

    def test_similar_lines_partials_and_extra_words(self):
        for text in (OPENING[:-4], OPENING[:-1], OPENING.replace('log', 'bag'),
                     OPENING.replace('hen', 'bat'), OPENING.replace('hen', 'dog'),
                     'wait ' + OPENING, OPENING.replace('hen', 'hen dog')):
            with self.subTest(text=text):
                self.assertNotIn('8', hits(stream(tracker(FOREST, 8), text)))
        longer = OPENING.replace('hen', 'hen and a bat')
        self.assertEqual(hits(stream(tracker(FOREST, 8), longer)), ['10'])

    def test_no_approximate_jump_after_a_manual_start_or_with_competing_text(self):
        m = tracker(FOREST, 8)
        m.start_at_page(1)
        self.assertNotIn('8', hits(stream(m, OPENING)))
        for alternative in (FOREST[7], OPENING, FOREST[7].replace('sat', 'sit'),
                            FOREST[7].replace('on a log', 'on the log')):
            m = tracker((*FOREST, alternative), 8)
            self.assertNotIn('8', hits(stream(m, OPENING)))


class FollowingPhraseTests(unittest.TestCase):
    def test_clearer_versions_of_the_same_line_also_work(self):
        for line in ('we sang a whittle', 'we sent a little', 'we sang a little'):
            with self.subTest(line=line):
                self.assertEqual(hits(stream(tracker(SONG, 3), LEAD + ' ' + line)), ['1', '2', '3'])

    def test_approximate_reading_after_a_confirmed_line(self):
        for explain in (False, True):
            m = tracker(SONG, 3, explain=explain)
            steps = stream(m, READING)
            self.assertEqual(hits(steps[:-1]), ['1', '2'])
            u = steps[-1]
            self.assertTrue(u.triggered)
            self.assertEqual((u.checkpoint_id, u.score, u.confirmations), ('3', 85, 2))
            self.assertEqual(m._buffer, READING.split())
            self.assertFalse(send(m, READING + ' yes', 4).triggered)
            if explain:
                self.assertEqual([w.kind for w in u.cue_word_evidence],
                                 ['exact', 'article_waived', 'sound', 'exact', 'spelling'])

    def test_context_does_not_allow_guessing_or_an_unfinished_ending(self):
        for words in ('we bought a whittle', 'we sent a whit', 'we sent a whistle',
                      'we sent no whittle', 'we sent a', 'we sent a littl', 'we lent a whittle'):
            with self.subTest(words=words):
                self.assertNotIn('3', hits(stream(tracker(SONG, 3), LEAD + ' ' + words)))
        self.assertFalse(hits(stream(tracker(SONG, 3), 'we sent a whittle')))
        m = tracker((*SONG, 'we sent a whittle'), 3)
        self.assertNotIn('3', hits(stream(m, READING)))


class EvidenceLimitsTests(unittest.TestCase):
    def test_preserves_author_settings(self):
        for lines, idx, text, required in ((FOREST, 8, OPENING, 'sat'), (SONG, 3, READING, 'sang')):
            for options in (dict(stability=3), dict(threshold=98), dict(min_coverage=1),
                            dict(required_words=[required])):
                with self.subTest(idx=idx, options=options):
                    self.assertNotIn(str(idx), hits(stream(tracker(lines, idx, **options), text)))

    def test_requires_separate_fresh_audio_for_the_end(self):
        for lines, idx, text in ((FOREST, 8, OPENING), (SONG, 3, READING)):
            self.assertFalse(send(tracker(lines, idx), text, 1).triggered)
            prefix = text.rsplit(' ', 1)[0]
            t = len(prefix.split()) * .25
            for end, start, final in ((t, 0, False), (t+4, 0, False), (t+.25, 1, False), (t+.25, 0, True)):
                with self.subTest(idx=idx, time=end, start=start, final=final):
                    m = tracker(lines, idx)
                    stream(m, prefix)
                    self.assertFalse(send(m, text, end, start, final).triggered)
