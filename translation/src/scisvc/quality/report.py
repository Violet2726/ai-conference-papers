"""Explain coverage, alignment and terminology findings without judging semantic quality."""

from scisvc.models import QualityReview, QualityReviewReason, TerminologyTerm

TERMINOLOGY_REVIEW_LIMIT = 10

# Large unverified passages or tables warrant attention even on very dense pages.
# Count the maximum extent for a page across outputs to avoid counting it twice.
ALIGNMENT_REVIEW_CHAR_SHARE = 0.025


ALIGNMENT_REVIEW_BLOCK_WORDS = 40


ALIGNMENT_REVIEW_CHARACTERS = 300


def alignment_record_needs_review(record: dict) -> bool:
    """Require review for material discrepancies or incomplete measurements."""
    if record.get("candidate_scan_truncated"):
        return True
    fields = (
        "unverified_source_characters",
        "unverified_source_char_share",
        "largest_unverified_source_block_words",
        "unverified_output_characters",
        "unverified_output_char_share",
    )
    values = [record.get(field) for field in fields]
    if not all(type(value) in (int, float) and value >= 0 for value in values):
        return True
    source_chars, source_share, largest_block_words, output_chars, output_share = values
    return (
        source_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or output_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or largest_block_words >= ALIGNMENT_REVIEW_BLOCK_WORDS
        or source_chars >= ALIGNMENT_REVIEW_CHARACTERS
        or output_chars >= ALIGNMENT_REVIEW_CHARACTERS
    )


def _alignment_reason(metrics: dict, reason) -> QualityReviewReason | None:
    records_by_page: dict[int, list[dict]] = {}
    for record in metrics.get("final_pdf_alignment_unverified") or []:
        if isinstance(record, dict) and isinstance(record.get("output_page"), int):
            records_by_page.setdefault(record["output_page"], []).append(record)
    kept_pages = []
    block_count = 0
    char_share = 0.0
    magnitude_known = True
    for page, records in sorted(records_by_page.items()):
        if not any(alignment_record_needs_review(record) for record in records):
            continue
        kept_pages.append(page)
        counts = [
            len(record.get("unverified_source_block_indices") or [])
            + len(record.get("unverified_output_block_indices") or [])
            for record in records
        ]
        shares = [
            record["unverified_source_char_share"]
            for record in records
            if isinstance(record.get("unverified_source_char_share"), (int, float))
        ]
        if len(shares) != len(records) or any(r.get("candidate_scan_truncated") for r in records):
            magnitude_known = False
        else:
            block_count += max(counts)
            char_share = max(char_share, max(shares))
    if not kept_pages:
        return None
    result = reason("alignment_unverified", kept_pages)
    if magnitude_known:
        result.unverified_block_count = block_count
        result.unverified_source_char_share = round(char_share, 4)
    return result


def quality_review_from_metrics(metrics: dict) -> QualityReview:
    flags = set(metrics.get("quality_flags") or [])
    mapping = {
        entry["output_page"]: entry["source_page"]
        for entry in metrics.get("page_mapping") or []
        if isinstance(entry, dict)
        and isinstance(entry.get("output_page"), int)
        and isinstance(entry.get("source_page"), int)
    }

    def reason(code: str, output_pages: list) -> QualityReviewReason:
        pages = sorted({page for page in output_pages if isinstance(page, int) and page >= 1})
        return QualityReviewReason(
            code=code,
            output_pages=pages,
            source_pages=sorted({mapping.get(page, page) for page in pages}),
        )

    reasons = []
    unlocated = set(metrics.get("unlocated_reasons") or [])
    if metrics.get("incomplete_clause_pages"):
        reasons.append(reason("incomplete_clause", metrics["incomplete_clause_pages"]))
    for code in ("claim_direction", "result_assignment"):
        pages = metrics.get(f"{code}_pages")
        if pages or code in unlocated:
            reasons.append(reason(code, pages or []))
    if metrics.get("possible_untranslated_pages") or metrics.get("unlocated_warning"):
        reasons.append(
            reason("possible_untranslated", metrics.get("possible_untranslated_pages") or [])
        )
    # Alignment unverified is a limit of the checker (geometry anchors
    # could not prove block correspondence), not evidence of missing
    # translation; it stays its own reason, never downgrades the
    # content-coverage status, and reaches the user only at material
    # magnitude (see alignment_record_needs_review).
    alignment = _alignment_reason(metrics, reason)
    if alignment is not None:
        reasons.append(alignment)
    # An identifier (arXiv number, DOI, URL) present in the source
    # page but missing or deformed in the output page is upstream
    # damage the alignment check cannot see: it proves blocks
    # correspond, not that retained text survived glyph assignment
    # and reflow character for character.
    if metrics.get("identifier_fidelity_pages") or "identifier_fidelity" in unlocated:
        reasons.append(
            reason("identifier_fidelity", metrics.get("identifier_fidelity_pages") or [])
        )
    if metrics.get("pdf_unsearchable_pages"):
        reasons.append(reason("pdf_text_not_fully_searchable", metrics["pdf_unsearchable_pages"]))
    # A retained rule (algorithm-box border, table rule) striking
    # through reflowed translated text: every glyph is present, so
    # only the geometry check sees it.
    if metrics.get("pdf_rule_collision_pages"):
        reasons.append(reason("pdf_rule_collision", metrics["pdf_rule_collision_pages"]))
    if metrics.get("pdf_variable_accent_pages"):
        reasons.append(reason("pdf_variable_accents", metrics["pdf_variable_accent_pages"]))
    if metrics.get("pdf_math_symbol_pages"):
        reasons.append(reason("pdf_math_symbols", metrics["pdf_math_symbol_pages"]))
    if metrics.get("pdf_math_delimiter_pages"):
        reasons.append(reason("pdf_math_delimiters", metrics["pdf_math_delimiter_pages"]))
    if metrics.get("pdf_figure_overlay_pages"):
        reasons.append(reason("pdf_figure_overlay", metrics["pdf_figure_overlay_pages"]))
    if metrics.get("pdf_template_pages"):
        reasons.append(reason("pdf_template_preserved", metrics["pdf_template_pages"]))
    if metrics.get("pdf_listing_pages"):
        reasons.append(reason("pdf_listing_fidelity", metrics["pdf_listing_pages"]))
    # Missing guidance and an observed disagreement are separate findings.
    if metrics.get("glossary_status") == "incomplete":
        reasons.append(QualityReviewReason(code="terminology_incomplete"))
    adherence = metrics.get("glossary_adherence")
    if isinstance(adherence, dict):
        low_terms = [
            TerminologyTerm(
                src=term["src"],
                tgt=term["tgt"],
                source_rows=term["source_rows"],
                rendered_rows=term["rendered_rows"],
            )
            for term in adherence.get("low_adherence_terms") or []
            if isinstance(term, dict)
            and isinstance(term.get("src"), str)
            and isinstance(term.get("tgt"), str)
            and isinstance(term.get("source_rows"), int)
            and isinstance(term.get("rendered_rows"), int)
        ]
        count = adherence.get("low_adherence_term_count")
        if low_terms or (isinstance(count, int) and count > 0):
            suggestion = reason("terminology_inconsistent", metrics.get("terminology_pages") or [])
            suggestion.terminology_term_count = (
                count if isinstance(count, int) and count > 0 else len(low_terms)
            )
            suggestion.terminology_terms = low_terms[:TERMINOLOGY_REVIEW_LIMIT]
            reasons.append(suggestion)
    if "upstream_fallback_used" in flags:
        reasons.append(reason("upstream_fallback_used", metrics["translated_fallback_pages"]))
    if "pdf_links_not_fully_preserved" in flags:
        reasons.append(reason("pdf_links_not_fully_preserved", metrics["incomplete_link_pages"]))
    if "no_translatable_content" in flags:
        return QualityReview(
            level="retained_only",
            reasons=[QualityReviewReason(code="no_translatable_content"), *reasons],
        )
    return QualityReview(level="review" if reasons else "checked", reasons=reasons)
