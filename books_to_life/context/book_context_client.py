"""WhisperLive audio client with negotiated live book-hint updates."""

import json
import threading

from whisper_live.client import Client, TranscriptionTeeClient

from books_to_life.context.book_context import CONTEXT_PROTOCOL_VERSION, MAX_CONTEXT_CHARS
from books_to_life.runtime.audio_runtime import prepare_stream_audio, wait_for_server


_UNSET = object()


class BookContextConnection(Client):
    def __init__(self, *args, **kwargs):
        self.book_context_supported = False
        self._context_revision = 0
        self._sent_revision = 0
        self._pending_context = None
        self._context_lock = threading.RLock()
        self._warned_legacy_server = False
        super().__init__(*args, **kwargs)

    def on_message(self, ws, message):
        data = json.loads(message)
        if data.get("uid") == self.uid:
            if data.get("type") == "book_context_capabilities":
                self.book_context_supported = data.get("version") == CONTEXT_PROTOCOL_VERSION
                if self.book_context_supported:
                    print("[BOOK_CONTEXT] Server supports live hint updates.")
                    self._send_pending_context()
                return
            if data.get("type") == "book_context_ack":
                print(f"[BOOK_CONTEXT] Server queued hint revision {data['revision']} for the next inference.")
                return
        super().on_message(ws, message)

    def queue_book_context(self, hints, *, short_hotwords=_UNSET):
        # Omission preserves the older protocol. Explicit null clears the
        # second graph in the same revision as the primary vocabulary.
        fields = {"initial_prompt": hints.initial_prompt, "hotwords": hints.hotwords}
        if short_hotwords is not _UNSET:
            fields["short_hotwords"] = short_hotwords
        if any(value is not None and (not isinstance(value, str) or len(value) > MAX_CONTEXT_CHARS)
               for value in fields.values()):
            print("[BOOK_CONTEXT] Explicit hints exceed the live-update limit; retaining startup hints.")
            return
        with self._context_lock:
            self._context_revision += 1
            self._pending_context = {
                "type": "book_context", "revision": self._context_revision, **fields,
            }
        if not self.book_context_supported:
            if self.recording and not self._warned_legacy_server:
                print("[BOOK_CONTEXT] Live updates unavailable; startup hints remain active. "
                      "Restart/rebuild the updated server to enable moving book context.")
                self._warned_legacy_server = True
            return
        self._send_pending_context()

    def _send_pending_context(self):
        with self._context_lock:
            if not self._pending_context or self._sent_revision == self._context_revision:
                return
            message = self._pending_context
            self.client_socket.send(json.dumps(message, ensure_ascii=False))
            self._sent_revision = message["revision"]


class BookTranscriptionClient(TranscriptionTeeClient):
    """Reuse upstream streaming with managed recording paths and our connection."""

    def __call__(self, audio=None, rtsp_url=None, hls_url=None, save_file=None):
        if audio is None:
            return super().__call__(audio=audio, rtsp_url=rtsp_url, hls_url=hls_url, save_file=save_file)
        if rtsp_url is not None or hls_url is not None:
            raise ValueError('Choose one audio source.')
        wait_for_server(self)
        # Keep the same paced player and packet transport; only prepare paths
        # here instead of WhisperLive's root-level *_resampled.wav helper.
        return self.play_file(prepare_stream_audio(audio))

    connection_type = None

    def __init__(self, *args, **kwargs):
        audio_options = {
            key: kwargs.pop(key, default)
            for key, default in (("save_output_recording", False),
                                 ("output_recording_filename", "./output_recording.wav"),
                                 ("mute_audio_playback", False))
        }
        if (audio_options["save_output_recording"]
                and not audio_options["output_recording_filename"].endswith(".wav")):
            raise ValueError("output_recording_filename must end with .wav")
        transcript_path = kwargs.pop("output_transcription_path", "./output.srt")
        if not transcript_path.endswith(".srt"):
            raise ValueError("output_transcription_path must end with .srt")
        kwargs["srt_file_path"] = transcript_path
        self.client = (self.connection_type or BookContextConnection)(*args, **kwargs)
        super().__init__([self.client], **audio_options)
