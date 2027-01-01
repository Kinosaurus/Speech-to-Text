import json
from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from books_to_life.cli import operator_panel as panel
from books_to_life.runtime.preflight_recognition import probe_nemo


class AudioProbeTests(TestCase):
    def replies(self):
        completed = [dict(start=0, end=.64, text='', completed=True)]
        return [
            dict(message='SERVER_READY', backend='nemotron', chunk_ms=160,
                 boost=1.3, short_boost=1., nemotron_mode='dual', short_opening=True),
            dict(type='book_context_capabilities', version=1),
            dict(segments=completed, short_segments=completed),
            dict(message='STREAM_DONE'),
        ]

    def probe(self, responses):
        client = Mock()
        client.recv.side_effect = [json.dumps({'uid': 'fixture', **response}) for response in responses]
        result = probe_nemo(9097, 'nemotron', 'fixture', mode='dual',
                            test_audio=True, connect=Mock(return_value=client))
        client.close.assert_called_once()
        return client, result

    def test_explicit_check_exercises_both_decoders_and_closes_the_stream(self):
        client, result = self.probe(self.replies())
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(json.loads(client.send.call_args.args[0])['nemotron_mode'], 'dual')
        self.assertEqual([call.args[0] for call in client.send_binary.call_args_list],
                         [bytes(10240 * 4), b'END_OF_AUDIO'])
        self.assertIn('640 ms', result['detail'])

    def test_rejects_incompatible_or_incomplete_dual_session(self):
        for index, update in ((0, {'short_boost': 1.3}), (0, {'short_opening': False}),
                              (2, {'short_segments': []}), (2, {'uid': 'another-session'}),
                              (2, {'status': 'ERROR', 'message': 'CUDA error'})):
            with self.subTest(update=update):
                responses = self.replies()
                responses[index].update(update)
                _, result = self.probe(responses)
                self.assertEqual(result['state'], 'error')

    def test_refused_and_timeout_have_different_messages(self):
        for error, expected in [(ConnectionRefusedError(), 'offline'), (TimeoutError(), 'Timed out')]:
            result = probe_nemo(9097, 'nemotron', 'fixture', connect=Mock(side_effect=error))
            self.assertIn(expected, result['summary'])


class PreflightTests(TestCase):
    def setUp(self):
        self.sessions = panel.Sessions({'sample': (Path('sample.json'), {'checkpoints': []})}, {})
        self.settings = dict(passage='sample', microphone='mic-0123456789abcdef', save=True,
                             start_page=11, nemotron_mode='keen')
        self.nemo = self.enterContext(patch.object(panel, 'check_nemo', return_value={
            'state': 'ready', 'detail': 'Verified', 'summary': 'Dual'}))
        self.story = self.enterContext(patch.object(panel, 'story_checks', return_value=[]))
        self.audio = self.enterContext(patch.object(panel, 'audio_checks', return_value=[]))

    def test_checks_selected_settings_and_keeps_live_cache_separate(self):
        data = self.sessions.preflight('nemotron', settings=self.settings)
        self.nemo.assert_called_once_with(9097, 'nemotron', mode='dual', test_audio=True)
        self.audio.assert_called_once_with(self.settings['microphone'], keen=True, sdk=self.sessions.keen_sdk,
                                           root=panel.ROOT, save=True, distro=self.sessions.recognition.distro,
                                           device_lock=panel._microphone_lock)
        self.story.assert_called_once_with(self.sessions, 'sample', 11)
        self.assertIn('checked_at', data)
        self.assertIn('standby', data['items'][0]['label'])
        self.assertEqual(data['items'][0]['state'], 'ready')
        self.assertEqual(data['items'][-1]['state'], 'unconfigured')
        self.assertEqual(self.sessions.recognition.state['state'], 'unknown')

    def test_original_avoids_keen_and_uses_single_decoder(self):
        self.sessions.preflight(settings={**self.settings, 'nemotron_mode': 'original'})
        self.assertFalse(self.audio.call_args.kwargs['keen'])
        self.nemo.assert_called_once_with(9097, 'nemotron', mode='original', test_audio=True)

    def test_whisper_does_not_check_nemotron(self):
        with patch.object(panel, 'check_external', return_value=dict(state='unknown', detail='Unverified')) as external:
            data = self.sessions.preflight('base.en', settings=self.settings)
        self.nemo.assert_not_called()
        external.assert_called_once_with(9090, 'Whisper Base (English)')
        self.assertFalse(self.audio.call_args.kwargs['keen'])
        self.assertEqual(data['items'][0]['state'], 'unknown')

    def test_preparing_or_reading_never_uses_the_server(self):
        self.sessions.scan_cancel = Event()
        with self.assertRaises(ValueError):
            self.sessions.preflight(settings=self.settings)
        self.sessions.scan_cancel = None
        self.sessions.process = Mock()
        with self.assertRaises(ValueError):
            self.sessions.preflight(settings=self.settings)
        self.nemo.assert_not_called()
        self.audio.assert_not_called()

    def test_discard_if_session_changed_during_offline_file_checks(self):
        def changed(*args, **kwargs):
            self.sessions.scan_token = 'new'
            return []
        self.audio.side_effect = changed
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.sessions.preflight(settings=self.settings)
