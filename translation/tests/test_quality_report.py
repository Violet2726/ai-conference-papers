from scisvc.quality.report import quality_review_from_metrics


def test_incomplete_terminology_is_visible_without_claiming_a_disagreement():
    result = quality_review_from_metrics({"glossary_status": "incomplete"})
    assert result.level == "review"
    assert [r.code for r in result.reasons] == ["terminology_incomplete"]
    assert not result.reasons[0].terminology_terms
    for status in ("not_run", "complete"):
        assert quality_review_from_metrics({"glossary_status": status}).level == "checked"


def test_quality_review_names_every_reason_with_source_pages():
    review = quality_review_from_metrics(
        {
            "quality_flags": [
                "possible_untranslated_pages",
                "alignment_unverified",
                "upstream_fallback_used",
                "pdf_links_not_fully_preserved",
            ],
            "possible_untranslated_pages": [2],
            "final_pdf_alignment_unverified": [
                _alignment_record(page, largest_unverified_source_block_words=56) for page in (1, 2)
            ],
            "identifier_fidelity_pages": [2],
            "pdf_unsearchable_pages": [2],
            "pdf_rule_collision_pages": [2],
            "pdf_variable_accent_pages": [2],
            "pdf_math_symbol_pages": [1],
            "translated_fallback_pages": [1],
            "incomplete_link_pages": [1, 2],
            "page_mapping": [
                {"output_page": 1, "source_page": 19},
                {"output_page": 2, "source_page": 20},
            ],
        }
    )
    assert review.level == "review"
    assert [(r.code, r.source_pages, r.output_pages) for r in review.reasons] == [
        ("possible_untranslated", [20], [2]),
        ("alignment_unverified", [19, 20], [1, 2]),
        ("identifier_fidelity", [20], [2]),
        ("pdf_text_not_fully_searchable", [20], [2]),
        ("pdf_rule_collision", [20], [2]),
        ("pdf_variable_accents", [20], [2]),
        ("pdf_math_symbols", [19], [1]),
        ("upstream_fallback_used", [19], [1]),
        ("pdf_links_not_fully_preserved", [19, 20], [1, 2]),
    ]


def _alignment_record(page, **overrides):
    record = {
        "pdf_output": "monolingual",
        "output_page": page,
        "source_page": page,
        "unverified_source_block_indices": [3],
        "unverified_output_block_indices": [],
        "candidate_scan_truncated": False,
        "unverified_source_characters": 15,
        "source_page_characters": 4000,
        "unverified_source_char_share": 0.0038,
        "largest_unverified_source_block_words": 2,
        "unverified_output_characters": 0,
        "output_page_characters": 2000,
        "unverified_output_char_share": 0.0,
    }
    record.update(overrides)
    return record


def test_alignment_review_grades_by_magnitude_not_page_presence():
    # A heading fragment (0.4% of the page) stays a metrics diagnostic;
    # it must not turn the task into "needs review".
    small = quality_review_from_metrics(
        {
            "final_pdf_alignment_unverified": [_alignment_record(1)],
        }
    )
    assert small.level == "checked"
    assert small.reasons == []

    # Material magnitude keeps the page and carries the magnitude into
    # the contract; the same page recorded for both outputs counts once.
    large_record = _alignment_record(
        4,
        unverified_source_block_indices=list(range(10)),
        unverified_output_block_indices=list(range(24)),
        unverified_source_characters=2000,
        source_page_characters=3573,
        unverified_source_char_share=0.5598,
        largest_unverified_source_block_words=102,
        unverified_output_characters=1036,
        unverified_output_char_share=0.6163,
    )
    review = quality_review_from_metrics(
        {
            "final_pdf_alignment_unverified": [
                _alignment_record(1),
                large_record,
                {**large_record, "pdf_output": "bilingual"},
            ],
        }
    )
    assert review.level == "review"
    (reason,) = review.reasons
    assert reason.code == "alignment_unverified"
    assert reason.output_pages == [4]
    assert reason.unverified_block_count == 34
    assert reason.unverified_source_char_share == 0.5598


def test_alignment_review_fails_closed_on_large_block_and_unknown_magnitude():
    # One body-paragraph block flags its page however dense the page is.
    paragraph = quality_review_from_metrics(
        {
            "final_pdf_alignment_unverified": [
                _alignment_record(
                    5,
                    unverified_source_characters=366,
                    source_page_characters=20000,
                    unverified_source_char_share=0.0183,
                    largest_unverified_source_block_words=52,
                )
            ],
        }
    )
    assert paragraph.reasons[0].output_pages == [5]

    # A large unmapped output side flags even with no source blocks.
    output_side = quality_review_from_metrics(
        {
            "final_pdf_alignment_unverified": [
                _alignment_record(
                    12,
                    unverified_source_block_indices=[],
                    unverified_output_block_indices=[4, 5],
                    unverified_source_characters=0,
                    unverified_source_char_share=0.0,
                    largest_unverified_source_block_words=0,
                    unverified_output_characters=900,
                    unverified_output_char_share=0.45,
                )
            ],
        }
    )
    assert output_side.reasons[0].output_pages == [12]
    assert output_side.reasons[0].unverified_block_count == 2

    for record in (
        _alignment_record(2, candidate_scan_truncated=True),
        {"output_page": 2, "unverified_source_block_indices": [1]},
    ):
        review = quality_review_from_metrics({"final_pdf_alignment_unverified": [record]})
        assert review.level == "review"
        assert review.reasons[0].output_pages == [2]
        assert review.reasons[0].unverified_block_count is None
        assert review.reasons[0].unverified_source_char_share is None


def test_quality_review_checked_and_retained_only():
    assert quality_review_from_metrics({}).level == "checked"
    retained = quality_review_from_metrics({"quality_flags": ["no_translatable_content"]})
    assert retained.level == "retained_only"
    assert [r.code for r in retained.reasons] == ["no_translatable_content"]


def test_quality_review_names_low_adherence_terminology():
    # Adherence was measured into metrics and then ignored; a term
    # rendered a different way in most of its rows now asks for a
    # look, naming the term and its counts. It is a review prompt
    # only -- the task still succeeded and no page is blamed, since
    # the row corpus carries no page attribution.
    review = quality_review_from_metrics(
        {
            "glossary_adherence": {
                "han_row_adherence": 0.7947,
                "low_adherence_term_count": 2,
                "low_adherence_terms": [
                    {
                        "src": "tractable",
                        "tgt": "可解",
                        "source_rows": 3,
                        "rendered_rows": 0,
                    },
                    {
                        "src": "denoising",
                        "tgt": "去噪",
                        "source_rows": 5,
                        "rendered_rows": 2,
                    },
                ],
            }
        }
    )
    assert review.level == "review"
    (reason,) = review.reasons
    assert reason.code == "terminology_inconsistent"
    assert reason.terminology_term_count == 2
    assert [(t.src, t.tgt, t.source_rows, t.rendered_rows) for t in reason.terminology_terms] == [
        ("tractable", "可解", 3, 0),
        ("denoising", "去噪", 5, 2),
    ]
    assert reason.source_pages == [] and reason.output_pages == []
    # Aggregate adherence alone, metrics recorded before low-adherence
    # terms existed, and an empty list never flag a paper.
    for metrics in (
        {"glossary_adherence": {"han_row_adherence": 0.5}},
        {"glossary_adherence": {"low_adherence_term_count": 0, "low_adherence_terms": []}},
        {"glossary_adherence": None},
    ):
        assert quality_review_from_metrics(metrics).level == "checked"


def test_math_separator_check_requires_the_otherwise_matching_operands():
    from scisvc.inspection.fidelity import math_delimiter_pages
    from scisvc.renderer import quality

    original = [
        "A(ζ(i), δ²\nk(i)) and A(ζ(i), δ²\nk(i)).",
        "A(t,u)",
        "B(a; b)",
        "(1,000) (Smith, 2025)",
    ]
    mono = ["两次 A(ζ(i),δ2k(i)) A(ζ(i)δ2k(i))", "重排后无法定位", "B(a; b)", "(1000) (Smith 2025)"]
    dual = [original[0], "A(t，u)", "B(a,b)", original[-1]]
    assert math_delimiter_pages(original, {"monolingual": mono}) == [1]
    assert math_delimiter_pages(original, {"bilingual": dual}) == [3]
    pages = math_delimiter_pages(original, {"monolingual": mono, "bilingual": dual})
    review = quality(
        {
            "page_mapping": [{"output_page": i, "source_page": i} for i in range(1, 5)],
            "pdf_math_delimiter_pages": pages,
            "required_rows": 5,
            "verified_rows": 5,
            "tracked_pages": 4,
        },
        17,
        4,
    )
    assert review.level == "review"
    (r,) = review.reasons
    assert (
        r.code == "pdf_math_delimiters" and r.output_pages == [1, 3] and r.source_pages == [18, 20]
    )


def test_numeric_vector_delimiters_need_the_same_sequence_of_operands():
    from scisvc.inspection.fidelity import math_delimiter_pages

    original = ["[-1, 0, 1]", "[1,000]", "[23, 45]", "[-1,0,1]"]
    output = ["[-1、0、1]", "[1000]", "[23,56]", "[-1,0,1]"]
    assert math_delimiter_pages(original, {"monolingual": output}) == [1]


def test_an_inner_call_cannot_hide_the_missing_outer_fence():
    from scisvc.inspection.fidelity import math_delimiter_pages

    text = "F(x) = (left(x), right(x))"
    original = [text] * 4
    outputs = [text, text[:-1] + " and so on", "No surviving match", text.replace(", ", " ")]
    assert math_delimiter_pages(original, {"monolingual": outputs}) == [2, 4]
