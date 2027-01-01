"""Local-only story diagnostics. No microphone, decoder, OSC or MapMap launch."""

from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import wave

from books_to_life.runtime.mapmap_cues import MapMapCue
from books_to_life.runtime.mapmap_story import StoryProject
from books_to_life.runtime.preflight_story import book_qr, read_passage, story_checks


class StoryPreflightTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.manifest = self.folder / 'checkpoints.json'
        self.data = {
            'book_id': 'sun', 'title': 'The sun',
            'pages': [{'page': 6, 'text': 'The moon shines brightly.'},
                      {'page': 8, 'text': 'Then comes the sun.'},
                      {'page': 9, 'text': 'The end.'}],
            'checkpoints': [
                dict(id='moon', page=6, book_id='sun', checkpoint_position=1,
                     checkpoint_text='The moon shines brightly', effect={}),
                dict(id='sunrise', page=8, book_id='sun', checkpoint_position=2,
                     checkpoint_text='Then comes the sun', effect={'sound': 'sun.wav'}),
            ],
        }
        self.manifest.write_text(json.dumps(self.data), encoding='utf-8')
        self.audio = self.folder / 'sun.wav'
        with wave.open(str(self.audio), 'wb') as sound:
            sound.setparams((1, 2, 22050, 0, 'NONE', 'not compressed'))
            sound.writeframes(bytes(4))
        self.image = self.folder / 'sun.png'
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        for path in (self.image, self.folder / 'grid.png'):
            path.write_bytes(pixel)
        layers = []
        for i in range(3):
            mesh = dict(className='Mesh', nRows='2', nColumns='2',
                        vertices=[[i, 0], [i + 1, 0], [i, 1], [i + 1, 1]])
            layers.append(dict(id=i, name=f'Wall {i}', sourceId=1, className='TextureLayer',
                               source=mesh, destination=deepcopy(mesh)))
        self.project = {
            'sources': [
                dict(id=1, className='Image', name='Wall calibration', opacity='1', uri='grid.png'),
                dict(id=2, className='Image', name='Sun', opacity='0', uri='sun.png'),
            ],
            'layers': layers + [dict(deepcopy(l), id=l['id'] + 3, sourceId=2) for l in layers],
        }
        self.master = self.folder / 'master.mmp'
        self.master.write_text(json.dumps(self.project), encoding='utf-8')
        cue = MapMapCue(None, 12346, self.master)
        selected = StoryProject(self.folder, self.master, 12346)
        self.session = SimpleNamespace(
            passages={'sun': (self.manifest, read_passage('sun', self.manifest))},
            book_codes={book_qr('sun'): 'sun'}, assignments={'sun': {'sunrise': '2'}}, cue=cue,
            story_passage='sun', story_project=selected,
            mapmap_cues=lambda key: {cp: cue.cues[v] for cp, v in self.session.assignments[key].items()
                                     if v in cue.cues})
        selected.prepare('sun', self.session.mapmap_cues('sun'))

    def checks(self, start_page=None):
        result = story_checks(self.session, 'sun', start_page)
        json.dumps(result, allow_nan=False)
        return {item['id']: item for item in result}

    def test_valid_files_and_selected_page_without_writes(self):
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.folder.iterdir()}

        before = snapshot()
        checks = self.checks(8)
        self.assertEqual(before, snapshot())
        self.assertEqual(set(checks), {'book', 'book_qr', 'scenes', 'walls', 'story_project', 'sounds'})
        for item in checks.values():
            self.assertEqual(item['state'], 'ready', item)
        self.assertIn('sunrise', checks['book']['detail'])
        self.assertIn('1/1', checks['scenes']['summary'])
        self.assertEqual(checks['scenes']['notes'], ['Page 8 · sunrise → Sun (scene 2)'])
        self.assertIn('reading progress · 1', checks['scenes']['detail'])
        self.assertIn('3 walls', checks['walls']['summary'])

    def test_invalid_start_and_no_remaining_checkpoints(self):
        self.assertEqual(self.checks(7)['book']['state'], 'error')
        self.assertEqual(self.checks(9)['book']['state'], 'warning')
        self.assertEqual(story_checks(self.session, 'unknown')[0]['state'], 'error')

    def test_revalidate_changed_or_damaged_manifest_and_qr_mapping(self):
        self.data['title'] = 'New edition'
        self.manifest.write_text(json.dumps(self.data), encoding='utf-8')
        self.session.book_codes.clear()
        checks = self.checks()
        self.assertEqual(checks['book']['state'], 'error')
        self.assertEqual(checks['book_qr']['state'], 'error')
        self.manifest.write_text('{', encoding='utf-8')
        self.assertEqual(self.checks()['book']['state'], 'error')

    def test_removed_or_corrupt_media_and_truncated_wav(self):
        self.audio.write_bytes(self.audio.read_bytes()[:-1])
        self.image.unlink()
        checks = self.checks()
        self.assertEqual(checks['sounds']['state'], 'warning')
        self.assertIn('sun.wav', checks['sounds']['notes'][0])
        self.assertEqual(checks['scenes']['state'], 'error')
        self.assertIn('sun.png', checks['scenes']['notes'][0])
        self.image.write_bytes(b'broken image')
        self.assertEqual(self.checks()['scenes']['state'], 'error')

    def test_stale_checkpoint_and_missing_assignment_are_not_tracking_only(self):
        self.session.assignments['sun'] = {'sunrise': '99', 'deleted': '2', 'moon': None}
        checks = self.checks()
        self.assertEqual(checks['scenes']['state'], 'error')
        self.assertEqual(len(checks['scenes']['notes']), 2)
        self.assertEqual(checks['scenes']['summary'], '0/2 assignments verified')

    def test_layout_mismatch_is_independent_of_readable_media(self):
        self.project['layers'][-1]['destination']['vertices'][0][0] += .1
        self.master.write_text(json.dumps(self.project), encoding='utf-8')
        checks = self.checks()
        self.assertEqual(checks['walls']['state'], 'warning')
        self.assertEqual(checks['story_project']['state'], 'warning')
        self.assertEqual(checks['scenes']['state'], 'ready')
        self.project['layers'][0]['destination']['vertices'][0] = [1, 0]
        self.master.write_text(json.dumps(self.project), encoding='utf-8')
        self.assertEqual(self.checks()['walls']['state'], 'error')

    def test_no_projection_configured_does_not_disable_audio(self):
        self.session.cue = None
        self.session.mapmap_cues = lambda key: {}
        self.session.assignments = {}
        checks = self.checks()
        self.assertEqual(checks['scenes']['state'], 'unconfigured')
        self.assertEqual(checks['sounds']['state'], 'ready')
