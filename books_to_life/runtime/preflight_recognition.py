"""Bounded, local recognition checks. Never captures or plays microphone audio."""
import json
import socket
from time import monotonic

import websocket


def check_external(port, label):
    endpoint = f'127.0.0.1:{port}'
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=2):
            return dict(state='unknown', summary=f'Port {port} accepts connections',
                        detail=f'{endpoint} accepted a TCP connection. Start a reading to verify {label} and transcription.')
    except OSError as error:
        return dict(state='error', summary=f'Cannot connect on port {port}',
                    detail=f'Start the {label} server on {endpoint} and check again. {error}')


def _test_audio(connection, uid, dual):
    """Exercise the real streaming path and its final response without a recording."""
    samples = 10240
    end = samples / 16000
    connection.send_binary(bytes(samples * 4))  # little-endian float32 silence
    connection.send_binary(b'END_OF_AUDIO')
    deadline = monotonic() + 8
    complete = False
    while monotonic() < deadline:
        connection.settimeout(max(.01, deadline - monotonic()))
        data = json.loads(connection.recv())
        if not isinstance(data, dict) or data.get('uid') != uid:
            raise ValueError('Unexpected response to the test audio.')
        if data.get('status') == 'ERROR':
            raise ValueError(str(data.get('message', 'Audio rejected'))[:200])
        if data.get('message') == 'STREAM_DONE':
            if not complete:
                raise ValueError('The stream ended without confirming all 640 ms of test audio.')
            return
        if 'segments' in data:
            streams = ['segments', 'short_segments'] if dual else ['segments']
            complete = all(
                isinstance(data.get(key), list) and len(data[key]) == 1 and isinstance(data[key][0], dict)
                and data[key][0].get('completed') is True and data[key][0].get('end') == end
                for key in streams
            )
    raise TimeoutError('No completion response to the test audio.')


def probe_nemo(port, backend, uid, *, mode='original', test_audio=False, connect=websocket.create_connection):
    endpoint = f'127.0.0.1:{port}'
    connection = None
    dual = backend == 'nemotron' and mode == 'dual'
    stage = 'connection'
    began = monotonic()
    try:
        connection = connect(
            f'ws://{endpoint}', timeout=5 if test_audio else 3, http_no_proxy=['127.0.0.1'],
        )
        options = {'uid': uid, 'model': backend, 'language': 'en'}
        if backend == 'nemotron':
            options['nemotron_mode'] = mode
            if dual:
                options['short_opening'] = True
        stage = 'model handshake'
        connection.send(json.dumps(options))
        reply = json.loads(connection.recv())
        if not isinstance(reply, dict) or reply.get('uid') != uid:
            raise ValueError('Unexpected session ID or server response.')
        if reply.get('status') == 'ERROR':
            raise ValueError(str(reply.get('message', 'The server rejected the connection.'))[:200])
        if reply.get('message') != 'SERVER_READY' or reply.get('backend') != backend:
            raise ValueError(f'Expected SERVER_READY for {backend}. Check which model is running.')
        if backend == 'nemotron':
            profile = 'Dual 1.3 / 1.0' if dual else 'Original 1.3'
            if (reply.get('nemotron_mode') != mode or reply.get('boost') != 1.3 or reply.get('chunk_ms') != 160
                    or (dual and (type(reply.get('short_boost')) not in (int, float)
                                  or reply['short_boost'] != 1.0 or reply.get('short_opening') is not True))
                    or (not dual and ('short_boost' in reply or reply.get('short_opening', False) is not False))):
                raise ValueError(f'Nemotron did not confirm {profile} at 160 ms. Restart the updated recognition server.')
            summary = f'{profile} · 160 ms'
        elif type(reply.get('chunk_ms')) is int and type(reply.get('right_ms')) is int:
            summary = f'{reply["chunk_ms"]} ms updates · {reply["right_ms"]} ms lookahead'
        else:
            summary = 'Parakeet NeMo responded'
        detail = f'SERVER_READY from {endpoint}. {summary}.'
        if test_audio:
            stage = 'audio test'
            _test_audio(connection, uid, dual)
            duration = round((monotonic() - began) * 1000)
            detail += (f' Completed a 640 ms synthetic silence stream in {duration} ms including connection and flush. '
                       'This verifies the audio path. Live recognition accuracy and effect timing still need a reading.')
        return dict(state='ready', summary=summary, detail=detail)
    except ConnectionRefusedError:
        return dict(state='error', summary='Server offline',
                    detail=f'No server accepted a connection at {endpoint}. Start the recognition server and wait for Ready.')
    except (TimeoutError, websocket.WebSocketTimeoutException):
        return dict(state='error', summary=f'Timed out during {stage}',
                    detail=f'{endpoint} did not respond in time. Allow GPU warm-up to finish, then check again.')
    except (ValueError, OSError, websocket.WebSocketException) as error:
        return dict(state='error', summary=f'Failed during {stage}',
                    detail=f'{endpoint} · {error or "The server closed the connection."}')
    finally:
        if connection is not None:
            try:
                connection.close(timeout=.5)
            except (OSError, websocket.WebSocketException):
                pass
