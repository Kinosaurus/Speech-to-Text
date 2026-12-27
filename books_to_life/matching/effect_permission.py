"""Checkpoint-local permission for one-shot effects, independent of progress."""
import math

from books_to_life.matching.checkpoint_matcher import WordEvidence, fuzz, normalize_text
from books_to_life.matching.phonetic_endpoint import (
    phonetic_endpoint_match, phonetic_split_match, phonetic_word_credit, pronunciations,
    child_spellings, close_cluster_variant, inferred_cue_phones, singapore_pronunciation_match,
)
from books_to_life.matching.word_boundaries import NEGATIONS, cue_ends, recent_boundary_matches

ARTICLES = frozenset({'a', 'an', 'the'})


def similar(left, right, threshold=75):
    # Preserve ordinary singular/plural variants without rewriting ASR text.
    def singular(word):
        return word[:-1] if len(word) > 4 and word.endswith('s') and not word.endswith('ss') else word
    return singular(left) == singular(right) or fuzz.ratio(left, right) >= threshold


def ordered_support(reference, query, credit=similar):
    """One query word cannot support two different reference words."""
    matrix = [[0] * (len(query) + 1) for _ in range(len(reference) + 1)]
    for i, word in enumerate(reference, 1):
        for j, heard in enumerate(query, 1):
            matrix[i][j] = max(matrix[i-1][j], matrix[i][j-1],
                               matrix[i-1][j-1] + credit(word, heard))
    i, j = len(reference), len(query)
    pairs = []
    while i and j:
        weight = credit(reference[i-1], query[j-1])
        if weight and matrix[i][j] == matrix[i-1][j-1] + weight:
            pairs.append((i-1, j-1)); i -= 1; j -= 1
        elif matrix[i-1][j] >= matrix[i][j-1]:
            i -= 1
        else:
            j -= 1
    return list(reversed(pairs))


def phrase_word_credit(expected, heard):
    if expected == heard:
        return 1.0
    if similar(expected, heard):
        return .75
    return phonetic_word_credit(expected, heard)


def anchor_word_evidence(reference, window, pairs, *, waive_articles=False,
                         phonetic_phrase=False, phonetic_endpoint=False):
    matched = dict(pairs)
    for index, expected in enumerate(reference):
        if index not in matched:
            kind = 'article_waived' if waive_articles and expected in ARTICLES else 'omitted'
            yield WordEvidence(expected, None, kind)
            continue
        heard = window[matched[index]]
        if heard == expected:
            yield WordEvidence(expected, heard, 'exact', 1.0)
        elif phonetic_phrase:
            kind = 'spelling' if similar(expected, heard) else 'sound'
            yield WordEvidence(expected, heard, kind, phrase_word_credit(expected, heard))
        else:
            kind = 'sound' if phonetic_endpoint and index == len(reference) - 1 else 'spelling'
            yield WordEvidence(expected, heard, kind)


def following_phrase_evidence(cue, heard):
    """Compare a short, contiguous line after an independently recognized boundary."""
    if len(heard) < 4 or cue[0] != heard[0] or cue[-1] in ARTICLES:
        return None
    if len(cue) == len(heard):
        omitted = None
    elif len(cue) == len(heard) + 1:
        omitted = next((i for i, word in enumerate(heard) if cue[i] != word and cue[i] in ARTICLES), None)
        if not omitted:
            return None
    else:
        return None
    evidence = []
    for i, word in enumerate(cue):
        if i == omitted:
            evidence.append(WordEvidence(word, None, 'article_waived'))
            continue
        actual = heard[i - int(omitted is not None and i > omitted)]
        if actual == word:
            evidence.append(WordEvidence(word, actual, 'exact', 1.0))
            continue
        if word in ARTICLES or actual in ARTICLES or word.startswith(actual) or actual.startswith(word):
            return None
        credit = phrase_word_credit(word, actual)
        if i == len(cue) - 1:
            # The last word must have a complete, recognizable ending.
            if credit < .75 or not any(
                    len(a) >= 3 and a[-2:] == b[-2:]
                    for a in pronunciations(word) for b in pronunciations(actual)):
                return None
        elif not credit and close_cluster_variant(word, actual):
            credit = .5
        if not credit:
            return None
        evidence.append(WordEvidence(word, actual, 'spelling' if similar(word, actual) else 'sound', credit))
    return evidence


class EffectPermission:
    def __init__(self, checkpoint, default_coverage, preceding_words):
        self.policy = checkpoint.get('effect_policy', 'one_shot')
        if self.policy not in ('one_shot', 'ambience'):
            raise ValueError("effect_policy must be 'one_shot' or 'ambience'.")
        self.anchor = normalize_text(checkpoint['checkpoint_text']).split()
        self.content_words = sum(word not in ARTICLES for word in self.anchor)
        self.has_omittable_articles = self.content_words < len(self.anchor) and self.anchor[-1] not in ARTICLES
        required = checkpoint.get('required_words', [])
        if (not isinstance(required, list) or any(not isinstance(w, str) or
                len(normalize_text(w).split()) != 1 or normalize_text(w) not in self.anchor for w in required)):
            raise ValueError('required_words must be a list of single words from checkpoint_text.')
        self.required = [normalize_text(w) for w in required]
        # Load the shared lexicon before streaming callbacks start.
        pronunciations(self.anchor[-1])
        self._child_spellings = tuple(child_spellings(word) for word in self.anchor)
        self.coverage = float(checkpoint.get('min_coverage', default_coverage))
        self.preceding = preceding_words

    def permits(self, buffer, *, allow_phonetic_endpoint=False, allow_word_boundaries=False,
                allow_article_omissions=False, allow_endpoint_fragment=False, word_evidence=None, ends=None):
        if self.policy == 'ambience':
            return True, None
        supported, reason = self.supports_anchor(buffer, allow_phonetic_endpoint=allow_phonetic_endpoint,
                                                  allow_word_boundaries=allow_word_boundaries,
                                                  word_evidence=word_evidence, ends=ends)
        if not supported and allow_article_omissions and self.article_omission_support(
                buffer, word_evidence=word_evidence, ends=ends):
            return True, None
        if (not supported and allow_endpoint_fragment and len(buffer) in cue_ends(buffer, ends)
                and self.supports_endpoint_fragment(buffer, word_evidence=word_evidence)):
            return True, None
        return supported, reason

    def unfinished_endpoint(self, buffer, *, ends=None):
        """A literal prefix is provisional unless the ending has independent support."""
        if self.policy != 'one_shot' or not self.supports_endpoint_fragment(buffer):
            return False
        expected, heard = self.anchor[-1], buffer[-1]
        return not (phrase_word_credit(expected, heard)
                    or singapore_pronunciation_match(expected, heard)
                    or self.supports_anchor(buffer, allow_phonetic_endpoint=True,
                                            allow_word_boundaries=True, ends=ends)[0])

    def supports_endpoint_fragment(self, buffer, *, word_evidence=None):
        """Accept a recent partial ending when the preceding cue is clear."""
        endpoint = self.anchor[-1]
        fragment = buffer[-1] if buffer else ''
        if (endpoint in self.required or fragment in {'a', 'i'} or fragment in NEGATIONS
                or not fragment.isalpha() or fragment == endpoint or not endpoint.startswith(fragment)):
            return False
        # Require five distinct exact words and allow at most one fewer
        # supported word than ordinary coverage for longer cues.
        minimum_context = max(5, math.ceil(len(self.anchor) * self.coverage) - 2)
        for offset in range(len(self.anchor) - minimum_context):
            context = self.anchor[offset:-1]
            start = len(buffer) - len(context) - 1
            if (start < 0 or buffer[start:-1] != context or len(set(context)) < 5
                    or any(word not in context for word in self.required)):
                continue
            if word_evidence is not None:
                pairs = [(i, i - offset) for i in range(offset, len(self.anchor))]
                word_evidence[:] = anchor_word_evidence(self.anchor, buffer[start:], pairs)
            return True
        return False

    def supports_anchor(self, buffer, *, allow_phonetic_endpoint=False, allow_word_boundaries=False,
                        word_evidence=None, ends=None):
        return self._supports_anchor(buffer, allow_phonetic_endpoint=allow_phonetic_endpoint,
                                     allow_word_boundaries=allow_word_boundaries, word_evidence=word_evidence, ends=ends)

    def supports_phonetic_anchor(self, buffer, *, include_partial=False, word_evidence=None, ends=None):
        # Candidate generation must use the same required-word checks as
        # effect permission, and must actually supply the complete exact prefix.
        return self._supports_anchor(buffer, allow_phonetic_endpoint=True, phonetic_only=True,
                                     include_partial=include_partial, word_evidence=word_evidence, ends=ends)[0]

    def article_omission_support(self, buffer, *, include_partial=False, word_evidence=None, ends=None):
        """Return ordered content-word evidence when the cue's articles are missing."""
        return self._supports_anchor(buffer, omitted_articles_only=True, include_partial=include_partial,
                                     word_evidence=word_evidence, ends=ends)[0]

    def singapore_phrase_support(self, buffer, threshold, segment_word_count, *, word_evidence=None):
        """Require a whole cue in one segment. New variants stay inside exact boundaries."""
        length = len(self.anchor)
        if min(len(buffer), segment_word_count) < length:
            return None
        start = len(buffer) - length
        window = buffer[start:]
        differences = [i for i, (word, heard) in enumerate(zip(self.anchor, window)) if word != heard]
        if not 1 <= len(differences) <= 2:
            return None
        exact_content = {word for word, token in zip(self.anchor, window)
                         if word == token and word not in ARTICLES}
        prefix = buffer[max(0, start - 3):start]
        spelling_count = 0
        for i in differences:
            reference, heard = self.anchor[i], window[i]
            if reference in self.required or reference in NEGATIONS:
                return None
            if heard in self._child_spellings[i]:
                spelling_count += 1
            elif not singapore_pronunciation_match(reference, heard):
                return None
        if len(differences) > 1 and not spelling_count:
            return None
        if spelling_count or length == 4:
            if (0 in differences or length - 1 in differences
                    or self.policy != 'one_shot'):
                return None
            if length == 4:
                # A four-word cue needs two extra exact, authored words immediately
                # before it in the same utterance. Never borrow an older segment.
                if (len(differences) != 1 or segment_word_count < 6
                        or len(prefix) < 2 or prefix[-2:] != self.preceding[-2:]):
                    return None
                exact_content.update(set(prefix[-2:]) - ARTICLES)
        if len(exact_content) < 4:
            return None
        score = 100 * (length - .25 * len(differences)) / length
        if score < max(threshold, 100 * self.coverage):
            return None
        if word_evidence is not None:
            word_evidence[:] = [
                WordEvidence(word, token, 'sound' if i in differences else 'exact', .75 if i in differences else 1.)
                for i, (word, token) in enumerate(zip(self.anchor, window))
            ]
        return score, length, length, tuple((start + i, self.anchor[i], .75) for i in differences)

    def phonetic_phrase_support(self, buffer, threshold, *, include_partial=False, word_evidence=None, ends=None):
        """Find recent ordered phrase evidence, including a supported endpoint."""
        reference = self.anchor
        if len(reference) < 3:
            return None
        best = None
        partial = ()
        for end in cue_ends(buffer, ends):
            endpoint = buffer[end - 1]
            end_credit = phrase_word_credit(reference[-1], endpoint)
            if not end_credit:
                continue
            start = max(0, end - len(self.anchor) - 3)
            window = buffer[start:end]
            pairs = ordered_support(reference[:-1], window[:-1], phrase_word_credit)
            pairs.append((len(reference) - 1, len(window) - 1))
            matches = [(reference[i], window[j]) for i, j in pairs]
            exact = [word for word, heard in matches if word == heard and word not in ARTICLES]
            if len(exact) < math.ceil(.6 * self.content_words):
                continue
            if len(set(exact)) < 2 or not any(phonetic_word_credit(word, heard) for word, heard in matches):
                continue
            omitted = 0
            if self.has_omittable_articles:
                matched_indices = {i for i, _ in pairs}
                omitted = sum(word in ARTICLES and i not in matched_indices for i, word in enumerate(reference))
            comparable_words = len(reference) - omitted
            score = 100 * sum(phrase_word_credit(word, heard) for word, heard in matches) / comparable_words
            if score < max(threshold, 100 * self.coverage):
                continue
            if any(not any(similar(word, heard, 85) for heard in window) for word in self.required):
                continue
            evidence = (score, len(matches), comparable_words)
            if best is None or evidence > best:
                best = evidence
                if word_evidence is not None:
                    word_evidence[:] = anchor_word_evidence(reference, window, pairs,
                                                           waive_articles=self.has_omittable_articles,
                                                           phonetic_phrase=True)
                if include_partial:
                    partial = tuple((start + j, word, phrase_word_credit(word, heard))
                                    for (_, j), (word, heard) in zip(pairs, matches) if word != heard)
        split_words = [] if word_evidence is not None else None
        split = self.phonetic_split_support(buffer, threshold, word_evidence=split_words, ends=ends)
        if split and (best is None or split > best):
            best = split
            # A grouped sound match has two transcript tokens. The cue evidence
            # records both without treating either token alone as the match.
            partial = ()
            if word_evidence is not None:
                word_evidence[:] = split_words
        if best and include_partial:
            return (*best, partial)
        return best

    def phonetic_split_support(self, buffer, threshold, *, word_evidence=None, ends=None):
        """Credit one grouped ASR pair given four other distinct exact words."""
        cue_length = len(self.anchor)
        if cue_length < 5:
            return None
        best = None
        for end in cue_ends(buffer, ends):
            if end <= cue_length:
                break
            start = end - cue_length - 1
            heard = buffer[start:end]
            for i, word in enumerate(self.anchor):
                left, right = heard[i:i + 2]
                if word in self.required or word in NEGATIONS or word == left + right:
                    continue
                grouped = heard[:i] + [left + ' ' + right] + heard[i + 2:]
                context = [(expected, token) for j, (expected, token) in
                           enumerate(zip(self.anchor, grouped)) if j != i]
                if len({expected for expected, token in context if expected == token}) < 4:
                    continue
                if any(not similar(expected, token, 85 if expected in self.required else 75)
                       for expected, token in context):
                    continue
                if not phonetic_split_match(word, left, right):
                    # A derived pronunciation gets no edit distance or fuzzy context.
                    if (i == 0 or i == cue_length - 1 or end != len(buffer)
                            or any(a != b for a, b in context)
                            or not any(a + b in inferred_cue_phones(word)
                                       for a in pronunciations(left) for b in pronunciations(right))):
                        continue
                credits = [fuzz.ratio(expected, token) / 100 for expected, token in context]
                credits.insert(i, .75)
                score = 100 * sum(credits) / cue_length
                if score < max(threshold, 100 * self.coverage) or (best and score <= best[0]):
                    continue
                best = (score, cue_length, cue_length)
                if word_evidence is not None:
                    word_evidence[:] = [
                        WordEvidence(expected, token, 'sound' if j == i else 'exact' if expected == token else 'spelling', credit)
                        for j, (expected, token, credit) in enumerate(zip(self.anchor, grouped, credits))
                    ]
        return best

    def _supports_anchor(self, buffer, *, allow_phonetic_endpoint=False,
                         allow_word_boundaries=False, phonetic_only=False, omitted_articles_only=False,
                         include_partial=False, word_evidence=None, ends=None):
        # Only the recent anchor neighbourhood can grant effect permission.
        # A later passage position or an old occurrence elsewhere is insufficient.
        if omitted_articles_only and not self.has_omittable_articles:
            return None, None
        for end in cue_ends(buffer, ends):
            if omitted_articles_only and buffer[end-1] != self.anchor[-1]:
                continue
            phonetic_endpoint = phonetic_only or not similar(self.anchor[-1], buffer[end-1])
            if phonetic_endpoint:
                # Phonetic support applies only after local acquisition and
                # the ENTIRE exact contiguous prefix, without rewriting ASR.
                # Required words remain independently checked below.
                prefix = self.anchor[:-1]
                if not (allow_phonetic_endpoint and len(prefix) >= 4
                        and len(set(prefix)) >= 4
                        and buffer[max(0, end-len(self.anchor)):end-1] == prefix
                        and phonetic_endpoint_match(self.anchor[-1], buffer[end-1])):
                    continue
            start = max(0, end-len(self.anchor)-3)
            window = buffer[start:end]
            pairs = ordered_support(self.anchor[:-1], window[:-1])
            full_coverage = len(pairs)+1 >= math.ceil(len(self.anchor)*self.coverage)
            article_support = None
            if omitted_articles_only:
                content = [(i, j) for i, j in pairs if self.anchor[i] not in ARTICLES]
                exact = {self.anchor[i] for i, j in content if self.anchor[i] == window[j]}
                heard_articles = len(pairs) - len(content)
                total = self.content_words + heard_articles
                if len(exact | {self.anchor[-1]}) >= 5 and len(pairs)+1 >= math.ceil(total*self.coverage):
                    article_support = (len(pairs)+1, total)
            if omitted_articles_only and (full_coverage or article_support is None):
                continue
            if not full_coverage and article_support is None:
                continue
            if any(not any(similar(word, heard, 85) for heard in window) for word in self.required):
                continue
            if word_evidence is not None:
                word_evidence[:] = anchor_word_evidence(
                    self.anchor, window, [*pairs, (len(self.anchor)-1, len(window)-1)],
                    waive_articles=omitted_articles_only, phonetic_endpoint=phonetic_endpoint,
                )
            if include_partial and omitted_articles_only:
                partial = tuple((start + j, self.anchor[i], None) for i, j in content
                                if self.anchor[i] != window[j])
                return (*article_support, partial), None
            if include_partial and phonetic_only:
                return ((end - 1, self.anchor[-1], .75),), None
            return (article_support if omitted_articles_only else True), None
        if allow_word_boundaries and self.supports_split_anchor(buffer, word_evidence=word_evidence, ends=ends):
            return True, None
        reason = ('No new cue ending was recognized.' if ends is not None and not ends else
                  'Could not confirm the cue in order, including its ending and required words.')
        return (None if omitted_articles_only else False), reason

    def supports_split_anchor(self, buffer, *, word_evidence=None, ends=None):
        return self.word_boundary_score(buffer, word_evidence=word_evidence, ends=ends) is not None

    def boundary_word_credit(self, word, heard):
        if word in NEGATIONS and heard != word:
            return None
        if similar(word, heard, 85 if word in self.required else 75):
            return fuzz.ratio(word, heard) / 100
        return None

    def word_boundary_score(self, buffer, *, word_evidence=None, ends=None):
        best = max(recent_boundary_matches(self.anchor, buffer, self.boundary_word_credit, ends=ends),
                   key=lambda result: result[0], default=None)
        if best is None:
            return None
        credit, groups = best
        if word_evidence is not None:
            word_evidence.clear()
            for expected, heard, group_credit in groups:
                if len(expected) != len(heard):
                    kind = 'split'
                else:
                    kind = 'exact' if expected == heard else 'spelling'
                word_evidence.append(WordEvidence(' '.join(expected), ' '.join(heard), kind, group_credit))
        return 100 * credit / len(self.anchor)
