"""Serve the Reading Pod operator panel and manage a single microphone session."""

import argparse
from datetime import datetime
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from os import fstat
from os.path import normcase, relpath
from pathlib import Path
import re
import subprocess
import sys
from threading import Condition, Event, Lock, RLock, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import websocket

from books_to_life.cli.keen_bridge import KeenBridge, SDK_FILES, sdk_directory
from books_to_life.runtime.mapmap_listener import check_mapmap_listener
from books_to_life.runtime.preflight_audio import audio_checks
from books_to_life.runtime.preflight_story import book_qr, read_passage, story_checks
from books_to_life.runtime.preflight_recognition import check_external, probe_nemo
from books_to_life.runtime.audio_runtime import microphone_choices
from books_to_life.runtime.mapmap_cues import DEFAULT_FADE_MS, MapMapCue
from books_to_life.runtime.mapmap_output import detect_output_size
from books_to_life.runtime.mapmap_scenes import wall_layout_for_editor
from books_to_life.runtime.mapmap_story import StoryProject
from books_to_life.runtime.mapmap_application import MapMapApplication
from books_to_life.runtime.recognition_server import RecognitionServer
from books_to_life.runtime.nemo_defaults import DEFAULT_RECOGNITION_MODEL, NEMO_MODELS, microphone_arguments


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / 'operator-panel/dist'
STORIES = ROOT / 'recordings/library/stories'
SCENES = ROOT / 'scenes'
DEFAULT_MAPMAP_TEMPLATE = ROOT / 'pod/mapmap/Reading Pod.mmp'
MODELS = {
    'parakeet-nemo': ('Parakeet NeMo', 9097, True),
    'nemotron': ('Nemotron · 160 ms', 9097, True),
    'base.en': ('Whisper Base (English)', 9090, True),
    'tiny.en': ('Whisper Tiny (English)', 9090, True),
    'medium.en': ('Whisper Medium (English)', 9090, True),
    'parakeet': ('Parakeet ONNX', 9091, False),
    'moonshine': ('Moonshine', 9091, False),
}
HINT_LEVELS = {'low': (0, 24), 'medium': (2, 64), 'high': (4, 96)}
FADE_OPTIONS_MS = (0, 250, DEFAULT_FADE_MS, 750, 1000)
TRIGGER = re.compile(r'^\[TRIGGER\] ([^:]+):')
TRANSCRIPT_PREFIX = '[PANEL_TRANSCRIPT] '
KEEN_PCM = '[KEEN_PCM] '
KEEN_STATE = '[KEEN_STATE] '
MICROPHONE_PREFIX = '[MICROPHONE] '
MIC_LEVEL = re.compile(r'^\[MIC_LEVEL\] (-?\d{1,2})$')
_microphone_lock = Lock()


def list_microphones():
    import pyaudio

    # Reinitialize PortAudio to see hot-plugged devices, one request at a time.
    with _microphone_lock:
        audio = pyaudio.PyAudio()
        try:
            return [{'id': mic.id, 'label': mic.label} for mic in microphone_choices(audio)]
        finally:
            audio.terminate()


def load_passages(*, book_errors=None):
    passages = {}
    for manifest in sorted(STORIES.glob('*/readers/*/checkpoints.json')):
        story, _, reader, _ = manifest.relative_to(STORIES).parts
        if reader != story and (story, reader) != ('sample', 'demo'):
            continue
        try:
            passage = read_passage(story, manifest)
        except (OSError, ValueError, TypeError, OverflowError, RecursionError) as error:
            logging.getLogger(__name__).warning('Skipping book manifest %s: %s', manifest, error)
            if book_errors is not None:
                book_errors.append({'path': str(manifest), 'error': str(error)})
            continue
        passages[story] = (manifest, passage)
    return passages


def page_checkpoint_index(passage, page):
    if type(page) is not int or not any(item['page'] == page for item in passage['pages']):
        raise ValueError('Choose a page in the selected book.')
    checkpoints = passage['checkpoints']
    return next((i for i, item in enumerate(checkpoints) if item['page'] >= page), len(checkpoints))


def cue_preview_url(passage, checkpoint):
    return '/cue-preview/' + quote(passage, safe='') + '/' + quote(str(checkpoint), safe='') + '.mp4'


def check_nemo(port, backend='parakeet-nemo', *, mode='original', test_audio=False):
    return probe_nemo(port, backend, str(uuid4()), mode=mode, test_audio=test_audio,
                      connect=websocket.create_connection)


class Sessions:
    def __init__(self, passages, ports, cue=None, *, assignment_file=None, assignment_defaults=None, scene_directory=SCENES,
                 story_directory=None, recognition_options=None, mapmap_launcher=None, book_errors=()):
        self.passages = passages
        self.book_errors = list(book_errors)
        self.preview_files = {}
        for passage, (manifest, data) in passages.items():
            for checkpoint in data['checkpoints']:
                preview = (checkpoint.get('effect') or {}).get('preview')
                if not isinstance(preview, str) or not preview:
                    continue
                try:
                    path = (manifest.parent / preview).resolve()
                    if path.suffix.lower() == '.mp4' and path.is_relative_to(manifest.parents[2]) and path.is_file():
                        self.preview_files[cue_preview_url(passage, checkpoint['id'])] = path
                except (OSError, ValueError, RuntimeError) as error:
                    logging.getLogger(__name__).warning('Skipping preview in %s: %s', manifest, error)
        self.ports = ports
        self.cue = cue
        self.assignment_file = assignment_file
        self.scene_directory = scene_directory if cue and cue.has_project_file else None
        self.assignments = {'sample': {'seed_found': cue.silver_seed}} if cue and cue.silver_seed else {}
        self.fade_ms = DEFAULT_FADE_MS
        settings_file = assignment_file if assignment_file and assignment_file.is_file() else assignment_defaults
        if settings_file is not None:
            stored = json.loads(settings_file.read_text(encoding='utf-8-sig'))
            assignments = stored
            if isinstance(stored, dict) and stored.get('version') == 1:
                assignments = stored.get('assignments')
                self.fade_ms = stored.get('fade_ms', DEFAULT_FADE_MS)
                if type(self.fade_ms) is not int or self.fade_ms not in FADE_OPTIONS_MS:
                    raise ValueError('Saved MapMap transition duration is invalid.')
            if not isinstance(assignments, dict) or any(
                not isinstance(checkpoints, dict) or any(value is not None and not isinstance(value, str)
                                                           for value in checkpoints.values())
                for checkpoints in assignments.values()
            ):
                raise ValueError('MapMap assignments must map passages and checkpoints to scene IDs or null.')
            self.assignments = assignments
        self.lock = RLock()
        self.level_changed = Condition(self.lock)
        self.mic_sample = None
        self.process = None
        self.scan_token = uuid4().hex
        self.scan_cancel = None
        self.book_codes = {book_qr(key): key for key in passages}
        self.keen = None
        self.keen_sdk = sdk_directory(ROOT)
        self.update_thread = None
        self.recognition = RecognitionServer(ROOT, ports.get(DEFAULT_RECOGNITION_MODEL, 9097),
                                             self.probe_recognition, **(recognition_options or {}))
        self.state = {'phase': 'idle', 'fired': [], 'message': '', 'settings': None,
                      'transcript': '', 'partial': [], 'scores': {}, 'cue_status': {}, 'match_evidence': {},
                      'reading_checkpoint': None, 'reading_page': None, 'start_page': None}
        self.story_project = StoryProject(story_directory, cue.project, cue.port) if story_directory else None
        self.mapmap_application = None
        if self.story_project:
            cue.story_project = self.story_project
            launcher = mapmap_launcher
            if launcher is None and cue.bridge is not None:
                launcher = Path(cue.bridge.__file__).resolve().parents[2] / 'Start-Reading-Pod-MapMap.ps1'
            self.mapmap_application = MapMapApplication(launcher, self.story_project, cue.port, check_mapmap_listener)
        self.story_passage = None
        if self.story_project and passages:
            saved = self.story_project.saved_passage()
            passage = saved if saved in passages else ('sample' if 'sample' in passages else next(iter(passages)))
            self.prepare_story(passage)

    @property
    def occupied(self):
        return self.process is not None or self.scan_cancel is not None

    def status(self):
        with self.lock:
            return {**self.state, 'fired': self.state['fired'][:], 'scores': self.state['scores'].copy(),
                    'scan_token': None if self.occupied else self.scan_token,
                    'keen': self.keen.status() if self.keen and not self.keen.closed else None,
                    # A readiness probe can block a reconnect to the single-client server.
                    'recognition': self.recognition.snapshot(refresh=not self.occupied),
                    'mapmap': self.mapmap_application.snapshot(refresh=self.scan_cancel is None) if self.mapmap_application else None,
                    'cue_status': self.state['cue_status'].copy(),
                    'match_evidence': self.state['match_evidence'].copy(),
                    'message': self.state['message'] or (self.cue.playback_error if self.cue else '') or ''}

    def microphone_levels(self):
        """Stream the latest peak only. Never hold the session lock during HTTP writes."""
        with self.lock:
            session = self.state
        previous = None
        while True:
            with self.level_changed:
                self.level_changed.wait_for(
                    lambda: self.mic_sample is not previous or session['phase'] != 'listening',
                    timeout=1,
                )
                if self.state is not session or session['phase'] != 'listening':
                    return
                previous = self.mic_sample
                level = previous[1] if previous and monotonic() - previous[0] < 1 else None
            yield level

    def probe_recognition(self):
        with self.lock:
            if (self.process is not None and self.process.poll() is None
                    and self.state['settings']['model'] == self.recognition.backend):
                return {'state': 'ready', 'detail': 'NeMo is serving the active reading session.'}
            return check_nemo(self.recognition.port, self.recognition.backend)

    def recognition_action(self, action, backend=None):
        if backend is not None and backend not in NEMO_MODELS:
            raise ValueError('Choose Parakeet NeMo or Nemotron.')
        if self.scan_cancel is not None or (action == 'start' and self.process is not None):
            raise ValueError('End the current experience before starting or switching recognition servers.')
        def finish_reading():
            self.end()
            process = self.process
            if process is not None:
                process.wait(timeout=75)

        if backend is None:
            return self.recognition.request(action, finish_reading if action == 'restart' else None)
        return self.recognition.request(action, finish_reading if action == 'restart' else None, backend=backend)

    def open_mapmap(self):
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before opening MapMap.')
            if not self.mapmap_application:
                raise ValueError('Start the panel with the Reading Pod master project and selected-story directory.')
            return self.mapmap_application.open()

    def mapmap_cues(self, passage):
        if not self.cue:
            return {}
        cues = self.cue.cues
        return {checkpoint: cues[cue_id] for checkpoint, cue_id in self.assignments.get(passage, {}).items()
                if cue_id in cues}

    def next_projection_video(self, passage, cues, after=None, *, start_index=0, played=()):
        checkpoints = self.passages[passage][1]['checkpoints']
        current = cues.get(after)
        if after is not None:
            start_index = next((i + 1 for i, item in enumerate(checkpoints) if str(item['id']) == after), 0)
        for checkpoint in checkpoints[start_index:]:
            ident = str(checkpoint['id'])
            if ident in played:
                continue
            cue = cues.get(ident)
            if cue and cue.hold_seconds is not None and cue != current:
                return cue
        return None

    def prepare_story(self, passage, listener=None):
        cues = self.mapmap_cues(passage)
        revision, layers = self.story_project.prepare(passage, cues)
        pid = listener.get('pid') if listener and listener['state'] == 'ready' else None
        self.cue.set_story_scope((revision, pid), cues, layers)
        if pid is not None:
            self.story_project.load(revision, pid)
        self.story_passage = passage
        return len({cue.source for cue in cues.values()}), pid is not None

    def select_story(self, body):
        passage = body.get('passage') if isinstance(body, dict) else None
        if not isinstance(passage, str) or passage not in self.passages:
            raise ValueError('Choose a listed story.')
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before switching stories.')
            if self.mapmap_application and self.mapmap_application.snapshot(refresh=False)['state'] == 'starting':
                raise ValueError('Wait for MapMap to finish opening before switching stories.')
            if not self.story_project:
                raise ValueError('Story switching is not configured for this panel.')
            count, ready = self.prepare_story(passage, check_mapmap_listener(self.cue.port))
        title = self.passages[passage][1]['title']
        detail = f'{title} loaded in MapMap' if ready else f'{title} prepared for the next MapMap launch'
        return {'message': f'{detail}. {count} projection scene{"s" if count != 1 else ""}.'}

    def assign_cue(self, body):
        if not isinstance(body, dict) or 'cue' not in body:
            raise ValueError('Choose a passage, checkpoint and MapMap scene.')
        passage, checkpoint, cue_id = (body.get(key) for key in ('passage', 'checkpoint', 'cue'))
        if not isinstance(passage, str) or passage not in self.passages or not isinstance(checkpoint, str):
            raise ValueError('Choose a listed passage and checkpoint.')
        if not any(str(item['id']) == checkpoint for item in self.passages[passage][1]['checkpoints']):
            raise ValueError('Choose a checkpoint in the selected passage.')
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before editing scene assignments.')
            if not self.cue or self.assignment_file is None:
                raise ValueError('The MapMap bridge is not configured for scene assignments.')
            if cue_id is not None and (not isinstance(cue_id, str) or cue_id not in self.cue.cues):
                raise ValueError('Choose a scene from the MapMap project.')
            assignments = {**self.assignments, passage: {**self.assignments.get(passage, {}), checkpoint: cue_id}}
            self.save_mapmap_settings(assignments, self.fade_ms)
            self.assignments = assignments
            if self.story_project and passage == self.story_passage:
                self.prepare_story(passage, check_mapmap_listener(self.cue.port))

    def set_transition(self, body):
        fade_ms = body.get('fade_ms') if isinstance(body, dict) else None
        if type(fade_ms) is not int or fade_ms not in FADE_OPTIONS_MS:
            raise ValueError('Choose a listed MapMap transition duration.')
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before editing the MapMap transition.')
            if not self.cue or self.assignment_file is None:
                raise ValueError('The MapMap bridge is not configured for transition settings.')
            self.save_mapmap_settings(self.assignments, fade_ms)
            self.fade_ms = fade_ms

    def update_scenes(self, action):
        with self.lock:
            purpose = 'importing scenes' if action == 'import' else 'applying the wall layout'
            if self.occupied:
                raise ValueError(f'End the active experience before {purpose}.')
            if self.scene_directory is None:
                raise ValueError(f'Start the panel with a saved MapMap project before {purpose}.')
            try:
                result = (self.cue.import_scenes(self.scene_directory) if action == 'import'
                          else self.cue.apply_wall_layout())
                if self.story_passage:
                    self.prepare_story(self.story_passage)
                return result
            except (KeyError, TypeError) as error:
                raise ValueError('The saved MapMap project has an invalid source or layer.') from error

    def save_mapmap_settings(self, assignments, fade_ms):
        payload = {'version': 1, 'assignments': assignments, 'fade_ms': fade_ms}
        self.assignment_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.assignment_file.with_suffix(f'.{uuid4().hex}.tmp')
        try:
            temp.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
            temp.replace(self.assignment_file)
        finally:
            temp.unlink(missing_ok=True)

    def catalog(self):
        try:
            microphones = list_microphones()
        except (ImportError, OSError):
            microphones = []
        passages = []
        for passage, (_, data) in self.passages.items():
            cues = self.mapmap_cues(passage)
            checkpoints = []
            for checkpoint in data['checkpoints']:
                ident = str(checkpoint['id'])
                cue = cues.get(ident)
                sound = (checkpoint.get('effect') or {}).get('sound')
                has_sound = isinstance(sound, str) and bool(sound)
                if cue:
                    playback = {'kind': 'mapmap', 'detail': cue.title, 'local_sound': has_sound and not cue.has_audio}
                elif has_sound:
                    playback = {'kind': 'local_sound', 'detail': Path(sound).stem.replace('_', ' ')}
                else:
                    playback = {'kind': 'tracking'}
                url = cue_preview_url(passage, ident)
                checkpoints.append({**checkpoint, 'playback': playback,
                                    'preview_url': url if url in self.preview_files else None,
                                    'mapmap_cue': self.assignments.get(passage, {}).get(ident)})
            passages.append({**data, 'checkpoints': checkpoints, 'book_qr': book_qr(passage)})
        return {
            'passages': passages,
            'book_errors': self.book_errors,
            'models': [
                {'id': key, 'label': name, 'port': self.ports.get(key, port), 'hints': hints, 'managed': key in NEMO_MODELS}
                for key, (name, port, hints) in MODELS.items()
            ],
            'default_model': DEFAULT_RECOGNITION_MODEL,
            'default_nemotron_mode': 'keen',
            'projection': self.cue is not None,
            'mapmap_project': self.cue.project.name if self.cue else None,
            'mapmap_story': self.story_passage,
            'mapmap_scene_directory': str(self.scene_directory) if self.scene_directory else None,
            'mapmap_cues': [{'id': ident, 'title': cue.title} for ident, cue in self.cue.cues.items()] if self.cue else [],
            'silver_seed_test': bool(self.cue and self.cue.silver_seed),
            'mapmap_transition': {'fade_ms': self.fade_ms, 'options_ms': FADE_OPTIONS_MS} if self.cue else None,
            'mapmap_layout': bool(self.cue and self.cue.output_layers),
            'microphones': microphones,
        }

    def preflight(self, backend=DEFAULT_RECOGNITION_MODEL, *, settings=None):
        # Polling uses the inexpensive readiness probe. Only a deliberate setup
        # check exercises the selected decoder with synthetic audio.
        if not isinstance(backend, str) or backend not in MODELS:
            raise ValueError('Choose a listed recognition model.')
        detailed = settings is not None
        if detailed and not isinstance(settings, dict):
            raise ValueError('Choose the setup to check.')
        settings = settings or {}
        mode = settings.get('nemotron_mode', 'keen') if backend == 'nemotron' else None
        if backend == 'nemotron' and mode not in ('keen', 'original', 'dual'):
            raise ValueError('Choose a listed recognition mode.')
        passage = settings.get('passage')
        if passage is not None and not isinstance(passage, str):
            raise ValueError('Choose a listed book.')
        port = self.ports.get(backend, MODELS[backend][1])
        began = monotonic()
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before checking setup.')
            server = self.recognition.snapshot(refresh=False)
            if backend not in NEMO_MODELS:
                nemo = check_external(port, MODELS[backend][0])
            elif server.get('busy') and server['state'] in ('starting', 'restarting'):
                nemo = dict(state='unknown', summary='Server is starting',
                            detail='Wait for the server to finish loading and check again.')
            elif detailed:
                nemo = check_nemo(port, backend, mode='dual' if mode in ('keen', 'dual') else 'original',
                                  test_audio=True)
            else:
                nemo = check_nemo(port, backend)
            if self.mapmap_application:
                mapmap = self.mapmap_application.check()
            elif self.cue:
                mapmap = check_mapmap_listener(self.cue.port)
            else:
                mapmap = {'state': 'unconfigured', 'detail': 'Start the panel with the MapMap bridge to test projection.'}
            if not detailed:
                return {'nemo': nemo, 'mapmap': mapmap}
            items = story_checks(self, passage, settings.get('start_page'))
            needs_projection = bool(self.mapmap_cues(passage)) if passage in self.passages else False
            configured_story = self.story_passage
            token = self.scan_token
        # Never hold the session lock during device enumeration or the WSL check.
        audio = audio_checks(settings.get('microphone', 'default'), keen=mode == 'keen',
                             sdk=self.keen_sdk, root=ROOT, save=settings.get('save') is True,
                             distro=self.recognition.distro, device_lock=_microphone_lock)
        label = 'Nemotron standby' if mode == 'keen' else MODELS[backend][0]
        recognition = dict(id='recognition', label=label, state=nemo['state'],
                           summary=nemo.get('summary') or 'Recognition server', detail=nemo['detail'])
        if nemo['state'] == 'ready' and mode == 'keen':
            recognition['detail'] += ' This recogniser covers each automatic KeenASR restart every 14 minutes.'
        if backend in NEMO_MODELS and backend != server.get('backend'):
            recognition.setdefault('notes', []).append('Start the selected model in the panel before reading.')
            recognition.update(state='error', summary='Different server selected')
        if nemo['state'] == 'error' and server.get('log') and backend in NEMO_MODELS:
            recognition.setdefault('notes', []).append('Server log · ' + server['log'])
        projection = dict(id='mapmap', label='MapMap OSC', state=mapmap['state'], detail=mapmap['detail'],
                          summary={'ready': 'Listener detected', 'error': 'Projection unavailable',
                                   'unknown': 'Listener unverified'}.get(mapmap['state'], 'No projection configured'))
        if mapmap['state'] == 'ready':
            if self.story_project and configured_story != passage:
                projection.update(state='warning', summary='Different book loaded')
                projection['detail'] += ' Select the intended book in the panel and check again.'
            elif self.story_project and self.mapmap_application:
                projection['summary'] = 'Listener and story confirmed' if self.mapmap_application.snapshot(
                    refresh=False).get('managed') else 'Listener detected'
            if mapmap.get('pid'):
                projection['notes'] = [f'MapMap process {mapmap["pid"]} · UDP {self.cue.port}']
        if not needs_projection and projection['state'] != 'ready':
            projection.update(state='unconfigured', summary='No assigned projection required')
        with self.lock:
            if token != self.scan_token or self.occupied:
                raise ValueError('The reading session changed during the check. Run Check setup again when idle.')
        return {'nemo': nemo, 'mapmap': mapmap, 'items': [recognition, *audio, projection, *items],
                'checked_at': datetime.now().astimezone().isoformat(timespec='seconds'),
                'elapsed_ms': round((monotonic() - began) * 1000)}

    def manual_cue(self, action, body):
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before testing projection.')
            if not self.cue:
                raise ValueError('The MapMap bridge is not configured.')
            if action == 'test' and not self.cue.silver_seed:
                raise ValueError('The Silver Seed scene is unavailable in this MapMap project.')
            selected = None
            if action == 'preview':
                ident = body.get('cue') if isinstance(body, dict) else None
                if not isinstance(ident, str) or ident not in self.cue.cues:
                    raise ValueError('Choose a scene from the MapMap project.')
                selected = self.cue.cues[ident]
            status = check_mapmap_listener(self.cue.port)
            if status['state'] == 'error':
                raise ValueError(status['detail'])
            if self.story_passage:
                self.prepare_story(self.story_passage, status)
                requested = selected or (self.cue.cues[self.cue.silver_seed] if action == 'test' else None)
                if requested and requested.source not in self.cue.story_cues:
                    raise ValueError('Choose a scene assigned to the selected story.')
            if selected is not None:
                self.cue.play(selected, self.fade_ms)
                return {'message': f'{selected.title} sent to MapMap.'}
            self.cue.reset()
            if action == 'test':
                self.cue.play(self.cue.cues[self.cue.silver_seed])
                return {'message': 'Silver Seed scene sent. Check the video and soundtrack at the pod.'}
            return {'message': 'Reset sent. Check that MapMap returns to the calibration grid.'}

    def apply_layout(self, body):
        if not isinstance(body, dict) or body.get('mode') not in ('auto', 'fit', 'original'):
            raise ValueError('Choose Fit output or Restore original.')
        size = None
        if body['mode'] == 'fit':
            size = (body.get('width'), body.get('height'))
            if any(type(value) is not int or not 240 <= value <= 8192 for value in size):
                raise ValueError('Enter output dimensions between 240 and 8192 pixels.')
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before adjusting the output layout.')
            if not self.cue:
                raise ValueError('The MapMap bridge is not configured.')
            status = check_mapmap_listener(self.cue.port)
            if status['state'] == 'error':
                raise ValueError(status['detail'])
            if body['mode'] == 'auto':
                size = detect_output_size(status.get('pid'))
                if size is None:
                    raise ValueError('Could not detect the MapMap output. Open it fullscreen or use Manual dimensions.')
            self.cue.set_output_layout(size, pid=status.get('pid'))
        action = 'applied and confirmed' if self.story_project else 'sent'
        return {'message': f'Fit {action} for {size[0]} × {size[1]}.' if size else f'Original output layout {action}.'}

    def wall_layout(self, action=None, body=None):
        with self.lock:
            if self.occupied:
                raise ValueError('End the active experience before editing the wall layout.')
            if self.scene_directory is None:
                raise ValueError('Start the panel with a saved MapMap project to edit its wall layout.')
            try:
                if action is None:
                    status = check_mapmap_listener(self.cue.port)
                    layout = self.cue.wall_layout(pid=status.get('pid'))
                    defaults = wall_layout_for_editor(DEFAULT_MAPMAP_TEMPLATE.read_bytes())
                    layout['default_corners'] = [wall['corners'] for wall in defaults['walls']]
                    layout['output_size'] = detect_output_size(status.get('pid'))
                    return layout
                if not isinstance(body, dict) or not isinstance(body.get('revision'), str):
                    raise ValueError('Open the wall editor to load the saved layout.')
                if action == 'preview':
                    status = check_mapmap_listener(self.cue.port)
                    if status['state'] == 'error':
                        raise ValueError(status['detail'])
                    return self.cue.preview_wall_layout(body['revision'], body.get('corners'), pid=status.get('pid'))
                status = check_mapmap_listener(self.cue.port)
                live = status['state'] == 'ready' and self.story_project is not None
                if live:
                    self.story_project.require_live_layout(status['pid'])
                saved = self.cue.save_wall_layout(body['revision'], body.get('corners'), live=live)
                saved['live_applied'] = False
                if live:
                    try:
                        self.story_project.apply_layout(self.cue.output_layers, status['pid'], saved['revision'])
                        saved['live_applied'] = True
                    except (OSError, ValueError) as error:
                        saved['apply_error'] = f'Layout saved to all scenes. Live update failed: {error}'
                elif self.story_passage:
                    self.prepare_story(self.story_passage)
                return saved
            except (KeyError, TypeError, IndexError) as error:
                raise ValueError('The saved MapMap project has an invalid wall layout.') from error

    def scan_book(self, body):
        """Reserve this idle period before doing any slow preflight or story work."""
        with self.lock:
            if self.occupied or self.state['phase'] not in ('idle', 'ended', 'error'):
                raise ValueError('Book scan ignored. A reading is already in progress.')
            if not isinstance(body, dict) or body.get('scan_token') != self.scan_token:
                raise ValueError('This book scan expired. Scan again when the panel is ready.')
            code = body.get('code')
            if not isinstance(code, str) or code not in self.book_codes:
                raise ValueError('Unknown book QR. Use a label for a book installed on this pod.')
            passage = self.book_codes[code]
            settings = dict(passage=passage, model='nemotron', nemotron_mode='keen',
                            microphone=body.get('microphone', 'default'), hints=body.get('hints', True),
                            strength=body.get('strength', 'medium'), save=body.get('save', False))
            self._validate_settings(settings)
            self.scan_token = uuid4().hex
            self.scan_cancel = cancel = Event()
            self.state = {'phase': 'preparing', 'fired': [], 'message': '', 'settings': settings,
                          'transcript': '', 'partial': [], 'scores': {}, 'cue_status': {}, 'match_evidence': {},
                          'reading_checkpoint': None, 'reading_page': None, 'start_page': None, 'microphone': None}
            self.update_thread = Thread(target=self._start_scanned_book, args=(settings, cancel), daemon=True)
            self.update_thread.start()

    def _start_scanned_book(self, settings, cancel):
        """Wait outside the session lock so End can cancel a cold start."""
        passage = settings['passage']
        deadline = monotonic() + 390
        warming = opening = False
        try:
            while not cancel.is_set():
                with self.lock:
                    if self.scan_cancel is not cancel:
                        return
                    if monotonic() >= deadline:
                        raise ValueError('Setup timed out. Check Preflight and scan again.')
                    asr = self.recognition.snapshot(refresh=False)
                    app = self.mapmap_application
                    projection = app.snapshot(refresh=False) if app else {}
                    if not asr['busy'] and not projection.get('busy'):
                        if self.recognition.backend != 'nemotron' or asr['state'] != 'ready':
                            if warming:
                                raise ValueError(asr.get('detail') or 'Nemotron did not start.')
                            self.recognition.request('start', backend='nemotron')
                            warming = True
                        elif self.mapmap_cues(passage) and check_mapmap_listener(self.cue.port)['state'] != 'ready':
                            if opening or not app or not self.story_project:
                                raise ValueError(projection.get('detail') or 'Open MapMap and scan again.')
                            # The launcher must open the scanned story, not the previous one.
                            self.prepare_story(passage)
                            app.open()
                            opening = True
                        else:
                            self.start(settings, scan=cancel)
                            return
                cancel.wait(.2)
        except Exception as error:
            with self.lock:
                if self.scan_cancel is cancel:
                    self.scan_cancel = None
                    self.state.update(phase='error', message=f'Could not start the scanned book. {error}')

    def _validate_settings(self, settings):
        if not isinstance(settings, dict):
            raise ValueError('Choose a passage and model.')
        passage, model, level = (settings.get(field) for field in ('passage', 'model', 'strength'))
        if not all(isinstance(value, str) for value in (passage, model, level)):
            raise ValueError('Choose a passage, model, and hint strength.')
        if passage not in self.passages or model not in MODELS or level not in HINT_LEVELS:
            raise ValueError('Choose a listed passage, model, and hint strength.')
        nemotron_mode = settings.get('nemotron_mode', 'dual')
        if model == 'nemotron' and nemotron_mode not in ('keen', 'dual', 'original'):
            raise ValueError('Choose a listed Nemotron mode.')
        hints = settings.get('hints')
        save = settings.get('save')
        microphone = settings.get('microphone', 'default')
        if not isinstance(microphone, str) or not re.fullmatch(r'default|[0-9]{1,6}|mic-[0-9a-f]{16}', microphone):
            raise ValueError('Choose a listed microphone.')
        if type(hints) is not bool or type(save) is not bool:
            raise ValueError('Choose whether to enable hints and save the recording.')
        return passage, model, level, nemotron_mode, hints, save, microphone

    def start(self, settings, *, played=(), resume_keen=None, scan=None):
        passage, model, level, nemotron_mode, hints, save, microphone = self._validate_settings(settings)

        manifest, passage_data = self.passages[passage]
        checkpoints = passage_data['checkpoints']
        start_page = settings.get('start_page')
        index = page_checkpoint_index(passage_data, start_page) if start_page is not None else 0
        skipped = {str(cp['id']): 'Skipped' for cp in checkpoints[:index] if str(cp['id']) not in played}
        _, default_port, supports_hints = MODELS[model]
        hints = hints and supports_hints
        # A page jump can restart the client within the same clock tick.
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        folder = ROOT / 'output/operator-sessions' / f'{stamp}-{uuid4().hex[:12]}'
        command = [
            sys.executable, '-X', 'utf8', '-u', '-m', 'books_to_life.cli.run_client',
            '--model', model, '--server', '127.0.0.1',
            '--port', str(self.ports.get(model, default_port)),
            '--checkpoints', str(manifest), '--matching_mode', 'split',
            '--connection_timeout', '20', '--stop-on-stdin-close', '--live-transcript',
            '--sound_volume', '1.0',
            '--transcript_file', str(folder / 'transcript.srt'),
        ]
        command += microphone_arguments(model)
        if model == 'nemotron':
            command += ['--nemotron-mode', 'dual' if nemotron_mode == 'keen' else nemotron_mode]
        if start_page is not None:
            command += ['--start-page', str(start_page)]
        if microphone != 'default':
            command += ['--input_device', microphone]
        if save:
            command += ['--save_output_recording', '--output_file', str(folder / 'recording.wav')]
        else:
            command += ['--no-save-output-recording']
        if hints:
            lookahead, words = HINT_LEVELS[level]
            command += ['--book_context_lookahead', str(lookahead), '--book_context_words', str(words)]
        else:
            command += ['--no_book_context']
        with self.lock:
            if self.process is not None or self.scan_cancel is not scan:
                raise ValueError('End the current session before starting another.')
            if self.mapmap_application and self.mapmap_application.snapshot(refresh=False)['state'] == 'starting':
                raise ValueError('Wait for MapMap to finish opening before starting the experience.')
            if model in NEMO_MODELS and self.recognition.snapshot(refresh=False)['busy']:
                raise ValueError('Wait for the recognition server to finish starting or checking readiness.')
            if model in NEMO_MODELS and self.recognition.backend != model:
                raise ValueError('Start the selected recognition model under Preflight first.')
            ready = True
            if self.story_project:
                _, ready = self.prepare_story(passage, check_mapmap_listener(self.cue.port))
            projection_cues = self.mapmap_cues(passage)
            if scan is not None and projection_cues and not ready:
                raise ValueError('MapMap disconnected while loading the book. Check Preflight and scan again.')
            # A fresh client has a fresh sound player. Keep already played
            # effects silent even when the operator goes back several pages.
            muted = set(played)
            if ready:
                muted.update(key for key, cue in projection_cues.items() if cue.has_audio)
            for checkpoint in sorted(muted):
                command.append(f'--mute-checkpoint-sound={checkpoint}')
            if self.cue:
                self.cue.reset()
                if self.story_project and ready:
                    self.cue.preload(self.next_projection_video(passage, projection_cues,
                                                                start_index=index, played=played))
            keen = None
            if model == 'nemotron' and nemotron_mode == 'keen':
                keen = resume_keen or KeenBridge(passage_data, self.lock, self.keen_sdk)
                command += ['--keen-full-e', '--keen-deadline', str(keen.client_deadline())]
            self.process = subprocess.Popen(
                command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
            )
            self.scan_cancel = None
            self.scan_token = uuid4().hex
            self.keen = keen
            if keen:
                keen.attach(self.process.stdin)
            self.mic_sample = None
            self.state = {
                'phase': 'starting', 'fired': list(played), 'message': '', 'transcript': '', 'microphone': None,
                'partial': [], 'scores': {}, 'cue_status': skipped, 'match_evidence': {},
                'reading_checkpoint': str(checkpoints[index]['id']) if index < len(checkpoints) else None,
                'reading_page': start_page or next((p['page'] for p in passage_data.get('pages', [])), None),
                'start_page': start_page,
                'settings': {'passage': passage, 'model': model, 'strength': level,
                             'hints': hints, 'save': save, 'microphone': microphone},
            }
            if model == 'nemotron':
                self.state['settings']['nemotron_mode'] = nemotron_mode
            self.update_thread = Thread(target=self.monitor, args=(self.process, passage), daemon=True)
            self.update_thread.start()

    def end(self):
        with self.lock:
            if self.scan_cancel is not None:
                self.scan_cancel.set()
                self.scan_cancel = None
                self.state.update(phase='ended', message='')
                return
            if self.process and self.state['phase'] != 'ending':
                self.stop_capture('ending')

    def restart_keen(self, body):
        with self.lock:
            if self.process is None or self.state['phase'] != 'listening' or not self.keen:
                raise ValueError('Restart KeenASR is available during a KeenASR Full E reading.')
            if not isinstance(body, dict) or not isinstance(body.get('id'), str):
                raise ValueError('Choose the active KeenASR session.')
            self.keen.restart(body['id'])

    def reset(self):
        with self.lock:
            if self.process is None or self.state['phase'] not in ('starting', 'listening'):
                raise ValueError('Start an experience before resetting it.')
            self.stop_capture('resetting')

    def jump(self, body):
        with self.lock:
            if self.process is None or self.state['phase'] != 'listening':
                raise ValueError('Wait for the experience to be listening before jumping.')
            passage = self.state['settings']['passage']
            if not isinstance(body, dict) or body.get('passage') != passage:
                raise ValueError('Choose a page in the active book.')
            page = body.get('page')
            page_checkpoint_index(self.passages[passage][1], page)
            # Reconnect only the client. This drops pending words, stale audio
            # and the previous decoder context before seeding the new hints.
            self.state['start_page'] = page
            self.stop_capture('jumping')

    def stop_capture(self, phase):
        self.state['phase'] = phase
        self.level_changed.notify_all()
        if self.keen:
            self.keen.detach(restart=phase in ('jumping', 'resetting'))
        else:
            self.process.stdin.close()
        if self.cue:
            self.cue.reset()

    def monitor(self, process, passage):
        failure = ''
        mapmap_cues = self.mapmap_cues(passage)
        with process.stdout:
            for raw in process.stdout:
                line = raw.rstrip()
                if line.startswith((KEEN_PCM, KEEN_STATE)):
                    with self.lock:
                        if self.keen and self.state['phase'] in ('starting', 'listening'):
                            if line.startswith(KEEN_PCM):
                                self.keen.feed(line[len(KEEN_PCM):])
                            else:
                                self.keen.update(json.loads(line[len(KEEN_STATE):]))
                    continue
                if match := MIC_LEVEL.fullmatch(line):
                    level = int(match[1])
                    with self.level_changed:
                        if self.state['phase'] == 'listening' and -60 <= level <= 0:
                            self.mic_sample = (monotonic(), level)
                            self.level_changed.notify_all()
                    continue
                if raw.startswith(TRANSCRIPT_PREFIX):
                    update = json.loads(raw[len(TRANSCRIPT_PREFIX):])
                    with self.lock:
                        if self.state['phase'] in ('resetting', 'jumping'):
                            continue
                        self.state['transcript'] = update['text']
                        self.state['partial'] = update['partial']
                        if 'reading_checkpoint' in update:
                            self.state['reading_checkpoint'] = update['reading_checkpoint']
                        if 'reading_page' in update:
                            self.state['reading_page'] = update['reading_page']
                        checkpoint = update['checkpoint']
                        terminal = (checkpoint in self.state['fired'] or
                                    self.state['cue_status'].get(checkpoint) in ('Skipped', 'Checkpoint withheld'))
                        if checkpoint is not None and (not terminal or update.get('triggered')):
                            if update.get('score') is not None:
                                self.state['scores'][checkpoint] = update['score']
                            if update.get('evidence'):
                                self.state['match_evidence'][checkpoint] = update['evidence']
                            if update.get('triggered'):
                                self.state['cue_status'].pop(checkpoint, None)
                        for ident in update.get('skipped', ()):
                            if ident not in self.state['fired']:
                                self.state['cue_status'][ident] = 'Skipped'
                        for ident in update.get('suppressed', ()):
                            if ident not in self.state['fired']:
                                self.state['cue_status'][ident] = 'Checkpoint withheld'
                        pending = update.get('pending')
                        if (pending and pending not in self.state['fired']
                                and not (pending == checkpoint and update.get('triggered'))):
                            self.state['cue_status'].setdefault(pending, 'Checking ending')
                    continue
                if line.startswith('[STARTUP]') or re.match(r'^(?:\w+Error:|run_client\.py: error:)', line):
                    failure = line[:300]
                with self.lock:
                    if self.state['phase'] in ('ending', 'resetting', 'jumping'):
                        continue
                    if raw.startswith(MICROPHONE_PREFIX):
                        self.state['microphone'] = raw[len(MICROPHONE_PREFIX):].strip()
                    if line == '[SESSION] Listening':
                        self.state['phase'] = 'listening'
                    trigger = TRIGGER.match(line)
                    if trigger and trigger[1] not in self.state['fired']:
                        self.state['fired'].append(trigger[1])
                        self.state['cue_status'].pop(trigger[1], None)
                        if trigger[1] in mapmap_cues:
                            try:
                                next_cue = self.next_projection_video(passage, mapmap_cues, after=trigger[1],
                                                                      played=self.state['fired'])
                                self.cue.play(mapmap_cues[trigger[1]], self.fade_ms, next_cue=next_cue)
                            except OSError as error:
                                self.state['message'] = f'MapMap scene failed. {error}'
        code = process.wait()
        with self.lock:
            if not self.keen:
                process.stdin.close()
            self.process = None
            if self.state['phase'] in ('resetting', 'jumping'):
                try:
                    if self.state['phase'] == 'jumping':
                        self.start({**self.state['settings'], 'start_page': self.state['start_page']},
                                   played=self.state['fired'], resume_keen=self.keen)
                    else:
                        self.start(self.state['settings'], resume_keen=self.keen)
                except (OSError, ValueError) as error:
                    if self.keen:
                        self.keen.detach()
                    self.state.update(phase='error', message=f'Could not restart the experience. {error}')
                return
            if self.keen:
                self.keen.detach()
            # A final transcript can revise the text, but a closed session
            # cannot supply any more evidence for a pending cue.
            for ident, status in self.state['cue_status'].items():
                if status == 'Checking ending':
                    self.state['cue_status'][ident] = 'Checkpoint withheld'
                    evidence = self.state['match_evidence'].setdefault(ident, {})
                    if not evidence.get('reason'):
                        evidence['reason'] = 'The session ended before the cue was confirmed.'
            if self.cue:
                try:
                    self.cue.reset()
                except OSError as error:
                    self.state['message'] = f'MapMap reset failed. {error}'
            self.state['phase'] = 'error' if code else 'ended'
            self.level_changed.notify_all()
            if code and not self.state['message']:
                self.state['message'] = failure or f'Speech client exited with code {code}. Check the selected recognition server.'


class PanelHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, sessions, **kwargs):
        self.sessions = sessions
        super().__init__(*args, directory=str(DIST), **kwargs)

    def send_json(self, data, status=200):
        payload = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        try:
            self.end_headers()
            self.wfile.write(payload)
        except ConnectionError:
            # End or handover can unmount the frame during its last request.
            self.close_connection = True

    def local_host(self):
        port = self.server.server_port
        return self.headers.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}')

    def end_headers(self):
        # The WebAssembly decoder shares audio with its workers. This requires
        # isolation on the top-level document as well as its child frame.
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Embedder-Policy', 'require-corp')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        super().end_headers()

    def keen_data(self, route):
        ident = parse_qs(route.query).get('id', [None])[0]
        audio = route.path == '/api/keen/audio'
        with self.sessions.lock:
            bridge = self.sessions.keen
            if not bridge or not bridge.active or bridge.id != ident or bridge.connected:
                bridge = None
            elif audio:
                bridge.connected = True
            else:
                book = {'text': bridge.text, 'generation': bridge.generation}
        if bridge is None:
            self.send_json({'error': 'Inactive or unavailable KeenASR session.'}, 409)
        elif not audio:
            self.send_json(book)
        else:
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                for packet in bridge.audio(ident):
                    self.wfile.write(packet)
            except ConnectionError:
                pass
            finally:
                with self.sessions.lock:
                    bridge.disconnect(ident)

    def send_head(self):
        if not self.local_host():
            self.send_error(403)
            return None
        route = urlsplit(self.path).path
        if route.startswith('/keen-sdk/'):
            name = route.removeprefix('/keen-sdk/')
            mime = SDK_FILES.get(name)
            path = self.sessions.keen_sdk / name if mime else None
        elif route.startswith('/cue-preview/'):
            mime = 'video/mp4'
            path = self.sessions.preview_files.get(self.path)
        elif route in ('/keen/index.html', '/keen/reader.js'):
            mime = 'text/html; charset=utf-8' if route.endswith('.html') else 'text/javascript'
            path = DIST / route[1:]
        else:
            return super().send_head()
        try:
            stream = path.open('rb') if path else None
        except OSError:
            stream = None
        if stream is None:
            self.send_error(404)
            return None
        self.send_response(200)
        self.send_header('Content-Type', mime)
        if route.endswith('.tgz'):
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Content-Length', str(fstat(stream.fileno()).st_size))
        self.end_headers()
        return stream

    def do_GET(self):
        if not self.local_host():
            self.send_error(403)
        elif self.path == '/api/catalog':
            self.send_json(self.sessions.catalog())
        elif self.path == '/api/microphones':
            try:
                microphones = list_microphones()
            except (ImportError, OSError):
                self.send_json({'error': 'Could not check connected microphones.'}, 503)
            else:
                self.send_json({'microphones': microphones})
        elif self.path == '/api/session':
            self.send_json(self.sessions.status())
        elif urlsplit(self.path).path in ('/api/keen/book', '/api/keen/audio'):
            self.keen_data(urlsplit(self.path))
        elif self.path == '/api/microphone-level':
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                for level in self.sessions.microphone_levels():
                    self.wfile.write(f'data: {json.dumps(level)}\n\n'.encode('ascii'))
            except ConnectionError:
                pass  # Browser closed the meter or left the reading view.
        elif self.path == '/api/mapmap/wall-layout':
            try:
                self.send_json(self.sessions.wall_layout())
            except (ValueError, OSError) as error:
                self.send_json({'error': str(error)}, 400)
        elif (self.path == '/' or self.path.startswith(('/assets/', '/cue-preview/', '/keen-sdk/'))
              or urlsplit(self.path).path in ('/keen/index.html', '/keen/reader.js')):
            super().do_GET()
        else:
            self.send_error(404)

    def do_POST(self):
        origin = self.headers.get('Origin')
        if not self.local_host() or origin not in (None, f'http://{self.headers.get("Host")}'):
            self.send_error(403)
            return
        if self.headers.get_content_type() != 'application/json':
            self.send_error(415)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= (65536 if self.path == '/api/keen/event' else 4096):
                raise ValueError('Invalid request length.')
            body = json.loads(self.rfile.read(length))
            if self.path == '/api/keen/event':
                with self.sessions.lock:
                    bridge = self.sessions.keen
                    active = (bridge and bridge.active and isinstance(body, dict) and body.get('id') == bridge.id)
                    if active:
                        bridge.receive(body)
                if active:
                    self.send_json({'ok': True})
                else:
                    self.send_json({'error': 'Inactive KeenASR session.'}, 409)
                return
            result = None
            if self.path == '/api/session/scan':
                self.sessions.scan_book(body)
            elif self.path == '/api/session/start':
                self.sessions.start(body)
            elif self.path == '/api/session/end':
                self.sessions.end()
            elif self.path == '/api/session/reset':
                self.sessions.reset()
            elif self.path == '/api/session/jump':
                self.sessions.jump(body)
            elif self.path == '/api/keen/restart':
                self.sessions.restart_keen(body)
            elif self.path in ('/api/recognition/start', '/api/recognition/restart'):
                result = self.sessions.recognition_action(self.path.rsplit('/', 1)[1], body.get('model'))
            elif self.path == '/api/mapmap/open':
                result = self.sessions.open_mapmap()
            elif self.path == '/api/preflight':
                if not isinstance(body, dict):
                    raise ValueError('Choose the setup to check.')
                result = self.sessions.preflight(body.get('model', DEFAULT_RECOGNITION_MODEL),
                                                 settings=body if 'passage' in body else None)
            elif self.path == '/api/mapmap/assignment':
                self.sessions.assign_cue(body)
                result = self.sessions.catalog()
            elif self.path == '/api/mapmap/story':
                result = self.sessions.select_story(body)
            elif self.path == '/api/mapmap/transition':
                self.sessions.set_transition(body)
                result = self.sessions.catalog()
            elif self.path in ('/api/mapmap/scenes/import', '/api/mapmap/scenes/apply-layout'):
                update = self.sessions.update_scenes(self.path.rsplit('/', 1)[1])
                result = {'catalog': self.sessions.catalog(), **update}
            elif self.path == '/api/mapmap/layout':
                result = self.sessions.apply_layout(body)
            elif self.path in ('/api/mapmap/wall-layout/preview', '/api/mapmap/wall-layout/save'):
                result = self.sessions.wall_layout(self.path.rsplit('/', 1)[1], body)
            elif self.path in ('/api/mapmap/test', '/api/mapmap/reset', '/api/mapmap/preview'):
                result = self.sessions.manual_cue(self.path.rsplit('/', 1)[1], body)
            else:
                self.send_error(404)
                return
        except (ValueError, OSError) as error:
            self.send_json({'error': str(error)}, 400)
            return
        self.send_json(self.sessions.status() if result is None else result)

    def log_message(self, format, *args):
        # Polling is frequent and the session status is already shown in the panel.
        pass


def initialize_mapmap_project(template, project):
    if project.is_file():
        return
    data = json.loads(template.read_text(encoding='utf-8-sig'))
    for source in data['sources']:
        if source.get('uri'):
            media = (template.parent / source['uri']).resolve(strict=True)
            source['uri'] = Path(relpath(media, project.parent)).as_posix()
    project.parent.mkdir(parents=True, exist_ok=True)
    try:
        with project.open('x', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
    except FileExistsError:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--open-browser', action='store_true')
    parser.add_argument('--whisper-port', type=int, default=9090)
    parser.add_argument('--nemo-port', type=int, default=9097)
    parser.add_argument('--nemo-distro', default='Ubuntu', help='WSL distribution used by the NeMo server controls.')
    parser.add_argument('--nemo-python',
                        help='Installed Python executable inside the NeMo WSL environment.')
    parser.add_argument('--nemo-model', type=Path, help='Windows path to the cached NeMo model.')
    parser.add_argument('--nemotron-model', type=Path, help='Windows path to the cached Nemotron checkpoint.')
    parser.add_argument('--native-port', type=int, default=9091)
    parser.add_argument('--mapmap-bridge', type=Path, help='Path to the handoff play_cue.py.')
    parser.add_argument('--mapmap-project', type=Path, help='Saved MapMap project. Defaults to the bridge’s spoken-cue project.')
    parser.add_argument('--mapmap-template', type=Path, help='Template for initializing a new local MapMap project.')
    parser.add_argument('--mapmap-story-dir', type=Path, help='Directory for the generated selected-story MapMap project.')
    parser.add_argument('--mapmap-launcher', type=Path, help='Path to Start-Reading-Pod-MapMap.ps1, inferred from the bridge by default.')
    parser.add_argument('--mapmap-default-assignments', type=Path, help='Initial cue assignments for a new local project.')
    parser.add_argument('--osc-port', type=int, default=12345)
    args = parser.parse_args()
    if not (DIST / 'index.html').is_file():
        parser.error('Build the React panel first. See operator-panel/README.md.')
    if args.mapmap_bridge and not args.mapmap_bridge.is_file():
        parser.error('--mapmap-bridge must point to the handoff play_cue.py file.')
    if args.mapmap_template and not args.mapmap_project:
        parser.error('--mapmap-template requires --mapmap-project.')
    if args.mapmap_story_dir and not args.mapmap_project:
        parser.error('--mapmap-story-dir requires --mapmap-project.')
    if args.mapmap_story_dir and not (args.mapmap_bridge or args.mapmap_launcher):
        parser.error('--mapmap-story-dir requires a MapMap launcher or handoff bridge.')
    ports = {model: {9090: args.whisper_port, 9091: args.native_port, 9097: args.nemo_port}[port]
             for model, (_, port, _) in MODELS.items()}
    try:
        if args.mapmap_template:
            initialize_mapmap_project(args.mapmap_template.resolve(), args.mapmap_project.resolve())
        cue = (MapMapCue(args.mapmap_bridge, args.osc_port, args.mapmap_project)
               if args.mapmap_bridge or args.mapmap_project else None)
        assignment_file = None
        if cue:
            project_key = sha256(normcase(str(cue.project)).encode()).hexdigest()[:24]
            assignment_file = ROOT / 'output/operator-mapmap' / f'{project_key}.json'
        story_directory = args.mapmap_story_dir.resolve() if args.mapmap_story_dir else None
        book_errors = []
        sessions = Sessions(load_passages(book_errors=book_errors), ports, cue,
                            assignment_file=assignment_file, story_directory=story_directory,
                            assignment_defaults=args.mapmap_default_assignments,
                            mapmap_launcher=args.mapmap_launcher, book_errors=book_errors,
                            recognition_options={'distro': args.nemo_distro, 'python': args.nemo_python,
                                                 'model': args.nemo_model, 'nemotron_model': args.nemotron_model})
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
        parser.error(f'Could not load operator panel configuration. {error}')
    with ThreadingHTTPServer(('127.0.0.1', args.port), partial(PanelHandler, sessions=sessions)) as server:
        url = f'http://127.0.0.1:{server.server_port}'
        print(f'Reading Pod panel available at {url}', flush=True)
        if args.open_browser:
            import webbrowser

            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            sessions.end()
            if sessions.update_thread:
                sessions.update_thread.join()


if __name__ == '__main__':
    main()
