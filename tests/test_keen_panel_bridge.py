"""Streaming protocol and session rollover, without microphones or recognizers."""

from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import MagicMock, Mock, patch

from books_to_life.cli import keen_bridge, operator_panel as panel


class Pipe:
    def __init__(self):
        self.lines = Queue()
        self.closed = Event()

    def write(self, line):
        self.lines.put(json.loads(line))

    def flush(self):
        pass

    def close(self):
        self.closed.set()


class KeenPanelTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sdk = Path(folder.name)
        for name in keen_bridge.SDK_FILES:
            target = self.sdk / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b'dummy')
        self.clock = self.enterContext(patch.object(keen_bridge, 'monotonic', return_value=100))
        self.enterContext(patch.object(panel, 'Thread'))  # Feed client output by hand.
        self.popen = self.enterContext(patch.object(panel.subprocess, 'Popen'))
        self.popen.side_effect = lambda *a, **kw: Mock(stdin=Pipe(), stdout=StringIO(), **{'wait.return_value': 0})
        book = {'pages': [{'page': 1, 'text': 'Hello cats!'}, {'page': 2, 'text': 'Hello dogs!'}],
                'checkpoints': [{'id': 'cats', 'page': 1}, {'id': 'dogs', 'page': 2}]}
        self.sessions = panel.Sessions({'book': (Path('book.json'), book)}, {})
        self.sessions.recognition = Mock(backend='nemotron', **{'snapshot.return_value': {'busy': False}})
        self.sessions.keen_sdk = self.sdk
        self.addCleanup(self.sessions.end)
        self.settings = dict(model='nemotron', nemotron_mode='keen', passage='book', hints=True,
                             save=False, strength='medium')

    def finish(self, lines=''):
        process = self.sessions.process
        process.stdout = StringIO(lines)
        self.sessions.monitor(process, 'book')
        self.assertTrue(process.stdin.closed.wait(1))

    def argument(self, option):
        args = self.popen.call_args.args[0]
        return args[args.index(option) + 1]

    def test_jumps_and_resets_keep_deadline_and_renew_if_the_deadline_passes(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        self.assertEqual(self.argument('--nemotron-mode'), 'dual')
        self.assertIn('--keen-full-e', self.popen.call_args.args[0])
        self.assertEqual(self.argument('--audio_chunk'), '1280')
        self.assertEqual(float(self.argument('--keen-deadline')), 940)
        self.assertEqual(self.sessions.status()['keen']['remaining_s'], 840)
        self.sessions.state.update(phase='listening', fired=['cats'])
        with self.sessions.lock:
            bridge.receive({'type': 'ready'})
            bridge.update({'engine': 'keen'})
        self.clock.return_value = 150
        self.sessions.jump({'passage': 'book', 'page': 2})
        self.finish('[KEEN_STATE] {"engine":"fallback"}\n[KEEN_PCM] dead\n')
        self.assertIs(self.sessions.keen, bridge)
        self.assertEqual(self.sessions.status()['keen']['remaining_s'], 790)
        self.assertEqual(self.sessions.status()['keen']['engine'], 'starting')
        self.assertEqual(float(self.argument('--keen-deadline')), 940)
        self.assertEqual(self.sessions.status()['fired'], ['cats'])
        self.assertFalse(bridge.ready)
        with self.sessions.lock:
            bridge.receive({'type': 'partial', 'generation': 0, 'text': 'old page'})
            bridge.receive({'type': 'ready', 'generation': 1})
            bridge.receive({'type': 'partial', 'generation': 1, 'text': 'new page'})
        pipe = self.sessions.process.stdin
        self.assertEqual(pipe.lines.get(timeout=1), {'type': 'ready'})
        self.assertEqual(pipe.lines.get(timeout=1), {'type': 'partial', 'text': 'new page'})
        self.sessions.reset()
        with self.sessions.lock:  # This time the frame resets before the client starts.
            bridge.receive({'type': 'ready', 'generation': 2})
        self.finish()
        self.assertEqual(self.sessions.process.stdin.lines.get(timeout=1), {'type': 'ready'})
        self.assertIs(self.sessions.keen, bridge)
        self.assertEqual(self.sessions.status()['fired'], [])
        self.assertEqual(float(self.argument('--keen-deadline')), 940)
        self.clock.return_value = 941
        expired = bridge.id
        self.assertEqual(self.sessions.status()['keen']['engine'], 'restarting')
        self.assertEqual(self.sessions.status()['keen']['remaining_s'], 0)
        self.sessions.reset()
        self.finish()
        self.assertNotEqual(bridge.id, expired)
        self.assertEqual(float(self.argument('--keen-deadline')), 1781)
        self.sessions.end()
        self.finish()
        self.assertIsNone(self.sessions.status()['keen'])
        self.sessions.start(self.settings)
        self.assertNotEqual(self.sessions.keen.id, bridge.id)
        self.assertEqual(float(self.argument('--keen-deadline')), 1781)

    def test_missing_sdk_falls_back_and_never_streams(self):
        (self.sdk / 'KeenASRCore.wasm').unlink()
        self.sessions.start(self.settings)
        self.assertEqual(float(self.argument('--keen-deadline')), 0)
        state = self.sessions.status()['keen']
        self.assertEqual(state['engine'], 'fallback')
        self.assertIn('KEENASR_SDK_DIR', state['reason'])
        self.assertFalse(self.sessions.keen.active)

    def test_monitor_does_not_reset_projection_or_replay_scenes_on_rotation(self):
        self.sessions.start(self.settings)
        cats, dogs = Mock(), Mock()
        self.sessions.cue = cue = Mock(cues={'scene1': cats, 'scene2': dogs}, playback_error='')
        self.sessions.assignments['book'] = {'cats': 'scene1', 'dogs': 'scene2'}

        def output():
            yield '[SESSION] Listening\n'
            yield '[KEEN_STATE] {"engine":"keen"}\n'
            yield '[TRIGGER] cats: {}\n'
            self.clock.return_value = 940
            yield '[KEEN_STATE] {"engine":"restarting"}\n'
            self.assertIsNone(self.sessions.status()['scan_token'])
            yield '[TRIGGER] cats: {}\n'
            yield '[TRIGGER] dogs: {}\n'
            yield '[KEEN_STATE] {"engine":"keen"}\n'
            yield '[TRIGGER] dogs: {}\n'
            self.assertEqual(self.sessions.state['fired'], ['cats', 'dogs'])
            self.assertEqual([c.args[0] for c in cue.play.call_args_list], [cats, dogs])
            cue.reset.assert_not_called()

        process = self.sessions.process
        process.stdout = MagicMock()
        process.stdout.__iter__.return_value = output()
        self.sessions.monitor(process, 'book')
        cue.reset.assert_called_once()  # Only when capture ends.

    def test_slow_audio_consumer_fails_closed_across_restart(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        with self.sessions.lock:
            bridge.connected = True
            bridge.receive({'type': 'ready'})
            for _ in range(9):
                bridge.feed('AA==')
            bridge.update({'engine': 'keen', 'pasketti': 'ready'})
        self.assertFalse(bridge.frames)
        self.assertEqual(self.sessions.status()['keen']['engine'], 'fallback')
        self.assertEqual(self.sessions.status()['keen']['pasketti'], 'ready')
        pipe = self.sessions.process.stdin
        self.assertEqual(pipe.lines.get(timeout=1)['type'], 'ready')
        self.assertEqual(pipe.lines.get(timeout=1)['type'], 'failed')
        self.sessions.reset()
        self.finish()
        self.assertEqual(float(self.argument('--keen-deadline')), 0)

    def test_refresh_hands_over_once_without_restarting_the_sdk(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        with self.sessions.lock:
            bridge.connected = True
            bridge.receive({'type': 'ready'})
            bridge.disconnect(bridge.id)
            bridge.disconnect(bridge.id)
        pipe = self.sessions.process.stdin
        self.assertEqual(pipe.lines.get(timeout=1)['type'], 'ready')
        self.assertEqual(pipe.lines.get(timeout=1)['type'], 'failed')
        self.assertFalse(bridge.active)
        self.assertIn('disconnected', self.sessions.status()['keen']['reason'])
        self.sessions.reset()
        self.finish()
        self.assertEqual(float(self.argument('--keen-deadline')), 0)

    def test_manual_restart_is_bound_to_one_live_reader_and_resets_only_its_deadline(self):
        with self.assertRaises(ValueError):
            self.sessions.restart_keen({'id': 'absent'})
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        old = bridge.id
        with self.assertRaises(ValueError):
            self.sessions.restart_keen({'id': old})
        self.sessions.state.update(phase='listening', fired=['cats'], reading_page=2,
                                   reading_checkpoint='dogs', transcript='hello')
        bridge.update({'engine': 'keen', 'pasketti': 'ready'})
        for value in (None, {}, {'id': 'other'}):
            with self.assertRaises(ValueError):
                self.sessions.restart_keen(value)
        self.clock.return_value = 555
        self.sessions.restart_keen({'id': old})
        new = bridge.id
        self.assertNotEqual(new, old)
        for ident in (old, new):
            with self.assertRaises(ValueError):
                self.sessions.restart_keen({'id': ident})
        state = self.sessions.status()
        self.assertEqual(state['keen']['engine'], 'restarting')
        self.assertEqual(state['keen']['remaining_s'], 840)
        self.assertEqual(state['fired'], ['cats'])
        self.assertEqual(state['reading_checkpoint'], 'dogs')
        self.assertEqual(state['reading_page'], 2)
        self.assertEqual(state['transcript'], 'hello')
        self.assertIsNone(state['scan_token'])
        self.assertEqual(self.popen.call_count, 1)
        pipe = self.sessions.process.stdin
        self.assertEqual(pipe.lines.get(timeout=1), {'type': 'cycle', 'manual': True, 'deadline': 1395})
        self.assertFalse(pipe.closed.is_set())
        with self.sessions.lock:
            bridge.update({'engine': 'restarting'})  # Concurrent timer.
            bridge.update({'engine': 'fallback', 'deadline': 940, 'can_restart': True})
            self.assertEqual(bridge.engine, 'restarting')
            self.assertEqual(bridge.id, new)
            bridge.update({'engine': 'keen'})
        self.sessions.end()
        with self.assertRaises(ValueError):
            self.sessions.restart_keen({'id': new})

    def test_explicit_retry_after_disconnect_requires_client_confirmation(self):
        self.sessions.start(self.settings)
        self.sessions.state['phase'] = 'listening'
        bridge = self.sessions.keen
        old = bridge.id
        with self.sessions.lock:
            bridge.update({'engine': 'keen'})
            bridge.disconnect(old)
            self.assertFalse(bridge.can_restart)
            bridge.update({'engine': 'fallback', 'can_restart': True, 'deadline': 940})
        self.assertTrue(self.sessions.status()['keen']['can_restart'])
        self.sessions.restart_keen({'id': old})
        self.assertNotEqual(bridge.id, old)
        self.assertFalse(bridge.can_restart)
        self.assertEqual(bridge.engine, 'restarting')

    def test_repeated_rotation_preserves_session_client_and_progress(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        process = self.sessions.process
        self.sessions.state.update(phase='listening', fired=['cats'], reading_page=2,
                                   reading_checkpoint='dogs', transcript='hello')
        token = self.sessions.scan_token
        with self.sessions.lock:
            bridge.update({'engine': 'keen', 'pasketti': 'ready'})
            bridge.connected = bridge.ready = True
        for deadline in (940, 1780):
            with self.sessions.lock:
                old = bridge.id
                retired = bridge.audio(old)
                self.assertIn(b'reset', next(retired))
                bridge.feed('old')
                self.clock.return_value = deadline
                bridge.update({'engine': 'restarting'})
                self.assertNotEqual(old, bridge.id)
                self.assertFalse(bridge.ready or bridge.connected or bridge.frames)
                self.assertEqual(bridge.status()['remaining_s'], 840)
                self.assertEqual(bridge.status()['engine'], 'restarting')
                self.assertEqual(bridge.status()['pasketti'], 'ready')
                bridge.connected = True
                bridge.receive({'type': 'ready'})
                bridge.feed('retired-packet')
                self.assertFalse(bridge.frames)
                bridge.update({'engine': 'keen'})
                bridge.feed('new')
                self.assertEqual(list(retired), [])
                bridge.disconnect(old)
                self.assertTrue(bridge.active and bridge.connected)
                self.assertEqual(list(bridge.frames), ['new'])
                self.assertIs(self.sessions.process, process)
                self.assertEqual(self.sessions.scan_token, token)
                self.assertEqual(self.sessions.state['reading_page'], 2)
                self.assertEqual(self.sessions.state['reading_checkpoint'], 'dogs')
                self.assertEqual(self.sessions.state['fired'], ['cats'])
                self.assertEqual(self.sessions.state['transcript'], 'hello')
                self.assertFalse(process.stdin.closed.is_set())
            self.assertEqual(process.stdin.lines.get(timeout=1),
                             {'type': 'cycle', 'deadline': deadline + 840})
            self.assertEqual(process.stdin.lines.get(timeout=1), {'type': 'ready'})
        self.assertEqual(self.popen.call_count, 1)

    def test_monitor_routes_pcm_only_while_the_browser_owns_the_stream(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        with self.sessions.lock:
            bridge.connected = True
            bridge.receive({'type': 'ready'})

        def output():
            yield '[SESSION] Listening\n'
            yield '[KEEN_STATE] {"engine":"keen"}\n'
            yield '[KEEN_STATE] {"pasketti":"ready"}\n'
            yield '[KEEN_PCM] AAAA\n'
            self.assertEqual(list(bridge.frames), ['AAAA'])
            self.assertEqual(self.sessions.status()['keen']['pasketti'], 'ready')
            yield '[KEEN_STATE] {"engine":"fallback","reason":"heartbeat timeout"}\n'
            yield '[KEEN_PCM] BBBB\n'
            self.assertFalse(bridge.frames)
            self.assertEqual(self.sessions.status()['keen']['reason'], 'heartbeat timeout')

        process = self.sessions.process
        process.stdout = MagicMock()
        process.stdout.__iter__.return_value = output()
        self.sessions.monitor(process, 'book')
        self.assertTrue(process.stdin.closed.wait(1))
        self.assertIsNone(self.sessions.status()['keen'])

    def test_http_round_trip_and_asset_isolation(self):
        self.sessions.start(self.settings)
        bridge = self.sessions.keen
        handler = partial(panel.PanelHandler, sessions=self.sessions)
        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), handler))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(path, data=None, **headers):
            conn = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            self.addCleanup(conn.close)
            if data is None:
                conn.request('GET', path)
            else:
                body = data if isinstance(data, bytes) else json.dumps(data)
                conn.request('POST', path, body, {'Content-Type': 'application/json', **headers})
            response = conn.getresponse()
            self.addCleanup(response.close)
            return response

        response = request('/keen-sdk/KeenASRCore.wasm')
        self.assertEqual(response.getheader('Content-Type'), 'application/wasm')
        self.assertEqual(response.getheader('Cross-Origin-Embedder-Policy'), 'require-corp')
        self.assertEqual(response.getheader('Cross-Origin-Opener-Policy'), 'same-origin')
        self.assertEqual(response.read(), b'dummy')
        model = request('/keen-sdk/models/keenAK3m-nnet3chain-en-us.tgz')
        self.assertEqual(model.getheader('Content-Encoding'), 'gzip')
        self.assertEqual(request('/keen-sdk/../secret').status, 404)
        self.assertEqual(request('/api/keen/book?id=old').status, 409)
        book = request('/api/keen/book?id=' + bridge.id)
        self.assertEqual(json.loads(book.read()), {'text': 'Hello cats! Hello dogs!', 'generation': 0})
        audio = request('/api/keen/audio?id=' + bridge.id)
        self.assertEqual(audio.readline(), b'event: reset\n')
        self.assertEqual(audio.readline(), b'data: 0\n')
        self.assertEqual(audio.readline(), b'\n')
        self.assertEqual(request('/api/keen/book?id=' + bridge.id).status, 409)
        self.assertEqual(request('/api/keen/audio?id=' + bridge.id).status, 409)
        path = '/api/keen/event'
        ready = {'id': bridge.id, 'type': 'ready'}
        # Origin is checked before reading a body. Unread request data can
        # reset the loopback socket on Windows before the client sees the 403.
        self.assertEqual(request(path, b'', Origin='http://elsewhere.invalid').status, 403)
        self.assertEqual(request(path, {**ready, 'id': 'old'}).status, 409)
        self.assertEqual(request(path, {**ready, 'type': 'partial'}).status, 400)
        self.assertEqual(request(path, {**ready, 'type': 'cycle', 'manual': True}).status, 400)
        self.assertEqual(request(path, ready).status, 200)
        self.assertEqual(self.sessions.process.stdin.lines.get(timeout=1), {'type': 'ready'})
        with self.sessions.lock:
            bridge.feed('AQI=')
        self.assertEqual(audio.readline(), b'data: AQI=\n')
        self.assertEqual(audio.readline(), b'\n')
        self.assertEqual(request(path, {**ready, 'type': 'partial', 'text': 'a' * 6000}).status, 200)
        self.assertEqual(len(self.sessions.process.stdin.lines.get(timeout=1)['text']), 6000)
        self.sessions.state['phase'] = 'listening'
        with self.sessions.lock:
            bridge.update({'engine': 'keen'})
        self.clock.return_value = 200
        restart = '/api/keen/restart'
        self.assertEqual(request(restart, {'id': 'old'}).status, 400)
        result = request(restart, {'id': ready['id']})
        self.assertEqual(result.status, 200)
        self.assertEqual(json.loads(result.read())['keen']['engine'], 'restarting')
        self.assertEqual(request(restart, {'id': ready['id']}).status, 400)
        self.assertEqual(self.sessions.process.stdin.lines.get(timeout=1),
                         {'type': 'cycle', 'manual': True, 'deadline': 1040})
        self.assertEqual(request(path, {**ready, 'type': 'failed'}).status, 409)
        self.assertEqual(request(path, {**ready, 'type': 'partial', 'text': 'old'}).status, 409)
        self.assertEqual(request('/api/keen/audio?id=' + ready['id']).status, 409)
        self.assertEqual(audio.read(), b'')
        ready = {'id': bridge.id, 'type': 'ready'}
        audio = request('/api/keen/audio?id=' + bridge.id)
        self.assertEqual(audio.readline(), b'event: reset\n')
        self.assertEqual(audio.readline(), b'data: 0\n')
        self.assertEqual(audio.readline(), b'\n')
        self.assertEqual(request(path, ready).status, 200)
        self.assertEqual(self.sessions.process.stdin.lines.get(timeout=1), {'type': 'ready'})
        self.assertEqual(request(path, {**ready, 'type': 'failed', 'reason': 'stalled'}).status, 200)
        self.assertEqual(audio.read(), b'')
        self.assertEqual(request(path, ready).status, 409)
        self.assertEqual(self.sessions.status()['keen']['reason'], 'stalled')
