"""Select source evidence, validate proposed terminology and merge document parts."""

import re
from collections import defaultdict
from collections.abc import Iterable

from scisvc.channel import GLOSSARY_BUILD_LIMIT
from scisvc.classification.annotations import _is_legal_notice, is_code_fragment
from scisvc.classification.people import is_affiliation_line, is_author_line
from scisvc.classification.rows import normalize_text
from scisvc.protection import ACRONYM, protect
from scisvc.quality.fields import _is_refusal, has_unwanted_translation_prefix
from scisvc.text_shape import (
    AUTHOR_CITATIONS,
    ENGINE_PLACEHOLDER_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    UNMAPPED_CID_PATTERN,
)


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


# Leave space for later parts even if the first part fills its quota.
# Only terms occurring in a request's source are sent to the model.
GLOSSARY_MAX_TERMS = 2 * GLOSSARY_BUILD_LIMIT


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


TERM_WORD = re.compile(r"[A-Za-z][A-Za-z]*(?:[-'][A-Za-z]+)*")


def term_key_word(word: str) -> str:
    """Lowercase with plural folding, so sample/samples count once."""
    lowered = word.lower()
    if len(lowered) > 4 and lowered.endswith("ies"):
        return lowered[:-3] + "y"
    if len(lowered) > 4 and lowered.endswith(("ses", "xes", "zes", "ches", "shes")):
        return lowered[:-2]
    if len(lowered) > 3 and lowered.endswith("s") and not lowered.endswith(("ss", "us", "is")):
        return lowered[:-1]
    return lowered


def _term_pattern(key: str):
    # A term inside a joined compound can have the opposite meaning.
    # A leading bullet or trailing dash is still a boundary.
    return re.compile(rf"(?<!\w)(?<!\w[-‐‑]){re.escape(key)}(?!\w|[-‐‑]\w)")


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
        and _term_pattern(normalized_term).search(normalized_source)
    )


def term_evidence(text: str) -> str:
    """Only prose can establish a term. Keep a barrier at every elision."""
    plain = _plain_row_text(text)
    if "(" in plain and ")" in plain:
        # Removing style changes around linked names and years leaves
        # padding inside the parentheses. Match the same complete
        # attributions that the translator preserves verbatim. Never
        # let the last word of one paragraph own a year in the next.
        parts = re.split(r"(\n\s*\n)", plain)
        for i in range(0, len(parts), 2):
            paragraph = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", parts[i]))
            for pattern in AUTHOR_CITATIONS:
                paragraph = pattern.sub(" … ", paragraph)
            parts[i] = paragraph
        plain = "".join(parts)
    plain = UNMAPPED_CID_PATTERN.sub(" … ", plain)
    return ENGINE_PLACEHOLDER_PATTERN.sub(" … ", plain)


def source_phrases(source: str, terms: Iterable[str]) -> dict[str, str]:
    """Map each observed form to its glossary owner for both guidance and review.

    The longest complete expression owns its span, not the entire row.
    A shorter term survives wherever it stands alone. Partial overlaps
    retain both expressions. Regular plurals need an observed singular
    and plural, never just two words that happen to share a stem.
    """
    plain = term_evidence(source)
    text = normalize_text(plain)
    forms: dict[str, set[str]] = defaultdict(set)
    for word in TERM_WORD.findall(plain):
        if not word.isupper():
            forms[term_key_word(word)].add(word.lower())
    owners = {term: term for term in terms}
    known = {term.casefold() for term in owners}
    for term in list(owners):
        # Pluralise the head, including in noun phrases with an of-complement.
        noun, connector, tail = term.partition(" of ")
        prefix, space, head = noun.rpartition(" ")
        if head.isupper():
            continue
        root = term_key_word(head)
        for word in sorted(forms.get(root, ())):
            variant = prefix + space + word + connector + tail
            if root in {word, head.lower()} and variant.casefold() not in known:
                owners[variant] = term
    spans = []
    for form in owners:
        key = normalize_text(form)
        if key and key in text:
            for hit in _term_pattern(key).finditer(text):
                spans.append((hit.start(), -hit.end(), form))
    found = set()
    right = -1
    for _, end, form in sorted(spans):
        if -end > right:
            found.add(form)
            right = -end
    return {form: owner for form, owner in owners.items() if form in found}


def term_pair(src: str, dst: str) -> tuple[str, str]:
    return _plain_row_text(src), _plain_row_text(dst)


def term_rows(glossary: list[dict[str, str]], rows: list[tuple[str, str]]):
    """Use the same alignment for late glossary decisions and final review."""
    mentions: dict[str, list[tuple[str, str]]] = {item["src"]: [] for item in glossary}
    for src, dst in rows:
        if src == dst:
            continue
        pair = term_pair(src, dst)
        for term in set(source_phrases(pair[0], mentions).values()):
            mentions[term].append(pair)
    return mentions


def _supported_glossary_terms(
    candidates: list[dict], source: str, *, limit: int = GLOSSARY_BUILD_LIMIT
) -> list[dict[str, str]]:
    """Keep only unambiguous renderings attested by this paper."""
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
        # for the model to interpret in context.
        if ACRONYM.fullmatch(src) and _HAN.search(tgt) and src not in tgt:
            continue
        if (
            not key
            or len(src) > 160
            or len(tgt) > 240
            or "\ufffd" in tgt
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
        masked, source_values = protect(src)
        # A mixed phrase must keep the same literal acronyms that the body
        # restores from markers. An expanded acronym would give the translator
        # an impossible target and manufacture a false consistency warning.
        if re.search("[a-z]", MARKER_PATTERN.sub("", masked)) and any(
            ACRONYM.fullmatch(value)
            and not re.search(rf"(?<![A-Za-z]){re.escape(value)}(?![A-Za-z])", tgt)
            for value in source_values.values()
        ):
            continue
        if MARKER_PATTERN.fullmatch(masked) and tgt != src:
            # The model cannot translate a literal unit hidden behind a
            # slot. A glossary instruction to expand it causes false alerts.
            continue
        if any(
            any(character.isdigit() for character in original)
            for original in (*source_values.values(), *protect(tgt)[1].values())
        ):
            continue
        previous = accepted.get(key)
        if previous is not None and normalize_text(previous["tgt"]) != normalize_text(tgt):
            conflicts.add(key)
            continue
        accepted.setdefault(key, {"src": src, "tgt": tgt})
    return [term for key, term in accepted.items() if key not in conflicts][:limit]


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


def _term_excerpts(source: str, terms: list[str]) -> str:
    """Show the opening and both early and late uses in a single selection pass."""
    plain = re.sub(r"\s+", " ", _plain_row_text(source))
    spans = [(0, 1400)]
    for term in terms:
        occurrences = re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", plain, re.IGNORECASE)
        if first := next(occurrences, None):
            last = first
            for occurrence in occurrences:
                last = occurrence
            for use in (first, last):
                spans.append((max(0, use.start() - 100), use.end() + 100))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], end)
        else:
            merged.append((start, end))
    return " … ".join(plain[start:end] for start, end in merged)


def _plain_row_text(text: str) -> str:
    return MARKER_PATTERN.sub(" … ", RICH_TAG_PATTERN.sub(" ", text))


_SECTION = re.compile(r"^(?:\d+|[A-Z](?=\.\d))(?:\.\d+)*[.。]?\s+")


def attested_rendering(mentions: list[tuple[str, str]], term: str) -> str | None:
    """Find a self-contained translation confirmed in independent running prose.

    A section label or a table entry can establish the *whole* equivalent.
    Shared characters between arbitrary sentences cannot. Require the same
    rendering at every occurrence, including a non-label occurrence. This
    establishes document consistency only, not semantic correctness.
    """
    if len(mentions) < 2:
        return None
    key = normalize_text(term)
    isolated = set()
    prose = []
    for src, dst in mentions:
        if normalize_text(_SECTION.sub("", src.strip())) != key:
            prose.append(dst)
            continue
        equivalent = _SECTION.sub("", dst.strip()).strip()
        if not 2 <= len(equivalent) <= 32 or not all(_HAN.fullmatch(c) for c in equivalent):
            return None
        isolated.add(equivalent)
    if not prose or len(isolated) != 1:
        return None
    target = isolated.pop()
    return target if all(_term_occurs(row, target) for row in prose) else None
