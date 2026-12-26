"""Match adjacent token groups without changing their transcript text."""


# Do not merge away a negation printed in the book (e.g. "not ice" vs "notice").
NEGATIONS = frozenset({'no', 'not', 'never', 'dont', "don't"})


def _boundary_paths(reference, heard, end, word_credit):
    # Walk backwards from a recent endpoint. A path must cover the full
    # reference in order and consume each transcript token at most once.
    states = [{} for _ in range(len(reference) + 1)]
    states[-1][end, False] = (0.0, ())
    for i in range(len(reference), 0, -1):
        word = reference[i - 1]
        for (j, changed), (score, suffix) in states[i].items():
            if j == 0:
                continue
            options = []
            credit = word_credit(word, heard[j - 1])
            if credit is not None:
                options.append((1, 1, credit))
            if j >= 2 and word == heard[j - 2] + heard[j - 1]:
                options.append((1, 2, 1.0))
            if (i >= 2 and reference[i - 2] not in NEGATIONS and word not in NEGATIONS
                    and reference[i - 2] + word == heard[j - 1]):
                options.append((2, 1, 2.0))
            for book_width, heard_width, credit in options:
                book_start, heard_start = i - book_width, j - heard_width
                key = (heard_start, changed or book_width != heard_width)
                previous = states[book_start].get(key)
                total = score + credit
                if previous is None or total > previous[0]:
                    group = (reference[book_start:i], heard[heard_start:j], credit)
                    states[book_start][key] = (total, (group, *suffix))
    return states[0]


def exact_boundary_match(reference, heard):
    """Allow an exact join of two adjacent words on either side."""
    if not reference or not heard or any(not word for word in (*reference, *heard)):
        return False
    if ''.join(reference) != ''.join(heard):
        return False
    paths = _boundary_paths(reference, heard, len(heard), lambda word, token: 1.0 if word == token else None)
    return (0, False) in paths or (0, True) in paths


def contiguous_boundary_match(reference, heard, word_credit):
    """Cover both sequences with at least one exact split or join."""
    return (0, True) in _boundary_paths(reference, heard, len(heard), word_credit)


def cue_ends(buffer, ends):
    """Streaming callers supply exclusive token ends, newest first.

    Standalone phrase checks have no update history. Retain their short
    trailing context rather than assuming the entire transcript is new.
    """
    return ends if ends is not None else range(len(buffer), max(0, len(buffer) - 4), -1)


def recent_boundary_matches(reference, buffer, word_credit, *, ends=None):
    """Yield credit and groups for eligible cues with a spacing change."""
    for end in cue_ends(buffer, ends):
        for (_, changed), (score, groups) in _boundary_paths(reference, buffer, end, word_credit).items():
            if changed:
                yield score, groups
