"""Exercise native socket messages without opening a microphone or network connection."""
import contextlib
import io
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from books_to_life.cli.run_nemo_server import handle_connection
from books_to_life.context.book_context import BookHints
from books_to_life.runtime.audio_runtime import wait_for_server
from books_to_life.runtime.native_stream_client import NativeConnection


def segment(text, end=.16, completed=False):
    return [dict(start=0, end=end, text=text, completed=completed)]


class NativeModeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def connection(self, mode='dual', short=None, model='nemotron'):
        with patch('whisper_live.client.websocket.WebSocketApp'), patch('whisper_live.client.threading.Thread'):
            client = NativeConnection('localhost', 9097, model=model, lang='en', hotwords='one two',
                                      transcription_callback=Mock(), nemotron_mode=mode, short_hotwords=short)
        self.addCleanup(client.INSTANCES.pop, client.uid)
        client.on_open(client.client_socket)
        return client

    def send(self, client, **message):
        client.on_message(client.client_socket, json.dumps(dict(uid=client.uid, **message)))

    def ready(self, client, **changes):
        fields = dict(message='SERVER_READY', backend='nemotron', nemotron_mode=client.nemotron_mode,
                      chunk_ms=160, boost=1.3)
        if client.nemotron_mode == 'dual':
            fields['short_boost'] = 1.0
        self.send(client, **{**fields, **changes})

    def test_dual_round_trip_delivers_short_only_change_and_eof_once_each(self):
        client = self.connection(short='one')
        ws = Mock()
        ws.recv.return_value = client.client_socket.send.call_args.args[0]
        ws.send.side_effect = lambda packet: client.on_message(client.client_socket, packet)
        ws.__iter__ = Mock(return_value=iter([bytes(4 * 5120), b'END_OF_AUDIO']))
        session = Mock(configuration=dict(nemotron_mode='dual', chunk_ms=160, boost=1.3, short_boost=1.0))
        session.feed.side_effect = [[], [('one', '')], [], [('one', 'won')]]
        session.finish.return_value = ('one two', 'won')
        factory = Mock(return_value=session)
        handle_connection(ws, factory, threading.Lock(), backend='nemotron')
        factory.assert_called_once_with(nemotron_mode='dual')
        session.set_hints.assert_called_once_with('one two', short_phrases='one')
        self.assertFalse(client.server_error)
        self.assertTrue(client.finished.is_set())
        self.assertTrue(client.book_context_supported)
        calls = client.transcription_callback.call_args_list
        self.assertEqual([c.kwargs['nemo_changed'] for c in calls], [[True, False], [False, True], [True, False]])
        self.assertEqual(calls[1].args, ('one', segment('one', .32)))
        self.assertEqual(calls[1].kwargs['short_segments'], segment('won', .32))
        self.assertEqual(calls[2].args, ('one two', segment('one two', .32, True)))
        with patch('books_to_life.runtime.native_stream_client.utils.create_srt_file') as write:
            client.write_srt_file('reading.srt')
        write.assert_called_once_with(segment('one two', .32, True), 'reading.srt')

    def test_original_keeps_single_callback_and_legacy_omits_mode(self):
        for mode in ('original', None):
            client = self.connection(mode)
            startup = json.loads(client.client_socket.send.call_args.args[0])
            self.assertNotIn('short_hotwords', startup)
            if mode:
                self.assertEqual(startup['nemotron_mode'], 'original')
                self.ready(client)
            else:
                self.assertNotIn('nemotron_mode', startup)
                self.send(client, message='SERVER_READY', backend='nemotron')
            self.send(client, segments=segment('hello'))
            client.transcription_callback.assert_called_once_with('hello', segment('hello'))
            self.assertTrue(client.recording)
            self.send(client, type='book_context_capabilities', version=1)
            client.queue_book_context(BookHints(None, 'new'))
            self.assertNotIn('short_hotwords', json.loads(client.client_socket.send.call_args.args[0]))

    def test_short_hints_are_nullable_and_queued_until_capabilities_arrive(self):
        client = self.connection()
        self.assertIsNone(json.loads(client.client_socket.send.call_args.args[0])['short_hotwords'])
        self.ready(client)
        client.queue_book_context(BookHints(None, 'one two'), short_hotwords='one')
        self.send(client, type='book_context_capabilities', version=1)
        client.queue_book_context(BookHints(None, 'three four'), short_hotwords=None)
        client.queue_book_context(BookHints(None, 'five six'), short_hotwords='x' * 6001)
        messages = [json.loads(c.args[0]) for c in client.client_socket.send.call_args_list[1:]]
        self.assertEqual([(m['revision'], m['hotwords'], m['short_hotwords']) for m in messages],
                         [(1, 'one two', 'one'), (2, 'three four', None)])

    def test_incompatible_server_is_rejected_before_recording(self):
        for fields in [dict(backend='parakeet-nemo'), dict(nemotron_mode='original'), dict(chunk_ms=80),
                       dict(boost=1.0), dict(short_boost=None), dict(short_boost=True)]:
            with self.subTest(fields=fields):
                client = self.connection()
                self.ready(client, **fields)
                self.assertFalse(client.recording)
                client.client_socket.close.assert_called_once()
                with self.assertRaisesRegex(ConnectionError, 'did not confirm Nemotron'):
                    wait_for_server(SimpleNamespace(clients=[client]), timeout=.1)
        client = self.connection('original')
        self.send(client, message='SERVER_READY', backend='nemotron', boost=1.3, chunk_ms=160)
        self.assertTrue(client.server_error)

    def test_invalid_or_unpaired_snapshots_cannot_reach_the_tracker(self):
        pair = dict(segments=segment('one'), short_segments=segment('won'), nemo_changed=[True, True])
        for invalid in [dict(short_segments=None), dict(short_segments=segment('won', .32)),
                        dict(segments=[]), dict(segments=segment('one', completed=True)),
                        dict(segments=segment('one', float('nan'))), dict(nemo_changed=[1, 1]),
                        dict(nemo_changed=[True, False]), dict(nemo_changed=None)]:
            with self.subTest(invalid=invalid):
                client = self.connection()
                self.ready(client)
                self.send(client, **{**pair, **invalid})
                self.assertTrue(client.server_error)
                self.assertFalse(client.recording)
                client.transcription_callback.assert_not_called()

    def test_bad_mode_and_early_end_are_rejected(self):
        with self.assertRaises(ValueError):
            self.connection('unknown')
        with self.assertRaises(ValueError):
            self.connection('original', short='one')
        wrong_backend = self.connection(model='parakeet-nemo')
        self.assertTrue(wrong_backend.server_error)
        wrong_backend.client_socket.send.assert_not_called()
        client = self.connection()
        self.ready(client)
        self.send(client, message='STREAM_DONE')
        self.assertTrue(client.server_error)
        with self.assertRaisesRegex(ConnectionError, 'final transcript'):
            client.wait_before_disconnect(timeout=.1)

    def test_callback_error_stops_session_instead_of_replaying_the_pair(self):
        client = self.connection()
        self.ready(client)
        client.transcription_callback.side_effect = RuntimeError('tracker failed')
        pair = dict(segments=segment('one'), short_segments=segment('won'), nemo_changed=[True, True])
        self.send(client, **pair)
        self.send(client, **pair)
        client.transcription_callback.assert_called_once()
        self.assertFalse(client.recording)
        self.assertIn('tracker failed', client.error_message)
        client.client_socket.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
