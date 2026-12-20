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
