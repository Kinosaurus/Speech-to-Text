"""Microphone selection and bounded startup for the pod client."""

import hashlib
import locale
import math
import re
import sys
import time
import wave
from collections import Counter, defaultdict, deque
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread


def prepare_stream_audio(source):
    """Reuse ready PCM files; cache conversions without root-level duplicates."""
    source = Path(source).resolve()
    try:
        with wave.open(str(source), 'rb') as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                    audio.getcomptype()) == (1, 2, 16000, 'NONE'):
                return str(source)
    except (wave.Error, EOFError):
        pass
    import av
    digest = hashlib.sha256()
    with source.open('rb') as data:
        for block in iter(lambda: data.read(1024 * 1024), b''):
            digest.update(block)
    cache = Path(__file__).resolve().parents[2] / 'recordings/library/.cache'
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f'{source.stem}-{digest.hexdigest()[:16]}-16k.wav'
    if target.is_file():
        return str(target)
    partial = target.with_suffix('.partial.wav')
    # An explicit Python file handle ensures Windows releases the converted
    # file before the atomic rename, even if PyAV stream objects remain alive.
    with partial.open('wb') as binary, av.open(str(source)) as incoming, \
            av.open(binary, mode='w', format='wav') as outgoing:
        stream = outgoing.add_stream('pcm_s16le', rate=16000)
        stream.layout = 'mono'
        resampler = av.AudioResampler(format='s16', layout='mono', rate=16000)
        for frame in incoming.decode(audio=0):
            frame.pts = None
            for converted in resampler.resample(frame):
                for packet in stream.encode(converted):
                    outgoing.mux(packet)
        for converted in resampler.resample(None):
            for packet in stream.encode(converted):
                outgoing.mux(packet)
        for packet in stream.encode(None):
            outgoing.mux(packet)
    partial.replace(target)
    return str(target)


def input_devices(audio):
    devices = (audio.get_device_info_by_index(index) for index in range(audio.get_device_count()))
    return [device for device in devices if device.get('maxInputChannels', 0) > 0]


@dataclass
class Microphone:
    id: str
    label: str
    devices: list


# PortAudio 19.7's DirectSound and WDM-KS backends don't implement
# blocking reads. DirectSound can even report success without providing
# samples, flooding recognition with buffers as fast as Python can send.
WINDOWS_BLOCKING_INPUTS = ('Windows WASAPI', 'MME')


def _windows_name(device):
    # PyAudio tries the process locale before UTF-8. The panel and its UTF-8
    # client must derive the same name, including non-ASCII manufacturer names.
    name = device['name']
    if isinstance(name, bytes):
        return name.decode('utf-8', errors='replace').strip()
    try:
        return name.encode(locale.getpreferredencoding(False)).decode('utf-8').strip()
    except UnicodeError:
        return name.strip()


def _windows_endpoints(audio, devices):
    by_driver = defaultdict(list)
    for device in devices:
        name = _windows_name(device)
        if name.casefold() == 'microsoft sound mapper - input':
            continue
        if re.match(r'^(Stereo Mix|PC Speaker)(?: \(|$)', name, re.IGNORECASE):
            continue
        driver = audio.get_host_api_info_by_index(device['hostApi'])['name']
        by_driver[driver].append((name, device))

    # Match MME's truncated names to full WASAPI endpoint names.
    groups = defaultdict(lambda: defaultdict(list))
    for driver in WINDOWS_BLOCKING_INPUTS:
        for name, device in by_driver[driver]:
            key = name.casefold()
            if driver == 'MME' and len(name) == 31 and key not in groups:
                matches = [full for full in groups if full.startswith(key)]
                if len(matches) > 1:
                    continue
                if matches:
                    key = matches[0]
            groups[key][driver].append((name, device))
    return groups


def microphone_choices(audio):
    """Resolve panel choices again at capture time, even if device indexes changed."""
    devices = input_devices(audio)
    if sys.platform != 'win32':
        return [Microphone(str(d['index']), microphone_label(audio, d), [d]) for d in devices]
    choices = []
    for key, interfaces in _windows_endpoints(audio, devices).items():
        # Keep identically named devices on the same driver distinct. Only
        # switch drivers when the name identifies one endpoint unambiguously.
        primary = max(interfaces.values(), key=len)
        if len(primary) > 1 and len(interfaces.get('MME', ())) == len(primary):
            # Use MME's rate conversion when we can't safely match devices
            # across drivers by name.
            primary = interfaces['MME']
        for number, (name, device) in enumerate(primary, 1):
            identity = f'{key}\0{number}\0{len(primary)}'
            ident = 'mic-' + hashlib.sha256(identity.encode()).hexdigest()[:16]
            if len(primary) > 1:
                choices.append(Microphone(ident, f'{name} ({number})', [device]))
                continue
            label = re.sub(r'^Microphone \((.+)\)$', r'\1', name)
            if label.startswith('Microphone Array ('):
                label = 'Microphone Array'
            choices.append(Microphone(ident, label, [entries[0][1] for entries in interfaces.values()]))

    labels = Counter(choice.label for choice in choices)
    for choice in choices:
        if labels[choice.label] > 1:
            choice.label = _windows_name(choice.devices[0])
    return choices


def microphone_label(audio, device):
    driver = audio.get_host_api_info_by_index(device['hostApi'])['name']
    return f"{device['name']} ({driver}, input {device['index']})"


def select_input_device(audio, selection=None):
    if selection is None or str(selection).casefold() == 'default':
        return audio.get_default_input_device_info()
    devices = input_devices(audio)
    if str(selection).isdigit():
        matches = [device for device in devices if device['index'] == int(selection)]
    else:
        matches = [device for device in devices
                   if str(selection).casefold() in device['name'].casefold()]
    if not matches:
        raise ValueError(f'No input microphone matches {selection!r}. Use --list_input_devices.')
    if len(matches) > 1:
        raise ValueError(f'Multiple microphones match {selection!r}. Use a device index from --list_input_devices.')
    return matches[0]


def _selected_microphone(audio, selection):
    if isinstance(selection, str) and re.fullmatch(r'mic-[0-9a-f]{16}', selection):
        for choice in microphone_choices(audio):
            if choice.id == selection:
                return choice
        raise ValueError('The selected microphone is disconnected. Reconnect it or choose another microphone.')
    device = select_input_device(audio, selection)
    if sys.platform == 'win32':
        # An explicit CLI index or an older panel can bypass grouped choices.
        driver = audio.get_host_api_info_by_index(device['hostApi'])['name']
        if driver not in WINDOWS_BLOCKING_INPUTS:
            raise ValueError(f'{driver} does not support blocking microphone reads. '
                             'Choose a Windows WASAPI or MME input.')
        if selection is None or str(selection).casefold() == 'default':
            for choice in microphone_choices(audio):
                if any(d['index'] == device['index'] for d in choice.devices):
                    return choice
    return Microphone(str(device['index']), device['name'], [device])


def configure_microphone(client, selection=None, chunk=4096):
    microphone = _selected_microphone(client.p, selection)
    # WhisperLive opens the default microphone during construction. Reopen only
    # when a different device/buffer was requested or the initial open failed.
    if selection is None and chunk == client.chunk and client.stream is not None:
        return {**client.p.get_default_input_device_info(), 'label': microphone.label}
    if client.stream is not None:
        client.stream.stop_stream()
        client.stream.close()
        client.stream = None
    client.chunk = chunk
    last_error = None
    for device in microphone.devices:
        try:
            if microphone.id.startswith('mic-') and not client.p.is_format_supported(
                    client.rate, input_device=device['index'], input_channels=client.channels,
                    input_format=client.format):
                continue
            client.stream = client.p.open(
                format=client.format, channels=client.channels, rate=client.rate,
                input=True, input_device_index=int(device['index']),
                frames_per_buffer=chunk,
            )
            return {**device, 'label': microphone.label}
        except (ValueError, OSError) as error:
            last_error = error
    detail = f' {last_error}' if last_error else ''
    raise OSError(f'Could not open {microphone.label} at {client.rate:g} Hz. '
                  f'Check the connection and close other apps using the microphone.{detail}') from last_error


def microphone_peak_dbfs(frames):
    """Peak of signed 16-bit PCM, with a -60 dBFS display floor."""
    import numpy as np
    samples = np.frombuffer(frames, dtype=np.int16)
    # Convert before negating so -32768 doesn't overflow.
    peak = max(int(samples.max(initial=0)), -int(samples.min(initial=0)))
    return max(-60, round(20 * math.log10(peak / 32768))) if peak else -60


@contextmanager
def microphone_meter(report):
    """Keep only recent buffers. Capture never waits for computation or output."""
    pending = deque(maxlen=4)
    stopped = Event()

    def publish():
        while not stopped.wait(0.08):
            count = len(pending)
            if count:
                peak = max(microphone_peak_dbfs(pending.popleft()) for _ in range(count))
                try:
                    report(peak)
                except OSError:
                    return  # Losing the display shouldn't interrupt a reading.

    worker = Thread(target=publish, name='mic-level', daemon=True)
    worker.start()
    try:
        yield pending.append
    finally:
        stopped.set()
        worker.join(timeout=0.2)


@contextmanager
def save_microphone_audio(client, destination, *, report_level=None):
    """Optionally record or meter the exact PCM frames sent for recognition."""
    if destination is None and report_level is None:
        yield
        return

    stream = client.stream
    read = stream.read
    with ExitStack() as stack:
        meter = stack.enter_context(microphone_meter(report_level)) if report_level is not None else None
        recording = None
        if destination is not None:
            path = Path(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            recording = stack.enter_context(wave.open(str(path), 'wb'))
            recording.setnchannels(client.channels)
            recording.setsampwidth(2)
            recording.setframerate(client.rate)

        def read_and_save(*args, **kwargs):
            frames = read(*args, **kwargs)
            if meter:
                meter(frames)
            if recording:
                recording.writeframes(frames)
            return frames

        stream.read = read_and_save
        try:
            yield
        finally:
            stream.read = read


def wait_for_server(client, timeout=180, stopping=None):
    """Wait without WhisperLive's busy spin, including model loading time."""
    deadline = time.monotonic() + timeout
    while not all(connection.recording for connection in client.clients):
        if stopping is not None and stopping.is_set():
            return
        for connection in client.clients:
            if connection.server_error or connection.waiting:
                detail = getattr(connection, 'error_message', None)
                if isinstance(detail, (str, Exception)) and detail:
                    raise ConnectionError(f'Recognition server error. {str(detail)[:400]}')
                raise ConnectionError('Recognition server rejected the session. Check the server logs.')
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Recognition server was not ready after {timeout:g}s. Check its address and logs.')
        time.sleep(0.05)
