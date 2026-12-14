"""Consolidated paper glossary: extraction support, filtering, adherence.

One bounded glossary is built from the whole paper and injected only
into requests whose source contains a term. This module owns what
counts as a supported term (evidenced by the paper text itself, no
protected values, no conflicting renderings) and the adherence
measurement that tells whether translations followed it. The engine
adapter owns when terms are requested and injected.
"""

import re
import unicodedata

from scisvc.content_classification import (
    _is_legal_notice,
    is_affiliation_line,
    is_author_line,
    is_code_fragment,
)
from scisvc.translation_quality import (
    MARKER_PATTERN,
    _is_refusal,
    has_unwanted_translation_prefix,
    protect,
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


def normalize_term_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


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
    return stripped or tgt.strip()


def _term_occurs(source: str, term: str) -> bool:
    normalized_source = normalize_term_text(source)
    normalized_term = normalize_term_text(term)
    if _HAN.search(normalized_term):
        # Chinese typesetting drops or inserts spaces around Latin
        # fragments freely ("RoBERTa 模型" vs "RoBERTa模型"), and a
        # parenthetical gloss is not part of the rendering; neither
        # difference is a terminology inconsistency, so neither may
        # count as a miss. The Han characters themselves must match
        # exactly -- a synonym still counts as not rendered.
        core = normalize_term_text(_canonical_rendering(term))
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
    deficit. A single bounded list, built once from the whole paper
    and injected only into requests whose source contains the term,
    keeps the consistency mechanism at a fraction of the cost.
    """
    accepted: dict[str, dict[str, str]] = {}
    conflicts: set[str] = set()
    for candidate in candidates[:200]:
        src = re.sub(r"\s+", " ", candidate["src"]).strip()
        tgt = _canonical_rendering(
            re.sub(r"\s+", " ", candidate["tgt"]).strip(), keep_slash="/" in src
        )
        key = normalize_term_text(src)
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
        if previous is not None and normalize_term_text(previous["tgt"]) != normalize_term_text(
            tgt
        ):
            conflicts.add(key)
            continue
        accepted.setdefault(key, {"src": src, "tgt": tgt})
    return [term for key, term in accepted.items() if key not in conflicts][:limit]


def _plain_row_text(text: str) -> str:
    return MARKER_PATTERN.sub(" ", re.sub(r"<[^>]*>", " ", text))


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
    bound and a term that recurs yet is never rendered as listed is
    the strong inconsistency signal. Counts only -- no paper text
    leaves the task process.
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
        if rendered == 0:
            never_rendered += 1
            if len(containing) >= 3:
                never_rendered_frequent += 1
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
    }
