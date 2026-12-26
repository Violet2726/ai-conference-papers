"""Validate proposed terms against their source, review translations and merge results."""

import re

from scisvc.classification.annotations import _is_legal_notice, is_code_fragment
from scisvc.classification.people import is_affiliation_line, is_author_line
from scisvc.classification.rows import normalize_text
from scisvc.protection import protect
from scisvc.quality.fields import _is_refusal, has_unwanted_translation_prefix
from scisvc.text_shape import MARKER_PATTERN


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
        if re.fullmatch(r"[A-Z]{2,}", src) and _HAN.search(tgt) and src not in tgt:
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
    occurrences = list(re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", plain, re.IGNORECASE))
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
