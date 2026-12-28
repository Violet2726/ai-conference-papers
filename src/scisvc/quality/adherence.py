"""Measure agreement between source-backed terms and validated translations."""

from scisvc.glossary import _HAN, _plain_row_text, _term_occurs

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

    A sentence may substitute a pronoun or synonym. This lexical lower
    bound indicates where to review terminology, without certifying meaning.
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
