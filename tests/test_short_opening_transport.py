"""Exercise short-cue audio-clock checks without GPU, network or devices."""
import contextlib
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from books_to_life.cli.run_nemo_server import handle_connection
from books_to_life.matching.dual_reading import DualReading
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher
from books_to_life.runtime.native_stream_client import NativeConnection


CONFIG = dict(nemotron_mode='dual', chunk_ms=160, boost=1.3, short_boost=1.)
READY = dict(backend='nemotron', **CONFIG)
ACTIVITY = dict(recent=True, quiet=True)


class ShortOpeningTransportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def client(self, enabled=True):
        with patch('whisper_live.client.websocket.WebSocketApp'), patch('whisper_live.client.threading.Thread'):
            client = NativeConnection('localhost', 9097, model='nemotron', lang='en', nemotron_mode='dual',
                                      short_opening=enabled, transcription_callback=Mock())
        self.addCleanup(client.INSTANCES.pop, client.uid)
        client.on_open(client.client_socket)
        return client

    def deliver(self, client, **fields):
        client.on_message(client.client_socket, json.dumps(dict(uid=client.uid, **fields)))

    def stream(self, frames, changes, enabled=True, callback=None):
        client = self.client(enabled)
        client.transcription_callback.side_effect = callback
        ws = Mock()
        ws.recv.return_value = client.client_socket.send.call_args.args[0]
        self.assertIs(json.loads(ws.recv.return_value).get('short_opening', False), enabled)
        ws.send.side_effect = lambda packet: client.on_message(client.client_socket, packet)
        ws.__iter__ = Mock(return_value=iter([*frames, b'END_OF_AUDIO']))
        session = Mock(configuration=CONFIG)
        samples = 0

        def feed(block):
            nonlocal samples
            samples += len(block)
            return [changes[samples]] if samples in changes else []

        session.feed.side_effect = feed
        session.finish.return_value = changes[max(changes)]
        handle_connection(ws, Mock(return_value=session), threading.Lock(), backend='nemotron')
        self.assertFalse(client.server_error)
        self.assertTrue(client.finished.is_set())
        return [(call.args[1][0], call.kwargs['nemo_changed'])
                for call in client.transcription_callback.call_args_list]

    def test_irregular_packets_emit_only_two_checks_with_causal_audio(self):
        audio = np.zeros(12800, dtype='<f4')
        audio[:2560] = audio[5120:7680] = .2
        # Neither check aligns to a frame boundary. The second burst must
        # not affect the first quiet decision.
        updates = self.stream([audio[:3000].tobytes(), audio[3000:].tobytes()], {2560: ('one', 'won')})
        self.assertEqual([part['end'] for part, _ in updates], [.16, .32, .48, .8])
        self.assertEqual([changed for _, changed in updates], [[True, True]] + [[False, False]] * 3)
        self.assertEqual([part['opening_activity']['quiet'] for part, _ in updates[:-1]], [False, True, False])
        self.assertTrue(all(part['opening_activity']['recent'] for part, _ in updates[:-1]))
        self.assertNotIn('opening_activity', updates[-1][0])
        self.assertTrue(updates[-1][0]['completed'])

    def test_revision_wins_over_due_tick_and_resets_the_clock(self):
        updates = self.stream([bytes(12800 * 4)], {2560: ('one', 'won'), 5120: ('one', 'one')})
        self.assertEqual([u['end'] for u, _ in updates], [.16, .32, .48, .64, .8])
        self.assertEqual(updates[1][1], [False, True])
        self.assertEqual([flags for _, flags in updates[2:]], [[False, False]] * 3)

    def test_formatting_revision_does_not_shift_checks_by_half_a_step(self):
        changes = {2560: ('one', 'one'), 3840: ('One.', 'one'), 7680: ('One.', 'One.')}
        updates = self.stream([bytes(15360 * 4)], changes)
        self.assertEqual([u['end'] for u, _ in updates], [.16, .24, .32, .48, .96])
        self.assertEqual([flags for _, flags in updates],
                         [[True, True], [True, False], [False, False], [False, True], [False, False]])

    def test_quiet_only_check_can_release_one_effect_without_an_extra_word_vote(self):
        line = 'the rabbit went in'
        cp = dict(id='rabbit', book_id='story', page=1, checkpoint_position=1,
                  checkpoint_text=line, effect={'scene': 'garden'})
        matcher = TimelyEvidenceMatcher(dict(book_id='story', pages=[dict(page=1, text=line)],
                                              checkpoints=[cp], stability=2))
        reader = DualReading(matcher)
        self.assertTrue(reader.short_opening)
        hits = []

        def process(text, segments, short_segments, nemo_changed):
            before = (reader.full._fresh_updates, reader.short._fresh_updates)
            update = reader.process(segments, short_segments, nemo_changed)
            if not any(nemo_changed):
                self.assertEqual((reader.full._fresh_updates, reader.short._fresh_updates), before)
            if update.triggered:
                hits.append((segments[0]['end'], update.confirmation_source, update.effect, nemo_changed))

        audio = np.zeros(12800, dtype='<f4')
        audio[:5120] = .2
        changes = {2560: ('the rabbit went',) * 2, 5120: (line,) * 2, 6400: (line + '.', line)}
        self.stream([audio.tobytes()], changes, callback=process)
        self.assertEqual(hits, [(.48, 'opening', cp['effect'], [False, False])])
        self.assertEqual(reader.short._fresh_updates, 2)

    def test_either_transcript_over_five_words_permanently_ends_activity(self):
        long_text = 'one two three four five-six'
        for long_pair in [(long_text, 'one'), ('one', long_text)]:
            with self.subTest(pair=long_pair):
                changes = {2560: ('one', 'one'), 5120: long_pair, 7680: ('one', 'one')}
                updates = self.stream([bytes(15360 * 4)], changes)
                self.assertEqual([u['end'] for u, _ in updates], [.16, .32, .48, .96])
                self.assertIn('opening_activity', updates[0][0])
                self.assertTrue(all('opening_activity' not in u for u, _ in updates[1:]))

    def test_no_unsolicited_checks_for_existing_clients_or_at_end(self):
        updates = self.stream([bytes(12800 * 4)], {2560: ('one', 'one')}, enabled=False)
        self.assertEqual([u['end'] for u, _ in updates], [.16, .8])
        self.assertTrue(all('opening_activity' not in u for u, _ in updates))
        updates = self.stream([bytes(4000 * 4)], {2560: ('one', 'one')})
        self.assertEqual([u['end'] for u, _ in updates], [.16, .25])
        self.assertTrue(updates[-1][0]['completed'])

    def test_request_requires_dual_and_ready_echo(self):
        client = self.client()
        self.deliver(client, message='SERVER_READY', **READY)
        self.assertTrue(client.server_error)
        self.assertIn('Restart', client.error_message)
        for mode, enabled in [('original', True), (None, True), ('dual', 1)]:
            with self.subTest(mode=mode, enabled=enabled):
                with self.assertRaises(ValueError):
                    NativeConnection('localhost', 9097, model='nemotron', nemotron_mode=mode,
                                     short_opening=enabled)
                ws = Mock()
                ws.recv.return_value = json.dumps(dict(uid='id', model='nemotron', short_opening=enabled,
                                                       nemotron_mode=mode))
                factory = Mock()
                with patch('traceback.print_exc'):
                    handle_connection(ws, factory, threading.Lock(), backend='nemotron')
                factory.assert_not_called()
                self.assertEqual(json.loads(ws.send.call_args.args[0])['status'], 'ERROR')

    def test_invalid_activity_and_extra_or_mistimed_checks_are_rejected(self):
        def send(client, end, changed, activity=ACTIVITY):
            part = dict(text='one', start=0, end=end, completed=False)
            self.deliver(client, segments=[dict(part, opening_activity=activity)], short_segments=[part],
                         nemo_changed=[changed, changed])

        for malformed in [None, {}, dict(recent=1, quiet=True), dict(recent=False, quiet='yes')]:
            client = self.client()
            self.deliver(client, message='SERVER_READY', short_opening=True, **READY)
            send(client, .16, True, malformed)
            self.assertTrue(client.server_error)
            client.transcription_callback.assert_not_called()
        for times in [(.16,), (.24,), (.48,), (.32, .48, .64)]:
            client = self.client()
            self.deliver(client, message='SERVER_READY', short_opening=True, **READY)
            send(client, .16, True)
            for t in times:
                send(client, t, False)
            self.assertTrue(client.server_error)
            self.assertEqual(client.transcription_callback.call_count, len(times))
