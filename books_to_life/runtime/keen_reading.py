"""Live Full E. One capture clock, independent trackers, one owner of effects."""

from base64 import b64encode
import json
import os
from queue import Empty, Queue, Full
from time import monotonic

from books_to_life.matching.alignment_matcher import AlignmentUpdate
from books_to_life.matching.keen_acoustic import HISTORY
from books_to_life.matching.keen_book import KeenBookTracker
from books_to_life.matching.keen_tracker import RATE, _words


def read_browser_events(fd, submit):
    """Read newline-delimited events to EOF without holding Python's stdin lock."""
    pending = bytearray()
    while block := os.read(fd, 8192):
        pending.extend(block)
        while (end := pending.find(b'\n')) >= 0:
            event = json.loads(pending[:end])
            del pending[:end + 1]
            submit(event)
        if len(pending) > 400_000:  # JSON can escape non-ASCII text in transit.
            raise ValueError("Oversized panel event")


class KeenReading:
    """Serialize SDK, Nemotron and phone callbacks on the capture thread.

    The microphone and page cursor outlive each 14-minute browser instance.
    A manual page change creates fresh trackers with the same SDK deadline.
    Only audio captured while the backup owns effects can release its hits.
    """

    START_TIMEOUT = 45
    HEARTBEAT_TIMEOUT = 5

    def __init__(self, matcher, deadline, emit, play, stopping, *, clock=monotonic, helper=None):
        self.clock = clock
        self.deadline = deadline
        self.emit = emit
        self.play = play
        self.stopping = stopping
        self.checkpoints = matcher.checkpoints
        self.ids = [str(c['id']) for c in self.checkpoints]
        self.ordinals = {key: i for i, key in enumerate(self.ids, 1)}
        self.pages = [matcher._page_at(end) for _, end in matcher.checkpoint_ranges]
        self.page = matcher.tracked_page
        self.base = self.cursor = matcher.current_index
        self.cues = [c['checkpoint_text'] for c in self.checkpoints]
        self.eligible = [len(_words(cue)) >= 2 for cue in self.cues]
        self.tracker = None
        self.engine = 'starting'
        self.events = Queue(maxsize=256)
        self.overrun = False
        self.sample = self.switched_at = 0
        self.keen_start = 0
        self.restart_until = None
        self.awaiting_cycle = self.replacement_ready = False
        self.pcm = bytearray()
        self.text = ''
        self.last_heartbeat = None
        self.phone = None
        if self.deadline <= 0:
            self._handoff('KeenASR unavailable')
        elif self.base < len(self.cues):
            try:
                self.tracker = KeenBookTracker(self.cues[self.base:], version='DABC', recovery_guard='full')
            except (ImportError, OSError, ValueError, RuntimeError) as error:
                self._handoff(f'Keen audio checks unavailable: {error}')
        try:
            if helper is None:
                from books_to_life.runtime.pasketti import PaskettiHelper
                helper = PaskettiHelper
            self.phone = helper(self.cues, self._phone_hit, self._phone_status)
            self.phone.start()
            self.phone.advance(self.cursor)
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            self._disable_phone(error)

    def _state(self, **values):
        self.emit('[KEEN_STATE] ' + json.dumps(values))

    def _phone_status(self, status):
        if not self.stopping.is_set():
            self._state(pasketti=status)

    def _disable_phone(self, error):
        if self.phone is not None:
            self.phone.close()
            self.phone = None
        self._phone_status(f'unavailable: {str(error)[:160]}')

    def _enqueue(self, *event):
        if self.stopping.is_set():
            return
        try:
            self.events.put_nowait(event)
        except Full:
            self.overrun = True

    def browser(self, event):
        # Server connection may still be warming while the browser is ready.
        # Use receipt time even before capture starts draining the queue.
        if event['type'] in ('ready', 'heartbeat'):
            self.last_heartbeat = self.clock()
        self._enqueue('browser', event)

    def _phone_hit(self, index, sample):
        self._enqueue('standby', sample, index, 'Pasketti')

    def nemotron(self, full, short, update, progress, page):
        """Called by the server socket thread. Keep inference off this thread."""
        sample = round(full['end'] * RATE)
        hit = self.ordinals[update.checkpoint_id] if update.triggered else 0
        self._enqueue('nemotron', sample, hit, full['text'], short['text'], progress, page)

    def _handoff(self, reason):
        if self.engine == 'fallback':
            return
        if self.engine != 'restarting':
            self.switched_at = self.sample
        self.engine = 'fallback'
        # Keep the already prepared book for an explicit operator retry. No
        # browser result may reactivate it while the backup owns the reading.
        self.pcm.clear()
        self._state(engine='fallback', reason=reason[:240], deadline=self.deadline,
                    can_restart=self.tracker is not None and not self.overrun)

    def _restart(self, now, *, packet_start=None):
        # A manual cycle arrives on the capture thread while it drains the
        # current packet. A scheduled one begins before capture advances.
        if self.engine != 'fallback':
            self.switched_at = self.sample if packet_start is None else packet_start
        self.engine = 'restarting'
        self.restart_until = now + self.START_TIMEOUT
        self.awaiting_cycle = packet_start is None
        self.replacement_ready = False
        self.last_heartbeat = None
        self.pcm.clear()
        if self.awaiting_cycle:
            self._state(engine='restarting', reason='')

    def _resume(self):
        # Commit all backup events from this packet before handing back.
        # The SDK starts a new local audio clock. The two standby recognizers
        # continue on the uninterrupted microphone clock.
        if self.tracker:
            self.tracker.restart_stream(self.cursor - self.base)
        self.keen_start = self.sample
        self.engine = 'keen'
        self._state(engine='keen', reason='')

    def _watchdog(self):
        if self.engine == 'fallback':
            return
        now = self.clock()
        if self.overrun:
            self._handoff('Recognition stream fell behind')
        elif self.engine == 'restarting':
            if now >= self.restart_until:
                self._handoff('KeenASR did not finish restarting')
        elif now >= self.deadline:
            self._restart(now)
        elif self.last_heartbeat is not None and now - self.last_heartbeat >= self.HEARTBEAT_TIMEOUT:
            self._handoff('KeenASR stopped responding')

    def _browser(self, event, *, packet_start=None):
        kind = event['type']
        if kind == 'cycle':
            # Only the panel can insert this ordered marker. A manual request
            # racing a scheduled restart acknowledges it without rotating twice.
            if self.awaiting_cycle and self.engine == 'restarting':
                self.deadline = event['deadline']
                self.awaiting_cycle = False
            elif event.get('manual') and packet_start is not None and self.engine in ('keen', 'fallback'):
                self._restart(self.clock(), packet_start=packet_start)
                self.deadline = event['deadline']
            return None
        if self.engine == 'fallback' or self.awaiting_cycle:
            return None
        if kind == 'failed':
            self._handoff(event.get('reason') or 'KeenASR stopped')
        elif kind == 'ready':
            if self.engine == 'starting':
                self.engine = 'keen'
                self._state(engine='keen', reason='')
            elif self.engine == 'restarting':
                if self.last_heartbeat is None:
                    self.last_heartbeat = self.clock()
                self.replacement_ready = True
        elif kind == 'partial' and self.engine == 'keen':
            return event['text']
        return None

    def wait_ready(self):
        """Allow the panel to initialize the book before opening the microphone."""
        until = self.clock() + self.START_TIMEOUT
        while self.engine == 'starting' and not self.stopping.is_set():
            self._watchdog()
            if self.clock() >= until:
                self._handoff('KeenASR did not finish loading')
            try:
                event = self.events.get(timeout=.1)
            except Empty:
                continue
            if event[0] == 'browser':
                self._browser(*event[1:])

    def _panel(self, index=0, source=None, skipped=()):
        self.emit('[PANEL_TRANSCRIPT] ' + json.dumps({
            'text': self.text, 'partial': [], 'reading_page': self.page,
            'reading_checkpoint': self.ids[self.cursor] if self.cursor < len(self.ids) else None,
            'checkpoint': self.ids[index - 1] if index else None, 'triggered': bool(index),
            'skipped': skipped,
            'evidence': {'confirmation_source': source, 'confirmations': 1, 'required': 1}
                        if index else None,
        }))

    def _release(self, index, source):
        if index <= self.cursor or self.stopping.is_set() or not self.eligible[index - 1]:
            return
        skipped = self.ids[self.cursor:index - 1]
        self.cursor = index
        self.page = max(self.page, self.pages[index - 1])
        self._panel(index, source, skipped)
        cp = self.checkpoints[index - 1]
        self.play(AlignmentUpdate(self.ids[index - 1], 0, 1, 1, True,
                                  index == len(self.ids), effect=cp.get('effect'), page=self.page))

    def _backup_owns(self, sample):
        # Recognition callbacks may arrive after the new SDK is ready.
        # Use capture time, never the order of delivery, for the boundary.
        end = self.keen_start if self.engine == 'keen' else self.sample
        return (self.engine != 'starting' and self.switched_at < sample <= end
                and self.sample - sample <= 2 * RATE)

    def _standby(self, sample, index, source, shadow):
        if not self.base < index <= len(self.ids) or not 0 <= self.sample - sample <= 2 * RATE:
            return
        if self._backup_owns(sample):
            self._release(index, source)
        elif self.engine == 'keen' and sample > self.keen_start:
            shadow.append(index - self.base)

    def _snapshot(self, sample, hit, full, short, progress, page, shadow):
        if self.phone:
            try:
                self.phone.observe(sample, full, short, progress)
            except (ValueError, OSError, RuntimeError) as error:
                self._disable_phone(error)
        current = self._backup_owns(sample)
        if current:
            if self.engine != 'keen':
                self.text = full
            self.page = max(self.page, page)
        self._standby(sample, hit, 'Nemotron', shadow)
        if current:
            skipped = self.ids[self.cursor:progress]
            self.cursor = max(self.cursor, progress)
            self._panel(skipped=skipped)

    def feed(self, frames):
        """Advance even through silence. Revisions precede same-packet deadlines."""
        if self.stopping.is_set():
            return
        self._watchdog()
        packet_start = self.sample
        self.sample += len(frames) // 2
        if self.phone:
            try:
                self.phone.feed(frames, self.sample)
            except (ValueError, OSError, RuntimeError) as error:
                self._disable_phone(error)
        shadow = []
        revision = None
        while not self.stopping.is_set():
            try:
                event = self.events.get_nowait()
            except Empty:
                break
            if event[0] == 'browser':
                value = self._browser(*event[1:], packet_start=packet_start)
                if value is not None:
                    revision = value
            elif event[0] == 'nemotron':
                self._snapshot(*event[1:], shadow)
            else:
                self._standby(*event[1:], shadow)
        if self.stopping.is_set():
            return
        if self.engine in ('fallback', 'restarting'):
            if self.phone:
                self.phone.advance(self.cursor)
            if self.engine == 'restarting' and self.replacement_ready:
                self._resume()
            return
        if self.engine != 'keen':
            return
        self.emit('[KEEN_PCM] ' + b64encode(frames).decode('ascii'))
        self.pcm.extend(frames)
        del self.pcm[:-2 * HISTORY]
        if revision is not None:
            self.text = revision
            self._panel()
        if self.tracker:
            try:
                self.tracker.advance(self.cursor - self.base)
                decisions = self.tracker.observe(self.sample - self.keen_start, pcm=self.pcm, keen=revision,
                                                 shadow_completed=shadow)
            except (ValueError, RuntimeError, OSError) as error:
                self._handoff(f'Keen audio check failed: {error}')
                return
            # This packet already belongs to Keen. Finish all its confirmed
            # decisions before the next packet can change ownership.
            for decision in decisions:
                self._release(self.base + decision.index, 'KeenASR Full E · ' + decision.match)

    def close(self):
        self.stopping.set()
        if self.tracker:
            self.tracker.close()
        if self.phone:
            self.phone.close()
