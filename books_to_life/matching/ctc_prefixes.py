"""Forward probabilities over individual sounds of a word in Pasketti CTC output."""

from functools import lru_cache
from itertools import product

import numpy as np


class CTCPrefixes:
    """CTC forward sums for dictionary phone prefixes, including IPA variants.

    The alphabet and IPA-to-CMU map come from the decoder and pause matcher.
    Each trie node is a unique sequence of collapsed CTC labels. Two states
    per node distinguish paths ending on a blank from those still emitting.
    """

    def __init__(self, vocab, ipa_to_cmu):
        if vocab.get('<blank>') != 0 or vocab.get('|') != 1:
            raise ValueError("Expected Pasketti CTC blank 0 and word boundary 1")
        self.width = len(vocab)
        self.variants = {}
        for spelling, phone in ipa_to_cmu.items():
            forms = [spelling]
            if len(spelling) == 2 and phone in ('AW', 'AY', 'EY', 'OW', 'OY'):
                forms.append('\u0361'.join(spelling))
            for form in forms:
                if all(ch in vocab for ch in form):
                    self.variants.setdefault(phone, set()).add(tuple(vocab[ch] for ch in form))

    @lru_cache(maxsize=1024)
    def _trie(self, phones):
        parents, tokens, nodes = [0], [0], {(): 0}
        endings = []
        paths = {()}
        for phone in phones:
            options = self.variants.get(phone)
            if not options or len(paths) * len(options) > 4096:
                return None
            paths = {a + b for a, b in product(paths, options)}
            for path in sorted(paths):
                for n in range(1, len(path) + 1):
                    if path[:n] not in nodes:
                        nodes[path[:n]] = len(nodes)
                        parents.append(nodes[path[:n-1]])
                        tokens.append(path[n-1])
            endings.append([nodes[path] for path in sorted(paths)])
        return np.array(parents[1:]), np.array(tokens), endings

    def scores(self, phones, segment):
        trie = self._trie(tuple(phones))
        if trie is None:
            return None
        parents, tokens, endings = trie
        repeats = tokens[parents] == tokens[1:]
        blank = np.full(len(tokens), -np.inf)
        emitting = np.full_like(blank, -np.inf)
        blank[0] = 0.
        for frame in segment:
            total = np.logaddexp(blank, emitting)
            enter = np.where(repeats, blank[parents], total[parents])
            emitting[1:] = np.logaddexp(emitting[1:], enter) + frame[tokens[1:]]
            blank = total + frame[0]
        total = np.logaddexp(blank, emitting)
        return np.array([np.logaddexp.reduce(total[idx]) for idx in endings])
