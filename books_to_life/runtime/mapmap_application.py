"""Open the Reading Pod MapMap launcher and report its OSC readiness."""

import json
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic, sleep


class MapMapApplication:
    def __init__(self, launcher, project, port, probe):
        self.launcher, self.project, self.port, self.probe = launcher, project, port, probe
        self.lock = Lock()
        self.next_check = 0
        self.worker = None
        self.state = {'state': 'unknown', 'detail': 'Checking MapMap.', 'busy': False,
                      'managed': sys.platform == 'win32' and launcher is not None and launcher.is_file()}

    def snapshot(self, *, refresh=True):
        with self.lock:
            if refresh and not self.state['busy'] and monotonic() >= self.next_check:
                self._start(False)
            return self.state.copy()

    def open(self):
        with self.lock:
            if self.state['busy']:
                raise ValueError('Wait for MapMap to finish opening or checking its connection.')
            if not self.state['managed']:
                raise ValueError(f'The Reading Pod MapMap launcher is unavailable at {self.launcher}.')
            self._start(True)
            return self.state.copy()

    def check(self):
        return self._verify_listener(self.probe(self.port))

    def _start(self, launch):
        self.state.update(busy=True)
        if launch:
            self.state.update(state='starting', detail='Opening MapMap with the selected story.')
        self.worker = Thread(target=self._run, args=(launch,), daemon=True)
        self.worker.start()

    def _run(self, launch):
        try:
            listener = self.probe(self.port)
            result = self._verify_listener(listener)
            if launch and result['state'] != 'ready' and listener.get('reason') != 'port_in_use':
                revision = self._project_revision()
                if listener['state'] == 'ready':
                    result = self._load_running(listener.get('pid'), revision)
                else:
                    result = self._launch_and_wait()
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            result = {'state': 'error', 'detail': str(error)}
        with self.lock:
            self.state = {**result, 'busy': False, 'managed': self.state['managed']}
            self.next_check = monotonic() + 10

    def _verify_listener(self, listener):
        if not self.state['managed'] or listener['state'] != 'ready':
            return listener
        if self._project_loaded(listener.get('pid')):
            return {**listener, 'detail': f'MapMap loaded the selected story and is listening on UDP {self.port}.'}
        return {'state': 'error', 'detail': f'MapMap is listening on UDP {self.port}. '
                'Use Open MapMap to load and confirm the selected story.'}

    def _load_running(self, pid, revision):
        if type(pid) is not int or pid <= 0:
            raise ValueError('Could not identify the running MapMap process. Try Open MapMap again.')
        try:
            self.project.load(revision, pid)
        except (OSError, ValueError) as error:
            raise ValueError(f'{error} If MapMap is still open, save your work and close it before trying again.') from error
        result = self.check()
        if result.get('pid') != pid:
            raise ValueError('The selected story is no longer confirmed in the same MapMap window. Try Open MapMap again.')
        return result

    def _launch_and_wait(self):
        command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                   '-File', str(self.launcher), '-ProjectPath', str(self.project.path), '-OscPort', str(self.port)]
        completed = subprocess.run(command, capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=20,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()
            raise ValueError(f'MapMap could not open. {detail[-600:]}')
        deadline = monotonic() + 30
        while True:
            result = self.check()
            if result['state'] == 'ready':
                return result
            if monotonic() >= deadline:
                raise ValueError('MapMap did not confirm the selected story. Check the MapMap window and OSC port.')
            sleep(.5)

    def _project_revision(self):
        try:
            project = json.loads(self.project.path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError as error:
            raise ValueError('Choose a story before opening MapMap.') from error
        except (OSError, ValueError) as error:
            raise ValueError('Could not read the selected-story file. Reselect the story and try Open MapMap again.') from error
        revision = project.get('readingPodRevision') if isinstance(project, dict) else None
        if not isinstance(revision, str) or not revision:
            raise ValueError('The selected story has no valid revision. Reselect it and try Open MapMap again.')
        return revision

    def _project_loaded(self, pid):
        if type(pid) is not int or pid <= 0:
            return False
        try:
            reply = json.loads(self.project.status_path.read_text(encoding='utf-8'))
            return (isinstance(reply, dict) and reply.get('pid') == pid and not reply.get('error')
                    and reply.get('revision') == self._project_revision())
        except (OSError, ValueError):
            return False
