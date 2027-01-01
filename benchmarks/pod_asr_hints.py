"""Replay the live confirmation rules on two saved transcript streams."""

from books_to_life.matching.dual_confirmation import DualConfirmation, short_hints


def corroborated_hits(full, short, sentences, *, require_ending=True, recover=False):
    """Simulate two independent trackers with a common audio clock, one recording.

    Accept short-hint hits directly. For a full-hint hit, require two matching
    words in the same positions among the last three, including one of the
    final two words of the sentence by default. The short decoder may catch up for up to
    eight 160 ms steps. Never use its future text to release
    a hit at an earlier time. A later checkpoint supersedes pending earlier ones.
    Set recover=True for the additional single-word and phonetic checks.
    """
    events = {}
    gate = DualConfirmation(sentences, require_ending=require_ending, recover=recover)
    for mode, stream in (("full", full), ("short", short)):
        for t, text, final in stream["events"]:
            if not final:
                events.setdefault(t, {})[mode] = text
        for index, t, final in stream["fired"]:
            if not final:
                if mode not in events.get(t, {}):
                    raise ValueError("Missing live transcript for checkpoint")
                events[t][mode + "_hit"] = index

    for t, update in sorted(events.items()):
        event = gate.step(t, (update.get("full"), update.get("short")),
                          (update.get("full_hit", 0), update.get("short_hit", 0)))
        if event:
            yield event
