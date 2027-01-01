"""Measure agreement between source-backed terms and validated translations."""

import re

from scisvc.classification.rows import normalize_text
from scisvc.glossary import _HAN, _term_occurs, attested_rendering, term_pair, term_rows
from scisvc.quality.report import TERMINOLOGY_REVIEW_LIMIT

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


def _covers_mentions(rows, forms, core):
    """A translated occurrence cannot account for multiple related source words."""
    words = re.compile(r"\b(?:" + "|".join(map(re.escape, forms)) + r")\b")
    for src, dst in rows:
        count = len(words.findall(normalize_text(src)))
        if not count or normalize_text(dst).replace(" ", "").count(core) < count:
            return False
    return True


def _grammatical_variant(term: dict[str, str], rows: list[tuple[str, str]]) -> bool:
    """Allow a grammatical change only with evidence for *each* mention.

    The literal counters still measure the model-supplied glossary. A missing
    modifier or a missing comparison must remain visible to reviewers.
    """
    src, target = term["src"], term["tgt"]
    # Chinese adverbial 地 is optional. Require the entire modified stem,
    # never a substring shared between unrelated technical terms.
    if re.fullmatch(r"[a-zA-Z]{3,}ly", src, re.I) and re.fullmatch(
        r"[\u3400-\u9fff]{2,}地", target
    ):
        return _covers_mentions(rows, (src.casefold(), src[:-2].casefold()), target[:-1])
    # Verb and adjunct have different syntax: "we compared" vs "compared
    # with". Do not extend the equivalence to a noun or a compound term.
    if src.casefold() not in {"compared", "contrasted"} or target not in {
        "比较",
        "对比",
        "相比",
        "相较",
    }:
        return False
    adjunct = re.compile(rf"\b{re.escape(src)}\s+(?:to|with|against)\b", re.I)
    return all(
        _term_occurs(dst, target)
        or (
            adjunct.search(original)
            and re.search(r"(?:与|和|跟)[^。！？；\n]{1,80}(?:相比|相较|对比|比较)|相[较比]于", dst)
        )
        for original, dst in rows
    )


def _inflected_phrase(term, glossary, mentions):
    """Allow a grammatical suffix or prefix with independent lexical evidence.

    Require two distinct examples of the base term without the derivative.
    The literal reference score remains separate.
    """
    src, target = term["src"], term["tgt"]
    if re.fullmatch(r"[a-z]{3,}ly", src) and re.fullmatch(r"[\u3400-\u9fff]{2,}上", target):
        sibling = src[:-2]
        cores = {target[:-1]}
    elif src.endswith("ed") and len(src) >= 6:
        sibling = src[:-2] + "ing"
        cores = {
            target[len(prefix) :]
            for prefix in ("经", "经过", "已", "已经", "被", "进行过")
            if target.startswith(prefix)
        }
    else:
        return False
    for other in glossary:
        core = other["tgt"]
        if other["src"] != sibling or len(core) < 2 or core not in cores:
            continue
        evidence = {
            normalize_text(original)
            for original, _ in mentions[sibling]
            if not _term_occurs(original, src)
        }
        return len(evidence) >= 2 and _covers_mentions(
            mentions[sibling] + mentions[src],
            (sibling.casefold(), src.casefold()),
            normalize_text(core).replace(" ", ""),
        )
    return False


def _glossary_adherence(
    glossary: list[dict[str, str]],
    rows: list[tuple[str, str]],
    *,
    differing_rows: set[tuple[str, str]] | None = None,
) -> dict[str, object] | None:
    """Measure how often validated rows use the glossary rendering.

    A sentence may substitute a pronoun or synonym. This lexical lower
    bound indicates where to review terminology, without certifying meaning.
    """
    if not glossary:
        return None
    mentions = term_rows(glossary, rows)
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
        containing = mentions[term["src"]]
        if not containing:
            continue
        rendered = sum(1 for _, translated in containing if _term_occurs(translated, term["tgt"]))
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
                # Keep the exact reference counts above. A document-wide
                # alternative supported by aligned text is not variation.
                and not (rendered == 0 and attested_rendering(containing, term["src"]))
                and not _inflected_phrase(term, glossary, mentions)
                and not _grammatical_variant(term, containing)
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
    if differing_rows is not None and low_adherence_terms:
        # Match only complete validated pairs for the terms shown to the reader.
        # A cache hit or an occurrence of the word alone gives no page evidence.
        differing = {
            pair
            for item in low_adherence_terms[:TERMINOLOGY_REVIEW_LIMIT]
            for pair in mentions[item["src"]]
            if not _term_occurs(pair[1], item["tgt"])
        }
        differing_rows.update(row for row in rows if term_pair(*row) in differing)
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
