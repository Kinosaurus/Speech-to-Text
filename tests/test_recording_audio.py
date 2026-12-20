from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from books_to_life.runtime import audio_runtime
from books_to_life.context.book_context_client import BookTranscriptionClient

ROOT = Path(__file__).resolve().parents[1]


def wav(path, rate=16000):
    with wave.open(str(path), 'wb') as out:
        out.setparams((1,2,rate,0,'NONE','not compressed'))
        out.writeframes(b'\0\0' * rate)


class RecordingAudioTests(unittest.TestCase):
    def test_peak_meter_handles_silence_and_both_pcm_extremes(self):
        for value, expected in [(0, -60), (1, -60), (3277, -20), (-16384, -6), (32767, 0), (-32768, 0)]:
            with self.subTest(value=value):
                self.assertEqual(audio_runtime.microphone_peak_dbfs(struct.pack('<hhh', 0, value, 0)), expected)

    def test_meter_does_not_change_pcm_or_wait_for_slow_display(self):
        with TemporaryDirectory(dir=ROOT) as directory:
            for save in (False, True):
                destination = Path(directory) / 'mic.wav'
                block = struct.pack('<h', -16384) * 1280
                read = Mock(return_value=block)
                client = SimpleNamespace(stream=SimpleNamespace(read=read), channels=1, rate=16000)
                started, resume = Event(), Event()
                peaks = []

                def report(peak):
                    peaks.append(peak)
                    started.set()
                    resume.wait(2)

                with audio_runtime.save_microphone_audio(client, destination if save else None, report_level=report):
                    try:
                        self.assertIs(client.stream.read(1280), block)
                        self.assertTrue(started.wait(2))
                        for _ in range(10):
                            self.assertIs(client.stream.read(1280), block)
                        self.assertEqual(peaks, [-6])
                    finally:
                        resume.set()
                self.assertIs(client.stream.read, read)
                self.assertEqual(destination.exists(), save)
                if save:
                    with wave.open(str(destination)) as recording:
                        self.assertEqual(recording.readframes(1280 * 12), block * 11)

    def test_ready_pcm_reuses_original_audio_bytes(self):
        with TemporaryDirectory(dir=ROOT) as directory:
            source=Path(directory)/'input.wav';wav(source)
            before=source.read_bytes()
            self.assertEqual(audio_runtime.prepare_stream_audio(source),str(source.resolve()))
            self.assertEqual(source.read_bytes(),before)
            self.assertEqual(list(Path(directory).iterdir()),[source])

    def test_conversion_preserves_duration_and_uses_managed_cache(self):
        with TemporaryDirectory(dir=ROOT) as directory:
            source=Path(directory)/'input.wav';wav(source,8000)
            with patch.object(audio_runtime,'__file__',str(Path(directory)/'books_to_life/runtime/audio_runtime.py')):
                target=Path(audio_runtime.prepare_stream_audio(source))
                self.assertEqual(target.parent,Path(directory)/'recordings/library/.cache')
                with wave.open(str(target)) as data:
                    self.assertEqual((data.getframerate(),data.getnchannels(),data.getsampwidth()),(16000,1,2))
                    self.assertEqual(data.getnframes(),16000)
                self.assertEqual(audio_runtime.prepare_stream_audio(source),str(target))
            self.assertFalse((Path(directory)/'input_resampled.wav').exists())

    def test_managed_client_keeps_the_existing_paced_player(self):
        with TemporaryDirectory(dir=ROOT) as directory:
            source=Path(directory)/'input.wav';wav(source)
            client=object.__new__(BookTranscriptionClient)
            client.clients=[SimpleNamespace(recording=True)]
            client.play_file=Mock()
            client(str(source))
            client.play_file.assert_called_once_with(str(source.resolve()))


if __name__=='__main__':unittest.main()
