"""Shared live and replay rules for paired Nemotron hypotheses."""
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


def _tail(text, count=3):
    return re.findall(r"[a-z0-9]+", text.casefold())[-count:]


def _missing_coda(word, heard):
    """Allow a consonant and vowel onset with one or two final consonants lost."""
    # The NeMo-only environment can still use the original hints without CMUdict.
    from books_to_life.matching.phonetic_endpoint import VOWELS, pronunciations

    # CMUdict pronounces a lone letter such as "b" as the word "bee".
    # Treat it as a possible fragment, not evidence of a spoken vowel.
    if word == heard or len(heard) < 2 or not heard.isalpha():
        return False
    for prefix in pronunciations(heard):
        if len(prefix) < 2 or prefix[0] in VOWELS or not VOWELS.intersection(prefix):
            continue
        for target in pronunciations(word):
            remainder = target[len(prefix):]
            if (target[:len(prefix)] == prefix and 1 <= len(remainder) <= 2
                    and VOWELS.isdisjoint(remainder)):
                return True
    return False


def _recover_ending(reference, full, short):
    if len(reference) == 1:
        # The cue may be just outside the normal three-word window.
        for length in (3, 4, 5):
            if (len(full) >= length and full[-length] == reference[0]
                    and full[-length:] == short[-length:]):
                return "single"
    if len(reference) >= 4 and full[-4:] == reference[-4:] and short:
        previous = reference[-4:-1]
        same = short[-4:-1] == previous
        omitted_article = previous[-1] in ("a", "an", "the") and short[-3:-1] == previous[:-1]
        if (same or omitted_article) and _missing_coda(reference[-1], short[-1]):
            return "phonetic"
    return None


class DualConfirmation:
    """Process one recording in audio order. Pass both decoder updates together."""

    def __init__(self, sentences, *, require_ending=True, recover=False):
        if recover and not require_ending:
            raise ValueError("Recovery requires the ending check")
        self.require_ending = require_ending
        self.recover = recover
        self.references = [_tail(s, 4) for s in sentences]
        self.position = 0
        self.pending = None
        self.short_tail = []

    def step(self, t, texts, hits):
        """Return one (index, audio time, source) or None. Missing text is None, missing hit is 0."""
        full_text, short_text = texts
        full_hit, short_hit = hits
        if (full_hit and full_text is None) or (short_hit and short_text is None):
            raise ValueError("Missing live transcript for checkpoint")
        if short_text is not None:
            self.short_tail = _tail(short_text, 5)
        if full_hit > self.position:
            self.pending = full_hit, t, _tail(full_text, 5)
        if short_hit > self.position:
            self.position = short_hit
            if self.pending and self.pending[0] <= self.position:
                self.pending = None
            return short_hit, t, "short"
        if self.pending is None:
            return None
        index, start, full = self.pending
        if index <= self.position or round(t - start, 3) > 1.28:
            self.pending = None
            return None
        if short_hit:
            return None
        reference = self.references[index - 1]
        short = self.short_tail
        matched = [a for a, b in zip(reversed(full[-3:]), reversed(short[-3:])) if a == b]
        via = None
        if len(matched) >= 2 and (not self.require_ending or any(w in reference[-2:] for w in matched)):
            via = "both"
        elif self.recover and full_hit == index and t == start and short_text is not None:
            # Recovery uses only fresh evidence from this packet. The original
            # confirmation rule can still use the normal pending window.
            via = _recover_ending(reference, full, short)
        if via:
            self.position = index
            self.pending = None
            return index, t, via
        return None
