"""Use WhisperLive's audio transport with native streaming model snapshots."""
import json
import threading

from websocket import WebSocketConnectionClosedException, WebSocketTimeoutException
from whisper_live import utils
from books_to_life.context.book_context_client import BookContextConnection, BookTranscriptionClient


class NativeConnection(BookContextConnection):
    def __init__(self, *args, **kwargs):
        self.finished = threading.Event()
        super().__init__(*args, **kwargs)

    def on_message(self, ws, message):
        value = json.loads(message)
        if value.get('uid') == self.uid and value.get('message') == 'STREAM_DONE':
            self.finished.set()
            return
        super().on_message(ws, message)

    def process_segments(self, segments, translated=False):
        if not segments:
            return
        # Native output is a revised full snapshot, not appended Whisper segments.
        self.transcript = list(segments)
        self.last_segment = None
        super().process_segments(segments, translated)

    def wait_before_disconnect(self, timeout=60):
        # The upstream file player calls this BEFORE sending END_OF_AUDIO.
        # Finalization must happen before it writes the transcript and closes.
        super().send_packet_to_server(self.END_OF_AUDIO.encode('utf-8'))
        if not self.finished.wait(timeout):
            raise TimeoutError(f'Recognition did not finish within {timeout} seconds. '
                               'The transcript may be incomplete.')

    def send_packet_to_server(self, message):
        if message == self.END_OF_AUDIO.encode('utf-8') and self.finished.is_set():
            return
        super().send_packet_to_server(message)

    def write_srt_file(self, output_path='output.srt'):
        utils.create_srt_file(self.transcript, output_path)


class NativeTranscriptionClient(BookTranscriptionClient):
    connection_type = NativeConnection

    def record_panel(self, stopping):
        """Stop between complete packets and bound live recognition I/O."""
        socket = self.client.client_socket.sock
        try:
            if socket is None:
                raise ConnectionError('Recognition disconnected before microphone capture started.')
            # An interrupt cannot wake a blocking socket.send on Windows.
            socket.settimeout(3)
            while self.client.recording and not stopping.is_set():
                data = self.stream.read(self.chunk, exception_on_overflow=False)
                self.multicast_packet(self.bytes_to_float_array(data).tobytes())
            if not self.client.recording:
                raise ConnectionError('Recognition disconnected during microphone capture.')
            self.client.wait_before_disconnect(timeout=5)
        except WebSocketTimeoutException as error:
            socket.abort()
            raise TimeoutError('Recognition stopped accepting microphone audio. '
                               'The transcript may be incomplete.') from error
        except WebSocketConnectionClosedException as error:
            raise ConnectionError('Recognition disconnected during microphone capture.') from error
        except TimeoutError:
            socket.abort()
            raise
        finally:
            # The panel saves PCM via save_microphone_audio, with no chunk files.
            # Close the microphone and preserve the last available transcript once.
            super().finalize_recording(0)

    def finalize_recording(self, n_audio_file):
        try:
            self.client.wait_before_disconnect()
        finally:
            super().finalize_recording(n_audio_file)
