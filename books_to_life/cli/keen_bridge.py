"""Replaceable browser recognizers sharing the panel client's microphone."""

from collections import deque
import json
from math import ceil
import os
from pathlib import Path
from threading import Condition, Thread
from time import monotonic
from uuid import uuid4


KEEN_SECONDS = 14 * 60
SDK_FILES = {
    'keenasr-web.js': 'text/javascript',
    'KeenASRCore.js': 'text/javascript',
    'KeenASRCore.ww.js': 'text/javascript',
    'KeenASRCore.aw.js': 'text/javascript',
    'KeenASRCore.wasm': 'application/wasm',
    'models/keenAK3m-nnet3chain-en-us.tgz': 'application/octet-stream',
}


def sdk_directory(root):
    configured = os.environ.get('KEENASR_SDK_DIR')
    if configured:
        return Path(configured).expanduser().resolve()
    installed = root / 'vendor/keenasr'
    if installed.is_dir():
        return installed
    return root / 'output/keen-corpus-21750e9/public/vendor/keenasr'


class KeenBridge:
    """The SDK lifetime spans client restarts. All state uses the session lock.

    No pipe or network writes run under the lock. A blocked reader must never
    stop the panel from responding to End or draining the client's stdout.
    """

    def __init__(self, passage, lock, sdk):
        self.changed = Condition(lock)
        self.id = uuid4().hex
        self.text = ' '.join(page['text'].strip() for page in passage['pages'])
        self.engine = 'starting'
        self.retryable = False
        self.reason = ''
        self.pasketti = 'starting'
        self.deadline = monotonic() + KEEN_SECONDS
        self.ready = self.connected = self.closed = False
        self.generation = 0
        self.frames = deque()
        self.events = None
        if not all((sdk / name).is_file() for name in SDK_FILES):
            self.engine = 'fallback'
            self.reason = 'KeenASR files are missing. Check KEENASR_SDK_DIR and the English model.'
            self.deadline = 0

    @property
    def active(self):
        return not self.closed and self.engine != 'fallback' and monotonic() < self.deadline

    @property
    def can_restart(self):
        return (not self.closed and self.events is not None
                and ((self.engine == 'keen' and self.active)
                     or (self.engine == 'fallback' and self.retryable)))

    def status(self):
        expired = not self.closed and self.engine != 'fallback' and not self.active
        return dict(id=self.id, engine='restarting' if expired else self.engine,
                    reason=self.reason, pasketti=self.pasketti, can_restart=self.can_restart,
                    remaining_s=max(0, ceil(self.deadline - monotonic())) if self.active else 0)

    def restart(self, ident):
        if ident != self.id or not self.can_restart:
            raise ValueError('KeenASR has changed or is already restarting. Check the current reading status.')
        self._rotate(manual=True)

    def _rotate(self, *, manual=False):
        # Only replace the browser. Replacing the queue would close the client's
        # stdin, which stops capture and ends the entire reading.
        self.id = uuid4().hex
        self.deadline = monotonic() + KEEN_SECONDS
        self.ready = self.connected = False
        self.retryable = False
        self.frames.clear()
        self.reason = ''
        if self.events is None:
            self.engine = 'starting'  # A manual jump/reset crossed the deadline.
        else:
            self.engine = 'restarting'
            self.events.clear()
            # The single writer orders this marker after any in-flight event
            # from the retired frame and before the replacement can post ready.
            event = {'type': 'cycle', 'deadline': self.deadline}
            if manual:
                event['manual'] = True
            self.events.append(event)
        self.changed.notify_all()

    def client_deadline(self):
        if self.closed or self.engine == 'fallback':
            return 0
        if monotonic() >= self.deadline:
            self._rotate()
        return self.deadline

    def attach(self, stream):
        self.events = deque()
        if self.ready and self.active:
            self.events.append({'type': 'ready'})
        Thread(target=self._write_events, args=(stream, self.events), daemon=True).start()

    def _write_events(self, stream, events):
        try:
            while True:
                with self.changed:
                    self.changed.wait_for(lambda: events is not self.events or events)
                    if events is not self.events:
                        return
                    event = events.popleft()
                stream.write(json.dumps(event) + '\n')
                stream.flush()
        except (ValueError, OSError):
            pass  # The client exited before receiving its final event.
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def detach(self, *, restart=False):
        self.events = None  # The writer closes stdin to stop just this client.
        self.retryable = False
        self.frames.clear()
        if restart:
            self.generation += 1
            self.pasketti = 'starting'
            self.ready = False  # Wait for the same frame to drain its previous page.
            if self.active:
                self.engine = 'starting'
        else:
            self.closed = True
        self.changed.notify_all()

    def update(self, state):
        if isinstance(state.get('pasketti'), str):
            self.pasketti = state['pasketti']
        if state.get('engine') == 'fallback':
            # A retired client state may cross a manual click on its way out.
            if self.engine == 'restarting' and state.get('deadline', self.deadline) != self.deadline:
                return
            self.retryable = state.get('can_restart') is True
        if self.closed or self.engine == 'fallback':
            return  # A page jump cannot restore a failed SDK.
        if state.get('engine') == 'restarting':
            if self.engine != 'restarting':
                self._rotate()
            return
        if state.get('engine') in ('starting', 'keen', 'fallback'):
            self.engine = state['engine']
            self.reason = str(state.get('reason', ''))
        if self.engine == 'fallback':
            self.frames.clear()
            self.changed.notify_all()

    def receive(self, body):
        kind = body.get('type')
        if kind not in ('ready', 'partial', 'heartbeat', 'failed'):
            raise ValueError('Invalid KeenASR event.')
        event = {'type': kind}
        for key in ('text', 'reason'):
            if key in body:
                if not isinstance(body[key], str):
                    raise ValueError('Invalid KeenASR message.')
                event[key] = body[key]
        if kind == 'partial' and 'text' not in event:
            raise ValueError('A KeenASR partial needs a transcript.')
        generation = body.get('generation', 0)
        if type(generation) is not int or generation < 0:
            raise ValueError('Invalid KeenASR page generation.')
        if generation != self.generation:
            return  # The browser was still finishing speech from a previous page.
        if kind == 'ready':
            self.ready = True
        if self.events is not None:
            if len(self.events) >= 32:
                self.events.clear()
                event = {'type': 'failed', 'reason': 'KeenASR transcript queue stalled.'}
            self.events.append(event)
        if event['type'] == 'failed':
            self.update({'engine': 'fallback', 'reason': event.get('reason', 'KeenASR stopped.')})
        self.changed.notify_all()

    def feed(self, encoded):
        if self.engine == 'restarting' or not (self.active and self.ready and self.connected):
            return
        if len(self.frames) >= 8:
            self.receive({'type': 'failed', 'generation': self.generation,
                          'reason': 'KeenASR browser audio fell behind.'})
            return
        self.frames.append(encoded)
        self.changed.notify_all()

    def disconnect(self, ident):
        if ident != self.id:
            return
        self.connected = False
        self.frames.clear()
        if self.active:
            # A reload must not silently create another SDK instance mid-book.
            self.receive({'type': 'failed', 'generation': self.generation,
                          'reason': 'KeenASR browser disconnected.'})

    def audio(self, ident):
        generation = -1
        while True:
            with self.changed:
                self.changed.wait_for(lambda: ident != self.id or self.frames
                                      or generation != self.generation or not self.active,
                                      timeout=1)
                if ident != self.id or not self.active:
                    return
                if generation != self.generation:
                    generation = self.generation
                    packet = f'event: reset\ndata: {generation}\n\n'
                elif self.frames:
                    packet = f'data: {self.frames.popleft()}\n\n'
                else:
                    packet = ': listening\n\n'
            yield packet.encode('ascii')
