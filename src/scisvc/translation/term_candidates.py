"""Mine recurring technical noun phrases before asking the model for terminology."""

import re
from collections import Counter, defaultdict

from scisvc.text_shape import MARKER_PATTERN

# Deterministic candidate mining. Free model selection has no
# coverage guarantee: the DDPM run rendered "tractable" three ways
# because a three-occurrence technical adjective, competing against
# a 60-term cap under a prompt that excluded "generic words", most
# likely never entered the table, and batches then chose
# independently. Frequency and distribution are computable, so
# they are computed: recurring expressions are mined from the part
# text and handed to the model as a measured list to work through,
# while the model keeps the semantic judgement (which expressions
# need one rendering, and what it is). Mining only guarantees the
# expression is put in front of the model with its recurrence
# evidence instead of being buried in tens of thousands of
# characters of paper text.
#
# Ranking is occurrence count first -- recurrence is what makes
# inconsistency visible -- with a bounded shape bonus so a
# low-count technical expression (acronym, hyphenated compound,
# technical suffix, long word, multiword phrase) outranks an
# equally frequent ordinary word for the bounded candidate list.
# The bonus is capped below two occurrences so shape never
# outweighs clearly stronger recurrence. Replay on real tracking
# corpora (DDPM/CLIP/Adam/ResNet) put "tractable" and
# "codelength" (3 occurrences each) inside the list, where raw
# frequency ranked them ~290th of 315.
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


_CANDIDATE_WORD = re.compile(r"[A-Za-z][A-Za-z]*(?:[-'][A-Za-z]+)*")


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


def _candidate_key_word(word: str) -> str:
    """Lowercase with plural folding, so sample/samples count once."""
    lowered = word.lower()
    if len(lowered) > 4 and lowered.endswith("ies"):
        return lowered[:-3] + "y"
    if len(lowered) > 4 and lowered.endswith(("ses", "xes", "zes", "ches", "shes")):
        return lowered[:-2]
    if len(lowered) > 3 and lowered.endswith("s") and not lowered.endswith(("ss", "us", "is")):
        return lowered[:-1]
    return lowered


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
    plain = MARKER_PATTERN.sub(" ", re.sub(r"<[^>]*>", " ", source))
    paragraphs = [paragraph for paragraph in re.split(r"\n\s*\n", plain) if paragraph.strip()]
    counts: Counter[str] = Counter()
    spread: dict[str, set[int]] = defaultdict(set)
    surfaces: dict[str, Counter[str]] = defaultdict(Counter)
    for index, paragraph in enumerate(paragraphs):
        tokens = [(match.group(), match.start()) for match in _CANDIDATE_WORD.finditer(paragraph)]
        for size in (1, 2, 3):
            for start in range(len(tokens) - size + 1):
                gram = tokens[start : start + size]
                if any(
                    paragraph[gram[k][1] + len(gram[k][0]) : gram[k + 1][1]] != " "
                    for k in range(size - 1)
                ):
                    continue
                words = [token[0] for token in gram]
                if any(word.lower() in _CANDIDATE_STOPWORDS for word in words):
                    continue
                if any(len(word) < 2 for word in words):
                    continue
                if size == 1 and len(words[0]) < 3 and not words[0].isupper():
                    continue
                key = " ".join(_candidate_key_word(word) for word in words)
                counts[key] += 1
                spread[key].add(index)
                surfaces[key][" ".join(words)] += 1
    candidates = {
        key: count
        for key, count in counts.items()
        if count >= _CANDIDATE_MIN_OCCURRENCES and len(spread[key]) >= _CANDIDATE_MIN_PARAGRAPHS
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
