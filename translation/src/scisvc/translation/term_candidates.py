"""Mine recurring technical noun phrases before asking the model for terminology."""

import re
from collections import Counter, defaultdict

from scisvc.glossary import _HAN, TERM_WORD, _plain_row_text, source_phrases, term_key_word
from scisvc.vocabulary import FUNCTION_WORDS

# Rank by frequency and spread with a small bonus for technical forms.
# The model decides which recurring expressions need one rendering.
GLOSSARY_CANDIDATE_LIMIT = 320


_CANDIDATE_MIN_OCCURRENCES = 3


_CANDIDATE_MIN_PARAGRAPHS = 2


# Function words and generic academic verbs/adverbs: recurrence of
# these carries no terminology signal. Technical nouns and
# adjectives stay, however ordinary they look ("equation",
# "function", "tractable") -- whether their rendering can vary is
# the model's judgement, not a stopword's.
_CANDIDATE_STOPWORDS = frozenset(
    """
    the a an and or of to in is are was were be been being for with on at
    by from as that this these those it its we our you your their they he
    she his her not no can could may might will would shall should do does
    did done have has had having than then so such into over under between
    through during before after above below up down out off again further
    once here there when where which who whom what how all any both each
    few more most other some only own same too very just also but if while
    because until per via within without upon about against among along
    across behind beyond plus except however therefore thus hence moreover
    furthermore nevertheless although whereas respectively given using used
    use uses based show shows shown propose proposed present presents
    provide provides achieve achieves obtain obtained result results paper
    work works method methods approach model models data task tasks set
    sets training train trained test testing evaluation evaluate
    performance improve improves improved improvement state art new novel
    first second one two three time way ways case cases number numbers
    value values large small high low different various several many much
    well known specific general particular following make makes made take
    takes get gets see seen find found note notes describe described
    define defined denote denotes let suppose assume consider considered
    called call calls refer refers referred section figure table appendix
    algorithm theorem lemma proof example examples better best often still
    due since either neither both rather instead otherwise indeed namely
    etc ie eg et al fig figs
    """.split()
)


# A generic head is useful only as part of a qualified noun phrase.
# Stopwords cannot supply the qualifier.
_COMPOUND_HEADS = frozenset(
    "algorithm data method methods model models set sets task tasks test training".split()
)


_TECHNICAL_SUFFIXES = (
    "able",
    "ible",
    "tion",
    "sion",
    "ity",
    "ness",
    "ment",
    "ance",
    "ence",
    "ive",
    "ous",
    "ical",
    "ology",
    "ometry",
)


def row_terms(source: str, terms: list[dict[str, str]]) -> dict[str, str]:
    """Send the spelling actually used in this row, under its complete expression."""
    entries = {term["src"]: term["tgt"] for term in terms}
    return {
        surface: entries[owner]
        for surface, owner in source_phrases(source, entries).items()
        if owner != entries[owner] and _HAN.search(entries[owner])
    }


def _mine_term_candidates(
    source: str, *, limit: int = GLOSSARY_CANDIDATE_LIMIT
) -> list[tuple[str, int]]:
    """Recurring expressions in the part text, ranked for selection.

    Returns (surface form, occurrences) pairs. An expression must
    recur at least three times across at least two paragraphs --
    below that, inconsistency has almost no surface to appear on,
    and the candidate list would drown in hapax noise. A shorter
    expression contained in a longer one of nearly the same count
    is dropped in favour of the phrase ("variational bound" over
    its parts when they almost always travel together).
    """
    plain = _plain_row_text(source)
    paragraphs = [paragraph for paragraph in re.split(r"\n\s*\n", plain) if paragraph.strip()]
    counts: Counter[str] = Counter()
    spread: dict[str, set[int]] = defaultdict(set)
    surfaces: dict[str, Counter[str]] = defaultdict(Counter)
    complete_compounds = set()
    for index, paragraph in enumerate(paragraphs):
        tokens = [(match.group(), match.start()) for match in TERM_WORD.finditer(paragraph)]
        for size in (1, 2, 3):
            for start in range(len(tokens) - size + 1):
                gram = tokens[start : start + size]
                if any(
                    paragraph[gram[k][1] + len(gram[k][0]) : gram[k + 1][1]] != " "
                    for k in range(size - 1)
                ):
                    continue
                words = [token[0] for token in gram]
                lower = [word.lower() for word in words]
                connected = size == 3 and lower[1] == "of"
                if connected:
                    content = (lower[0], lower[-1])
                elif size > 1 and lower[-1] in _COMPOUND_HEADS:
                    content = lower[:-1]
                else:
                    content = lower
                if any(word in _CANDIDATE_STOPWORDS for word in content):
                    continue
                if any(len(word) < 2 for word in words):
                    continue
                if size == 1 and len(words[0]) < 3 and not words[0].isupper():
                    continue
                key = " ".join(term_key_word(word) for word in words)
                # An internal connector can straddle a much longer
                # expression. Require at least one observed right boundary
                # so a bare modifier cannot masquerade as its complement.
                if connected:
                    end = gram[-1][1] + len(words[-1])
                    if (
                        start + size == len(tokens)
                        or paragraph[end : tokens[start + size][1]].strip()
                        or tokens[start + size][0].lower() in FUNCTION_WORDS
                    ):
                        complete_compounds.add(key)
                counts[key] += 1
                spread[key].add(index)
                surfaces[key][" ".join(words)] += 1
    candidates = {
        key: count
        for key, count in counts.items()
        if count >= _CANDIDATE_MIN_OCCURRENCES
        and len(spread[key]) >= _CANDIDATE_MIN_PARAGRAPHS
        and (" of " not in key or key in complete_compounds)
    }
    subsumed: set[str] = set()
    for key, count in candidates.items():
        words = key.split()
        if len(words) == 1:
            continue
        for sub_size in range(1, len(words)):
            for start in range(len(words) - sub_size + 1):
                sub = " ".join(words[start : start + sub_size])
                if sub in candidates and count >= 0.8 * candidates[sub]:
                    subsumed.add(sub)
    ranked = []
    for key, count in candidates.items():
        if key in subsumed:
            continue
        surface = surfaces[key].most_common(1)[0][0]
        words = surface.split()
        bonus = 0.0
        if any(len(word) >= 2 and word.isupper() for word in words):
            bonus += 1.0
        if any("-" in word for word in words):
            bonus += 0.8
        if any(word.lower().endswith(_TECHNICAL_SUFFIXES) for word in words):
            bonus += 0.8
        if any(len(word) >= 10 for word in words):
            bonus += 0.4
        if len(words) > 1:
            bonus += 0.5
        ranked.append((-(count + min(bonus, 1.9)), -len(spread[key]), surface, count))
    ranked.sort()
    return [(surface, count) for _score, _spread, surface, count in ranked[:limit]]
