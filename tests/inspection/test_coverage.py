import json

from scisvc.classification.decision import classify_row
from scisvc.inspection.tracking import inspect_translation_tracking


def test_document_task_fails_if_tracking_is_missing(tmp_path):
    work_dir = tmp_path / "no-tracking"
    work_dir.mkdir()
    _metrics, flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)
    assert error == "TRANSLATION_TRACKING_MISSING"
    assert flags == ["translation_tracking_unavailable"]


def test_retained_only_selection_passes_tracking_without_han(tmp_path):
    # Selecting only reference pages legitimately yields no Chinese:
    # every row stands on retention evidence, so tracking passes and
    # reports no_translatable_content instead of a missing-translation
    # failure. Unchanged prose without evidence still fails.
    reference = (
        "Qiang Wang, Bei Li, Tong Xiao, Jingbo Zhu, Changliang Li, Derek F. "
        "Wong, and Lidia S. Chao. Learning deep transformer models for "
        "machine translation. In ACL, 2019."
    )
    work_dir = tmp_path / "references-only"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": reference,
                        "output": reference,
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={"monolingual": [reference], "bilingual": [reference]},
        source_pages=[reference],
    )
    assert error is None
    assert flags == ["no_translatable_content"]
    assert metrics["translatable_pages"] == []
    assert "possible_untranslated_pages" not in metrics
    assert metrics["retained_source_rows"] == {"reference": 1}

    prose = "We study translation quality in depth across every benchmark."
    record["page"][0]["paragraph"][0].update(pdf_unicode=prose, output=prose)
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={"monolingual": [prose]},
        source_pages=[prose],
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_tracking_does_not_fail_a_synonym_glossary_rendering(tmp_path):
    # The glossary guides the model; it is not an exact-string gate.
    # A faithful synonym rendering ("贝叶斯方法" for a glossary entry
    # "贝叶斯推理") must not fail the whole task.
    work_dir = tmp_path / "term-consistency"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": "Bayesian inference estimates posterior uncertainty.",
                        "output": "贝叶斯方法估计后验不确定性。",
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1
    )

    assert error is None


def test_coverage_gate_rejects_unchanged_row_without_retention_evidence(tmp_path):
    # The gate must not reuse the routing classifier as its sole
    # arbiter: an unchanged row without positive retention evidence is
    # untranslated prose, while a retained author row is counted.
    author = "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"
    toc = "3.1 Language Modeling, Cloze, and Completion Tasks . . . . . . . . 10"
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [
            {"id": 0, "input": author, "layout_label": "plain text"},
            {"id": 1, "input": toc, "layout_label": "plain text"},
        ]
    )
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": author,
                        "output": author,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [{"input": prompt}],
                    },
                    {
                        "pdf_unicode": toc,
                        "output": toc,
                        "multi_paragraph_index": 1,
                        "llm_translate_trackers": [{"input": prompt}],
                    },
                ]
            }
        ]
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, _flags, error = inspect_translation_tracking(tmp_path, required=True, expected_pages=1)
    assert error == "TRANSLATION_COVERAGE_FAILED"
    assert metrics["failed_paragraph_index"] == 1


def test_coverage_gate_uses_bibliography_region_as_independent_evidence(tmp_path):
    # A reference fragment whose text shape no pattern recognizes is
    # retained inside the bibliography region and rejected outside
    # it: region membership, not the routing classifier, decides.
    fragment = "insic Dimensionality and Subspace Regularization for Low-Rank"
    assert classify_row(fragment, "plain text").evidence is None
    rows = [
        {"id": 0, "input": "We propose a method.", "layout_label": "plain text"},
        {"id": 1, "input": "REFERENCES", "layout_label": "title"},
        {"id": 2, "input": fragment, "layout_label": "plain text"},
        {"id": 3, "input": "A Appendix", "layout_label": "title"},
        {"id": 4, "input": "We report further results.", "layout_label": "plain text"},
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )
    outputs = ["我们提出一种方法。", "参考文献", fragment, "A 附录", "我们报告进一步结果。"]
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": row["input"],
                        "output": output,
                        "multi_paragraph_index": row["id"],
                        "llm_translate_trackers": [{"input": prompt}],
                    }
                    for row, output in zip(rows, outputs, strict=True)
                ]
            }
        ]
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    retained: dict[int, list[tuple[str, ...]]] = {}
    metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1, retained_texts=retained
    )
    assert error is None
    assert metrics["bibliography_region_rows"] == 1
    assert metrics["retained_source_rows"] == {"reference_region": 1}
    assert any(fragment in row for row in retained[1])

    # The same fragment before the heading is untranslated prose.
    record["page"][0]["paragraph"][0]["pdf_unicode"] = fragment
    record["page"][0]["paragraph"][0]["output"] = fragment
    (tmp_path / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_coverage_gate_rejects_untranslated_appendix_after_mislabelled_heading(tmp_path):
    # Correct output passes and wrong output is rejected under the
    # same region rule: retained references, translated appendix.
    rows = [
        {"id": 0, "input": "REFERENCES", "layout_label": "title"},
        {
            "id": 1,
            "input": "insic Dimensionality and Subspace Regularization for Low-Rank",
            "layout_label": "plain text",
        },
        {"id": 2, "input": "A PPENDIX", "layout_label": "plain text"},
        {
            "id": 3,
            "input": "We report further results and ablations here.",
            "layout_label": "plain text",
        },
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )

    def record(outputs):
        return {
            "page": [
                {
                    "paragraph": [
                        {
                            "pdf_unicode": row["input"],
                            "output": output,
                            "multi_paragraph_index": row["id"],
                            "llm_translate_trackers": [{"input": prompt}],
                        }
                        for row, output in zip(rows, outputs, strict=True)
                    ]
                }
            ]
        }

    fragment = rows[1]["input"]
    translated = ["参考文献", fragment, "附录", "我们在此报告进一步结果与消融实验。"]
    (tmp_path / "translate_tracking.json").write_text(
        json.dumps(record(translated)), encoding="utf-8"
    )
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1
    )
    assert error is None

    untranslated = ["参考文献", fragment, "A PPENDIX", rows[3]["input"]]
    (tmp_path / "translate_tracking.json").write_text(
        json.dumps(record(untranslated)), encoding="utf-8"
    )
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"

    # The same fragment as a selection starting inside the
    # bibliography is retained only with the carried-in state.
    selection_prompt = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
        + json.dumps([{"id": 0, "input": fragment, "layout_label": "plain text"}])
    )
    selection = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": fragment,
                        "output": fragment,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [{"input": selection_prompt}],
                    }
                ]
            }
        ]
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(selection), encoding="utf-8")
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1, bibliography_initial_inside=True
    )
    assert error is None
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_coverage_gate_validates_the_row_the_model_was_given(tmp_path):
    # The structured row fragments a table-of-contents entry across
    # style runs; pdf_unicode serializes the same entry with spaces.
    # The gate must check the output against the row the model saw,
    # exactly as the adapter did, not against a second serialization.
    structured = (
        "<style id='1'>6</style><style id='3'>2.1 Model and Architectures "
        ". . . . . . . . . . 8</style>"
    )
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": "6 2.1 Model and Architectures . . . . . . . . . . 8",
                        "input": structured,
                        "output": (
                            "<style id='1'>6</style><style id='3'>2.1 模型与架构 "
                            ". . . . . . . . . . 8</style>"
                        ),
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    _metrics, _flags, error = inspect_translation_tracking(
        tmp_path, required=True, expected_pages=1
    )
    assert error is None


def test_title_labeled_author_does_not_fail_translation_coverage(tmp_path):
    author = "Feng Liu"
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": author, "layout_label": "title"}]
    )
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": author,
                        "input": author,
                        "output": author,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [{"input": prompt}],
                    }
                ]
            }
        ]
    }
    work_dir = tmp_path / "title-labeled-author"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    metrics, flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={"monolingual": [author]},
        document_labels={author.lower()},
    )

    assert error is None, flags
    assert "translation_coverage_failed" not in flags
    assert metrics["preserved_document_label_paragraphs"] == 1


def test_body_provenance_ends_retention_even_when_tracking_omits_the_appendix_heading(tmp_path):
    from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key

    reference = "A comparison of mathematical inference techniques"
    body = "We evaluate the results and discuss the limitations of this experiment."
    ref_key = bibliography_row_key(reference)
    provenance = BibliographyProvenance(
        frozenset([ref_key]), ref_key, (bibliography_row_key(body),)
    )

    def check(output):
        record = {
            "page": [
                {
                    "paragraph": [
                        {
                            "pdf_unicode": reference,
                            "output": reference,
                            "llm_translate_trackers": [],
                        },
                        {"pdf_unicode": body, "output": output, "llm_translate_trackers": []},
                    ]
                }
            ]
        }
        (tmp_path / "translate_tracking.json").write_text(json.dumps(record))
        return inspect_translation_tracking(
            tmp_path,
            required=True,
            expected_pages=1,
            bibliography_initial_inside=True,
            bibliography_provenance=provenance,
        )

    metrics, flags, error = check("我们评估结果并讨论该实验的局限性。")
    assert error is None and "no_translatable_content" not in flags
    assert metrics["bibliography_region_rows"] == 1
    assert check(body)[2] == "TRANSLATION_COVERAGE_FAILED"


def test_template_evidence_is_consumed_separately_in_each_translation():
    from scisvc.inspection.coverage import _scan_alignment
    from scisvc.inspection.pages import OutputPages, SourcePages

    rows = ("Read the next passage [text].", "Return only the key phrase from [text].")
    text = "\n".join(rows)
    source = SourcePages(
        texts=[text],
        blocks=[[text]],
        geometry=[[(text, 0, 0, 100, 50)]],
        references=[set()],
        listings={1: [rows]},
    )

    def rendered(content, origin):
        return OutputPages(
            texts=[content],
            blocks=[[content]],
            widths=[100 + origin],
            geometry=[[(content, origin, 0, origin + 100, 50)]],
        )

    outputs = {"monolingual": rendered(text, 0), "bilingual": rendered(text, 100)}
    assert not _scan_alignment(source, outputs, {})[0]
    assert not _scan_alignment(source, outputs, {})[2]
    outputs["bilingual"] = rendered(rows[1], 100)
    assert _scan_alignment(source, outputs, {})[2] == [1]
    outputs["bilingual"] = rendered(text, 100)
    source.listings[1].append(rows)
    assert _scan_alignment(source, outputs, {})[2] == [1]
