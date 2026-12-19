import contextlib
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from websocket import WebSocketTimeoutException

from books_to_life.cli.run_native_server import handle_stream
from books_to_life.runtime.native_stream_client import NativeConnection, NativeTranscriptionClient


class NativeStreamTests(unittest.TestCase):
    def test_stream_updates_and_final_words_precede_done(self):
        socket = Mock()
        socket.recv.return_value = json.dumps({'uid': 'test', 'model': 'moonshine', 'language': 'en'})
        socket.__iter__ = Mock(return_value=iter([np.zeros(4096, dtype='<f4').tobytes(), b'END_OF_AUDIO']))
        stream = Mock()
        stream.text.side_effect = [SimpleNamespace(full='a'), SimpleNamespace(full='a child')]
        session = Mock()
        session.stream.return_value = contextlib.nullcontext(stream)
        model = Mock()
        model.session.return_value = contextlib.nullcontext(session)
        args = SimpleNamespace(model='moonshine', threads=2, max_seconds=60)
        lock = threading.Lock()
        handle_stream(socket, model, Mock(), args, lock)
        messages = [json.loads(call.args[0]) for call in socket.send.call_args_list]
        self.assertEqual(messages[0]['message'], 'SERVER_READY')
        self.assertEqual(messages[-2]['segments'][0]['text'], 'a child')
        self.assertTrue(messages[-2]['segments'][0]['completed'])
        self.assertEqual(messages[-2]['segments'][0]['end'], 0.256)
        self.assertEqual(messages[-1]['message'], 'STREAM_DONE')
        stream.finalize.assert_called_once()
        self.assertFalse(lock.locked())

    def test_wrong_model_rejected_before_inference(self):
        socket = Mock()
        socket.recv.return_value = json.dumps({'uid': 'test', 'model': 'small.en'})
        model = Mock()
        handle_stream(socket, model, Mock(), SimpleNamespace(model='moonshine'), threading.Lock())
        self.assertEqual(json.loads(socket.send.call_args.args[0])['status'], 'ERROR')
        model.session.assert_not_called()

    def test_client_sends_end_before_waiting_and_avoids_duplicate_end(self):
        client = NativeConnection.__new__(NativeConnection)
        client.finished = Mock()
        client.finished.wait.return_value = True
        client.finished.is_set.return_value = True
        with patch('books_to_life.context.book_context_client.BookContextConnection.send_packet_to_server') as send:
            client.wait_before_disconnect()
            client.send_packet_to_server(b'END_OF_AUDIO')
        send.assert_called_once_with(b'END_OF_AUDIO')
        client.finished.wait.assert_called_once_with(60)

    def panel_client(self):
        client = NativeTranscriptionClient.__new__(NativeTranscriptionClient)
        client.client = Mock(recording=True)
        client.clients = [client.client]
        client.chunk = 1280
        client.stream = Mock()
        client.stream.read.return_value = bytes(2 * client.chunk)
        client.p = Mock()
        client.save_output_recording = False
        return client

    def test_panel_end_finishes_the_current_packet_and_saves_the_transcript(self):
        client = self.panel_client()
        stopping = threading.Event()
        client.client.send_packet_to_server.side_effect = lambda packet: stopping.set()
        client.record_panel(stopping)
        client.client.send_packet_to_server.assert_called_once_with(bytes(4 * client.chunk))
        client.client.wait_before_disconnect.assert_called_once_with(timeout=5)
        client.client.client_socket.sock.abort.assert_not_called()
        client.client.write_srt_file.assert_called_once()

    def test_panel_timeout_releases_microphone_and_saves_partial_transcript(self):
        for stage in ('send', 'finish'):
            with self.subTest(stage=stage):
                client = self.panel_client()
                stopping = threading.Event()
                if stage == 'send':
                    client.client.send_packet_to_server.side_effect = WebSocketTimeoutException()
                else:
                    stopping.set()
                    client.client.wait_before_disconnect.side_effect = TimeoutError()
                with self.assertRaises(TimeoutError):
                    client.record_panel(stopping)
                client.client.client_socket.sock.settimeout.assert_called_once_with(3)
                client.client.client_socket.sock.abort.assert_called_once()
                client.stream.close.assert_called_once()
                client.p.terminate.assert_called_once()
                client.client.close_websocket.assert_called_once()
                client.client.write_srt_file.assert_called_once()


if __name__ == '__main__':
    unittest.main()
