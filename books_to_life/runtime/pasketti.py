"""Live pause confirmations alongside dual Nemotron, using one shared mic."""
import json
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
from time import monotonic

from books_to_life.runtime.pasketti_checks import CONTEXT
from books_to_life.runtime.pasketti_match import PauseMatcher
from books_to_life.runtime.pasketti_vad import PACKET, RATE, SpeechClock, SpeechStream


def _open_worker():
    script = Path(__file__).with_name('pasketti_worker.py')
    if sys.platform == 'win32':
        cmd = ['wsl.exe', '-d', 'Ubuntu', '--exec', 'bash', '-c',
               'exec ~/.venvs/pod-pasketti-test/bin/python -IBu pasketti_worker.py']
    else:
        python = Path.home() / '.venvs/pod-pasketti-test/bin/python'
        cmd = [str(python) if python.is_file() else sys.executable, '-IBu', script.name]
    return subprocess.Popen(cmd, cwd=script.parent, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _read(worker):
    detail = ''
    for line in worker.stdout:
        text = line.decode('utf8', errors='replace').replace('\x00', '').strip()
        if text.startswith('PASKETTI '):
            return text[len('PASKETTI '):]
        if text:
            detail = text[-180:]
    raise RuntimeError(detail or 'The Pasketti worker stopped.')


class PaskettiHelper:
    """Never run VAD, GPU inference, or pipe operations in a mic callback.

    The scheduler continues with live audio while the model loads. Windows
    that predate readiness are skipped, never replayed on a later page.
    The primary recognizer keeps working if this optional helper is offline.
    """

    def __init__(self, cues, on_hit, on_status):
        self._cues = list(cues)
        self._on_hit = on_hit
        self._on_status = on_status
        self._events = queue.Queue(maxsize=128)
        self._windows = queue.Queue(maxsize=1)
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._worker = None
        self._deadline = None
        self._threads = []

    def start(self):
        if self._threads or self._stopped.is_set():
            return
        self._deadline = monotonic() + 120
        self._on_status('starting')
        for fn in (self._schedule, self._decode):
            thread = threading.Thread(target=self._run, args=(fn,), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _run(self, fn):
        try:
            fn()
        except Exception as error:
            if not self._stopped.is_set():
                self._stopped.set()
                self._on_status(f'unavailable: {error}')
                self._terminate()

    def _post(self, *event):
        if self._stopped.is_set():
            return
        try:
            self._events.put_nowait(event)
        except queue.Full:
            self._stopped.set()
            self._on_status('unavailable: pause processor fell behind')

    def feed(self, pcm, end_sample):
        self._post('pcm', bytes(pcm), end_sample)

    def observe(self, sample, full, short, progress):
        self._post('text', sample, full, short, progress)

    def advance(self, index):
        self._post('advance', index)

    def _schedule(self):
        clock, vad = SpeechClock(), SpeechStream()
        matcher = PauseMatcher(self._cues)
        tick = 0
        pending = bytearray()
        tail = bytearray()
        while not self._stopped.is_set():
            deadline = self._deadline
            if deadline is not None and monotonic() > deadline:
                raise TimeoutError('Pasketti GPU did not respond')
            try:
                kind, *args = self._events.get(timeout=.2)
            except queue.Empty:
                continue
            hit = None
            if kind == 'pcm':
                pcm, end = args
                pending.extend(pcm)
                if len(pending) != 2 * (end - tick):
                    raise ValueError('Discontinuous Pasketti audio')
                while len(pending) >= 2 * PACKET:
                    block = pending[:2 * PACKET]
                    del pending[:2 * PACKET]
                    tick += PACKET
                    tail.extend(block)
                    del tail[:-2 * CONTEXT]
                    if clock.tick(tick, vad.feed(block)) and self._ready.is_set():
                        # Never stall the live clock while waiting for the GPU.
                        try:
                            self._windows.put_nowait((tick, bytes(tail)))
                        except queue.Full:
                            pass
            elif kind == 'advance':
                matcher.advance(*args)
            elif kind == 'text':
                hit = matcher.observe(*args)
            elif kind == 'phones' and tick - args[0] <= 2 * RATE:
                hit = matcher.pause(*args)
            if hit and tick - hit[1] <= 2 * RATE and not self._stopped.is_set():
                self._on_hit(*hit)

    def _decode(self):
        worker = self._worker = _open_worker()
        try:
            if self._stopped.is_set():
                return
            if _read(worker) != 'READY':
                raise RuntimeError('Unexpected Pasketti startup response')
            if self._stopped.is_set():
                return
            self._deadline = None
            self._ready.set()
            self._on_status('ready')
            while not self._stopped.is_set():
                try:
                    tick, pcm = self._windows.get(timeout=.2)
                except queue.Empty:
                    if worker.poll() is not None:
                        raise RuntimeError('Pasketti worker stopped')
                    continue
                self._deadline = monotonic() + 5
                worker.stdin.write(struct.pack('<I', len(pcm)) + pcm)
                worker.stdin.flush()
                ipa, age = json.loads(_read(worker))
                self._deadline = None
                self._post('phones', tick, pcm, ipa, age)
        finally:
            try:
                worker.stdin.close()
            finally:
                try:
                    worker.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
                worker.stdout.close()

    def _terminate(self):
        worker = self._worker
        if worker and worker.poll() is None:
            worker.terminate()

    def close(self):
        self._stopped.set()
        # Give a warmed CUDA worker time to release its model on EOF before
        # the panel starts the next capture. Never wait for a cold startup.
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2.25 if self._ready.is_set() else .4)
        self._terminate()
        for thread in self._threads:
            if thread is not threading.current_thread() and thread.is_alive():
                thread.join(timeout=.4)
        self._on_status('stopped')
