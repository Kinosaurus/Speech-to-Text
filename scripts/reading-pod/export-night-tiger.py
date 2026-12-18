"""Build the Night Tiger PNG packs and private reading sheet locally."""

from base64 import b64encode
from html import escape
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
STORY = ROOT / 'recordings/library/stories/night_tiger'
GALLERY = ROOT / 'picture-gallery'
BUNDLE = ROOT / 'pod/mapmap'
OUTPUT = ROOT / 'output/Night-Tiger-PNGs'


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def export(output):
    manifest = STORY / 'readers/night_tiger/checkpoints.json'
    if not manifest.is_file():
        raise SystemExit(f'Place the private checkpoint file at {manifest} and rerun.')
    checkpoints = read_json(manifest)['checkpoints']
    assignments = read_json(BUNDLE / 'assignments.json')['assignments']['night_tiger']
    sources = {str(s['id']): s for s in read_json(BUNDLE / 'Reading Pod.mmp')['sources']}
    gallery = {(GALLERY / image['source_video']).resolve(): image
               for image in read_json(GALLERY / 'index.json')['images']
               if image['gallery_id'] == 'night-tiger'}
    scenes = {}
    rows = []
    for checkpoint in checkpoints:
        key = checkpoint['id']
        effect = checkpoint.get('effect') or {}
        if key not in assignments and not effect.get('visual'):
            continue
        if key not in assignments or not effect.get('visual'):
            raise SystemExit('The checkpoint file and scene assignments differ. Check the Night Tiger edition.')
        source = sources[assignments[key]]
        video = (BUNDLE / source['uri']).resolve()
        if video != (manifest.parent / effect['visual']).resolve() or video not in gallery:
            raise SystemExit(f'Check the scene and gallery entry for {key}.')
        number = len(rows) + 1
        page = int(checkpoint['page'])
        title = source['name'].removeprefix('Night Tiger - ')
        png = GALLERY / gallery.pop(video)['file']
        scenes[f'{number:02d} - Page {page:02d} - {title}.png'] = png
        encoded = b64encode(png.read_bytes()).decode('ascii')
        rows.append(
            f'<article><img src="data:image/png;base64,{encoded}" alt="{escape(title)}">'
            f'<div><b>{number:02d} · {escape(title)}</b> &nbsp; Page {page}'
            f'<p>“{escape(checkpoint["checkpoint_text"])}”</p><code>{escape(key)}</code></div></article>'
        )
    if len(rows) != 14 or len(rows) != len(assignments):
        raise SystemExit('Expected 14 Night Tiger cues. Check the private checkpoint file.')

    all_images = {f'01 - Current scenes/{name}': path for name, path in scenes.items()}
    for image in gallery.values():
        all_images[f'02 - Other gallery scenes/{image["title"]}.png'] = GALLERY / image['file']
    all_images['03 - Artwork sheet/projection-art.png'] = STORY / 'cues/projection-art.png'
    output.mkdir(parents=True, exist_ok=True)
    for filename, images in [('Night-Tiger-14-Scenes.zip', scenes), ('Night-Tiger-All-PNGs.zip', all_images)]:
        with ZipFile(output / filename, 'w') as archive:
            for name, path in images.items():
                archive.write(path, name)

    sheet = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Night Tiger · Spoken triggers</title>
<style>
body{font:16px/1.4 "Segoe UI",sans-serif;color:#192846;max-width:850px;margin:auto;padding:1rem}
h1{font:700 26px Georgia,serif;border-bottom:2px solid #192846;padding-bottom:10px}
article{display:grid;grid-template-columns:30% 1fr;gap:22px;align-items:center;
padding:12px 0;border-bottom:1px solid #d7dfe9;break-inside:avoid}
img{width:100%;border-radius:6px}p{font:20px/1.3 Georgia,serif;margin:6px 0}
code,small{font-size:12px;color:#485e7f}
@media screen and (max-width:600px){article{grid-template-columns:1fr;gap:10px}}
@page{size:A4;margin:12mm}
@media print{body{padding:0}section+section{break-before:page}article{padding:3mm 0}p{font-size:14pt}}
</style><body>"""
    for index in (0, 7):
        sheet += '<section><h1>Night Tiger · Spoken triggers</h1>'
        sheet += ''.join(rows[index:index + 7]) + '<small>Reading Pod · Private reference</small></section>'
    (output / 'Night-Tiger-Spoken-Triggers.html').write_text(sheet + '</body></html>', encoding='utf-8')
    print(f'Wrote two PNG archives and a private trigger sheet to {output}')


if __name__ == '__main__':
    export(OUTPUT)
