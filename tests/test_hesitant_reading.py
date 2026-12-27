"""Two observations of a hesitant reading must describe the same occurrence."""
import unittest

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


OWL = 'hoot hoot said the owl'
NEST = 'she built the little nest'
HORSE = 'the horse can run fast'
LEAD = 'we left the barn and the horse was brown'


def tracker(*cues, first=None, explain=True):
    checkpoints = [
        dict(id=str(i), checkpoint_position=i, page=1, book_id='farm',
             checkpoint_text=cue, effect={'effect_id': str(i)})
        for i, cue in enumerate(cues, 1)
    ]
    checkpoints[0].update(first or {})
    m = TimelyEvidenceMatcher(dict(
        book_id='farm', threshold=82, min_coverage=.8, stability=2,
        pages=[dict(page=1, text=' '.join(cues))], checkpoints=checkpoints))
    m.explain_matches = explain
    return m


def send(m, text, seconds, start=0, final=False):
    return m.process(text, [dict(text=text, start=start, end=seconds, completed=final)])


def stream(m, text):
    words = text.split()
    return [send(m, ' '.join(words[:i]), i*.25) for i in range(1, len(words)+1)]


def hits(steps):
    return [u.checkpoint_id for u in steps if u.triggered]


class RepeatedWordTests(unittest.TestCase):
    def test_keeps_printed_repeat_and_fires_on_new_ending(self):
        for explain in (False, True):
            m = tracker(OWL, 'we will look for a patch of moss', explain=explain)
            steps = stream(m, 'hoot hoot hoot hoot the owl we will look for a patch of moss')
            self.assertFalse(hits(steps[:5]))
            self.assertEqual(hits(steps), ['1', '2'])
            result = steps[5]
            self.assertTrue(result.triggered)
            self.assertEqual((result.confirmations, result.score), (2, 80))
            self.assertEqual(m._buffer[:4], ['hoot']*4)
            if explain:
                self.assertEqual([e.kind for e in result.cue_word_evidence],
                                 ['exact', 'exact', 'omitted', 'exact', 'exact'])

    def test_hesitation_after_one_missed_line(self):
        m = tracker('she put the basket on the grass', 'she picked up the sticks', NEST, 'duck felt sleepy')
        text = ('she put the basket on the grass see pick on the uh up up the stone '
                'see built built the whittle nest')
        steps = stream(m, text)
        self.assertEqual(hits(steps), ['1', '3'])
        self.assertEqual(steps[-1].skipped_checkpoint_ids, ('2',))
        self.assertEqual(steps[-1].cue_word_evidence[-2].heard, 'whittle')
        # Preserve the successive partial hypotheses for the next short line.
        updates = ['du', 'duck', 'duck bel', 'duck belt', 'duck belt sleep', 'duck belt sleepy']
        following = [send(m, text + ' ' + part, 7 + i*.25) for i, part in enumerate(updates)]
        self.assertEqual(hits(following), ['4'])
        self.assertTrue(following[-1].triggered)

    def test_do_not_guess_from_a_batch_unfinished_ending_or_unrelated_repeat(self):
        self.assertFalse(send(tracker(OWL), 'hoot hoot hoot hoot the owl', 1).triggered)
        for heard in ('hoot hoot hoot hoot the', 'hoot hoot hoot hoot the truck',
                      'hoot hoot hoot hoot the o', 'we we hoot hoot the owl',
                      'hoot hoot hoot hoot not owl'):
            with self.subTest(heard=heard):
                self.assertFalse(hits(stream(tracker(OWL), heard)))

    def test_competing_cue_and_author_constraints(self):
        heard = 'hoot hoot hoot hoot the owl'
        for opts in (dict(required_words=['said']), dict(min_coverage=.9),
                     dict(threshold=90), dict(stability=3)):
            with self.subTest(opts=opts):
                self.assertFalse(hits(stream(tracker(OWL, first=opts), heard)))
        self.assertFalse(hits(stream(tracker(OWL, 'hoot hoot cried the owl'), heard)))
        self.assertFalse(hits(stream(tracker('hoot hoot not the owl'), heard)))

    def test_same_utterance_and_fresh_audio_required(self):
        for t, start in [(1.25, 0), (4, 0), (1.5, 1)]:
            m = tracker(OWL)
            stream(m, 'hoot hoot hoot hoot the')
            self.assertFalse(send(m, 'hoot hoot hoot hoot the owl', t, start).triggered)


class RestartTests(unittest.TestCase):
    prefix = LEAD + ' and horse slow down the horse can run'

    def test_completed_word_after_fragment_fires_without_waiting_for_conversation(self):
        for explain in (False, True):
            m = tracker(LEAD, HORSE, explain=explain)
            self.assertEqual(hits(stream(m, self.prefix)), ['1'])
            self.assertFalse(send(m, self.prefix + ' f', 4.5).triggered)
            result = send(m, self.prefix + ' fast', 4.75)
            self.assertTrue(result.triggered)
            self.assertEqual((result.checkpoint_id, result.confirmations, result.score), ('2', 2, 100))
            self.assertFalse(send(m, self.prefix + ' fast okay', 5).triggered)

    def test_stale_disjoint_or_rewritten_audio_cannot_supply_an_extra_vote(self):
        for first, end, start in [('f', 8, 0), ('f', 4.75, 1), ('noise', 4.75, 0)]:
            with self.subTest(first=first, end=end, start=start):
                m = tracker(LEAD, HORSE)
                stream(m, self.prefix)
                send(m, self.prefix + ' ' + first, 4.5)
                self.assertFalse(send(m, self.prefix + ' fast', end, start).triggered)

    def test_no_new_vote_on_one_shot_or_incomplete_audio(self):
        self.assertFalse(send(tracker(HORSE), HORSE, 1).triggered)
        m = tracker(LEAD, HORSE)
        stream(m, self.prefix)
        self.assertFalse(send(m, self.prefix + ' f', 4.5).triggered)
        self.assertFalse(send(m, self.prefix + ' f', 4.75).triggered)
        self.assertFalse(send(m, self.prefix + ' frog', 5).triggered)
