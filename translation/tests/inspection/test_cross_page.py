import json

from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.inspection.tracking import inspect_translation_tracking


def test_cross_page_numbers_are_checked_against_final_pdf_text(tmp_path):
    source = "We observe Yi | xi ~ N(0.5, 0.052) and compare the posterior."
    body = "We study Bayesian models."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    work_dir = tmp_path / "cross-page-number-tracking"
    work_dir.mkdir()
    record = {
        "cross_page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "output": "我们观测该分布并比较后验。",
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [{"input": prompt}],
                    }
                ]
            }
        ],
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": body,
                        "output": "我们研究贝叶斯模型。",
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [
                            {
                                "input": (
                                    "Role block.\n\n## Structure Rules\nKeep IDs.\n"
                                    "## Here is the input:\n\n"
                                    + json.dumps(
                                        [{"id": 0, "input": body, "layout_label": "plain text"}]
                                    )
                                )
                            }
                        ],
                    }
                ]
            }
        ],
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    source_pages = [source.replace("N(0.5, 0.052)", "N(0.5) 0.052") + " " + body]
    final_pages = {
        "monolingual": ["我们观测该分布 0.5, 0.052 并比较后验。我们研究贝叶斯模型。"],
        "bilingual": ["我们观测该分布 0.5, 0.052 并比较后验。我们研究贝叶斯模型。"],
    }
    metrics, flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages=final_pages,
        source_pages=source_pages,
    )
    assert error is None
    assert flags == []
    assert metrics["tracking_numeric_checks_deferred_to_final_pdf"] == 1

    # Preserving every number does not excuse a lost clause.
    lost_clause = {"monolingual": ["我们观测该分布 0.5, 0.052。我们研究贝叶斯模型。"]}
    assert (
        inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=1,
            final_translation_pages=lost_clause,
            source_pages=source_pages,
        )[2]
        == "OUTPUT_TRANSLATION_MISSING"
    )

    missing_value_pages = {
        kind: ["我们观测该分布 0.5 并比较后验。我们研究贝叶斯模型。"] for kind in final_pages
    }
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages=missing_value_pages,
        source_pages=source_pages,
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_cross_page_empty_output_reuses_only_a_validated_page_translation(tmp_path):
    source = (
        "In this section we briefly discuss the martingale posterior framework of Fong et al. "
        "(2023), and provide more context on how we apply its ideas to test for Bayesian behavior."
    )
    translated = (
        "本节中，我们简要讨论 Fong 等人（2023）的鞅后验框架，并进一步说明"
        "我们如何应用其思想来检验贝叶斯行为。"
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}], ensure_ascii=False
    )
    split_at = source.index(", and")
    source_parts = [source[: split_at + 1], source[split_at + 2 :]]
    output_split_at = translated.index("并进一步")
    output_parts = [translated[:output_split_at], translated[output_split_at:]]
    page_prompt = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
        + json.dumps(
            [
                {"id": index, "input": part, "layout_label": "plain text"}
                for index, part in enumerate(source_parts)
            ],
            ensure_ascii=False,
        )
    )
    work_dir = tmp_path / "cross-page-duplicate-translation"
    work_dir.mkdir()
    record = {
        "cross_page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "output": "",
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [
                            {
                                "input": prompt,
                                "output": "",
                                "has_error": True,
                                "error_message": "fallback to translate",
                                "fallback_to_translate": True,
                            }
                        ],
                    }
                ]
            }
        ],
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source_part,
                        "output": output_part,
                        "multi_paragraph_index": index,
                        "llm_translate_trackers": [{"input": page_prompt}],
                    }
                    for index, (source_part, output_part) in enumerate(
                        zip(source_parts, output_parts, strict=True)
                    )
                ]
            }
        ],
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    final_pages = {"monolingual": [translated], "bilingual": [translated]}

    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages=final_pages,
        source_pages=[source],
    )

    assert error is None
    assert metrics["cross_page_duplicate_outputs_reused"] == 1

    missing_translation_pages = {
        "monolingual": ["未包含该段落。"],
        "bilingual": ["未包含该段落。"],
    }
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages=missing_translation_pages,
        source_pages=[source],
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_cross_page_reference_entry_inherits_the_bibliography_region(tmp_path):
    # A reference entry split across a page boundary also appears as a
    # cross_page paragraph. Routing retains it on bibliography
    # provenance; the gate must inherit the region of the page rows
    # it duplicates instead of judging the copy as body prose.
    part_one = "J. Smith, A. Doe, and B. Lee. A study of dialogue systems"
    part_two = "for open-domain conversation with large models, 2022."
    entry = f"{part_one} {part_two}"
    body = "We study dialogue systems."

    def record(with_heading):
        page_one = [{"pdf_unicode": body, "output": "我们研究对话系统。"}]
        if with_heading:
            page_one.append({"pdf_unicode": "References", "output": "参考文献"})
        page_one.append({"pdf_unicode": part_one, "output": part_one})
        return {
            "cross_page": [{"paragraph": [{"pdf_unicode": entry, "output": entry}]}],
            "page": [
                {"paragraph": page_one},
                {"paragraph": [{"pdf_unicode": part_two, "output": part_two}]},
            ],
        }

    for with_heading, expected_error in [(True, None), (False, "TRANSLATION_COVERAGE_FAILED")]:
        work_dir = tmp_path / f"cross-page-reference-{with_heading}"
        work_dir.mkdir()
        (work_dir / "translate_tracking.json").write_text(
            json.dumps(record(with_heading)), encoding="utf-8"
        )
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir, required=True, expected_pages=2
        )
        assert error == expected_error

    # The page rows also splice the page number between the two
    # halves (DDPM gen-0745: last entry of page 9 joined to the
    # first of page 10); the cross-page copy carries no
    # furniture, so region inheritance tolerates that one seam.
    seam_record = {
        "cross_page": [{"paragraph": [{"pdf_unicode": entry, "output": entry}]}],
        "page": [
            {
                "paragraph": [
                    {"pdf_unicode": body, "output": "我们研究对话系统。"},
                    {"pdf_unicode": "References", "output": "参考文献"},
                    {"pdf_unicode": part_one, "output": part_one},
                    {"pdf_unicode": "9", "output": "9"},
                ]
            },
            {"paragraph": [{"pdf_unicode": part_two, "output": part_two}]},
        ],
    }
    work_dir = tmp_path / "cross-page-reference-seam"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(json.dumps(seam_record), encoding="utf-8")
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=2
    )
    assert error is None

    # Extraction also cuts the cross-page copy at line grain: the
    # author-list first line of an entry whose page row is the whole
    # entry. The fragment inherits the region; the same fragment
    # appearing as body prose outside the region does not.
    authors = "Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen, and N. DasSarma."
    fragment = (
        "Training a helpful and harmless assistant with reinforcement learning from human feedback"
    )
    whole_entry = f"{authors} {fragment}, 2022."

    def fragment_record(body_also_has_fragment):
        page_one = [{"pdf_unicode": body, "output": "我们研究对话系统。"}]
        if body_also_has_fragment:
            page_one.append({"pdf_unicode": fragment, "output": fragment})
        page_one.append({"pdf_unicode": "References", "output": "参考文献"})
        page_one.append({"pdf_unicode": whole_entry, "output": whole_entry})
        return {
            "cross_page": [{"paragraph": [{"pdf_unicode": fragment, "output": fragment}]}],
            "page": [{"paragraph": page_one}],
        }

    for competing, expected_error in [(False, None), (True, "TRANSLATION_COVERAGE_FAILED")]:
        work_dir = tmp_path / f"cross-page-fragment-{competing}"
        work_dir.mkdir()
        (work_dir / "translate_tracking.json").write_text(
            json.dumps(fragment_record(competing)), encoding="utf-8"
        )
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir, required=True, expected_pages=1
        )
        assert error == expected_error

    # The entry can also exist only as a cross-page paragraph, with
    # no page-row copy at all: region inheritance then has nothing
    # to inherit, and a real 457-character entry failed a whole
    # paper at this gate while routing had retained it. Document
    # provenance -- the entry between the References heading and
    # its close in the original PDF, nowhere outside it -- is the
    # same structure read from the source lines; a competing
    # occurrence outside the bibliography still vetoes it.
    long_entry = (
        "[1] Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen, N. DasSarma, "
        "D. Drain, S. Fort, D. Ganguli, T. Henighan, N. Joseph, S. Kadavath, "
        "J. Kernion, T. Conerly, S. El-Showk, N. Elhage, Z. Hatfield-Dodds, "
        "D. Hernandez, T. Hume, S. Johnston, S. Kravec, L. Lovitt, N. Nanda, "
        "C. Olsson, D. Amodei, T. Brown, J. Clark, S. McCandlish, C. Olah, "
        "B. Mann, and J. Kaplan. Training a helpful and harmless assistant "
        "with reinforcement learning from human feedback, 2022."
    )

    def provenance_record(outside):
        return {
            "cross_page": [{"paragraph": [{"pdf_unicode": long_entry, "output": long_entry}]}],
            "page": [
                {
                    "paragraph": [
                        {"pdf_unicode": body, "output": "我们研究对话系统。"},
                        {"pdf_unicode": "References", "output": "参考文献"},
                    ]
                }
            ],
        }, BibliographyProvenance(
            frozenset(),
            bibliography_row_key(long_entry),
            (bibliography_row_key(long_entry),) if outside else (),
        )

    for outside, expected_error in [(False, None), (True, "TRANSLATION_COVERAGE_FAILED")]:
        record, provenance = provenance_record(outside)
        work_dir = tmp_path / f"cross-page-provenance-{outside}"
        work_dir.mkdir()
        (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=1,
            bibliography_provenance=provenance,
        )
        assert error == expected_error


def test_reflowed_formula_needs_exact_binding_and_order_in_each_pdf():
    from scisvc.inspection.quantities import final_pdf_preserves_numbers

    src = "We use the following range 𝑙𝑟 = {0.1, 0.05, 0.001},"
    pages = [src, "Other methods"]
    first = "使用以下范围 𝑙𝑟="
    second = "Running header\n{0.1,0.05,0.001}, n=10"
    pdfs = {"monolingual": [first, second], "bilingual": [first, second]}
    assert final_pdf_preserves_numbers(src, pages, pdfs)
    for bad in [
        ["使用以下范围 m=", second],
        [first, "Other data 0.1, 0.05, 0.001"],
        [first, "{0.1,0.05,0.002}"],
        [first, "{0.1,0.001,0.05}"],
        [first, "{0.1,0.05,0.001,0.01}"],
        [first, "no\n" * 8 + second],
    ]:
        assert not final_pdf_preserves_numbers(src, pages, dict(pdfs, monolingual=bad))


def test_translation_unit_preserves_styled_decimal_across_page_boundary():
    from scisvc.inspection.tracking_index import UnitEvidence

    rows = [
        dict(multi_paragraph_id=4, input="We use 0<style>.</style>05 for", output="我们使用"),
        dict(multi_paragraph_id=4, input="validation.", output="0.05 进行验证。"),
    ]

    def intact():
        units = UnitEvidence([{"cross_page": [{"paragraph": rows}]}], None)
        return units.integrity((0, "cross_page", 4))

    assert intact()
    rows[1]["output"] = "0.5 进行验证。"
    assert not intact()
    rows[1]["output"] = "0.05 进行验证。"
    rows[1]["multi_paragraph_id"] = 5
    assert not intact()


def test_split_instruction_preserves_step_number_and_next_label():
    from scisvc.inspection.tracking_index import UnitEvidence

    rows = [
        dict(multi_paragraph_id=3, input="16: Goto Step 8.", output="16: 转到步"),
        dict(
            multi_paragraph_id=3,
            input="<style>17: </style>else",
            output="骤 8.<style>17: </style>否则",
        ),
    ]

    def intact():
        units = UnitEvidence([{"page": [{"paragraph": rows}]}], None)
        return units.integrity((0, "page", 3))

    assert intact()
    rows[1]["output"] = "骤 7.<style>17: </style>否则"
    assert not intact()
