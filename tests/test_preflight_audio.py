"""Setup checks must not start model inference, open devices or record a sample."""
from io import BytesIO
from pathlib import Path
import subprocess
from tarfile import TarInfo
import tarfile
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import Mock, patch

from books_to_life.cli.keen_bridge import SDK_FILES
from books_to_life.runtime import preflight_audio as checks
from books_to_life.runtime.audio_runtime import Microphone
from books_to_life.runtime.sound_player import RATE


class AudioCheckTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sdk = self.root / 'sdk'
        self.portaudio = Mock(paInt16=8)
        self.audio = self.portaudio.PyAudio.return_value
        self.enterContext(patch.dict('sys.modules', pyaudio=self.portaudio))
        self.audio.get_default_input_device_info.return_value = dict(index=3, name='Desk microphone', hostApi=1)
        self.audio.get_default_output_device_info.return_value = dict(index=4, name='Speakers', hostApi=1)
        self.audio.get_host_api_info_by_index.return_value = dict(name='MME')
        self.audio.get_device_count.return_value = 0
        self.audio.is_format_supported.return_value = True
        self.guard = Lock()
        self.worker = self.enterContext(patch.object(checks, '_worker_result',
                                                    return_value={'gpu': 'Test GPU', 'missing': []}))
        self.enterContext(patch.object(checks, 'find_spec', return_value=Mock(origin=str(self.root / 'init.py'))))
        folder = self.root / 'assets'
        folder.mkdir()
        for name in ('silero_encoder_v5.onnx', 'silero_decoder_v5.onnx'):
            (folder / name).write_bytes(b'test')

    def run_checks(self, mic='default', keen=False):
        items = checks.audio_checks(mic, keen=keen, sdk=self.sdk, root=self.root, save=False, device_lock=self.guard)
        self.audio.open.assert_not_called()
        self.assertFalse(self.guard.locked())
        return {row['id']: row for row in items}

    def test_default_devices_and_read_only_destination(self):
        def supported(rate, **kwargs):
            self.assertTrue(self.guard.locked())
            return True
        self.audio.is_format_supported.side_effect = supported
        items = self.run_checks()
        self.assertEqual(set(items), {'microphone', 'sound_output', 'storage'})
        self.assertIn('Desk microphone', items['microphone']['detail'])
        self.assertIn('Speakers', items['sound_output']['detail'])
        self.audio.is_format_supported.assert_any_call(16000, input_device=3, input_channels=1, input_format=8)
        self.audio.is_format_supported.assert_any_call(RATE, output_device=4, output_channels=2, output_format=8)
        self.audio.terminate.assert_called_once()
        self.assertFalse((self.root / 'output').exists())
        self.worker.assert_not_called()

    def test_grouped_input_uses_same_fallbacks_as_recording(self):
        mic = Microphone('mic-0000000000000001', 'Wireless Mic Rx', [
            dict(index=7, hostApi=1), dict(index=19, hostApi=1)])
        self.audio.is_format_supported.side_effect = [ValueError('Unsupported'), True, True]
        with patch('books_to_life.runtime.audio_runtime._selected_microphone', return_value=mic) as resolve:
            items = self.run_checks(mic.id)
        resolve.assert_called_once_with(self.audio, mic.id)
        self.assertEqual(items['microphone']['state'], 'ready')
        self.assertIn('Wireless Mic Rx', items['microphone']['detail'])
        self.assertIn('input 19', items['microphone']['detail'])

    def test_disconnected_and_unsupported_input_independent_of_output(self):
        items = self.run_checks('mic-0000000000000001')
        self.assertEqual(items['microphone']['state'], 'error')
        self.assertEqual(items['sound_output']['state'], 'ready')
        self.audio.is_format_supported.side_effect = ValueError('Unsupported')
        items = self.run_checks()
        self.assertEqual(items['microphone']['state'], 'error')
        self.assertEqual(items['sound_output']['state'], 'warning')

    def test_missing_driver_does_not_suppress_other_checks(self):
        self.portaudio.PyAudio.side_effect = OSError('No PortAudio')
        items = self.run_checks(keen=True)
        self.assertEqual(items['microphone']['state'], 'error')
        self.assertEqual(items['sound_output']['state'], 'unknown')
        self.assertEqual(items['keen_assets']['state'], 'warning')
        self.assertEqual(items['pasketti']['state'], 'ready')

    def test_storage_warning_is_specific_to_audio_recording(self):
        with patch.object(checks.shutil, 'disk_usage', return_value=Mock(free=10_000_000)):
            self.assertEqual(checks._storage(self.root, False)['state'], 'ready')
            self.assertEqual(checks._storage(self.root, True)['state'], 'warning')
        with patch.object(checks.os, 'access', return_value=False):
            self.assertEqual(checks._storage(self.root, False)['state'], 'error')

    def test_sdk_file_headers_and_invalid_archive(self):
        for name in SDK_FILES:
            path = self.sdk / name
            path.parent.mkdir(exist_ok=True, parents=True)
            if name.endswith('.tgz'):
                with tarfile.open(path, 'w:gz') as archive:
                    info = TarInfo('stub')
                    info.size = 4
                    archive.addfile(info, BytesIO(b'test'))
            else:
                path.write_bytes(b'\0asm\x01\0\0\0' if name.endswith('.wasm') else b'/*installed*/')
        self.assertEqual(self.run_checks(keen=True)['keen_assets']['state'], 'ready')
        (self.sdk / 'KeenASRCore.wasm').write_bytes(b'invalid')
        next(self.sdk.rglob('*.tgz')).write_bytes(b'truncated')
        row = self.run_checks(keen=True)['keen_assets']
        self.assertEqual(row['state'], 'warning')
        self.assertEqual(len(row['notes']), 2)

    def test_helper_cache_gpu_and_timeout_failures(self):
        self.worker.return_value = dict(missing=['model.safetensors'], gpu=None)
        row = self.run_checks(keen=True)['pasketti']
        self.assertEqual(row['state'], 'warning')
        self.assertIn('model.safetensors', row['notes'][0])
        self.assertIn('CUDA', row['notes'][0])
        self.worker.side_effect = subprocess.TimeoutExpired('probe', 12)
        self.assertEqual(self.run_checks(keen=True)['pasketti']['state'], 'unknown')
        self.worker.side_effect = OSError('Access denied')
        self.assertEqual(self.run_checks(keen=True)['pasketti']['state'], 'warning')

    def test_missing_pause_detector_reported_before_wsl_probe(self):
        with patch.object(checks, 'find_spec', return_value=None):
            row = self.run_checks(keen=True)['pasketti']
        self.assertEqual(row['state'], 'warning')
        self.assertIn('faster-whisper', row['notes'][0])
        self.worker.assert_not_called()

    def test_worker_reports_incomplete_cache_or_hidden_gpu_without_opening_devices(self):
        cache = self.root / '.cache/pod-pasketti/phonetic/test'
        cache.mkdir(parents=True)
        (cache / 'config.json').write_text('truncated', encoding='utf-8')
        with patch.object(Path, 'home', return_value=self.root), \
                patch.dict(checks.os.environ, CUDA_VISIBLE_DEVICES='-1'), \
                patch('ctypes.CDLL') as cuda:
            probe = checks._worker_probe('test')
        cuda.assert_not_called()
        self.assertIsNone(probe['gpu'])
        self.assertIn('model.safetensors', probe['missing'])
        self.assertIn('config.json', probe['missing'])
        self.assertIn('CUDA build of PyTorch', probe['missing'])
