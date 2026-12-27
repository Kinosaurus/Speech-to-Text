"""Conservative dictionary-based endpoint comparison; no book-specific aliases."""
from functools import lru_cache

import cmudict
from books_to_life.matching.phone_features import CONSONANTS, close_phone_features, close_pronunciation_features


VOWELS = frozenset('AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW'.split())
DEVOICED_STOP_SIBILANT = {
    ('B', 'Z'): ('P', 'S'),
    ('D', 'Z'): ('T', 'S'),
    ('G', 'Z'): ('K', 'S'),
}
INITIAL_TH_STOPS = {'TH': 'T', 'DH': 'D'}
REDUCIBLE_FINAL_CLUSTERS = frozenset({
    ('S', 'T'), ('S', 'K'), ('N', 'T'), ('N', 'D'), ('L', 'T'), ('L', 'D'),
})


@lru_cache(maxsize=1)
def _dictionary():
    return cmudict.dict()


@lru_cache(maxsize=8192)
def pronunciations(word):
    return tuple(tuple(phone.rstrip('012') for phone in phones)
                 for phones in _dictionary().get(word, ()))


@lru_cache(maxsize=4096)
def inferred_cue_phones(word):
    """Regular forms absent from CMU. Only used for exact internal split matches."""
    if pronunciations(word) or not word.isalpha():
        return ()
    if word.startswith('un') and word.endswith('ing'):
        return tuple(('AH', 'N', *p) for p in pronunciations(word[2:]) if p[-2:] == ('IH', 'NG'))
    if word.endswith('s') and len(word) >= 5:
        # A sibilant followed by the syllabic plural/third-person suffix.
        stems = [word[:-1]]
        if word.endswith('es'):
            stems.append(word[:-2])
        return tuple((*p, 'IH', 'Z') for stem in stems for p in pronunciations(stem)
                     if p[-1] in {'S', 'Z', 'SH', 'ZH', 'CH', 'JH'})
    return ()


@lru_cache(maxsize=4096)
def child_spellings(word):
    """Conservative recognizer spellings for a known book word, never other dictionary words."""
    phones = pronunciations(word) or inferred_cue_phones(word)
    if len(word) < 3 or not word.isalpha() or not phones:
        return frozenset()
    variants = set()
    for p in phones:
        if word.startswith(('r', 'l')) and len(p) > 1 and p[0] in {'R', 'L'} and p[1] in VOWELS:
            variants.add('w' + word[1:])
        if len(word) < 4:
            continue
        if word.startswith(('sp', 'st', 'sk', 'sm', 'sn')) and p[0] == 'S':
            variants.add(word[1:])
        if word.startswith('th') and p[0] in INITIAL_TH_STOPS:
            variants.add(INITIAL_TH_STOPS[p[0]].lower() + word[2:])
        if p[-2:] in REDUCIBLE_FINAL_CLUSTERS and word.endswith(('t', 'k', 'd')):
            variants.add(word[:-1])
        if word.endswith('ing') and p[-2:] == ('IH', 'NG'):
            variants.update((word[:-1], word[:-1] + "'"))
    # Do not let red/wed, light/wight or star/tar become interchangeable.
    return frozenset(v for v in variants if not pronunciations(v.rstrip("'")))


@lru_cache(maxsize=8192)
def singapore_pronunciation_match(reference, heard):
    """Compare a book word to one Singapore English variant in the ASR text."""
    if reference == heard or reference.endswith("n't") or reference in {'cannot', 'cant'}:
        return False
    heard_phones = set(pronunciations(heard))
    for phones in pronunciations(reference):
        if phones[0] in INITIAL_TH_STOPS and (INITIAL_TH_STOPS[phones[0]], *phones[1:]) in heard_phones:
            return True
        if phones[-2:] in REDUCIBLE_FINAL_CLUSTERS and phones[:-1] in heard_phones:
            return True
        # Preserve R before a vowel, including at the start of the next syllable.
        for i, phone in enumerate(phones[1:], 1):
            if (phone == 'R' and phones[i - 1] in VOWELS
                    and (i + 1 == len(phones) or phones[i + 1] not in VOWELS)
                    and phones[:i] + phones[i + 1:] in heard_phones):
                return True
    return False


def _distance(left, right, vowel_cost=1.0, *, feature_credit=False):
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            substitution = 0 if a == b else vowel_cost if a in VOWELS and b in VOWELS else 1
            if feature_credit and substitution == 1 and close_phone_features(a, b):
                substitution = .5
            current.append(min(previous[j] + 1, current[j-1] + 1, previous[j-1] + substitution))
        previous = current
    return previous[-1]


@lru_cache(maxsize=4096)
def phonetic_middle_match(reference, left, right):
    """Compare one distinguishing word with two ASR words in a repeated sentence pattern."""
    for expected in pronunciations(reference):
        syllables = sum(p in VOWELS for p in expected)
        for first in pronunciations(left):
            for second in pronunciations(right):
                actual = first + second
                if expected[-1] != actual[-1] or sum(p in VOWELS for p in actual) != syllables:
                    continue
                distance = _distance(expected, actual, vowel_cost=.25, feature_credit=True)
                if distance <= .4 * max(len(expected), len(actual)):
                    return True
    return False


@lru_cache(maxsize=8192)
def changed_final_consonant(reference, heard):
    """One different final stop or fricative after the same onset and vowel."""
    if reference.startswith(heard) or heard.startswith(reference):
        return False
    for expected in pronunciations(reference):
        if len(expected) < 3 or expected[0] not in CONSONANTS or expected[-2] not in VOWELS:
            continue
        for actual in pronunciations(heard):
            if (actual[:-1] == expected[:-1] and actual[-1] != expected[-1]
                    and actual[-1] in CONSONANTS and expected[-1] in CONSONANTS
                    and CONSONANTS[expected[-1]][2] == CONSONANTS[actual[-1]][2]
                    and CONSONANTS[expected[-1]][2] in {'stop', 'fricative'}):
                return True
    return False


@lru_cache(maxsize=8192)
def phonetic_endpoint_match(reference, heard):
    """Dictionary-based structural or articulatory endpoint support.

    Vowel substitutions cost 0.25, other edits cost 1. The total must be at
    most 1.25 and at most 25% of the longer pronunciation. This deliberately
    tolerates some pronunciation/ASR variants only under the caller's strong
    exact-context and prior-acquisition checks. A second route supports equal
    length pronunciations with the same last phone and at most two one-feature
    substitutions, at most one consonantal. It permits no phone gaps. These are
    text/lexicon heuristics, not acoustic verification. Unknown words fail closed.
    """
    for expected in pronunciations(reference):
        for actual in pronunciations(heard):
            if close_pronunciation_features(expected, actual):
                return True
            if (min(len(expected), len(actual)) < 3 or expected[0] in VOWELS
                    or expected[0] != actual[0] or expected[-2:] != actual[-2:]):
                continue
            consonants = tuple(p for p in expected if p not in VOWELS)
            heard_consonants = tuple(p for p in actual if p not in VOWELS)
            if min(len(consonants), len(heard_consonants)) < 2:
                continue
            if _distance(consonants, heard_consonants) > 1:
                continue
            distance = _distance(expected, actual, vowel_cost=.25)
            if distance <= 1.25 and distance <= .25 * max(len(expected), len(actual)):
                return True
    return False


@lru_cache(maxsize=8192)
def phonetic_word_credit(reference, heard):
    """Score sound-alikes for a phrase whose other words corroborate the cue."""
    if reference == heard:
        return 0.0
    expected_phones, heard_phones = pronunciations(reference), pronunciations(heard)
    if set(expected_phones).intersection(heard_phones) or phonetic_endpoint_match(reference, heard):
        return .75
    credit = 0.0
    for expected in expected_phones:
        for actual in heard_phones:
            # Some Singapore English speakers overlap DRESS and TRAP vowels
            # and weaken final voicing. Credit this combination in a phrase
            # when the onset and the final consonants' place and manner agree.
            if (len(expected) == len(actual) and len(expected) >= 4
                    and expected[:-3] == actual[:-3] and expected[-4] not in VOWELS
                    and {expected[-3], actual[-3]} == {'AE', 'EH'}
                    and (DEVOICED_STOP_SIBILANT.get(expected[-2:]) == actual[-2:]
                         or DEVOICED_STOP_SIBILANT.get(actual[-2:]) == expected[-2:])):
                return .75
            if (min(len(expected), len(actual)) >= 3
                    and expected[0] == actual[0] and expected[0] not in VOWELS
                    and (expected[-1] == actual[-1] or (
                        expected[-1] not in VOWELS and actual[-1] not in VOWELS
                        and close_phone_features(expected[-1], actual[-1])))
                    and _distance(expected, actual, vowel_cost=.25) <= 2.25):
                credit = .5
    return credit


@lru_cache(maxsize=8192)
def close_cluster_variant(reference, heard):
    """A similar internal word with an extra final stop, e.g. /s ae ng/ vs /s eh n t/."""
    for expected in pronunciations(reference):
        if len(expected) < 3 or expected[-2] not in VOWELS or expected[-1] not in CONSONANTS:
            continue
        for actual in pronunciations(heard):
            if (actual[-2:] in REDUCIBLE_FINAL_CLUSTERS and expected[:-2] == actual[:-3]
                    and (expected[-2] == actual[-3] or close_phone_features(expected[-2], actual[-3]))
                    and (expected[-1] == actual[-2] or close_phone_features(expected[-1], actual[-2]))):
                return True
    return False


@lru_cache(maxsize=8192)
def phonetic_split_match(reference, left, right):
    """Compare one book word with the combined sounds of two ASR words."""
    for expected in pronunciations(reference):
        if len(expected) < 5:
            continue
        expected_consonants = tuple(phone for phone in expected if phone not in VOWELS)
        for first in pronunciations(left):
            for second in pronunciations(right):
                actual = first + second
                if (abs(len(expected) - len(actual)) > 1
                        or expected[:2] != actual[:2] or expected[-2:] != actual[-2:]):
                    continue
                actual_consonants = tuple(phone for phone in actual if phone not in VOWELS)
                if _distance(expected_consonants, actual_consonants) > 1:
                    continue
                distance = _distance(expected, actual, vowel_cost=.25)
                if distance <= 2.25 and distance <= max(len(expected), len(actual)) / 3:
                    return True
    return False
