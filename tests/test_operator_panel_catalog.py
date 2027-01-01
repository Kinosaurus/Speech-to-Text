from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from time import monotonic
import tempfile
import unittest
from unittest.mock import Mock, patch

from books_to_life.cli import operator_panel
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


class OperatorPanelCatalogTests(unittest.TestCase):
    def probe_nemo(self, backend, **fields):
        connection = Mock()
        connection.recv.return_value = json.dumps({
            'uid': 'probe', 'message': 'SERVER_READY', 'backend': backend, **fields,
        })
        with patch.object(operator_panel.websocket, 'create_connection', return_value=connection), \
                patch.object(operator_panel, 'uuid4', return_value='probe'):
            result = operator_panel.check_nemo(9097, backend)
        connection.close.assert_called_once()
        return result, json.loads(connection.send.call_args.args[0])

    def test_preflight_verifies_nemotron_modes_without_changing_parakeet(self):
        status, options = self.probe_nemo('nemotron', nemotron_mode='original', boost=1.3, chunk_ms=160)
        self.assertEqual(status['state'], 'ready')
        self.assertEqual(options['nemotron_mode'], 'original')
        status, options = self.probe_nemo('parakeet-nemo')
        self.assertEqual(status['state'], 'ready')
        self.assertNotIn('nemotron_mode', options)

    def test_old_or_misconfigured_nemotron_server_requires_restart(self):
        for fields in ({}, {'nemotron_mode': 'original', 'boost': 1.0, 'chunk_ms': 160},
                       {'nemotron_mode': 'dual', 'boost': 1.3, 'chunk_ms': 160},
                       {'nemotron_mode': 'original', 'boost': 1.3, 'chunk_ms': 560}):
            with self.subTest(fields=fields):
                status, _ = self.probe_nemo('nemotron', **fields)
                self.assertEqual(status['state'], 'error')
                self.assertIn('Restart', status['detail'])

    def test_dual_pending_clears_on_confirmation_or_withheld_even_without_score(self):
        sessions = operator_panel.Sessions({}, {})

        def event(checkpoint, **updates):
            payload = dict(text='reading', partial=[], checkpoint=checkpoint, score=None, **updates)
            return operator_panel.TRANSCRIPT_PREFIX + json.dumps(payload) + '\n'

        process = Mock(stdout=StringIO(
            event('first', pending='first') +
            event('first', suppressed=['first'], pending='first', evidence={'reason': 'Ending not confirmed'}) +
            event('next', pending='next') +
            event('next', triggered=True, evidence={'confirmation_source': 'phonetic'})
        ))
        process.wait.return_value = 0
        sessions.monitor(process, 'sample')
        self.assertEqual(sessions.state['cue_status'], {'first': 'Checkpoint withheld'})
        self.assertEqual(sessions.state['match_evidence']['first']['reason'], 'Ending not confirmed')
        self.assertEqual(sessions.state['match_evidence']['next']['confirmation_source'], 'phonetic')
        self.assertEqual(sessions.state['fired'], [])  # Only [TRIGGER] plays a scene.

    def test_end_closes_pending_cue_without_losing_earlier_reasons_or_playing(self):
        sessions = operator_panel.Sessions({}, {})
        sessions.state.update(phase='listening', settings={'model': 'nemotron', 'nemotron_mode': 'dual'},
                              cue_status={'earlier': 'Checkpoint withheld', 'other': 'Skipped'},
                              match_evidence={'earlier': {'reason': 'Incomplete phrase'}})
        pending = dict(text='reading', partial=[], checkpoint='last', score=100,
                       pending='last', evidence={'confirmations': 1, 'required': 1})
        final = dict(text='reading', partial=[], checkpoint=None, score=None, pending=None)
        process = Mock(stdout=StringIO(''.join(
            operator_panel.TRANSCRIPT_PREFIX + json.dumps(event) + '\n' for event in (pending, final)
        )))

        def finish():
            self.assertEqual(sessions.state['cue_status']['last'], 'Checking ending')
            sessions.state['phase'] = 'ending'
            return 0

        process.wait.side_effect = finish
        sessions.monitor(process, 'sample')
        self.assertEqual(sessions.state['phase'], 'ended')
        self.assertEqual(sessions.state['cue_status'], {
            'earlier': 'Checkpoint withheld', 'other': 'Skipped', 'last': 'Checkpoint withheld',
        })
        self.assertEqual(sessions.state['match_evidence']['earlier']['reason'], 'Incomplete phrase')
        self.assertEqual(sessions.state['match_evidence']['last']['confirmations'], 1)
        self.assertIn('session ended', sessions.state['match_evidence']['last']['reason'])
        self.assertEqual(sessions.state['fired'], [])

    def test_meter_stream_expires_stale_peaks_and_stops_at_session_end(self):
        sessions = operator_panel.Sessions({}, {})
        self.assertEqual(list(sessions.microphone_levels()), [])
        sessions.state['phase'] = 'listening'
        sessions.mic_sample = (monotonic(), -17)
        stream = sessions.microphone_levels()
        self.assertEqual(next(stream), -17)
        sessions.mic_sample = (monotonic() - 2, -4)
        self.assertIsNone(next(stream))
        sessions.state['phase'] = 'ending'
        with self.assertRaises(StopIteration):
            next(stream)

    def test_meter_lines_cannot_alter_transcripts_or_trigger_effects(self):
        sessions = operator_panel.Sessions({}, {})
        process = Mock(stdout=StringIO('[SESSION] Listening\n[MIC_LEVEL] -8\n[MIC_LEVEL] 20\n'
                                       '[MIC_LEVEL] -99\n[MIC_LEVEL] bad\n[TRIGGER] seed: {}\n'))
        process.wait.return_value = 0
        sessions.monitor(process, 'sample')
        self.assertEqual(sessions.mic_sample[1], -8)
        self.assertEqual(sessions.state['fired'], ['seed'])
        self.assertEqual(sessions.state['transcript'], '')
        self.assertEqual(list(sessions.microphone_levels()), [])

    def test_startup_keeps_valid_books_and_reports_invalid_manifest_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / 'dist'
            dist.mkdir()
            (dist / 'index.html').touch()
            text = 'we walked along the quiet lane'
            book = {
                'book_id': 'good', 'title': 'Valid Book', 'pages': [{'page': 1, 'text': text}],
                'checkpoints': [{'id': 'cue', 'book_id': 'good', 'checkpoint_position': 1,
                                 'checkpoint_text': text, 'effect': {}}],
            }
            valid = root / 'stories/good/readers/good/checkpoints.json'
            valid.parent.mkdir(parents=True)
            valid.write_text(json.dumps(book), encoding='utf-8-sig')
            self.assertEqual(TimelyEvidenceMatcher.from_file(valid).title, 'Valid Book')

            malformed = root / 'stories/sample/readers/demo/checkpoints.json'
            malformed.parent.mkdir(parents=True)
            malformed.write_text('{"title":', encoding='utf-8')
            invalid = root / 'stories/invalid/readers/invalid/checkpoints.json'
            invalid.parent.mkdir(parents=True)
            invalid.write_text(json.dumps({**book, 'pages': []}), encoding='utf-8')
            nonfinite = root / 'stories/nonfinite/readers/nonfinite/checkpoints.json'
            nonfinite.parent.mkdir(parents=True)
            book['checkpoints'][0]['effect']['brightness'] = float('nan')
            nonfinite.write_text(json.dumps(book), encoding='utf-8')

            with patch.object(operator_panel, 'DIST', dist), patch.object(operator_panel, 'STORIES', root / 'stories'), \
                    patch('sys.argv', ['operator_panel']), patch.object(operator_panel, 'ThreadingHTTPServer') as server, \
                    redirect_stdout(StringIO()), self.assertLogs(operator_panel.__name__, 'WARNING') as warnings:
                operator_panel.main()

            sessions = server.call_args.args[1].keywords['sessions']
            with patch.object(operator_panel, 'list_microphones', return_value=[]):
                catalog = sessions.catalog()
            self.assertEqual([item['id'] for item in catalog['passages']], ['good'])
            errors = {item['path']: item['error'] for item in catalog['book_errors']}
            self.assertIn('Expecting value', errors[str(malformed)])
            self.assertIn('non-empty', errors[str(invalid)])
            self.assertIn('Out of range float', errors[str(nonfinite)])
            for path in (malformed, invalid, nonfinite):
                self.assertTrue(any(str(path) in message for message in warnings.output))
            json.dumps(catalog, allow_nan=False)

    def test_preflight_uses_the_managed_mapmap_story_check(self):
        sessions = operator_panel.Sessions({}, {})
        sessions.cue = Mock(port=12346)
        sessions.mapmap_application = Mock()
        sessions.mapmap_application.check.return_value = {'state': 'error', 'detail': 'Story is unconfirmed.'}
        with patch.object(operator_panel, 'check_nemo', return_value={'state': 'ready'}), \
                patch.object(operator_panel, 'check_mapmap_listener') as listener:
            result = sessions.preflight()
        self.assertEqual(result['mapmap'], {'state': 'error', 'detail': 'Story is unconfirmed.'})
        sessions.mapmap_application.check.assert_called_once_with()
        listener.assert_not_called()
