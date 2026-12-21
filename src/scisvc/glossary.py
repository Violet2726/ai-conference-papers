"""Consolidated paper glossary: extraction support, filtering, adherence.

One bounded glossary covers the whole paper and is injected only
into requests whose source contains a term. The engine translates in
20-page parts and only exposes each part's text when that part
starts, so the glossary is built from the first part and then
extended by merging each later part's terms -- never frozen at the
first part, which left appendix terminology outside a glossary that
claimed whole-paper coverage. This module owns what counts as a
supported term (evidenced by the paper text itself, no protected
values, no conflicting renderings), how part glossaries merge, and
the adherence measurement that tells whether translations followed
it. The engine adapter owns when terms are requested and injected.

Consistency amplifies whatever rendering it is given, right or
wrong: one build chose the variational bound's direction for a
whole paper, and no layer checked the chosen tgt against the
paper's own usage. A rendering therefore passes two checks before
it is injected. Deterministic form rules reject or canonicalise
renderings whose shape cannot be used as written (an acronym
expanded into Han the body never writes, a proper name with a
category noun glued on, a trailing modifier particle). The
remaining Han renderings go through one bounded model review per
part build -- src, tgt, and the term's own contexts from the
paper -- which may correct or drop a rendering but never add
terms; a dropped term is merely unforced, while a wrong forced
rendering is wrong everywhere.
"""

import re
from collections import Counter, defaultdict

from scisvc.content_classification import (
    _is_legal_notice,
    is_affiliation_line,
    is_author_line,
    is_code_fragment,
    normalize_text,
)
from scisvc.protection import protect
from scisvc.text_shape import MARKER_PATTERN
from scisvc.translation_quality import _is_refusal, has_unwanted_translation_prefix


def _term_extraction_source(user_prompt: str) -> str:
    marker = re.search(r"(?im)^\s*(?:Input Text|Source Text|Text to Analyze)\s*:\s*", user_prompt)
    if marker is None:
        return ""
    remainder = user_prompt[marker.end() :]
    opening = re.match(r"\s*`{3,4}[^\r\n]*\r?\n", remainder)
    if opening:
        content = remainder[opening.end() :]
        closing = re.search(r"\r?\n\s*`{3,4}\s*(?:\r?\n|$)", content)
        if closing:
            return content[: closing.start()].strip()
    ending = re.search(r"(?im)^\s*(?:Return JSON|Output Format)\b", remainder)
    return remainder[: ending.start()].strip() if ending else remainder.strip()


# One glossary build (one engine part) asks for at most 60 terms --
# the bound the single whole-paper build always used. The merged
# table may hold twice that, so a later part's terminology is not
# crowded out by a first part that filled its own quota, while the
# table stays bounded however many parts a long paper splits into.
# Injection cost does not grow with the table (only terms occurring
# in a request's source are injected); the cap bounds the adherence
# scan and the metrics record.
GLOSSARY_BUILD_LIMIT = 60
GLOSSARY_MAX_TERMS = 120

_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_PARENTHETICAL = re.compile(r"[(\uff08][^)\uff09]*[)\uff09]")


def _canonical_rendering(tgt: str, *, keep_slash: bool = False) -> str:
    """One exact rendering, without gloss or alternatives.

    Glossary candidates arrive as "低秩适配（LoRA）" or "适配/适应":
    injected verbatim, the parenthetical instructs the model to
    repeat an abbreviation the source row may not contain, and the
    slash offers two renderings where consistency needs one. The
    canonical form keeps the main rendering only. A rendering that
    is entirely parenthetical is kept as-is.
    """
    stripped = _PARENTHETICAL.sub(" ", tgt)
    if not keep_slash:
        # "编码器/解码器" for "encoder/decoder" is one rendering, not
        # two alternatives; the caller keeps the slash then.
        stripped = re.split(r"[/\uff0f]", stripped)[0]
    stripped = re.sub(r"\s+", " ", stripped).strip(" \t\u3002.,;:\uff1b\uff1a")
    # A trailing modifier particle is grammar, not terminology:
    # "pre-trained -> 预训练的" misses every noun-form use
    # ("预训练模型") in adherence and instructs the model to write
    # the particle where the sentence does not want it. The stem
    # matches both forms.
    if len(stripped) > 2 and stripped.endswith("\u7684"):
        stripped = stripped[:-1]
    return stripped or tgt.strip()


def _term_occurs(source: str, term: str) -> bool:
    normalized_source = normalize_text(source)
    normalized_term = normalize_text(term)
    if _HAN.search(normalized_term):
        # Chinese typesetting drops or inserts spaces around Latin
        # fragments freely ("RoBERTa 模型" vs "RoBERTa模型"), and a
        # parenthetical gloss is not part of the rendering; neither
        # difference is a terminology inconsistency, so neither may
        # count as a miss. The Han characters themselves must match
        # exactly -- a synonym still counts as not rendered.
        core = normalize_text(_canonical_rendering(term))
        compact_source = re.sub(r"\s+", "", normalized_source)
        compact_core = re.sub(r"\s+", "", core)
        return bool(compact_core) and compact_core in compact_source
    return bool(
        normalized_source
        and normalized_term
        and re.search(rf"(?<!\w){re.escape(normalized_term)}(?!\w)", normalized_source)
    )


def _supported_glossary_terms(
    candidates: list[dict], source: str, *, limit: int = 60
) -> list[dict[str, str]]:
    """Keep only glossary entries evidenced by the paper text itself.

    One consolidated glossary replaces BabelDOC's per-chunk term
    extraction: in the BERT full-paper run that stage cost 68 of 220
    model requests and 108k of 443k tokens (completion exceeding
    prompt, as every chunk generated its own unbounded list), while
    the page-range successes that never ran it showed no terminology
    deficit. A bounded list per engine part, merged across parts and
    injected only into requests whose source contains the term,
    keeps the consistency mechanism at a fraction of the cost: one
    glossary request per part instead of one per chunk.
    """
    accepted: dict[str, dict[str, str]] = {}
    conflicts: set[str] = set()
    for candidate in candidates[:200]:
        src = re.sub(r"\s+", " ", candidate["src"]).strip()
        tgt = _canonical_rendering(
            re.sub(r"\s+", " ", candidate["tgt"]).strip(), keep_slash="/" in src
        )
        key = normalize_text(src)
        # A proper name with a category noun glued on ("Youtube-BB
        # -> YouTube-BB 数据集", "AdamW -> AdamW 优化器") is not a
        # rendering the body can use at every mention: rows keep
        # the bare name, adherence reads that as inconsistency, and
        # the instruction asks for the noun where the sentence
        # already supplies one. Canonicalise to the name itself,
        # in the source's own spelling; keeping the name is the
        # only guidance such an entry can honestly give.
        compact_src = re.sub(r"\s+", "", src).casefold()
        compact_tgt = re.sub(r"\s+", "", tgt).casefold()
        if (
            compact_tgt.startswith(compact_src)
            and len(compact_tgt) > len(compact_src)
            and all(_HAN.match(character) for character in compact_tgt[len(compact_src) :])
        ):
            tgt = src
        # A lone acronym rendered as its Han expansion ("OCR ->
        # 光学字符识别", "AI -> 人工智能") instructs a form Chinese
        # academic prose does not use at every mention -- the body
        # keeps the acronym (12 of 13 OCR rows in one run), so the
        # entry manufactures the inconsistency it then reports.
        # The expansion, when the paper spells it out, enters as
        # its own term. Composite forms ("ZS CLIP -> 零样本CLIP")
        # are compositional renderings, not expansions, and stay
        # for the model review to judge.
        if (
            re.fullmatch(r"[A-Z]{2,}", src)
            and _HAN.search(tgt)
            and src not in tgt
        ):
            continue
        if (
            not key
            or len(src) > 160
            or len(tgt) > 240
            or not _term_occurs(source, src)
            or _is_legal_notice(src)
            or is_author_line(src)
            or is_affiliation_line(src)
            or is_code_fragment(src)
            or MARKER_PATTERN.search(src)
            or MARKER_PATTERN.search(tgt)
            or has_unwanted_translation_prefix(tgt, src)
            or _is_refusal(tgt, src)
        ):
            continue
        # A term carrying a protected value ("ResNet-50 -> ResNet-50",
        # "F1 score -> F1 分数") reaches the model only as a marker in
        # the source rows, so the glossary entry can do nothing but
        # instruct the model to write that value literally beside its
        # marker -- the duplication the marker contract forbids. The
        # marker already preserves the value exactly; such entries
        # are dropped, not injected.
        if any(
            any(character.isdigit() for character in original)
            for text in (src, tgt)
            for original in protect(text, "glossary")[1].values()
        ):
            continue
        previous = accepted.get(key)
        if previous is not None and normalize_text(previous["tgt"]) != normalize_text(tgt):
            conflicts.add(key)
            continue
        accepted.setdefault(key, {"src": src, "tgt": tgt})
    return [term for key, term in accepted.items() if key not in conflicts][:limit]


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
        if count >= _CANDIDATE_MIN_OCCURRENCES
        and len(spread[key]) >= _CANDIDATE_MIN_PARAGRAPHS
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


def _merge_glossary_terms(
    existing: list[dict[str, str]],
    additions: list[dict[str, str]],
    *,
    limit: int = GLOSSARY_MAX_TERMS,
) -> list[dict[str, str]]:
    """Merge a later part's terms into the glossary already in use.

    An entry already injected into earlier parts always wins: a
    later part proposing a different rendering for the same source
    term must not change the rendering mid-paper, which is exactly
    the inconsistency the glossary exists to prevent. New source
    terms are appended until the merged cap; the caller sizes the
    build request to the remaining room, so the cap only binds when
    the model returns more than asked.
    """
    merged = list(existing)
    seen = {normalize_text(term["src"]) for term in merged}
    for term in additions:
        if len(merged) >= limit:
            break
        key = normalize_text(term["src"])
        if key in seen:
            continue
        seen.add(key)
        merged.append(term)
    return merged


def _reviewable_glossary_terms(
    terms: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Entries whose tgt is a translation judgement worth checking.

    Identity entries (proper names kept as written) carry no
    rendering decision; everything with Han in the tgt does.
    """
    return [term for term in terms if _HAN.search(term["tgt"]) and term["tgt"] != term["src"]]


def _term_contexts(source: str, term: str, *, limit: int = 2) -> list[str]:
    """The term's own contexts from the part text, for tgt review.

    First and last occurrence, so a sense that only the appendix
    usage disambiguates is in front of the reviewer; each context
    is a bounded window around the occurrence, plain text only.
    """
    plain = _plain_row_text(source)
    occurrences = list(
        re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", plain, re.IGNORECASE)
    )
    if not occurrences:
        return []
    chosen = [occurrences[0]]
    if len(occurrences) > 1:
        chosen.append(occurrences[-1])
    contexts = []
    for match in chosen[:limit]:
        start = max(0, match.start() - 160)
        end = min(len(plain), match.end() + 160)
        context = re.sub(r"\s+", " ", plain[start:end]).strip()
        if context and context not in contexts:
            contexts.append(context)
    return contexts


def _apply_glossary_review(
    additions: list[dict[str, str]],
    verdicts: list[dict],
    source: str,
) -> tuple[list[dict[str, str]], int, int]:
    """Apply model-review verdicts to one build's additions.

    A verdict may correct a rendering or drop the term; it may
    never add a term or touch an entry that was not under review.
    A corrected rendering must pass the same supported-term filter
    as an original candidate, or the term is dropped instead --
    an unforced term risks inconsistency, a wrong forced rendering
    is wrong at every mention. Conflicting verdicts for one term
    drop it. Returns (terms, corrected, dropped).
    """
    reviewable = {normalize_text(term["src"]) for term in _reviewable_glossary_terms(additions)}
    decisions: dict[str, dict | None] = {}
    for verdict in verdicts:
        key = normalize_text(verdict["src"])
        if key not in reviewable:
            continue
        if key in decisions and decisions[key] != verdict:
            decisions[key] = None
        else:
            decisions.setdefault(key, verdict)
    terms: list[dict[str, str]] = []
    corrected = 0
    dropped = 0
    for term in additions:
        key = normalize_text(term["src"])
        if key not in decisions:
            terms.append(term)
            continue
        verdict = decisions[key]
        if verdict is None or verdict["verdict"] == "drop":
            dropped += 1
            continue
        replacement = _supported_glossary_terms(
            [{"src": term["src"], "tgt": verdict["tgt"]}], source, limit=1
        )
        if not replacement:
            dropped += 1
            continue
        if normalize_text(replacement[0]["tgt"]) != normalize_text(term["tgt"]):
            corrected += 1
        terms.append(replacement[0])
    return terms, corrected, dropped


def _plain_row_text(text: str) -> str:
    return MARKER_PATTERN.sub(" ", re.sub(r"<[^>]*>", " ", text))


# When does low adherence ask a human to look? A faithful row may
# pronominalise a repeated mention or use a synonym, so the aggregate
# ratio (0.79 on the DDPM run) mixes legitimate variation with real
# inconsistency and must not flag a paper by itself. Per term the
# signal is sharper: a Han rendering used in fewer than half of at
# least three source rows means the majority of mentions chose
# something else -- the tractable-style three-renderings failure --
# while one or two rows can be a single pronominalisation. This
# grades a review prompt only; it never fails a task.
LOW_ADHERENCE_MIN_ROWS = 3
LOW_ADHERENCE_MAX_RATIO = 0.5
LOW_ADHERENCE_REPORT_LIMIT = 20


def _glossary_adherence(
    glossary: list[dict[str, str]], rows: list[tuple[str, str]]
) -> dict[str, object] | None:
    """Measure how often validated rows use the glossary rendering.

    Until now the glossary was injected on faith: metrics recorded
    only how many terms were built, never whether translations
    followed them, so a glossary the model ignored was
    indistinguishable from one it honoured. This counts, per term,
    the translated source rows containing the term and how many of
    their translations contain the glossary rendering. It is a
    measurement, not a gate: a faithful row may pronominalise a
    repeated mention or use a synonym, so adherence is a lower
    bound. Terms whose rendering is used in a minority of their
    recurring rows are named in ``low_adherence_terms`` (worst
    first, bounded) so the quality review can point at the actual
    terminology instead of a bare ratio; the full table is recorded
    separately in task metrics (``glossary_entries``).
    """
    if not glossary:
        return None
    translated_rows = [
        (_plain_row_text(source), _plain_row_text(translated))
        for source, translated in rows
        if translated != source
    ]
    terms_evaluated = 0
    source_rows = 0
    rendered_rows = 0
    han_terms = 0
    han_source_rows = 0
    han_rendered_rows = 0
    never_rendered = 0
    never_rendered_frequent = 0
    low_adherence_terms: list[dict[str, object]] = []
    for term in glossary:
        containing = [
            translated
            for source, translated in translated_rows
            if _term_occurs(source, term["src"])
        ]
        if not containing:
            continue
        rendered = sum(1 for translated in containing if _term_occurs(translated, term["tgt"]))
        terms_evaluated += 1
        source_rows += len(containing)
        rendered_rows += rendered
        # Renderings kept in the source language (proper names) are
        # restored by markers and inflate adherence trivially; the
        # Han-rendering subset is the consistency signal that can
        # actually fail.
        if _HAN.search(term["tgt"]):
            han_terms += 1
            han_source_rows += len(containing)
            han_rendered_rows += rendered
            if (
                len(containing) >= LOW_ADHERENCE_MIN_ROWS
                and rendered / len(containing) < LOW_ADHERENCE_MAX_RATIO
            ):
                low_adherence_terms.append(
                    {
                        "src": term["src"],
                        "tgt": term["tgt"],
                        "source_rows": len(containing),
                        "rendered_rows": rendered,
                    }
                )
        if rendered == 0:
            never_rendered += 1
            if len(containing) >= 3:
                never_rendered_frequent += 1
    low_adherence_terms.sort(
        key=lambda term: (
            -(term["source_rows"] - term["rendered_rows"]),
            term["src"],
        )
    )
    return {
        "terms_evaluated": terms_evaluated,
        "terms_without_translated_source_rows": len(glossary) - terms_evaluated,
        "source_rows": source_rows,
        "rendered_rows": rendered_rows,
        "row_adherence": round(rendered_rows / source_rows, 4) if source_rows else None,
        "han_rendering_terms": han_terms,
        "han_source_rows": han_source_rows,
        "han_rendered_rows": han_rendered_rows,
        "han_row_adherence": (
            round(han_rendered_rows / han_source_rows, 4) if han_source_rows else None
        ),
        "terms_never_rendered": never_rendered,
        "terms_never_rendered_frequent": never_rendered_frequent,
        "low_adherence_term_count": len(low_adherence_terms),
        "low_adherence_terms": low_adherence_terms[:LOW_ADHERENCE_REPORT_LIMIT],
    }
