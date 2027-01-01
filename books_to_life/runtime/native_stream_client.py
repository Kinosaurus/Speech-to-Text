"""Use WhisperLive's audio transport with native streaming model snapshots."""
import json
import math
import threading
import time

from websocket import WebSocketConnectionClosedException, WebSocketTimeoutException
from whisper_live import utils
from books_to_life.context.book_context_client import BookContextConnection, BookTranscriptionClient
from books_to_life.matching.opening_activity import OpeningClock
from books_to_life.runtime.nemo_parakeet import hint_phrases


def _snapshot(segments):
    """Validate one cumulative native transcript before it reaches the tracker."""
    if not isinstance(segments, list) or len(segments) != 1 or not isinstance(segments[0], dict):
        raise ValueError('Expected one Nemotron snapshot per decoder.')
    part = segments[0]
    end = part.get('end')
    if (not isinstance(part.get('text'), str) or type(part.get('completed')) is not bool
            or type(part.get('start')) not in (float, int) or part['start'] != 0
            or type(end) not in (float, int) or not math.isfinite(end) or end < 0):
        raise ValueError('Invalid Nemotron snapshot.')
    return part


class NativeConnection(BookContextConnection):
    def __init__(self, *args, nemotron_mode=None, short_hotwords=None, short_opening=False, **kwargs):
        if nemotron_mode not in (None, 'dual', 'original'):
            raise ValueError('Unknown Nemotron mode.')
        if short_hotwords is not None and nemotron_mode != 'dual':
            raise ValueError('Short hints require dual Nemotron.')
        if type(short_opening) is not bool or (short_opening and nemotron_mode != 'dual'):
            raise ValueError('Short opening checks require dual Nemotron and a boolean flag.')
        hint_phrases(short_hotwords)
        self.nemotron_mode = nemotron_mode
        self.short_hotwords = short_hotwords
        self.short_opening = short_opening
        self._opening_clock = OpeningClock() if short_opening else None
        self._last_pair = ('', '')
        self._last_end = 0
        self._final_received = False
        self.finished = threading.Event()
        super().__init__(*args, **kwargs)

    def on_open(self, ws):
        if not self.nemotron_mode:
            return super().on_open(ws)
        if self.model != 'nemotron':
            self._reject(ws, 'A Nemotron mode requires the Nemotron model.')
            return
        options = dict(uid=self.uid, language=self.language, task=self.task, model=self.model,
                       enable_translation=self.enable_translation, hotwords=self.hotwords,
                       nemotron_mode=self.nemotron_mode)
        if self.nemotron_mode == 'dual':
            options['short_hotwords'] = self.short_hotwords
        if self.short_opening:
            options['short_opening'] = True
        ws.send(json.dumps(options))

    def _reject(self, ws, message):
        self.recording = False
        self.on_error(ws, message)
        self.finished.set()
        if ws is not None:
            ws.close()

    def _check_ready(self, data):
        if data.get('short_opening', False) is not self.short_opening:
            raise ValueError('Nemotron did not confirm the requested short opening setting. '
                             'Restart the recognition server with the updated code.')
        short = data.get('short_boost')
        dual = self.nemotron_mode == 'dual'
        if (self.recording or data.get('backend') != 'nemotron' or data.get('chunk_ms') != 160
                or data.get('nemotron_mode') != self.nemotron_mode or data.get('boost') != 1.3
                or (dual and (type(short) not in (float, int) or short != 1.0))
                or (not dual and 'short_boost' in data)):
            raise ValueError(f'The recognition server did not confirm Nemotron {self.nemotron_mode} '
                             'at 160 ms with the requested boosts. Restart it with the updated code.')

    def _check_opening(self, full, pair, changed):
        clock = self._opening_clock
        if full['completed'] or clock is None or not clock.active:
            if 'opening_activity' in full or (not full['completed'] and not changed):
                raise ValueError('Unexpected short opening update.')
            return
        samples = round(full['end'] * 16000)
        if not changed and (clock.next_sample != samples or samples / 16000 != full['end']):
            raise ValueError('Unexpected short opening check time.')
        clock.observe(pair, samples)
        if not clock.active:
            if 'opening_activity' in full:
                raise ValueError('Short opening activity continued past five words.')
            return
        activity = full.get('opening_activity')
        if (not isinstance(activity, dict) or set(activity) != {'recent', 'quiet'}
                or any(type(v) is not bool for v in activity.values())):
            raise ValueError('Invalid short opening activity.')

    def _check_snapshot(self, data):
        if not self.recording or self._final_received:
            raise ValueError('Unexpected Nemotron transcript outside the active stream.')
        full = _snapshot(data.get('segments'))
        if full['end'] < self._last_end:
            raise ValueError('Nemotron audio time moved backwards.')
        if self.nemotron_mode == 'dual':
            short = _snapshot(data.get('short_segments'))
            flags = data.get('nemo_changed')
            pair = full['text'], short['text']
            if (full['end'] != short['end'] or full['completed'] != short['completed']
                    or not isinstance(flags, list) or any(type(flag) is not bool for flag in flags)
                    or flags != [a != b for a, b in zip(pair, self._last_pair)]
                    or 'opening_activity' in short):
                raise ValueError('Nemotron dual snapshots are out of sync.')
            self._check_opening(full, pair, any(flags))
            self._last_pair = pair
        elif 'short_segments' in data or 'nemo_changed' in data or 'opening_activity' in full:
            raise ValueError('Unexpected dual transcript in original mode.')
        self._last_end = full['end']
        self._final_received = full['completed']

    def on_message(self, ws, message):
        if not self.nemotron_mode:
            data = json.loads(message)
            if data.get('uid') == self.uid and data.get('message') == 'STREAM_DONE':
                self.finished.set()
                return
            return super().on_message(ws, message)
        if self.server_error:
            return
        try:
            value = json.loads(message)
            if not isinstance(value, dict) or 'uid' not in value:
                raise ValueError('Invalid recognition server message.')
            if value['uid'] != self.uid:
                return
            if value.get('status') == 'ERROR':
                raise ValueError(str(value.get('message', 'Nemotron rejected the session.')))
            if any(key in value for key in ('segments', 'short_segments', 'nemo_changed')):
                if any(key in value for key in ('message', 'type', 'status')):
                    raise ValueError('Unexpected control fields in Nemotron transcript.')
                self._check_snapshot(value)
            elif value.get('message') == 'SERVER_READY':
                self._check_ready(value)
            elif value.get('message') == 'STREAM_DONE':
                if not self._final_received:
                    raise ValueError('Nemotron stopped before sending the final transcript.')
                self.finished.set()
                return
            elif (value.get('type') not in ('book_context_capabilities', 'book_context_ack')
                  and value.get('status') not in ('WARNING', 'WAIT') and value.get('message') != 'DISCONNECT'):
                raise ValueError('Unexpected Nemotron server message.')
        except (ValueError, TypeError, OverflowError) as error:
            self._reject(ws, str(error))
            return
        if self.nemotron_mode == 'dual' and 'segments' in value and callable(self.transcription_callback):
            # Keep the primary snapshot for SRT. Dispatch one callback even
            # when only the short decoder changed, or when EOF changed neither.
            segments = value['segments']
            part = segments[0]
            self.transcript = list(segments)
            self.last_segment = None if part['completed'] else part
            self.last_received_segment = part['text']
            self.last_response_received = time.time()
            try:
                self.transcription_callback(part['text'].strip(), segments,
                                            short_segments=value['short_segments'], nemo_changed=value['nemo_changed'])
            except Exception as error:
                # A partial tracker update cannot safely be applied a second time.
                self._reject(ws, f'Nemotron dual transcript processing failed. {error}')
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
        if not getattr(self, 'server_error', False):
            super().send_packet_to_server(self.END_OF_AUDIO.encode('utf-8'))
            if not self.finished.wait(timeout):
                raise TimeoutError(f'Recognition did not finish within {timeout} seconds. '
                                   'The transcript may be incomplete.')
        if getattr(self, 'server_error', False):
            raise ConnectionError(getattr(self, 'error_message', 'Recognition failed before the final transcript.'))

    def send_packet_to_server(self, message):
        if message == self.END_OF_AUDIO.encode('utf-8') and self.finished.is_set():
            return
        super().send_packet_to_server(message)

    def write_srt_file(self, output_path='output.srt'):
        utils.create_srt_file(self.transcript, output_path)


class NativeTranscriptionClient(BookTranscriptionClient):
    connection_type = NativeConnection

    def record_panel(self, stopping, *, on_pcm=None):
        """Stop between complete packets and bound live recognition I/O."""
        socket = self.client.client_socket.sock
        try:
            if socket is None:
                raise ConnectionError('Recognition disconnected before microphone capture started.')
            # An interrupt cannot wake a blocking socket.send on Windows.
            socket.settimeout(3)
            while self.client.recording and not stopping.is_set():
                data = self.stream.read(self.chunk, exception_on_overflow=False)
                if on_pcm is not None:
                    on_pcm(data)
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
