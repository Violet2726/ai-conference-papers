"""Explain coverage, alignment and terminology findings without judging semantic quality."""

from scisvc.models import QualityReview, QualityReviewReason, TerminologyTerm

# When does unproven block correspondence ask a human to look?
#
# The alignment checker judges blocks but used to report pages, so one
# eight-character formula fragment flagged a page exactly like a page
# whose correspondence could not be proven at all. Replaying three real
# papers (Adam, ResNet, DDPM; twelve flagged pages) showed eleven pages
# carrying at most 2.3% of the page's source characters in unverified
# blocks -- numbered headings whose Chinese box shrank below the area
# threshold, formula fragments, a split table header -- every one with
# its translation present in an overlapping output block, and one page
# (DDPM p4, 56% of the page) where correspondence genuinely could not
# be proven across an algorithm box and display formulas. The smallest
# page worth keeping in that sample carried 3.9%.
#
# A page therefore reaches the user only when the unverified magnitude
# is material by any independent measure: at least 2.5% of the page's
# characters on either side (between the sample's noise ceiling and
# its smallest real case, biased toward flagging), one unverified
# source block of at least 40 words (a body paragraph, however dense
# the page), or at least 300 unverified characters on either side.
# Below that the page stays in metrics as a diagnostic record and does
# not turn the task into "needs review". This grades the prompt only:
# alignment proves correspondence, not that translation happened --
# missing translation remains the unchanged-English hard gate's job,
# which this threshold does not touch. Magnitude comes from block and
# character counts, evidence independent of the content classification
# that routed translation.
ALIGNMENT_REVIEW_CHAR_SHARE = 0.025


ALIGNMENT_REVIEW_BLOCK_WORDS = 40


ALIGNMENT_REVIEW_CHARACTERS = 300


def alignment_record_needs_review(record: dict) -> bool | None:
    """Grade one page's alignment record; ``None`` if magnitude unknown.

    Unknown magnitude must fail closed: callers treat ``None`` as
    needing review, so metrics recorded before magnitude existed keep
    flagging exactly as they did.
    """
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
    if not all(isinstance(value, (int, float)) for value in values):
        return None
    source_chars, source_share, largest_block_words, output_chars, output_share = values
    return (
        source_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or output_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or largest_block_words >= ALIGNMENT_REVIEW_BLOCK_WORDS
        or source_chars >= ALIGNMENT_REVIEW_CHARACTERS
        or output_chars >= ALIGNMENT_REVIEW_CHARACTERS
    )


def _alignment_reason(metrics: dict, reason) -> QualityReviewReason | None:
    pages = sorted(
        {page for page in metrics.get("alignment_unverified_pages") or [] if isinstance(page, int)}
    )
    if not pages:
        return None
    records_by_page: dict[int, list[dict]] = {}
    for record in metrics.get("final_pdf_alignment_unverified") or []:
        if isinstance(record, dict) and isinstance(record.get("output_page"), int):
            records_by_page.setdefault(record["output_page"], []).append(record)
    kept_pages = []
    block_count = 0
    char_share = 0.0
    magnitude_known = True
    for page in pages:
        # Monolingual and bilingual outputs record the same page
        # separately; the page is graded by its largest record so a
        # disagreement between outputs fails closed, and its magnitude
        # is counted once.
        records = records_by_page.get(page) or []
        verdicts = [alignment_record_needs_review(record) for record in records]
        if records and not any(verdict is not False for verdict in verdicts):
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
        if not records or len(shares) != len(records):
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
    if metrics.get("claim_direction_pages"):
        reasons.append(reason("claim_direction", metrics["claim_direction_pages"]))
    if metrics.get("possible_untranslated_pages"):
        reasons.append(reason("possible_untranslated", metrics["possible_untranslated_pages"]))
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
    if metrics.get("identifier_fidelity_pages"):
        reasons.append(reason("identifier_fidelity", metrics["identifier_fidelity_pages"]))
    if metrics.get("pdf_unsearchable_pages"):
        reasons.append(reason("pdf_text_not_fully_searchable", metrics["pdf_unsearchable_pages"]))
    # A retained rule (algorithm-box border, table rule) striking
    # through reflowed translated text: every glyph is present, so
    # only the geometry check sees it.
    if metrics.get("pdf_rule_collision_pages"):
        reasons.append(reason("pdf_rule_collision", metrics["pdf_rule_collision_pages"]))
    # Glossary adherence used to be measured and then ignored: a term
    # rendered three different ways across the paper left no trace a
    # reader could act on. Terms rendered in a minority of their
    # recurring rows (graded in glossary.py, where the measurement
    # lives) now ask for a look, naming the terms. This is a review
    # prompt, never a gate: a synonym or pronominalised mention is
    # faithful translation, so low adherence must not fail a task or
    # downgrade coverage.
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
            reasons.append(
                QualityReviewReason(
                    code="terminology_inconsistent",
                    terminology_term_count=(
                        count if isinstance(count, int) and count > 0 else len(low_terms)
                    ),
                    terminology_terms=low_terms[:10],
                )
            )
    for code in ("upstream_fallback_used", "pdf_links_not_fully_preserved"):
        if code in flags:
            reasons.append(QualityReviewReason(code=code))
    if "no_translatable_content" in flags:
        return QualityReview(
            level="retained_only",
            reasons=[QualityReviewReason(code="no_translatable_content"), *reasons],
        )
    return QualityReview(level="review" if reasons else "checked", reasons=reasons)
