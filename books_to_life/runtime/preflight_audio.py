"""Read-only panel checks. Never open an audio stream or start a recognizer."""

from contextlib import nullcontext
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zlib

WORKER_TIMEOUT_SECONDS = 25


def _item(key, label, state, summary, detail, *notes):
    return dict(id=key, label=label, state=state, summary=summary, detail=detail, notes=list(notes))


def _microphone(audio, selection, sample_format):
    from books_to_life.runtime.audio_runtime import _selected_microphone

    notes = []
    try:
        mic = _selected_microphone(audio, selection)
        for device in mic.devices:
            index = int(device['index'])
            driver = audio.get_host_api_info_by_index(device['hostApi'])['name']
            try:
                if audio.is_format_supported(16000, input_device=index, input_channels=1,
                                             input_format=sample_format):
                    source = 'System default' if selection in (None, 'default') else 'Selected microphone'
                    return _item('microphone', 'Microphone', 'ready', '16 kHz mono input supported',
                                 f'{source} · {mic.label} · {driver}, input {index}. '
                                 'Check the live level and transcript when reading. No audio was captured.', *notes)
            except (OSError, ValueError) as error:
                notes.append(f'{driver}, input {index} · {error}')
        return _item('microphone', 'Microphone', 'error', 'Required input format unavailable',
                     f'{mic.label} did not report 16 kHz, mono, 16-bit PCM support. '
                     'Choose another input or reconnect the receiver.', *notes)
    except (OSError, ValueError, KeyError) as error:
        return _item('microphone', 'Microphone', 'error', 'Microphone unavailable',
                     'Reconnect the input or choose another microphone in Session setup.', str(error))


def _output(audio, sample_format):
    from books_to_life.runtime.sound_player import RATE

    try:
        device = audio.get_default_output_device_info()
        index = int(device['index'])
        driver = audio.get_host_api_info_by_index(device['hostApi'])['name']
        if not audio.is_format_supported(RATE, output_device=index, output_channels=2,
                                         output_format=sample_format):
            raise ValueError('Unsupported stereo format')
        return _item('sound_output', 'Local sound output', 'ready', f'{RATE / 1000:g} kHz stereo supported',
                     f'{device["name"]} · {driver}, output {index}. '
                     'Use Test checkpoint to check volume, routing and audibility.')
    except (OSError, ValueError, KeyError) as error:
        return _item('sound_output', 'Local sound output', 'warning', 'Check default speakers',
                     f'Could not confirm {RATE / 1000:g} kHz stereo output for local effects. '
                     'Select the intended default audio output and retry.', str(error))


def _devices(microphone, device_lock):
    try:
        import pyaudio
        with device_lock if device_lock is not None else nullcontext():
            audio = pyaudio.PyAudio()
            try:
                return [_microphone(audio, microphone, pyaudio.paInt16), _output(audio, pyaudio.paInt16)]
            finally:
                audio.terminate()
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        return [_item('microphone', 'Microphone', 'error', 'Audio driver unavailable',
                      'Check PyAudio and system sound settings, then retry.', str(error)),
                _item('sound_output', 'Local sound output', 'unknown', 'No audio device list',
                      'Retry after resolving the audio driver issue.')]


def _storage(root, save):
    folder = root / 'output/operator-sessions'
    existing = folder
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    try:
        if not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
            raise OSError(f'No directory write access reported for {existing}.')
        free = shutil.disk_usage(existing).free
    except OSError as error:
        return _item('storage', 'Session storage', 'error', 'Check the recording folder',
                     f'Check permissions and disk access for {folder}.', str(error))
    wav_size = 16000 * 2 * 60 * 15 + 44
    state = 'error' if not free else 'warning' if save and free < wav_size else 'ready'
    detail = 'Local transcript and WAV enabled. 15 minutes of audio takes about 29 MB.' if save else (
        'A local transcript is saved. WAV recording is off.')
    if state != 'ready':
        detail += ' Free up space before reading.'
    size = f'{free / 1e9:.2f} GB' if free >= 1e9 else f'{free / 1e6:.1f} MB'
    return _item('storage', 'Session storage', state, f'{size} free',
                 detail, f'Destination · {folder}', 'Checked directory access and free space without creating a file.')


def _keen_assets(sdk):
    from books_to_life.cli.keen_bridge import SDK_FILES

    issues = []
    entries = 0
    for name in SDK_FILES:
        path = sdk / name
        try:
            with path.open('rb') as stream:
                header = stream.read(128)
            if not header.strip() or header.startswith((b'version https://git-lfs', b'<!DOCTYPE', b'<html')):
                raise ValueError('Invalid file header')
            if name.endswith('.wasm') and header[:8] != b'\0asm\x01\0\0\0':
                raise ValueError('Invalid WebAssembly header')
            if name.endswith('.tgz'):
                # Walk the entire archive without extracting model contents.
                with tarfile.open(path, 'r:gz') as bundle:
                    entries = sum(1 for member in bundle if member.isfile() and member.size)
                    if not entries:
                        raise ValueError('Empty model archive')
        except (OSError, EOFError, tarfile.TarError, zlib.error, ValueError) as error:
            issues.append(f'{name} · {error}')
    if issues:
        return _item('keen_assets', 'KeenASR files', 'warning', 'KeenASR may be unavailable',
                     'Check KEENASR_SDK_DIR and reinstall missing or invalid files. '
                     'The panel can fall back to Nemotron.', *issues)
    return _item('keen_assets', 'KeenASR files', 'ready', f'{len(SDK_FILES)} SDK and model files found',
                 f'Checked local file headers and {entries} model archive entries. '
                 'SDK initialization and transcript callbacks require a live experience.',
                 f'SDK folder · {sdk}')


def _worker_probe(revision):
    """Run in the helper environment, with no model loading, writes or downloads."""
    cache = Path.home() / '.cache/pod-pasketti/phonetic' / revision
    missing = [name for name in ('numpy', 'transformers', 'safetensors') if find_spec(name) is None]
    torch = find_spec('torch')
    if not torch or not torch.origin or not (Path(torch.origin).parent / 'lib/libtorch_cuda.so').is_file():
        missing.append('CUDA build of PyTorch')
    for filename in ('config.json', 'preprocessor_config.json', 'tokenizer_config.json', 'vocab.json'):
        path = cache / filename
        try:
            valid = path.is_file() and json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            valid = False
        if not valid:
            missing.append(filename)
    weights = cache / 'model.safetensors'
    if not weights.is_file() or not weights.stat().st_size:
        missing.append(weights.name)
    elif 'safetensors' not in missing:
        # Validate the tensor index and its bounds without loading any weights.
        from safetensors import safe_open
        with safe_open(str(weights), framework='np') as index:
            if not index.keys():
                missing.append(weights.name)
    # Query the driver directly. Loading all of torch can itself take longer
    # than the setup check has available on a cold or busy pod.
    gpu = None
    if os.environ.get('CUDA_VISIBLE_DEVICES') not in ('', '-1'):
        import ctypes
        driver = ctypes.CDLL('libcuda.so.1')
        device = ctypes.c_int()
        name = ctypes.create_string_buffer(256)
        if (driver.cuInit(0) == 0 and driver.cuDeviceGet(ctypes.byref(device), 0) == 0
                and driver.cuDeviceGetName(name, len(name), device) == 0):
            gpu = name.value.decode(errors='replace')
    return {'missing': missing, 'gpu': gpu}


def _worker_result():
    from books_to_life.runtime.pasketti_worker import REVISION

    script = Path(__file__).resolve()
    if sys.platform == 'win32':
        # The Pasketti worker uses Ubuntu even when NeMo uses another distro.
        command = ['wsl.exe', '-d', 'Ubuntu', '--exec', 'bash', '-c',
                   'exec ~/.venvs/pod-pasketti-test/bin/python -IB preflight_audio.py "$1"', 'probe', REVISION]
    else:
        venv = Path.home() / '.venvs/pod-pasketti-test/bin/python'
        command = [str(venv) if venv.is_file() else sys.executable, '-IB', script.name, REVISION]
    result = subprocess.run(command, cwd=script.parent, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            timeout=WORKER_TIMEOUT_SECONDS, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise OSError((result.stderr or result.stdout).replace('\0', '').strip()[-320:])
    return json.loads(result.stdout.strip().splitlines()[-1])


def _pasketti(distro):
    missing = [name for name in ('numpy', 'onnxruntime') if find_spec(name) is None]
    package = find_spec('faster_whisper')
    if package is None or not package.origin:
        missing.append('faster-whisper')
    else:
        assets = Path(package.origin).parent / 'assets'
        for name in ('silero_encoder_v5.onnx', 'silero_decoder_v5.onnx'):
            path = assets / name
            try:
                available = path.is_file() and path.stat().st_size
            except OSError:
                available = False
            if not available:
                missing.append(name)
    if missing:
        return _item('pasketti', 'Pasketti helper', 'warning', 'Pause detection files missing',
                     'Restore requirements-asr.txt in the panel environment. Nemotron can continue alone.',
                     'Missing · ' + ', '.join(missing))
    environment = 'Ubuntu WSL' if sys.platform == 'win32' else 'Linux'
    if sys.platform == 'win32' and distro != 'Ubuntu':
        environment += f' (NeMo uses {distro})'
    try:
        probe = _worker_result()
        if probe['missing'] or not probe['gpu']:
            problems = list(probe['missing'])
            if not probe['gpu']:
                problems.append('CUDA GPU')
            return _item('pasketti', 'Pasketti helper', 'warning', 'Worker dependencies unavailable',
                         f'Check the helper environment, cached model and GPU in {environment}. '
                         'Nemotron can continue alone.', 'Missing or invalid · ' + ', '.join(problems))
    except subprocess.TimeoutExpired:
        return _item('pasketti', 'Pasketti helper', 'unknown', 'Helper check timed out',
                     f'No result from {environment} within {WORKER_TIMEOUT_SECONDS} seconds. '
                     'Retry when the environment is running.')
    except (OSError, IndexError, ValueError, KeyError, TypeError) as error:
        return _item('pasketti', 'Pasketti helper', 'warning', 'Could not verify the helper',
                     f'Check the pod-pasketti-test environment in {environment}. '
                     'Nemotron can continue alone.', str(error))
    return _item('pasketti', 'Pasketti helper', 'ready', 'Helper files and CUDA detected',
                 f'{environment} · {probe["gpu"]}. Found the Silero and cached model files. '
                 'Check Pasketti status during reading to confirm worker startup.')


def audio_checks(microphone, *, keen, sdk, root, save, distro='Ubuntu', device_lock=None):
    results = _devices(microphone, device_lock)
    results.append(_storage(Path(root), save))
    if keen:
        results.extend((_keen_assets(Path(sdk)), _pasketti(distro)))
    return results


if __name__ == '__main__':
    print(json.dumps(_worker_probe(sys.argv[1])))
