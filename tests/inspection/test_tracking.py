import json

import pytest

from scisvc.classification.decision import _retention_evidence
from scisvc.inspection.english import _unchanged_english_run
from scisvc.inspection.rows import _restore_babeldoc_placeholders
from scisvc.inspection.tracking import inspect_translation_tracking
from scisvc.quality.numbers import _validate_preserved_numbers


def test_tracking_uses_formula_placeholders_before_flat_numeric_check(tmp_path):
    formula_source = "E(x*,y*) log p(y* | x*, D) = N−21test (cid:80)N i=1log p(y*i | x*i , D);"
    source = (
        "2. (normalized) log-likelihood is E(x*,y*) log p(y* | x*, D) = "
        "N−21test (cid:80)N i=1 log p(y*i | x*i , D);"
    )
    structured_source = "2. (normalized) log-likelihood is {v1}"
    output = "2. （归一化）对数似然为{v1}"
    placeholders = [{"type": "formula", "placeholder": "{v1}", "formula_chars": formula_source}]
    restored = _restore_babeldoc_placeholders(output, placeholders)
    # Glued formula digits ("i=1log", "N−21test") count symmetrically
    # on both sides instead of producing a flattened numeric mismatch.
    _validate_preserved_numbers(source, restored)

    work_dir = tmp_path / "formula-tracking"
    work_dir.mkdir()
    short_formula_source = "1. The predictive accuracy is E(x*) arg max p(y | x*, D)"
    short_formula_input = "1. The predictive accuracy is {v1}arg max{v2}"
    short_formula_output = "1. 预测准确率为{v1}arg max{v2}"
    record = {
        "cross_page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "input": structured_source,
                        "output": output,
                        "placeholders": placeholders,
                        "multi_paragraph_id": 13,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": short_formula_source,
                        "input": short_formula_input,
                        "output": short_formula_output,
                        "placeholders": [
                            {"type": "formula", "placeholder": "{v1}", "formula_chars": "E(x*)"},
                            {
                                "type": "formula",
                                "placeholder": "{v2}",
                                "formula_chars": "p(y | x*, D)",
                            },
                        ],
                        "multi_paragraph_id": 14,
                        "multi_paragraph_index": 1,
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ],
        "page": [{"paragraph": []}],
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)
    assert error is None, metrics
    assert flags == []


def test_tracking_gate_exempts_plain_row_literal_template(tmp_path):
    # CLIP p7 plain row (gen-1135): a faithful translation retaining
    # the quoted prompt template failed the coverage gate with
    # untranslated fragment "a photo of a label", because the gate
    # strips the {v1}/{v2} slot apparatus before validating and the
    # unstyled row has no typeset signal to re-derive literal-ness
    # from. The judgement is made on the unstripped row instead.
    source = (
        "Another issue we encountered is that it is relatively rare in our "
        "pre-training dataset for the text paired with the image to be just "
        "a single word. Usually the text is a full sentence describing the "
        "image in some way. To help bridge this distribution gap, we found "
        "that using the prompt template “A photo of a {v1}label{v2}.” to be "
        "a good default that"
    )
    translated = (
        "我们遇到的另一个问题是，在我们的预训练数据集中，与图像配对的文本"
        "仅为一个词的情况相对少见。通常，文本是以某种方式描述图像的完整"
        "句子。为了弥合这种分布差异，我们发现，使用提示模板"
        "“A photo of a {v1} label {v2}.”是一个不错的默认选择，它"
    )
    leaked = translated.replace(
        "通常，文本是以某种方式描述图像的完整句子。",
        "Usually the text is a full sentence describing the image.",
    )
    for name, output, expect_error in (
        ("faithful", translated, None),
        ("leaked", leaked, "TRANSLATION_COVERAGE_FAILED"),
    ):
        work_dir = tmp_path / name
        work_dir.mkdir()
        record = {
            "cross_page": [],
            "cross_column": [],
            "page": [
                {
                    "paragraph": [
                        {
                            "pdf_unicode": source.replace("{v1}label{v2}", "{label}"),
                            "input": source,
                            "output": output,
                            "placeholders": [
                                {
                                    "type": "formula",
                                    "placeholder": "{v1}",
                                    "formula_chars": "{",
                                },
                                {
                                    "type": "formula",
                                    "placeholder": "{v2}",
                                    "formula_chars": "}",
                                },
                            ],
                            "multi_paragraph_id": 68,
                            "multi_paragraph_index": 0,
                            "llm_translate_trackers": [],
                        }
                    ]
                }
            ],
        }
        (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
        metrics, flags, error = inspect_translation_tracking(
            work_dir, required=True, expected_pages=1
        )
        assert error == expect_error, metrics
        assert flags == ([] if expect_error is None else ["translation_coverage_failed"])


def test_tracking_does_not_register_translatable_short_fragments_as_retained(tmp_path):
    rows = [
        ("Method", "方法"),
        ("Ogbn-arxiv", "Ogbn-arxiv"),
        ("Flickr", "Flickr"),
        ("Ogbn-products", "Ogbn-products"),
        ("Ogbn-papers", "Ogbn-papers"),
        ("acc↑", "acc↑"),
        ("acc↑", "acc↑"),
        ("acc↑", "acc↑"),
        ("acc↑", "acc↑"),
    ]
    prompt_rows = [
        {"id": index, "input": source, "layout_label": "plain text"}
        for index, (source, _output) in enumerate(rows)
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        prompt_rows, ensure_ascii=False
    )
    paragraphs = [
        {
            "pdf_unicode": source,
            "input": source,
            "output": output,
            "multi_paragraph_index": index,
            "llm_translate_trackers": [{"input": prompt}],
        }
        for index, (source, output) in enumerate(rows)
    ]
    work_dir = tmp_path / "tracking-retained-table-labels"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps({"page": [{"paragraph": paragraphs}]}), encoding="utf-8"
    )
    retained: dict[int, list[tuple[str, ...]]] = {}

    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1, retained_texts=retained
    )

    assert error is None
    retained_rows = retained[1]
    assert all("Method" not in row for row in retained_rows)
    assert all(any(label in row for row in retained_rows) for label in ("Ogbn-arxiv", "Flickr"))
    source = "Method\n" + "\n".join(source for source, _output in rows[1:])
    translated = "方法\n" + "\n".join(source for source, _output in rows[1:])
    assert _unchanged_english_run([source], [translated], retained_texts=retained_rows)[0] == 0

    paragraphs[0]["output"] = "Method"
    (work_dir / "translate_tracking.json").write_text(
        json.dumps({"page": [{"paragraph": paragraphs}]}), encoding="utf-8"
    )
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


@pytest.mark.parametrize(
    "output",
    [
        None,
        "Although the evidence remains uncertain, the result does not establish causality "
        "across the data distribution.",
    ],
    ids=["missing-output", "source-fallback"],
)
def test_tracking_fails_when_a_readable_paragraph_is_missing_or_untranslated(tmp_path, output):
    source = (
        "Although the evidence remains uncertain, the result does not establish causality "
        "across the data distribution."
    )
    work_dir = tmp_path / "tracking"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "input": "input prompt",
                        "output": output,
                        "multi_paragraph_id": 1,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [
                            {
                                "input": "input prompt",
                                "output": output or "",
                                "has_error": output is None,
                                "error_message": "fallback to translate" if output is None else "",
                                "placeholder_full_match": True,
                                "fallback_to_translate": output is None,
                            }
                        ],
                    }
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, _flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)
    assert error == "TRANSLATION_COVERAGE_FAILED"
    # Metrics persist with the job record: structure only, never
    # source or translation text excerpts.
    assert not any("excerpt" in key for key in metrics)
    assert "failed_tracker_diagnostics" not in metrics


def test_tracking_checks_numbers_in_a_changed_optional_venue_row(tmp_path):
    source = "Proceedings of the 42nd International Conference on Machine Learning, PMLR 267, 2025."
    changed = source.replace("2025.", "2024.")
    assert _retention_evidence(source) == "venue"

    work_dir = tmp_path / "tracking-changed-venue"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "input": source,
                        "output": changed,
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    metrics, _flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)

    assert error == "TRANSLATION_COVERAGE_FAILED"
    assert metrics["failed_error_code"] == "PROTECTED_CONTENT_MISMATCH"


def test_tracking_rejects_an_untranslated_formula_placeholder_fragment(tmp_path):
    source = "t ht(xt)/nt for every"
    structured_source = "{v1} for every"
    work_dir = tmp_path / "tracking-math-fragment"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "input": structured_source,
                        "output": structured_source,
                        "multi_paragraph_id": 115,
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

    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_tracking_does_not_complete_an_empty_math_translation(tmp_path):
    source = "t ht(xt)/nt for every"
    structured_source = "{v1} for every"
    work_dir = tmp_path / "tracking-empty-math-fragment"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": source,
                        "input": source,
                        "output": "",
                        "multi_paragraph_id": 115,
                        "llm_translate_trackers": [
                            {
                                "input": structured_source,
                                "output": "",
                                "has_error": True,
                                "error_message": "fallback to translate",
                                "placeholder_full_match": True,
                                "fallback_to_translate": True,
                            }
                        ],
                    }
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_tracking_does_not_flag_a_page_for_a_preserved_math_expression(tmp_path):
    formula = "δ ← min{g, (Aj − τ)/k, mina:ca>0 Ra/ca}"
    prose = "The proof follows from independence along every path."
    work_dir = tmp_path / "tracking-math-only-row"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": formula,
                        "input": formula,
                        "output": formula,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": prose,
                        "input": prose,
                        "output": "证明来自沿每条路径的独立性。",
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    _metrics, flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)

    assert error is None
    assert "possible_untranslated_pages" not in flags
    assert "possible_untranslated_pages" not in _metrics


def test_only_translated_rows_with_an_identified_page_locate_a_fallback(tmp_path):
    formula = "δ ← min{g, (Aj − τ)/k, mina:ca>0 Ra/ca}"
    source = "The model learned to recognize new objects."

    def row(text, output):
        return dict(
            pdf_unicode=text,
            input=text,
            output=output,
            llm_translate_trackers=[{"fallback_to_translate": True}],
        )

    record = {
        "page": [
            {"paragraph": [row(formula, formula)]},
            {"paragraph": [row(source, "模型学会了识别新物体。")]},
        ]
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, flags, error = inspect_translation_tracking(tmp_path, required=True, expected_pages=2)
    assert error is None
    assert "upstream_fallback_used" in flags
    assert metrics["translated_fallback_pages"] == [2]
