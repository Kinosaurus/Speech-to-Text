"""Replay schedules using the panel's causal speech pause detector."""

from books_to_life.runtime.pasketti_vad import (
    CONTEXT, FRAME, MIN_BURST, PACKET, QUIET, RATE, STARTUP, SpeechClock, SpeechStream, sessions,
)


def scheduled(scores, samples):
    """Read only complete frames available at each 80 ms trigger opportunity."""
    if len(scores) != samples // FRAME:
        raise ValueError('VAD score count disagrees with PCM length')
    clock = SpeechClock()
    for stop in range(PACKET, samples + 1, PACKET):
        if clock.tick(stop, scores[clock.frames:stop // FRAME]):
            yield stop


def speech_pauses(pcm):
    yield from scheduled(SpeechStream().feed(pcm), len(pcm) // 2)


def hybrid_pauses(energy, speech):
    """Keep every energy trigger and fill gaps without rechecking the same pause.

    Coalesce a VAD trigger within 320 ms *after* an existing trigger. Never
    consult future energy decisions to decide whether a VAD trigger survives.
    """
    old = iter(energy)
    upcoming = next(old, None)
    previous = None
    for tick in speech:
        while upcoming is not None and upcoming <= tick:
            yield upcoming
            previous = upcoming
            upcoming = next(old, None)
        if previous is None or tick - previous > 4 * PACKET:
            yield tick
            previous = tick
    if upcoming is not None:
        yield upcoming
    yield from old
