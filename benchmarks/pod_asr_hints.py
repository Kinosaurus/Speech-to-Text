"""Offline alternatives to sentence-level Nemotron boosting."""
import re

from books_to_life.runtime.nemo_parakeet import hint_phrases


def short_hints(hotwords, max_words=3):
    """Limit ordered context without giving the decoder overlapping phrases.

    Balance groups so that a four-word line becomes two pairs rather than
    a triple followed by an isolated final word. Keep checkpoint boundaries.
    """
    if not 1 <= max_words <= 3:
        raise ValueError("Expected a span of one to three words.")
    seen = set()
    result = []
    for sentence in hint_phrases(hotwords):
        words = sentence.split()
        groups = (len(words) + max_words - 1) // max_words
        size, extra = divmod(len(words), groups)
        start = 0
        for index in range(groups):
            stop = start + size + int(index < extra)
            phrase = " ".join(words[start:stop])
            start = stop
            if phrase.casefold() not in seen:
                result.append(phrase)
                seen.add(phrase.casefold())
                if len(result) == 32:
                    return ", ".join(result)
    return ", ".join(result) or None


def _tail(text):
    return re.findall(r"[a-z0-9]+", text.casefold())[-3:]


def corroborated_hits(full, short, sentences, *, require_ending=True):
    """Simulate two independent trackers with a common audio clock, one recording.

    Accept short-hint hits directly. For a full-hint hit, require two matching
    words in the same positions among the last three, including one of the
    final two words of the sentence by default. The short decoder may catch up for up to
    eight 160 ms steps. Never use its future text to release
    a hit at an earlier time. A later checkpoint supersedes pending earlier ones.
    """
    events = {}
    for mode, stream in (("full", full), ("short", short)):
        for t, text, final in stream["events"]:
            if not final:
                events.setdefault(t, {})[mode] = _tail(text)
        for index, t, final in stream["fired"]:
            if not final:
                if mode not in events.get(t, {}):
                    raise ValueError("Missing live transcript for checkpoint")
                events[t][mode + "_hit"] = index

    position = 0
    pending = None
    short_tail = []
    for t, update in sorted(events.items()):
        short_tail = update.get("short", short_tail)
        if update.get("full_hit", 0) > position:
            pending = update["full_hit"], t, update["full"]
        hit = update.get("short_hit", 0)
        if hit > position:
            position = hit
            yield position, t, "short"
        if pending is None:
            continue
        index, start, tail = pending
        if index <= position or round(t - start, 3) > 1.28:
            pending = None
            continue
        matched = [a for a, b in zip(reversed(tail), reversed(short_tail)) if a == b]
        ending = _tail(sentences[index - 1])[-2:]
        if hit <= 0 and len(matched) >= 2 and (not require_ending or any(word in ending for word in matched)):
            position = index
            pending = None
            yield position, t, "both"
