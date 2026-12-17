import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from books_to_life.cli.operator_panel import ROOT, Sessions, initialize_mapmap_project, load_passages
from books_to_life.runtime.mapmap_application import MapMapApplication
from books_to_life.runtime.mapmap_cues import MapMapCue


class BundledMapMapTests(unittest.TestCase):
    def test_clean_project_uses_packaged_media_and_cue_assignments(self):
        bundle = ROOT / 'pod/mapmap'
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory) / 'local state' / 'Reading Pod.mmp'
            initialize_mapmap_project(bundle / 'Reading Pod.mmp', project)
            data = json.loads(project.read_text(encoding='utf-8'))
            for source in data['sources']:
                path = Path(source['uri'])
                self.assertFalse(path.is_absolute())
                self.assertTrue((project.parent / path).is_file())
            cue = MapMapCue(None, 12346, project)
            sessions = Sessions(load_passages(), {}, cue, assignment_defaults=bundle / 'assignments.json')
            self.assertEqual(cue.silver_seed, '2')
            self.assertTrue(cue.cues['2'].has_audio)
            media_by_source = {source['id']: Path(source['uri']).name for source in data['sources']}
            self.assertEqual(
                {key: media_by_source[value.source] for key, value in sessions.mapmap_cues('sample').items()},
                {'seed_found': 'silver-seed-at-the-gate.mp4',
                 'grass_grows': 'ribbon-of-grass.mp4',
                 'clouds_arrive': 'clouds-over-golden-hills.mp4',
                 'flower_opens': 'blue-flower-reveal.mp4'},
            )
            self.assertEqual(sessions.fade_ms, 250)

            data['local_edit'] = True
            project.write_text(json.dumps(data), encoding='utf-8')
            initialize_mapmap_project(bundle / 'Reading Pod.mmp', project)
            self.assertTrue(json.loads(project.read_text(encoding='utf-8'))['local_edit'])

    def test_night_tiger_projects_the_fourteen_sound_cues_on_all_three_walls(self):
        # Checkpoint IDs can differ from the media names. No private book text is needed.
        expected = {
            'sunset': 'sunset', 'page_08': 'cat_on_quilt', 'page_10': 'moving_shadows',
            'page_12': 'silver_garden', 'page_14': 'moonrise', 'page_17': 'night_tiger_reveal',
            'cat_greeting': 'cat_greeting', 'tiger_pounce': 'tiger_pounce', 'page_23': 'moth_pounce',
            'owl': 'owl', 'page_29': 'skyward', 'page_31': 'spell_fades',
            'page_33': 'cat_purr', 'page_35': 'tiger_dream',
        }
        bundle = ROOT / 'pod/mapmap'
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            project = Path(directory) / 'Reading Pod.mmp'
            initialize_mapmap_project(bundle / project.name, project)
            sessions = Sessions({}, {}, MapMapCue(None, 12346, project),
                                assignment_defaults=bundle / 'assignments.json',
                                story_directory=Path(directory) / 'live')
            cues = sessions.mapmap_cues('night_tiger')
            self.assertEqual(set(cues), set(expected))
            sessions.prepare_story('night_tiger')
            story = json.loads(sessions.story_project.path.read_text(encoding='utf-8'))
            sources = {s['id']: s for s in story['sources']}
            grid = next(s['id'] for s in sources.values() if s['name'] == 'Wall calibration')

            def walls(source_id):
                return [layer['destination']['vertices'] for layer in story['layers']
                        if layer['sourceId'] == source_id and layer['visible'] == 'true']

            self.assertEqual(len(walls(grid)), 3)
            for checkpoint, stem in expected.items():
                with self.subTest(checkpoint=checkpoint):
                    cue = cues[checkpoint]
                    self.assertEqual(Path(sources[cue.source]['uri']), ROOT / 'scenes/Night Tiger' / f'{stem}.mp4')
                    self.assertFalse(cue.has_audio)  # Keep the separate checkpoint sound enabled.
                    self.assertEqual(walls(cue.source), walls(grid))


class MapMapApplicationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.launcher = root / 'Start Reading Pod.ps1'
        self.launcher.touch()
        self.project = SimpleNamespace(path=root / 'Selected Story.mmp', status_path=root / 'story.status', load=Mock())
        self.project.path.write_text(json.dumps({'readingPodRevision': 'chosen-story'}), encoding='utf-8')
        self.acknowledge('chosen-story')
        self.ready = {'state': 'ready', 'pid': 123, 'detail': 'Listener found'}
        self.offline = {'state': 'error', 'detail': 'No listener'}

    def acknowledge(self, revision, pid=123):
        self.project.status_path.write_text(json.dumps({'pid': pid, 'revision': revision}), encoding='utf-8')

    def application(self, probe):
        application = MapMapApplication(self.launcher, self.project, 12346, probe)
        application.state['managed'] = True
        return application

    def finish(self, application):
        application.worker.join(timeout=3)
        self.assertFalse(application.worker.is_alive())
        return application.snapshot(refresh=False)

    def test_open_reuses_running_mapmap_without_another_launch(self):
        app = self.application(Mock(return_value=self.ready))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run') as launch:
            app.open()
            state = self.finish(app)
        self.assertEqual(state['state'], 'ready')
        self.assertEqual(state['pid'], 123)
        self.project.load.assert_not_called()
        launch.assert_not_called()

    def test_listener_without_selected_story_acknowledgement_stays_unready(self):
        self.acknowledge('other-story')
        app = self.application(Mock(return_value=self.ready))
        app.snapshot()
        state = self.finish(app)
        self.assertEqual(state['state'], 'error')
        self.assertIn('Use Open MapMap', state['detail'])
        self.assertNotIn('pid', state)
        self.project.load.assert_not_called()

    def test_unmanaged_connection_reports_listener_status(self):
        app = self.application(Mock(return_value=self.ready))
        app.state['managed'] = False
        self.project.status_path.unlink()
        self.assertEqual(app.check(), self.ready)

    def test_open_loads_selected_story_in_running_mapmap_without_another_launch(self):
        self.acknowledge('other-story')
        self.project.load.side_effect = self.acknowledge
        app = self.application(Mock(return_value=self.ready))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run') as launch:
            app.open()
            state = self.finish(app)
        self.assertEqual(state['state'], 'ready')
        self.assertEqual(state['pid'], 123)
        self.project.load.assert_called_once_with('chosen-story', 123)
        launch.assert_not_called()

    def test_open_preserves_an_unavailable_running_mapmap(self):
        self.project.status_path.unlink()
        self.project.load.side_effect = ValueError('MapMap did not confirm the story load.')
        app = self.application(Mock(return_value=self.ready))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run') as launch:
            app.open()
            state = self.finish(app)
        self.assertEqual(state['state'], 'error')
        self.assertIn('save your work and close it', state['detail'])
        self.assertFalse(state['busy'])
        launch.assert_not_called()

    def test_open_passes_project_and_port_then_waits_for_acknowledgement(self):
        app = self.application(Mock(side_effect=[self.offline, self.ready, self.ready]))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run', return_value=Mock(returncode=0)) as launch, \
                patch.object(app, '_project_loaded', side_effect=[False, True]), \
                patch('books_to_life.runtime.mapmap_application.sleep'):
            app.open()
            state = self.finish(app)
        self.assertEqual(state['state'], 'ready')
        self.assertFalse(state['busy'])
        command = launch.call_args.args[0]
        self.assertEqual(command[command.index('-ProjectPath') + 1], str(self.project.path))
        self.assertEqual(command[command.index('-OscPort') + 1], '12346')

    def test_project_acknowledgement_must_match_pid_and_revision(self):
        app = self.application(Mock())
        self.assertTrue(app._project_loaded(123))
        self.assertFalse(app._project_loaded(456))
        self.acknowledge('other-story')
        self.assertFalse(app._project_loaded(123))
        self.project.path.write_text('{}', encoding='utf-8')
        self.project.status_path.write_text(json.dumps({'pid': 123}), encoding='utf-8')
        self.assertFalse(app._project_loaded(123))

    def test_duplicate_clicks_cannot_launch_concurrently(self):
        entered, release = Event(), Event()

        def probe(port):
            entered.set()
            release.wait(2)
            return self.ready

        app = self.application(probe)
        app.open()
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaises(ValueError):
                app.open()
        finally:
            release.set()
            self.finish(app)

    def test_launcher_error_is_visible_and_clears_busy(self):
        app = self.application(Mock(return_value=self.offline))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run',
                   return_value=Mock(returncode=1, stderr='Save and close MapMap first.')):
            app.open()
            state = self.finish(app)
        self.assertEqual(state['state'], 'error')
        self.assertIn('Save and close MapMap first.', state['detail'])
        self.assertFalse(state['busy'])

    def test_unrelated_port_owner_prevents_launch(self):
        app = self.application(Mock(return_value={'state': 'error', 'reason': 'port_in_use',
                                                  'detail': 'Another process owns the port.'}))
        with patch('books_to_life.runtime.mapmap_application.subprocess.run') as launch:
            app.open()
            self.assertEqual(self.finish(app)['state'], 'error')
        launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
