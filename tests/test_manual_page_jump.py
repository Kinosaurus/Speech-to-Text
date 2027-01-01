from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from books_to_life.cli import operator_panel as panel
from books_to_life.context.book_context import BookContext
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


def story():
    cues = [
        ('first', 6, 'A quiet mouse ran across the room'),
        ('short', 17, 'Four green birds sing'),
        ('target', 19, 'The lantern lit the winding path'),
        ('second', 19, 'A little boat reached the shore'),
        ('last', 21, 'Three friends walked home through the forest'),
    ]
    pages = {6: '', 17: '', 18: 'The sky was still bright', 19: '', 21: '', 22: 'The end'}
    checks = []
    for i, (name, page, text) in enumerate(cues, 1):
        pages[page] = (pages[page] + ' ' + text).strip()
        checks.append(dict(id=name, page=page, book_id='book', checkpoint_position=i,
                           checkpoint_text=text, effect={}))
    return dict(book_id='book', title='A walk', stability=1, checkpoints=checks,
                pages=[dict(page=page, text=text) for page, text in pages.items()])


def speak(tracker, text, time=3):
    return tracker.process(text, [dict(start=0, end=time, text=text, completed=False)])


class ManualPageMatcherTests(unittest.TestCase):
    def test_position_and_hints_move_without_triggering_anything(self):
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(19)
        self.assertEqual(tracker.tracked_word_position, tracker.page_ranges[19][0])
        self.assertEqual(tracker.tracked_page, 19)
        self.assertEqual(tracker.skipped_checkpoint_ids, {'first', 'short'})
        self.assertFalse(tracker.triggered_checkpoint_ids)
        self.assertEqual(tracker.current_checkpoint['id'], 'target')
        text = tracker.current_checkpoint['checkpoint_text']
        hints = BookContext(tracker, lookahead=0).hints
        self.assertEqual(hints.hotwords, text)
        self.assertTrue(hints.initial_prompt.startswith(text.lower()))
        self.assertEqual(BookContext(tracker, lookahead=0, phrase_only=True).hints.hotwords, text)
        self.assertFalse(speak(tracker, 'the lantern', 1).triggered)
        self.assertTrue(speak(tracker, text).triggered)
        self.assertEqual(tracker.triggered_checkpoint_ids, {'target'})
        self.assertEqual(tracker.current_checkpoint['id'], 'second')
        self.assertFalse(speak(tracker, text).triggered)

    def test_page_without_a_cue_starts_at_its_text_and_points_to_the_next_cue(self):
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(18)
        self.assertEqual(tracker.tracked_page, 18)
        self.assertEqual(tracker.current_checkpoint['id'], 'target')
        self.assertTrue(BookContext(tracker).hints.initial_prompt.startswith('the sky'))
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(22)
        self.assertIsNone(tracker.current_checkpoint)
        self.assertIsNone(BookContext(tracker).hints.hotwords)
        self.assertFalse(speak(tracker, 'the end').triggered)

    def test_jump_requires_a_valid_page_and_a_new_stream(self):
        tracker = TimelyEvidenceMatcher(story())
        for invalid in (None, True, 19.0, '19', 7, 0):
            with self.assertRaises(ValueError):
                tracker.start_at_page(invalid)
        speak(tracker, 'a quiet mouse')
        with self.assertRaises(ValueError):
            tracker.start_at_page(19)
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(6)
        with self.assertRaises(ValueError):
            tracker.start_at_page(19)

    def test_manual_start_can_hear_a_short_page_between_unrelated_words(self):
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(17)
        text = "don't say four green birds sing who is calling us now"
        self.assertTrue(speak(tracker, text).triggered)
        self.assertEqual(tracker.triggered_checkpoint_ids, {'short'})

    def test_four_word_start_requires_exact_unique_whole_page(self):
        tracker = TimelyEvidenceMatcher(story())
        tracker.start_at_page(17)
        self.assertFalse(speak(tracker, 'four green birds', 1).triggered)
        self.assertFalse(speak(tracker, 'four green birds swing', 2).triggered)
        self.assertTrue(speak(tracker, 'four green birds sing').triggered)
        self.assertEqual(tracker.triggered_checkpoint_ids, {'short'})
        for change in ('no jump', 'repeated', 'part of a page', 'higher minimum'):
            with self.subTest(change=change):
                book = story()
                if change == 'repeated':
                    book['pages'][-1]['text'] = 'four green birds sing'
                if change == 'part of a page':
                    book['pages'][1]['text'] += ' all day'
                if change == 'higher minimum':
                    book['alignment'] = {'minimum_words': 6}
                tracker = TimelyEvidenceMatcher(book)
                if change != 'no jump':
                    tracker.start_at_page(17)
                self.assertFalse(speak(tracker, 'four green birds sing').triggered)

    def test_catalog_infers_pages_for_checkpoints_with_no_explicit_page(self):
        book = story()
        del book['checkpoints'][2]['page']
        with TemporaryDirectory() as folder, patch.object(panel, 'STORIES', Path(folder)):
            path = Path(folder) / 'book/readers/book/checkpoints.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(book), encoding='utf-8')
            data = panel.load_passages()['book'][1]
            self.assertEqual(data['checkpoints'][2]['page'], 19)
            self.assertEqual(panel.page_checkpoint_index(data, 19), 2)


class ManualPageSessionTests(unittest.TestCase):
    def setUp(self):
        data = story()
        self.cues = {cp['id']: SimpleNamespace(source=i, has_audio=False, hold_seconds=5)
                     for i, cp in enumerate(data['checkpoints'])}
        self.cue = Mock(cues=self.cues, silver_seed=None, has_project_file=False, playback_error='')
        self.sessions = panel.Sessions({'book': (Path('book.json'), data)}, {}, cue=self.cue)
        self.sessions.assignments = {'book': {name: name for name in self.cues}}
        self.sessions.story_project = Mock()
        self.sessions.prepare_story = Mock(return_value=(None, True))
        self.sessions.recognition = Mock(backend='nemotron')
        self.sessions.recognition.snapshot.return_value = {'busy': False}
        self.settings = dict(passage='book', model='nemotron', strength='medium',
                             microphone='3', hints=True, save=True)
        for target, name in ((panel, 'Thread'), (panel, 'check_mapmap_listener'), (panel.subprocess, 'Popen')):
            patcher = patch.object(target, name)
            self.addCleanup(patcher.stop)
            mock = patcher.start()
            if name == 'Popen':
                self.popen = mock
                self.popen.side_effect = self.capture

    @staticmethod
    def capture(*args, **kwargs):
        process = Mock(stdin=StringIO(), stdout=StringIO())
        process.wait.return_value = 0
        return process

    def finish(self, output=''):
        process = self.sessions.process
        process.stdout = StringIO(output)
        self.sessions.monitor(process, 'book')

    def jump(self, page):
        self.sessions.state['phase'] = 'listening'
        self.sessions.jump({'passage': 'book', 'page': page})

    @property
    def command(self):
        return self.popen.call_args.args[0]

    def test_start_at_page_selects_first_cue_and_preloads_it_silently(self):
        self.sessions.start({**self.settings, 'start_page': 19})
        state = self.sessions.status()
        self.assertEqual(state['start_page'], 19)
        self.assertEqual(state['reading_checkpoint'], 'target')
        self.assertEqual(state['cue_status'], {'first': 'Skipped', 'short': 'Skipped'})
        self.assertEqual(state['fired'], [])
        self.assertEqual(self.command[self.command.index('--start-page') + 1], '19')
        self.assertEqual(self.command[self.command.index('--nemotron-mode') + 1], 'dual')
        self.assertEqual(state['settings']['nemotron_mode'], 'dual')
        self.cue.preload.assert_called_once_with(self.cues['target'])
        self.cue.play.assert_not_called()

    def test_original_mode_and_disabled_hints_survive_jump_and_reset(self):
        settings = {**self.settings, 'nemotron_mode': 'original', 'hints': False}
        self.sessions.start(settings)
        self.jump(17)
        self.finish()
        self.sessions.reset()
        self.finish()
        self.assertEqual(self.sessions.status()['settings'], settings)
        self.assertEqual(self.popen.call_count, 3)
        for call in self.popen.call_args_list:
            args = call.args[0]
            self.assertEqual(args[args.index('--nemotron-mode') + 1], 'original')
            self.assertIn('--no_book_context', args)

    def test_unknown_nemotron_mode_cannot_silently_fall_back(self):
        for mode in ('single', None, []):
            with self.assertRaisesRegex(ValueError, 'Nemotron mode'):
                self.sessions.start({**self.settings, 'nemotron_mode': mode})
        self.popen.assert_not_called()

    def test_other_models_ignore_nemotron_mode(self):
        self.sessions.start({**self.settings, 'model': 'base.en', 'nemotron_mode': 'original'})
        self.assertNotIn('--nemotron-mode', self.command)
        self.assertNotIn('nemotron_mode', self.sessions.status()['settings'])

    @patch.object(panel, 'datetime')
    def test_jump_discards_old_packets_and_preserves_settings(self, clock):
        # Windows may return the same time for the initial session and its restart.
        clock.now.return_value.strftime.return_value = '20260101-120000-000000'
        self.sessions.start(self.settings)
        previous = self.command
        self.sessions.state.update(fired=['first'], transcript='old', scores={'first': 93})
        self.jump(19)
        self.assertTrue(self.sessions.process.stdin.closed)
        self.assertEqual(self.sessions.status()['phase'], 'jumping')
        self.assertEqual(self.sessions.status()['start_page'], 19)
        self.finish('[SESSION] Listening\n[TRIGGER] short: {}\n[PANEL_TRANSCRIPT] {}\n')
        state = self.sessions.status()
        self.assertEqual(state['phase'], 'starting')
        self.assertEqual(state['reading_page'], 19)
        self.assertEqual(state['fired'], ['first'])
        self.assertEqual(state['cue_status'], {'short': 'Skipped'})
        self.assertEqual(state['transcript'], '')
        self.assertEqual(state['scores'], {})
        self.assertEqual(state['settings'], {**self.settings, 'nemotron_mode': 'dual'})
        self.assertEqual(self.command[self.command.index('--nemotron-mode') + 1], 'dual')
        self.assertEqual(self.command[self.command.index('--input_device') + 1], '3')
        for flag in ('--transcript_file', '--output_file'):
            self.assertNotEqual(self.command[self.command.index(flag) + 1], previous[previous.index(flag) + 1])
        self.cue.play.assert_not_called()

    def test_rewind_unskips_unplayed_cues_and_mutes_played_audio_and_video(self):
        self.sessions.start({**self.settings, 'start_page': 19})
        self.sessions.state['fired'] = ['target']
        self.jump(17)
        self.finish()
        self.assertEqual(self.sessions.state['cue_status'], {'first': 'Skipped'})
        self.assertIn('--mute-checkpoint-sound=target', self.command)
        self.cue.preload.assert_called_with(self.cues['short'])
        self.finish('[SESSION] Listening\n[TRIGGER] short: {}\n[TRIGGER] target: {}\n')
        self.cue.play.assert_called_once_with(self.cues['short'], self.sessions.fade_ms,
                                              next_cue=self.cues['second'])
        self.assertEqual(self.sessions.state['fired'], ['target', 'short'])

    def test_reset_after_jump_can_replay_from_the_beginning(self):
        self.sessions.start({**self.settings, 'start_page': 19})
        self.sessions.state['fired'] = ['target']
        self.jump(21)
        self.finish()
        self.sessions.reset()
        self.finish()
        self.assertNotIn('--start-page', self.command)
        self.assertFalse(any(arg.startswith('--mute-checkpoint-sound') for arg in self.command))
        self.assertEqual(self.sessions.state['fired'], [])
        self.assertEqual(self.sessions.state['reading_checkpoint'], 'first')
        self.assertEqual(self.sessions.state['reading_page'], 6)

    def test_end_during_jump_cancels_restart(self):
        self.sessions.start(self.settings)
        self.jump(19)
        self.sessions.end()
        self.finish()
        self.assertEqual(self.popen.call_count, 1)
        self.assertEqual(self.sessions.state['phase'], 'ended')

    def test_invalid_and_duplicate_requests_cannot_interrupt_reading(self):
        valid = {'passage': 'book', 'page': 19}
        with self.assertRaises(ValueError):
            self.sessions.jump(valid)
        with self.assertRaises(ValueError):
            self.sessions.start({**self.settings, 'start_page': 7})
        self.sessions.start(self.settings)
        with self.assertRaises(ValueError):
            self.sessions.jump(valid)
        self.sessions.state['phase'] = 'listening'
        for body in (None, {}, {**valid, 'passage': 'another'}, {**valid, 'page': 7},
                     {**valid, 'page': True}, {**valid, 'page': '19'}):
            with self.assertRaises(ValueError):
                self.sessions.jump(body)
        self.assertFalse(self.sessions.process.stdin.closed)
        self.sessions.jump(valid)
        with self.assertRaises(ValueError):
            self.sessions.jump({**valid, 'page': 21})
        self.finish()
        self.assertEqual(self.sessions.state['reading_page'], 19)


if __name__ == '__main__':
    unittest.main()
