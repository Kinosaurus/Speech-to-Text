"""Paired live recognition, through the same callback the panel launches."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from books_to_life.context.book_context import BookContext
from books_to_life.matching.dual_reading import DualReading
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher
from books_to_life.matching.transcript_display import TranscriptEvidence


CUE = 'the lantern lit the winding path'
NEXT = 'the quiet white owl spread its wings'


def story():
    lines = [(6, 'begin', 'a quiet mouse ran across the room'),
             (19, 'lantern', CUE), (20, 'owl', NEXT)]
    return dict(book_id='night', title='A walk', stability=1,
                pages=[dict(page=page, text=text) for page, _, text in lines],
                checkpoints=[dict(id=key, book_id='night', page=page, checkpoint_position=i * 10,
                                  checkpoint_text=text, effect={'scene': key})
                             for i, (page, key, text) in enumerate(lines, 1)])


def segments(t, text, final=False):
    return [dict(start=0, end=t, text=text, completed=final)]


def packet(t, full, short, final=False):
    return segments(t, full or '', final), segments(t, short or '', final), [full is not None, short is not None]


def reading():
    matcher = TimelyEvidenceMatcher(story())
    matcher.start_at_page(19)
    return DualReading(matcher, BookContext(matcher, lookahead=0, phrase_only=True))


class LiveDualTests(unittest.TestCase):
    def test_page_start_and_independent_hints(self):
        d = reading()
        self.assertEqual(d.tracked_page, 19)
        self.assertEqual(d.current_checkpoint['id'], 'lantern')
        self.assertEqual(d.short_hotwords, 'the lantern lit, the winding path')
        self.assertIsNone(d.refresh())
        up = d.process(*packet(3., CUE, 'we walked'))
        self.assertFalse(up.triggered)
        self.assertIsNone(up.effect)
        self.assertEqual(up.effect_pending_checkpoint_id, 'lantern')
        self.assertEqual(d.current_checkpoint['id'], 'lantern')
        hints, short = d.refresh()
        self.assertEqual(hints.hotwords, NEXT)
        self.assertEqual(short, 'the lantern lit, the winding path')
        self.assertIsNone(d.refresh())
        up = d.process(*packet(3.16, None, CUE))
        self.assertTrue(up.triggered)
        self.assertEqual(up.confirmation_source, 'short')
        self.assertEqual(up.checkpoint_id, 'lantern')
        self.assertEqual(up.skipped_checkpoint_ids, ())
        self.assertEqual(up.additional_suppressed_checkpoint_ids, ())
        self.assertIsNone(up.effect_pending_checkpoint_id)
        self.assertEqual(d.current_checkpoint['id'], 'owl')
        hints, short = d.refresh()
        self.assertEqual(hints.hotwords, NEXT)
        self.assertIn('owl', short)
        self.assertFalse(d.process(*packet(4., CUE + ' again', None)).triggered)

    def test_delayed_agreement_uses_original_effect_without_stale_offsets(self):
        d = reading()
        d.process(*packet(3., CUE, None))
        update = d.process(*packet(4.28, None, 'a winding path'))
        self.assertTrue(update.triggered)
        self.assertEqual(update.effect, {'scene': 'lantern'})
        self.assertEqual(update.confirmation_source, 'both')
        panel = TranscriptEvidence().update(CUE, d.full._buffer, update)
        self.assertEqual(panel['evidence']['confirmation_source'], 'both')
        self.assertEqual(panel['partial'], [])
        self.assertEqual(d.full._fresh_updates, 1)

    def test_too_late_and_final_cannot_release_pending_effect(self):
        d = reading()
        d.process(*packet(3., CUE, None))
        update = d.process(*packet(4.29, None, 'a winding path'))
        self.assertFalse(update.triggered)
        self.assertEqual(update.additional_suppressed_checkpoint_ids, ('lantern',))
        self.assertIn('1.28 seconds', update.effect_suppression_reason)
        self.assertIsNone(update.effect_pending_checkpoint_id)
        d = reading()
        d.process(*packet(3., CUE, None))
        self.assertFalse(d.process(*packet(3.01, CUE, CUE, True)).triggered)
        self.assertEqual(d.short._fresh_updates, 0)

    def test_short_first_and_forward_only(self):
        d = reading()
        first = d.process(*packet(2., None, CUE))
        self.assertTrue(first.triggered)
        self.assertEqual(first.confirmation_source, 'short')
        self.assertFalse(d.process(*packet(3., CUE, None)).triggered)
        second = d.process(*packet(4., CUE + ' ' + NEXT, CUE + ' ' + NEXT))
        self.assertTrue(second.triggered)
        self.assertEqual(second.checkpoint_id, 'owl')
        self.assertTrue(second.completed)
        self.assertEqual(d.tracked_page, 20)
        self.assertIsNone(d.current_checkpoint)
        self.assertFalse(d.process(*packet(5., CUE, CUE)).triggered)
        self.assertEqual(d.tracked_page, 20)

    def test_a_single_decoder_cannot_display_a_jump_past_an_unresolved_cue(self):
        book = story()
        lead = 'our little garden lit up under the first beams of the golden morning sun'
        book['pages'][-1]['text'] = lead + ' ' + NEXT
        matcher = TimelyEvidenceMatcher(book)
        matcher.start_at_page(19)
        d = DualReading(matcher)
        prefix = ''
        for i, word in enumerate(lead.split(), 1):
            prefix = (prefix + ' ' + word).strip()
            d.process(*packet(i * .5, 'we walked away' if i == 1 else None, prefix))
        self.assertEqual(d.short.tracked_page, 20)
        self.assertEqual(d.tracked_page, 19)
        self.assertEqual(d.current_checkpoint['id'], 'lantern')
        for i, word in enumerate(lead.split(), 1):
            d.process(*packet(7 + i * .5, ' '.join(lead.split()[:i]), None))
        self.assertEqual(d.tracked_page, 20)
        self.assertEqual(d.current_checkpoint['id'], 'owl')
        self.assertFalse(d.process(*packet(16., CUE, CUE)).triggered)

    def test_no_context_keeps_both_hints_off(self):
        d = DualReading(TimelyEvidenceMatcher(story()))
        self.assertIsNone(d.short_hotwords)
        self.assertIsNone(d.refresh())

    def exercise_cli(self, mode, packets):
        output = StringIO()
        sound = Mock()
        sound.sounds = {}
        connection = Mock()
        client = Mock()
        client.client = connection

        def connect(*args, **options):
            self.assertEqual(options['nemotron_mode'], mode)
            self.assertEqual('short_hotwords' in options, mode == 'dual')

            def play(path):
                for t, full, short, final in packets:
                    parts, other, changed = packet(t, full, short, final)
                    extras = dict(short_segments=other, nemo_changed=changed) if mode == 'dual' else {}
                    options['transcription_callback'](full, parts, **extras)

            client.side_effect = play
            return client

        with TemporaryDirectory() as temp:
            book = Path(temp) / 'book.json'
            book.write_text(json.dumps(story()), encoding='utf-8')
            audio = Path(temp) / 'input.wav'
            audio.touch()
            args = ['run_client', '--files', str(audio), '--model', 'nemotron', '--nemotron-mode', mode,
                    '--start-page', '19', '--checkpoints', str(book), '--matching_mode', 'split',
                    '--live-transcript', '--transcript_file', str(Path(temp) / 'file.srt')]
            with (patch.object(sys, 'argv', args), redirect_stdout(output),
                  patch('books_to_life.runtime.native_stream_client.NativeTranscriptionClient', connect),
                  patch('books_to_life.runtime.audio_runtime.wait_for_server'),
                  patch('books_to_life.runtime.sound_player.SoundPlayer', return_value=sound)):
                runpy.run_module('books_to_life.cli.run_client', run_name='__main__')
        return output.getvalue(), sound, connection

    def test_only_confirmed_live_hits_reach_sound_and_projection(self):
        output, sound, connection = self.exercise_cli('dual', [
            (2., CUE, 'flowers', False), (2.32, CUE, 'a winding path', False),
            (4., CUE + ' ' + NEXT, CUE + ' ' + NEXT, True)])
        self.assertEqual(output.count('[TRIGGER]'), 1)
        self.assertIn('[TRIGGER] lantern:', output)
        self.assertIn('"confirmation_source": "both"', output)
        sound.handle_update.assert_called_once()
        self.assertIn('short_hotwords', connection.queue_book_context.call_args.kwargs)

    def test_unconfirmed_cue_plays_only_in_original_mode(self):
        for mode, count in [('dual', 0), ('original', 1)]:
            with self.subTest(mode=mode):
                output, sound, _ = self.exercise_cli(mode, [(2., CUE, 'flowers', False),
                                                           (2.16, CUE, CUE, True)])
                self.assertEqual(output.count('[TRIGGER]'), count)
                self.assertEqual(sound.handle_update.call_count, count)


if __name__ == '__main__':
    unittest.main()
