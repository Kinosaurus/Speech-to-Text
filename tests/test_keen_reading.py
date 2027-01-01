import json
import os
from threading import Event
import unittest

import numpy as np

from books_to_life.matching.alignment_matcher import AlignmentUpdate
from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher
from books_to_life.runtime.keen_reading import KeenReading, read_browser_events

LINES = ['the bear came down the hill', 'a little blue boat', 'the skies grew dark']
FRAME = (6000 * np.sin(np.arange(1280) * .11)).astype('<i2').tobytes()


class Phone:
    def __init__(self, cues, hit, status):
        self.hit = hit
        self.status = status
        self.heard = []
        self.samples = 0

    def start(self):
        self.status('ready')

    def feed(self, raw, sample):
        self.samples = sample

    def advance(self, index):
        self.cursor = index

    def observe(self, *args):
        self.heard.append(args)

    def close(self):
        self.closed = True


def book():
    pages = []
    checkpoints = []
    offset = 0
    for n, cue in enumerate(LINES, 1):
        end = offset + len(cue.split())
        pages.append(dict(page=n, text=cue))
        checkpoints.append(dict(book_id='story', id=f'cue{n}', checkpoint_position=n, checkpoint_text=cue,
                                word_start=offset, word_end=end, page=n, effect={}))
        offset = end
    return TimelyEvidenceMatcher(dict(book_id='story', pages=pages, checkpoints=checkpoints))


class KeenReadingTest(unittest.TestCase):
    def session(self, *, page=1, deadline=840, ready=True):
        matcher = book()
        matcher.start_at_page(page)
        self.now = 0
        self.lines = []
        self.hits = []
        self.stop = Event()
        self.run_live = KeenReading(matcher, deadline, self.lines.append, lambda u: self.hits.append(u.checkpoint_id),
                                    self.stop, clock=lambda: self.now, helper=Phone)
        self.addCleanup(self.run_live.close)
        if ready:
            self.event('ready')
            self.run_live.wait_ready()

    def event(self, kind, text=''):
        self.run_live.browser(dict(type=kind, text=text))

    def tick(self, count=1):
        for _ in range(count):
            self.run_live.feed(FRAME)

    def shadow(self, n, sample=None):
        s = self.run_live.sample if sample is None else sample
        self.run_live.nemotron(dict(text=LINES[n-1], end=s/16000), dict(text='short'),
                               AlignmentUpdate('cue' + str(n), 100, 1, 1, True, False), n, n)

    def test_deadline_cancels_pending_and_denies_old_standby_updates(self):
        self.session()
        self.event('partial', LINES[0])
        self.tick(5)
        self.assertEqual(self.hits, ['cue1'])
        self.now = 839
        self.event('heartbeat')
        self.event('partial', LINES[1])
        self.tick(4)
        old = self.run_live.sample
        self.now = 840
        self.tick()
        self.assertEqual(self.run_live.engine, 'restarting')
        self.assertEqual(self.hits, ['cue1'])
        self.event('partial', LINES[2])
        self.event('ready')
        self.shadow(2, old)
        self.run_live.phone.hit(3, old)
        self.tick(6)
        self.assertEqual(self.hits, ['cue1'])
        self.shadow(1)
        self.tick()
        self.shadow(2)
        self.tick()
        self.run_live.phone.hit(2, self.run_live.sample)
        self.run_live.phone.hit(3, self.run_live.sample)
        self.tick()
        self.assertEqual(self.hits, ['cue1', 'cue2', 'cue3'])
        self.assertEqual(self.run_live.phone.samples, self.run_live.sample)
        self.assertEqual(sum(line.startswith('[KEEN_PCM]') for line in self.lines), 9)

    def cycle(self, seconds):
        self.now = seconds
        self.tick()
        self.assertEqual(self.run_live.engine, 'restarting')
        self.run_live.browser(dict(type='cycle', deadline=seconds + 840))

    def test_two_cycles_keep_phone_page_and_once_only_effects(self):
        self.session()
        live = self.run_live
        phone = live.phone
        self.event('partial', LINES[0])
        self.tick(7)
        self.assertEqual(self.hits, ['cue1'])
        # A revision about to settle in the retired SDK must not fire.
        self.event('partial', LINES[2])
        self.tick(3)
        self.event('ready')
        self.event('failed')
        self.cycle(840)
        self.event('ready')
        # Backup callback queued behind ready in the same capture packet.
        self.shadow(2)
        phone.hit(2, live.sample)
        self.tick()
        self.assertEqual((live.engine, live.page, live.cursor), ('keen', 2, 2))
        self.assertEqual(self.hits, ['cue1', 'cue2'])
        self.event('partial', LINES[1])
        self.tick(8)
        self.assertEqual(self.hits, ['cue1', 'cue2'])
        self.assertEqual(live.engine, 'keen')
        self.cycle(1680)
        self.tick(30)
        self.event('ready')
        self.tick()
        self.assertEqual((live.engine, live.page, live.deadline), ('keen', 2, 2520))
        self.event('partial', LINES[2])
        self.tick(8)
        self.assertEqual(self.hits, ['cue1', 'cue2', 'cue3'])
        self.assertEqual(live.page, 3)
        self.assertIs(live.phone, phone)
        self.assertEqual(phone.samples, live.sample)
        self.assertFalse(self.stop.is_set())

    def test_manual_restart_during_live_or_fallback_keeps_all_progress(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                self.session()
                live = self.run_live
                self.event('partial', LINES[0])
                self.tick(7)
                if retry:
                    self.event('failed')
                    self.tick()
                    self.assertEqual(live.engine, 'fallback')
                    self.tick()
                self.now = 2
                self.event('partial', LINES[2])  # Queued by the old reader.
                live.browser({'type': 'cycle', 'manual': True, 'deadline': 842})
                self.tick()
                self.assertEqual(live.engine, 'restarting')
                self.assertEqual(live.deadline, 842)
                self.assertEqual(self.hits, ['cue1'])
                self.shadow(2)
                live.phone.hit(2, live.sample)
                self.tick()
                self.event('ready')
                self.tick(5)
                self.assertEqual(live.engine, 'keen')
                self.assertEqual((live.page, live.cursor), (2, 2))
                self.event('partial', LINES[1])
                self.tick(7)
                self.assertEqual(self.hits, ['cue1', 'cue2'])
                self.event('partial', LINES[2])
                self.tick(7)
                self.assertEqual(self.hits, ['cue1', 'cue2', 'cue3'])
                self.assertEqual(live.page, 3)
                self.now = 840
                self.event('heartbeat')
                self.tick()
                self.assertEqual(live.engine, 'keen')
                self.now = 842
                self.tick()
                self.assertEqual(live.engine, 'restarting')

    def test_manual_restart_coalesces_with_simultaneous_automatic_deadline(self):
        self.session()
        self.now = 840
        self.run_live.browser({'type': 'cycle', 'manual': True, 'deadline': 1680})
        self.tick()
        self.assertEqual(self.run_live.engine, 'restarting')
        self.event('ready')
        self.tick()
        self.assertEqual(self.run_live.engine, 'keen')
        self.assertEqual(self.run_live.deadline, 1680)

    def test_only_late_results_from_the_backup_window_can_play_after_ready(self):
        self.session()
        live = self.run_live
        self.tick(3)
        old = live.sample
        self.cycle(840)
        self.tick(3)
        gap = live.sample
        self.event('ready')
        self.tick(2)
        self.assertEqual(live.engine, 'keen')
        self.shadow(3, old)
        live.phone.hit(1, gap)
        self.shadow(1, gap)
        self.shadow(3)  # Now a shadow observation again.
        self.tick()
        self.assertEqual(self.hits, ['cue1'])
        self.tick(26)
        live.phone.hit(2, gap)
        self.tick()
        self.assertEqual(self.hits, ['cue1'])
        self.event('partial', LINES[1])
        self.tick(7)
        self.assertEqual((live.engine, live.page), ('keen', 2))
        self.assertEqual(self.hits, ['cue1', 'cue2'])

    def test_restart_failure_or_timeout_keeps_backup_in_charge(self):
        for failed in (True, False):
            with self.subTest(failed=failed):
                self.session()
                self.cycle(840)
                self.run_live.phone.hit(1, self.run_live.sample)
                self.tick()
                if failed:
                    self.event('failed')
                else:
                    self.now += self.run_live.START_TIMEOUT
                self.tick()
                self.assertEqual(self.run_live.engine, 'fallback')
                self.event('ready')
                self.shadow(2)
                self.tick()
                self.now = 1680
                self.tick()
                self.assertEqual(self.run_live.engine, 'fallback')
                self.assertEqual(self.hits, ['cue1', 'cue2'])

    def test_handback_preserves_a_forward_jump_and_never_revives_skipped_cues(self):
        self.session()
        self.cycle(840)
        self.shadow(2)
        self.tick()
        self.event('ready')
        self.tick()
        self.event('partial', LINES[0])
        self.tick(7)
        self.assertEqual(self.hits, ['cue2'])
        self.assertEqual(self.run_live.page, 2)
        self.event('partial', LINES[2])
        self.tick(7)
        self.assertEqual(self.hits, ['cue2', 'cue3'])

    def test_full_e_uses_both_shadow_sources_without_releasing_them(self):
        for source in ('nemotron', 'pasketti'):
            with self.subTest(source=source):
                self.session()
                self.event('partial', 'the bear came down')
                self.tick(2)
                if source == 'nemotron':
                    self.shadow(1)
                else:
                    self.run_live.phone.hit(1, self.run_live.sample)
                self.tick(30)
                self.event('partial', 'the bear came down wait wait down the hill')
                self.tick(5)
                self.assertFalse(self.hits)
                self.assertEqual(self.run_live.tracker.blocked_recoveries[0].source, 'shadow')

    def test_page_jump_and_forward_only(self):
        self.session(page=2)
        self.event('partial', LINES[0])
        self.tick(6)
        self.assertFalse(self.hits)
        self.event('partial', LINES[2])
        self.tick(6)
        self.event('partial', LINES[1])
        self.tick(6)
        self.assertEqual(self.hits, ['cue3'])
        result = [json.loads(s.split(' ', 1)[1]) for s in self.lines if s.startswith('[PANEL_TRANSCRIPT]')]
        self.assertEqual(result[-1]['reading_page'], 3)
        self.assertIsNone(result[-1]['reading_checkpoint'])
        self.assertEqual(next(x['skipped'] for x in result if x['triggered']), ['cue2'])

    def test_cleared_hypothesis_withdraws_a_pending_cue(self):
        self.session()
        self.event('partial', LINES[0])
        self.tick(4)
        self.event('partial', '')
        self.tick(2)
        self.assertFalse(self.hits)

    def test_browser_failure_hands_over_once_even_if_browser_recovers(self):
        self.session()
        self.event('partial', LINES[0])
        self.tick(3)
        self.event('failed')
        self.tick()
        self.event('ready')
        self.event('partial', LINES[2])
        self.tick(6)
        self.assertFalse(self.hits)
        self.shadow(1)
        self.tick()
        self.run_live.phone.hit(2, self.run_live.sample)
        self.tick()
        self.assertEqual(self.hits, ['cue1', 'cue2'])
        self.assertEqual(self.run_live.engine, 'fallback')

    def test_heartbeat_tracks_actual_receipt_during_slow_nemotron_connect(self):
        self.session()
        self.now = 10
        self.event('heartbeat')
        self.tick()
        self.assertEqual(self.run_live.engine, 'keen')
        self.now = 15
        self.tick()
        self.assertEqual(self.run_live.engine, 'fallback')
        self.event('ready')
        self.tick()
        self.assertEqual(self.run_live.engine, 'fallback')

    def test_missing_sdk_failed_sdk_and_stale_pause(self):
        for ready in (True, False):
            self.session(deadline=0 if ready else 840, ready=ready)
            if not ready:
                self.event('failed')
                self.run_live.wait_ready()
            self.assertEqual(self.run_live.engine, 'fallback')
            self.tick(30)
            self.run_live.phone.hit(1, 1280)
            self.tick()
            self.assertFalse(self.hits)
            self.shadow(1)
            self.tick()
            self.assertEqual(self.hits, ['cue1'])
            self.stop.set()
            self.shadow(2)
            self.tick()
            self.assertEqual(self.hits, ['cue1'])

    def test_panel_pipe_reads_all_events_then_stops_on_eof(self):
        r, w = os.pipe()
        received = []
        with os.fdopen(w, 'wb') as stream:
            stream.write(b'{"type":"ready"}\r\n{"type":"heartbeat"}\n')
        with os.fdopen(r, 'rb') as stream:
            read_browser_events(stream.fileno(), received.append)
        self.assertEqual(received, [{'type': 'ready'}, {'type': 'heartbeat'}])
