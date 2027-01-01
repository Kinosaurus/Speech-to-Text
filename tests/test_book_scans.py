"""Book scanners share the real panel session lock and use a simulated client."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import MagicMock, Mock, patch

from books_to_life.cli import keen_bridge, operator_panel as panel


class BookScanTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(panel, 'list_microphones', return_value=[]))
        sdk = Path(self.enterContext(TemporaryDirectory()))
        for asset in keen_bridge.SDK_FILES:
            path = sdk / asset
            path.parent.mkdir(exist_ok=True)
            path.touch()
        passages = {
            key: (Path(key + '.json'), {
                'id': key, 'title': key.title(),
                'pages': [{'page': 1, 'text': 'The sun rose.'}, {'page': 2, 'text': 'The sun set.'}],
                'checkpoints': [{'id': 'sunrise', 'page': 1}, {'id': 'sunset', 'page': 2}],
            }) for key in ('first', 'second')
        }
        self.panel = panel.Sessions(passages, {})
        self.panel.keen_sdk = sdk
        self.recognition = Mock(backend='nemotron')
        self.recognition.snapshot.return_value = {
            'backend': 'nemotron', 'state': 'ready', 'busy': False, 'managed': True,
        }
        self.panel.recognition = self.recognition
        self.codes = {p['id']: p['book_qr'] for p in self.panel.catalog()['passages']}
        self.scan = {'code': self.codes['second'], 'scan_token': self.panel.status()['scan_token']}
        self.exit_allowed = Event()
        self.exit_allowed.set()
        self.popen = self.enterContext(patch.object(panel.subprocess, 'Popen', side_effect=self.fake_client))
        self.addCleanup(self.stop)

    def fake_client(self, *args, **kwargs):
        # Keep the real monitor and stdin writer running through End and Jump.
        lines = Queue()
        client = Mock(stdout=MagicMock(), lines=lines)
        client.stdout.__iter__.side_effect = lambda: iter(lines.get, None)
        client.stdin.close.side_effect = lambda: lines.put(None)
        client.wait.side_effect = lambda: 0 if self.exit_allowed.wait(5) else 1
        client.poll.return_value = None
        return client

    def stop(self):
        self.exit_allowed.set()
        self.panel.end()
        if self.panel.update_thread:
            self.panel.update_thread.join(timeout=4)

    def phase(self, expected):
        deadline = monotonic() + 4
        while monotonic() < deadline:
            state = self.panel.status()
            if state['phase'] == expected or state['phase'] == 'error':
                break
            sleep(.01)
        self.assertEqual(state['phase'], expected, state['message'])
        return state

    def listen(self):
        self.phase('starting')
        self.panel.process.lines.put('[SESSION] Listening\n')
        return self.phase('listening')

    def assert_blocked(self):
        before = self.panel.status()
        self.assertIsNone(before['scan_token'])
        client = self.panel.process
        for code in (*self.codes.values(), 'https://example.com/queue'):
            with self.assertRaises(ValueError):
                self.panel.scan_book({**self.scan, 'code': code})
        self.assertIs(self.panel.process, client)
        after = self.panel.status()
        for key in ('phase', 'settings', 'fired', 'reading_page', 'start_page'):
            self.assertEqual(after[key], before[key])

    def test_catalog_codes_are_stable_and_only_identify_installed_books(self):
        self.assertEqual(len(set(self.codes.values())), 2)
        for book in self.panel.catalog()['passages']:
            self.assertRegex(book['book_qr'], r'^RPBOOK[0-9A-F]{16}$')
            self.assertEqual(book['book_qr'], self.codes[book['id']])
        for body in (None, {}, {'code': self.scan['code']}, {'scan_token': self.scan['scan_token']},
                     *({**self.scan, 'code': code} for code in (
                         'second', 'RPBOOK0000000000000000', 'https://example.com/queue',
                         self.scan['code'].lower(), self.scan['code'] + '0', '', [], None))):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.panel.scan_book(body)
        self.assertEqual(self.panel.status()['scan_token'], self.scan['scan_token'])
        self.recognition.request.assert_not_called()
        self.popen.assert_not_called()

    def test_scan_starts_the_scanned_book_in_full_e_from_the_beginning(self):
        self.panel.scan_book({**self.scan, 'microphone': 'mic-0123456789abcdef',
                              'hints': True, 'strength': 'high', 'save': False,
                              # Only the scanned book selects a passage. Old manual
                              # settings must never carry a model or page into a scan.
                              'passage': 'first', 'model': 'base.en', 'nemotron_mode': 'original',
                              'start_page': 2})
        state = self.listen()
        self.assertEqual(state['settings']['passage'], 'second')
        self.assertEqual(state['settings']['model'], 'nemotron')
        self.assertEqual(state['settings']['nemotron_mode'], 'keen')
        self.assertEqual(state['settings']['strength'], 'high')
        self.assertIsNone(state['start_page'])
        self.assertEqual(state['reading_page'], 1)
        self.assertEqual(state['reading_checkpoint'], 'sunrise')
        self.assertIsNotNone(state['keen'])
        args = self.popen.call_args.args[0]
        self.assertEqual(args[args.index('--checkpoints') + 1], 'second.json')
        self.assertEqual(args[args.index('--input_device') + 1], 'mic-0123456789abcdef')
        self.assertIn('--keen-full-e', args)
        self.assertIn('--no-save-output-recording', args)
        self.assertNotIn('--start-page', args)

    def test_cold_start_requests_nemotron_once_then_starts_the_book(self):
        self.recognition.backend = 'parakeet-nemo'
        requested = Event()

        def start(action, *, backend):
            self.recognition.backend = backend
            self.recognition.snapshot.return_value.update(backend=backend, busy=True, state='starting')
            requested.set()

        self.recognition.request.side_effect = start
        self.panel.scan_book(self.scan)
        self.assertTrue(requested.wait(3))
        self.phase('preparing')
        self.assert_blocked()
        self.popen.assert_not_called()
        self.recognition.snapshot.return_value.update(busy=False, state='ready')
        self.assertEqual(self.listen()['settings']['passage'], 'second')
        self.recognition.request.assert_called_once_with('start', backend='nemotron')
        self.assertEqual(self.popen.call_count, 1)

    def test_startup_failure_releases_the_pod_but_expires_the_scan(self):
        self.recognition.snapshot.return_value.update(state='error')
        self.recognition.request.side_effect = ValueError('Nemotron unavailable')
        self.panel.scan_book(self.scan)
        error = self.phase('error')
        self.assertIn('Nemotron unavailable', error['message'])
        self.popen.assert_not_called()
        self.recognition.snapshot.return_value.update(state='ready')
        with self.assertRaises(ValueError):
            self.panel.scan_book(self.scan)
        self.panel.scan_book({**self.scan, 'scan_token': error['scan_token']})
        self.listen()
        self.assertEqual(self.popen.call_count, 1)

    def test_simultaneous_scans_admit_exactly_one_book(self):
        start = Barrier(2)

        def scan(book):
            start.wait(timeout=4)
            try:
                self.panel.scan_book({**self.scan, 'code': self.codes[book]})
                return book
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = list(filter(None, pool.map(scan, self.codes)))
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.listen()['settings']['passage'], winners[0])
        self.assertEqual(self.popen.call_count, 1)

    def test_scans_are_discarded_through_transitions_and_cannot_replay_after_end(self):
        self.panel.scan_book(self.scan)
        self.phase('starting')
        self.assert_blocked()
        self.listen()
        self.assert_blocked()
        for action, phase in ((lambda: self.panel.jump({'passage': 'second', 'page': 2}), 'jumping'),
                              (self.panel.reset, 'resetting'), (self.panel.end, 'ending')):
            self.exit_allowed.clear()
            action()
            self.phase(phase)
            self.assert_blocked()
            self.exit_allowed.set()
            if phase != 'ending':
                self.listen()
        fresh = self.phase('ended')['scan_token']
        self.assertTrue(fresh)
        self.assertNotEqual(fresh, self.scan['scan_token'])
        with self.assertRaises(ValueError):
            self.panel.scan_book(self.scan)
        self.assertEqual(self.popen.call_count, 3)
        self.panel.scan_book({'code': self.codes['first'], 'scan_token': fresh})
        self.assertEqual(self.listen()['settings']['passage'], 'first')

    def test_manual_reading_also_blocks_book_scans(self):
        self.panel.start(dict(model='nemotron', nemotron_mode='original', passage='first',
                              hints=True, strength='medium', save=False))
        self.listen()
        self.assert_blocked()
        self.panel.end()
        self.phase('ended')
        with self.assertRaises(ValueError):
            self.panel.scan_book(self.scan)
        self.assertEqual(self.popen.call_count, 1)

    def test_end_during_preparation_cancels_the_scan(self):
        self.recognition.snapshot.return_value.update(busy=True, state='starting')
        self.panel.scan_book(self.scan)
        self.phase('preparing')
        self.assert_blocked()
        worker = self.panel.update_thread
        self.panel.end()
        self.recognition.snapshot.return_value.update(busy=False, state='ready')
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.phase('ended')
        with self.assertRaises(ValueError):
            self.panel.scan_book(self.scan)
        self.popen.assert_not_called()

    def configure_projection(self):
        scene = Mock(source='sun', has_audio=True, hold_seconds=5)
        self.panel.assignments = {'second': {'sunrise': 'gold'}}
        self.panel.cue = Mock(port=12346, cues={'gold': scene}, playback_error='')
        self.panel.story_project = Mock()
        self.panel.story_project.prepare.return_value = ('revision', {'layer'})
        app = self.panel.mapmap_application = Mock()
        app.snapshot.return_value = {'busy': False, 'state': 'error', 'detail': 'MapMap not ready'}
        self.listener = self.enterContext(patch.object(panel, 'check_mapmap_listener'))
        self.listener.return_value = {'state': 'error'}
        return app, scene

    def test_scanned_book_is_prepared_before_opening_mapmap_and_loaded_before_listening(self):
        app, scene = self.configure_projection()
        opened = Event()

        def launch():
            app.snapshot.return_value.update(busy=True, state='starting')
            opened.set()

        app.open.side_effect = launch
        self.panel.scan_book(self.scan)
        self.assertTrue(opened.wait(3))
        self.assertEqual(self.panel.story_passage, 'second')
        self.panel.story_project.prepare.assert_called_once_with('second', {'sunrise': scene})
        self.assert_blocked()
        self.popen.assert_not_called()
        self.listener.return_value = {'state': 'ready', 'pid': 22}
        app.snapshot.return_value.update(busy=False, state='ready')
        self.listen()
        self.panel.story_project.load.assert_called_once_with('revision', 22)
        self.panel.cue.preload.assert_called_once_with(scene)
        self.panel.cue.play.assert_not_called()
        self.assertIn('--mute-checkpoint-sound=sunrise', self.popen.call_args.args[0])

    def test_projector_failure_does_not_start_microphone_or_keep_a_pending_scan(self):
        app, _ = self.configure_projection()
        self.panel.scan_book(self.scan)
        state = self.phase('error')
        app.open.assert_called_once()
        self.assertIn('MapMap not ready', state['message'])
        self.popen.assert_not_called()
        self.assertNotEqual(state['scan_token'], self.scan['scan_token'])

    def test_http_scan_does_not_replace_an_active_reading(self):
        handler = partial(panel.PanelHandler, sessions=self.panel)
        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), handler))
        Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.addCleanup(server.shutdown)

        def post(code):
            conn = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            self.addCleanup(conn.close)
            body = json.dumps({**self.scan, 'code': code})
            conn.request('POST', '/api/session/scan', body, {'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

        status, accepted = post(self.codes['second'])
        self.assertEqual(status, 200)
        self.assertEqual(accepted['settings']['passage'], 'second')
        self.listen()
        status, rejected = post(self.codes['first'])
        self.assertIn(status, (400, 409))
        self.assertIn('error', rejected)
        self.assertEqual(self.panel.status()['settings']['passage'], 'second')
        self.assertEqual(self.popen.call_count, 1)
