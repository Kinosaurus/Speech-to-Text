"""GPU-only Nemotron and Parakeet server with live phrase hints (Linux/WSL)."""
import argparse
import json
import math
import os
from pathlib import Path
import threading

import numpy as np
from websockets.sync.server import serve
from websockets.exceptions import ConnectionClosed

from books_to_life.context.book_context import CONTEXT_PROTOCOL_VERSION, parse_context_message
from books_to_life.matching.opening_activity import OpeningActivity, OpeningClock
from books_to_life.runtime.nemo_parakeet import NemoParakeetSession, hint_phrases, load_model
from books_to_life.runtime.nemo_defaults import CHUNK_MS, RIGHT_MS, MIC_PACKET_SAMPLES, NEMO_MODELS


def warm_model(model,chunk_ms,right_ms,boost):
    """Initialize CUDA inference before readiness, without microphone input."""
    session=NemoParakeetSession(model,chunk_ms,right_ms,boost)
    try:
        session.set_hints(None)
        session.feed(np.zeros(32000,dtype=np.float32))
        session.finish()
    finally:
        session.close()


def _session_hints(data, mode, *, initial=False):
    """Validate both phrase sets before modifying either decoder."""
    full = data.get('hotwords')
    hint_phrases(full)
    if mode != 'dual':
        if mode == 'original' and 'short_hotwords' in data:
            raise ValueError('Short hints require dual Nemotron.')
        return {}
    if initial and 'hotwords' not in data and 'short_hotwords' not in data:
        return {'short_phrases': None}
    if 'hotwords' not in data or 'short_hotwords' not in data:
        raise ValueError('A dual update needs both hotwords and short_hotwords.')
    short = data.get('short_hotwords')
    hint_phrases(short)
    return {'short_phrases': short}


def handle_connection(socket, factory, lock, max_seconds=3600, backend='parakeet-nemo'):
    uid = None
    session = None
    acquired = False
    def send(**data):
        socket.send(json.dumps({'uid': uid, **data}))
    try:
        options = json.loads(socket.recv(timeout=30))
        uid = options['uid']
        if options.get('model') != backend:
            raise ValueError(f'Use --model {backend} with this server.')
        if options.get('language') not in (None, 'en') or options.get('task') == 'translate' or options.get('enable_translation'):
            raise ValueError('English transcription only.')
        mode = options.get('nemotron_mode')
        if 'nemotron_mode' in options and (backend != 'nemotron' or mode not in ('dual', 'original')):
            raise ValueError('Choose dual or original mode with the Nemotron model.')
        dual = mode == 'dual'
        short_opening = options.get('short_opening', False)
        if type(short_opening) is not bool or (short_opening and not dual):
            raise ValueError('Short opening checks require dual Nemotron and a boolean flag.')
        activity = OpeningActivity() if short_opening else None
        extra = _session_hints(options, mode, initial=True)
        acquired = lock.acquire(blocking=False)
        if not acquired:
            raise ValueError('Another reading session is active.')
        session = factory(nemotron_mode=mode) if mode else factory()
        session.set_hints(options.get('hotwords'), **extra)
        configuration = getattr(session, 'configuration', {})
        ready = dict(configuration) if isinstance(configuration, dict) else {}
        if short_opening:
            ready['short_opening'] = True
        send(message='SERVER_READY', backend=backend, **ready)
        send(type='book_context_capabilities', version=CONTEXT_PROTOCOL_VERSION, hint_mode='phrases')
        revision = 0
        samples = 0
        previous = ('', '')
        clock = OpeningClock() if short_opening else None

        def transcript(snapshot, final=False):
            nonlocal previous, activity

            def segments(text):
                return [{'start': 0, 'end': samples / 16000, 'text': text, 'completed': final}]

            if dual:
                full, short = snapshot
                changed = [full != previous[0], short != previous[1]]
                if not final and not any(changed) and (clock is None or samples != clock.next_sample):
                    return
                primary = segments(full)
                if activity is not None and not final:
                    clock.observe(snapshot, samples)
                    if clock.active:
                        primary[0]['opening_activity'] = activity.snapshot()
                    else:
                        activity = None
                send(segments=primary, short_segments=segments(short), nemo_changed=changed)
                previous = snapshot
            else:
                send(segments=segments(snapshot))

        for packet in socket:
            if isinstance(packet, str):
                try:
                    new_revision, hints = parse_context_message(packet)
                    if new_revision <= revision:
                        raise ValueError('Hint revisions must increase within this session.')
                    extra = _session_hints(json.loads(packet), mode)
                    if not dual:
                        session.set_hints(hints.hotwords)
                except (ValueError, TypeError) as error:
                    send(status='WARNING', message=str(error))
                    continue
                # A backend failure while swapping the graphs must end the
                # session rather than letting the decoders run out of sync.
                if dual:
                    session.set_hints(hints.hotwords, **extra)
                revision = new_revision
                send(type='book_context_ack', revision=revision)
                print(f'[BOOK_CONTEXT] Applied revision {revision}', flush=True)
                continue
            if packet == b'END_OF_AUDIO':
                transcript(session.finish(), final=True)
                send(message='STREAM_DONE')
                return
            if not isinstance(packet, bytes) or len(packet) % 4:
                raise ValueError('Expected mono float32 audio at 16 kHz.')
            audio = np.frombuffer(packet, dtype='<f4').copy()
            if not np.isfinite(audio).all():
                raise ValueError('Audio must contain finite samples.')
            if samples + len(audio) > max_seconds * 16000:
                raise ValueError('Session duration limit exceeded.')
            # A file client can send more than one mic packet in a frame.
            # Keep the audio clock aligned with the actual decoder update.
            size = MIC_PACKET_SAMPLES if mode else max(1, len(audio))
            start = 0
            while start < len(audio):
                # Split irregular WebSocket frames at each audio-clock check.
                # Activity must never include samples after that check.
                count = size
                if clock is not None and clock.next_sample is not None:
                    count = min(count, clock.next_sample - samples)
                block = audio[start:start + count]
                start += len(block)
                samples += len(block)
                if activity is not None:
                    activity.feed(block)
                for snapshot in session.feed(block):
                    transcript(snapshot)
                # A revision on this block already handled its check.
                if clock is not None and samples == clock.next_sample:
                    transcript(previous)
    except ConnectionClosed:
        pass
    except Exception as error:
        import traceback
        traceback.print_exc()
        try:
            send(status='ERROR', message=str(error))
        except ConnectionClosed:
            pass
    finally:
        try:
            if session is not None:
                session.close()
        finally:
            if acquired:
                lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-path', type=Path, required=True)
    parser.add_argument('--backend', choices=NEMO_MODELS, default='parakeet-nemo')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=9097)
    parser.add_argument('--chunk-ms', type=int, default=CHUNK_MS)
    parser.add_argument('--right-ms', type=int, default=RIGHT_MS)
    parser.add_argument('--boost', type=float, default=1.0)
    parser.add_argument('--max-seconds', type=int, default=3600)
    args = parser.parse_args()
    if not args.model_path.is_file():
        parser.error('Download the selected backend’s .nemo checkpoint first.')
    if args.backend == 'nemotron' and args.chunk_ms not in (80, 160, 560, 1120):
        parser.error('Nemotron supports trained chunk sizes 80, 160, 560 or 1120 ms.')
    if args.backend == 'parakeet-nemo' and any(x <= 0 or x % 80 or x > 1040 for x in (args.chunk_ms, args.right_ms)):
        parser.error('Chunk/right context must be multiples of 80 ms between 80 and 1040.')
    if not math.isfinite(args.boost) or not 0 <= args.boost <= 5 or args.max_seconds < 1:
        parser.error('Boost must be between 0 and 5; session limit must be positive.')
    os.environ.setdefault('PYTORCH_CUDA_ALLOC_CONF', 'expandable_segments:True')
    import torch
    torch.set_num_threads(2)
    if args.backend == 'nemotron':
        from books_to_life.runtime.nemotron import load_model as load_nemotron, NemotronSession
        model = load_nemotron(args.model_path, chunk_ms=args.chunk_ms)
        def factory(*, nemotron_mode=None):
            return NemotronSession(model, chunk_ms=args.chunk_ms, boost=args.boost, nemotron_mode=nemotron_mode)

        print(f'[ASR] Nemotron CUDA, bfloat16; {args.chunk_ms} ms chunks; legacy client boost={args.boost}',
              flush=True)
    else:
        model = load_model(args.model_path, args.chunk_ms, args.right_ms)
        factory = lambda: NemoParakeetSession(model, args.chunk_ms, args.right_ms, args.boost)
        print(f'[ASR] Parakeet Unified CUDA {torch.cuda.get_device_name()}, bfloat16; phrase boosting={args.boost}', flush=True)
        print(f'[ASR] Buffered streaming: 5600 ms left, {args.chunk_ms} ms chunk, {args.right_ms} ms right.', flush=True)
    lock = threading.Lock()
    print('[ASR] Warming CUDA with two seconds of synthetic silence before readiness.',flush=True)
    if args.backend == 'nemotron':
        session = factory()
        try:
            session.feed(np.zeros(32000, dtype=np.float32))
            session.finish()
        finally:
            session.close()
    else:
        warm_model(model,args.chunk_ms,args.right_ms,args.boost)
    with serve(lambda ws: handle_connection(ws, factory, lock, args.max_seconds, backend=args.backend),
               args.host, args.port, max_size=65536) as server:
        print(f'[READY] ws://{args.host}:{args.port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
