"""Read-only checks of the selected reading, local files and saved projection."""

from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import wave

from books_to_life.matching.timely_matcher import TimelyEvidenceMatcher


_INVALID = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError)


def book_qr(passage):
    # Book labels must survive changes to the title, positions and scene assignments.
    return 'RPBOOK' + sha256(passage.encode('utf-8')).hexdigest()[:16].upper()


def read_passage(story, manifest):
    """Use the same normalization in the startup catalog and the fresh check."""
    data = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or not isinstance(data.get('title'), str) or not data['title'].strip():
        raise ValueError('Book manifest must be an object with a non-empty title.')
    matcher = TimelyEvidenceMatcher(data)
    for checkpoint, (start, _) in zip(matcher.checkpoints, matcher.checkpoint_ranges):
        if checkpoint.get('page') is None:
            checkpoint['page'] = next(number for number, (left, right) in matcher.page_ranges.items()
                                      if left <= start < right)
    passage = {'id': story, 'title': data['title'], 'pages': sorted(data['pages'], key=lambda p: p['page']),
               'checkpoints': matcher.checkpoints}
    json.dumps(passage, ensure_ascii=False, allow_nan=False).encode('utf-8')
    return passage


def _item(key, label, state, summary, detail, notes=()):
    result = dict(id=key, label=label, state=state, summary=summary, detail=detail)
    if notes:
        result['notes'] = list(notes)
    return result


def _book(manifest, book, passage, start_page):
    try:
        current = read_passage(passage, manifest)
        if current != book:
            raise ValueError('The file differs from the panel catalog. Restart the panel to reload the book.')
        pages = [p['page'] for p in current['pages']]
        start = pages[0] if start_page is None else start_page
        if type(start) is not int or start not in pages:
            raise ValueError('Select a starting page in this book.')
        checkpoints = current['checkpoints']
        remaining = [c for c in checkpoints if c['page'] >= start]
        summary = (f'{len(pages)} page{"s" if len(pages) != 1 else ""} · '
                   f'{len(checkpoints)} checkpoint{"s" if len(checkpoints) != 1 else ""}')
        detail = f'{book["title"]} starts on page {start}. '
        if not remaining:
            return _item('book', 'Book and start page', 'warning', summary,
                         detail + 'No checkpoints remain. Choose an earlier page to see effects.')
        return _item('book', 'Book and start page', 'ready', summary,
                     detail + f'Checkpoints remaining · {len(remaining)}. The first is {remaining[0]["id"]} '
                     f'on page {remaining[0]["page"]}.', [str(manifest)])
    except _INVALID as error:
        return _item('book', 'Book and start page', 'error', 'Check the book or start page',
                     str(error), [str(manifest)])


def _sounds(manifest, checkpoints, cues):
    """Check the WAV assets without instantiating SoundPlayer or opening a device."""
    issues = []
    muted = local = 0
    for cp in checkpoints:
        ident = str(cp['id'])
        effect = cp.get('effect') or {}
        name = effect.get('sound')
        if not name:
            continue
        if ident in cues and cues[ident].has_audio:
            muted += 1
            continue
        try:
            delay = float(effect.get('sound_delay', 0))
            if not math.isfinite(delay) or delay < 0:
                raise ValueError('Invalid sound delay')
            with wave.open(str(manifest.parent / name), 'rb') as sound:
                channels, width, rate, frames, compression, _ = sound.getparams()
                if width != 2 or channels not in (1, 2) or compression != 'NONE' or not frames or rate <= 0:
                    raise ValueError('Expected a nonempty 16-bit mono or stereo PCM WAV')
                sound.setpos(frames - 1)
                if len(sound.readframes(1)) != channels * width:
                    raise ValueError('Truncated WAV data')
            local += 1
        except (*_INVALID, wave.Error, EOFError) as error:
            issues.append(f'{ident} · {name} · {str(error) or "Unreadable WAV"}')
    detail = (f'Local effects replaced by scene audio with projection connected · {muted}. '
              'Test playback to check volume and timing.')
    return _item('sounds', 'Local sound files', 'warning' if issues else 'ready' if local or muted else 'unconfigured',
                 f'{local}/{local + len(issues)} local WAV effects verified' if local or issues else
                 'Scene audio only' if muted else 'No local WAV effects', detail, issues)


def _media(project, source):
    """Check a local media file and decode one video or image frame, without playback."""
    import av
    uri = source.get('uri')
    if not isinstance(uri, str) or not uri or uri.startswith(('//', '\\')):
        raise ValueError('Expected a local media file')
    media = project.parent / uri
    try:
        with media.open('rb') as stream, av.open(stream, options={'protocol_whitelist': 'file'}) as clip:
            if not clip.streams.video or next(clip.decode(video=0), None) is None:
                raise ValueError('No decodable first frame')
            return bool(clip.streams.audio)
    except (av.FFmpegError, OSError, ValueError) as error:
        raise ValueError(f'{media.name} · {error}') from error


def _scenes(master, path, checkpoints, assignments, cues):
    issues = []
    passed = set()
    pages = {str(c['id']): c['page'] for c in checkpoints}
    by_id = {str(source['id']): source for source in master['sources']}
    assigned = {k: v for k, v in assignments.items() if v is not None}
    verified = {}
    tracking = sum(str(c['id']) not in assigned and not (c.get('effect') or {}).get('sound')
                   for c in checkpoints)
    for key, ident in assigned.items():
        try:
            if key not in pages:
                raise ValueError('Checkpoint is missing from the book')
            if ident not in by_id:
                raise ValueError('Source ID is missing from the master project')
            source = by_id[ident]
            cue = cues.get(key)
            if ident not in passed:
                audio = _media(path, source)
                if cue is None or cue.source != source['id']:
                    raise ValueError('Scene is unavailable in the loaded panel catalog')
                if cue.has_audio != audio:
                    raise ValueError('Scene audio changed since the panel opened')
                if str(source.get('opacity')) not in ('0', '0.0'):
                    raise ValueError('Scene should start at zero opacity')
                passed.add(ident)
            verified[key] = f'Page {pages[key]} · {key} → {cue.title} (scene {ident})'
        except (*_INVALID, ImportError) as error:
            page = f'Page {pages[key]} · ' if key in pages else ''
            issues.append(f'{page}{key} → scene {ident} · {error}')
    detail = (f'Scenes with a decodable first frame · {len(passed)}. '
              f'Checkpoints used only for reading progress · {tracking}.')
    if issues:
        detail += ' Restore missing files or correct assignments, then reload the panel.'
    return _item('scenes', 'Scene assignments', 'error' if issues else 'ready' if assigned else 'unconfigured',
                 f'{len(assigned) - len(issues)}/{len(assigned)} assignments verified' if assigned else
                 'No projections assigned', detail, [*issues, *(verified[k] for k in pages if k in verified)])


def _walls(master, path, cues):
    from books_to_life.runtime.mapmap_scenes import apply_edited_corners, editable_walls, is_wall_mesh, source_center_x
    walls = editable_walls(master)
    corners = [wall['destination']['vertices'] for wall in walls]
    # Reuse the wall editor's validation of finite, convex, correctly ordered corners.
    # It propagates edits to all scenes, so validate only an in-memory copy.
    apply_edited_corners(deepcopy(master), corners)
    calibration = next(src for src in master['sources'] if src['id'] == walls[0]['sourceId'])
    _media(path, calibration)
    sources = {cue.source: cue.title for cue in cues.values()}
    issues = []
    for source, title in sources.items():
        layers = [layer for layer in master['layers'] if layer.get('sourceId') == source
                  and str(layer.get('visible', True)).lower() == 'true']
        if (len(layers) != 3 or not all(is_wall_mesh(layer) for layer in layers)
                or [layer['destination']['vertices'] for layer in sorted(layers, key=source_center_x)] != corners):
            issues.append(f'{title} · Saved wall geometry differs from the calibration grid.')
    return _item('walls', 'Saved wall layout', 'warning' if issues else 'ready',
                 f'3 walls · {len(sources) - len(issues)}/{len(sources)} layouts match' if sources else
                 '3 saved walls · No assigned scenes',
                 ('Apply the saved layout to all scenes. ' if issues else '') +
                 'Use the grid on the actual walls to confirm physical alignment.', issues)


def _story_project(sessions, passage, master, path, cues):
    from books_to_life.runtime.mapmap_scenes import calibration_meshes
    project = sessions.story_project
    if not project:
        return _item('story_project', 'Selected MapMap project', 'unconfigured',
                     'Using the master project', 'This panel does not prepare a per-book project.')
    current = json.loads(project.path.read_text(encoding='utf-8-sig'))
    sources = {calibration_meshes(master)[0]['sourceId'], *(cue.source for cue in cues.values())}
    expected = {s['id']: (path.parent / s['uri']).resolve() for s in master['sources'] if s['id'] in sources}
    actual = {s['id']: (project.path.parent / s['uri']).resolve() for s in current['sources']}

    def layout(layers):
        return {layer['id']: (layer['sourceId'], layer['source'], layer['destination'], layer.get('visible', True))
                for layer in layers}

    layers = layout(layer for layer in master['layers'] if layer.get('sourceId') in sources)
    matches = (sessions.story_passage == passage == current.get('readingPodStory')
               and current.get('readingPodRevision') and actual == expected
               and layers == layout(current['layers']))
    return _item('story_project', 'Selected MapMap project', 'ready' if matches else 'warning',
                 'Saved project matches this book' if matches else 'Selected project is missing or stale',
                 'Checked the saved story, media paths and wall layers. Confirm the running project in MapMap.'
                 if matches else 'Reselect this book to rebuild its project and load it in MapMap.',
                 [str(project.path)])


def story_checks(sessions, passage, start_page=None):
    """Check local files without triggering an effect, writing the project or contacting MapMap."""
    if not isinstance(passage, str) or passage not in sessions.passages:
        return [_item('book', 'Book and start page', 'error', 'Choose an installed book',
                      'Select a passage in Session setup and check again.')]
    manifest, book = sessions.passages[passage]
    code = book_qr(passage)
    qr_ok = sessions.book_codes.get(code) == passage
    items = [_book(manifest, book, passage, start_page),
             _item('book_qr', 'Book QR label', 'ready' if qr_ok else 'error',
                   'Label maps to this book' if qr_ok else 'Book code mismatch',
                   'Test the physical scanner when the pod is idle. A valid scan starts a reading.'
                   if qr_ok else 'Restart the panel and print the label for this book.', [code])]
    checkpoints = book['checkpoints']
    cues = sessions.mapmap_cues(passage)
    items.append(_sounds(manifest, checkpoints, cues))
    assignments = sessions.assignments.get(passage, {})
    if not sessions.cue or not sessions.cue.has_project_file:
        items.append(_item('scenes', 'Scene assignments', 'unknown' if cues else 'unconfigured',
                           'No master project to inspect', 'Use the Reading Pod launcher for projection checks.'))
        return items
    path = sessions.cue.project
    try:
        master = json.loads(path.read_text(encoding='utf-8-sig'))
    except _INVALID as error:
        items.append(_item('scenes', 'Scene assignments', 'error', 'Cannot read the master project', str(error)))
        return items
    for key, label, check, args in (
        ('scenes', 'Scene assignments', _scenes, (master, path, checkpoints, assignments, cues)),
        ('walls', 'Saved wall layout', _walls, (master, path, cues)),
        ('story_project', 'Selected MapMap project', _story_project, (sessions, passage, master, path, cues)),
    ):
        try:
            items.append(check(*args))
        except (*_INVALID, ImportError, StopIteration) as error:
            items.append(_item(key, label, 'error', f'Could not verify {label.lower()}',
                               f'{str(error) or "Missing calibration data"}. Check {path.name} and reselect the book.'))
    return items
