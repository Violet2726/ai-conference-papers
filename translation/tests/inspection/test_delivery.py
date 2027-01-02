"""A recoverable gap must not hide either the usable paper or the location of the gap."""

import json

import pytest

from scisvc.errors import ServiceError
from scisvc.inspection.completeness import DocumentCoverage, _pages_for_fragment
from scisvc.inspection.tracking import inspect_translation_tracking
from scisvc.quality.adherence import _glossary_adherence
from scisvc.renderer import quality

SOURCE = (
    "We compare the results of a retrieval system with two independent baselines "
    "on a collection of public queries. Human assessors evaluate the top results "
    "and report the agreement between relevance judgements."
)
ZH = (
    "我们用公开查询集，将检索系统的结果与两种独立基线进行比较。"
    "人工评审者评估排名靠前的结果，并报告相关性判断的一致程度。"
)
SMALL = "We present the results."
SHORT = "下文展示结果。"


def inspect(folder, rows, visible):
    path = folder / "translate_tracking.json"
    path.write_text(
        json.dumps({"page": [{"paragraph": [{"pdf_unicode": s, "output": o}]} for s, o in rows]})
    )
    return inspect_translation_tracking(
        folder,
        required=True,
        expected_pages=len(rows),
        source_pages=[r[0] for r in rows],
        final_translation_pages=visible,
    )


def test_local_echo_has_coordinates_and_verified_row_count(tmp_path):
    rows = [(SOURCE, ZH), (SMALL, SMALL)]
    metrics, _, error = inspect(tmp_path, rows, {"monolingual": [ZH, SMALL]})
    assert error is None
    assert metrics["uncertain_pages"] == [2]
    assert metrics["required_rows"] == 2 and metrics["verified_rows"] == 1
    metrics.update(
        possible_untranslated_pages=metrics["uncertain_pages"],
        page_mapping=[{"output_page": n, "source_page": n} for n in [1, 2]],
    )
    q = quality(metrics, 8, 2)
    assert q.coverage["verified"] == 1
    assert q.level == "review"
    assert len(q.reasons) == 1
    issue = q.reasons[0]
    assert issue.code == "possible_untranslated"
    assert issue.source_pages == [10] and issue.output_pages == [2]
    assert SOURCE not in q.model_dump_json() and SMALL not in q.model_dump_json()


@pytest.mark.parametrize("bad", ["", SMALL])
def test_missing_small_page_of_text_requires_review(tmp_path, bad):
    metrics, _, err = inspect(
        tmp_path,
        [(SOURCE, ZH), (SMALL, SHORT)],
        {"monolingual": [ZH, bad], "bilingual": [ZH, SHORT]},
    )
    assert err is None
    assert metrics["verified_rows"] == 1
    assert metrics["uncertain_pages"] == [2]


def test_a_long_untranslated_paragraph_outweighs_several_short_headings(tmp_path):
    rows = [(SOURCE, SOURCE), (SMALL, SHORT), (SMALL, SHORT)]
    _, _, error = inspect(tmp_path, rows, {"monolingual": [SOURCE, SHORT, SHORT]})
    assert error == "TRANSLATION_COVERAGE_FAILED"


@pytest.mark.parametrize("missing", [0, 1])
def test_both_requested_artifacts_need_a_translated_majority(tmp_path, missing):
    outputs = [[ZH, SHORT], [ZH, SHORT]]
    outputs[missing][0] = ""
    _, _, error = inspect(
        tmp_path,
        [(SOURCE, ZH), (SMALL, SHORT)],
        {"bilingual": outputs[0], "monolingual": outputs[1]},
    )
    assert error == "OUTPUT_TRANSLATION_MISSING"


def test_score_order_does_not_certify_the_owners_of_the_scores(tmp_path):
    # The location and every score survived, but the translation attributes
    # both scores to a single subject. Keep coverage and attribution distinct.
    source = (
        "The new encoder trails the reference, which uses the first layer, "
        "obtaining 25.81 BLEU on TED and 27.52 BLEU, respectively."
    )
    target = (
        "新编码器落后于参考系统，后者仅使用第一层，在 TED 上分别取得 25.81 BLEU 和 27.52 BLEU。"
    )
    metrics, _, error = inspect(
        tmp_path, [(SOURCE, ZH), (source, target)], {"monolingual": [ZH, target]}
    )
    assert error is None
    metrics["page_mapping"] = [dict(output_page=i, source_page=i) for i in [1, 2]]
    report = quality(metrics, 5, 2)
    assert report.coverage["verified"] == report.coverage["required"] == 2
    assert report.level == "review" and report.semantic_review == "not_performed"
    assert [reason.code for reason in report.reasons] == ["result_assignment"]
    assert report.reasons[0].source_pages == [7]
    assert report.reasons[0].output_pages == [2]
    assert "25.81" not in report.model_dump_json()


def test_a_local_number_mismatch_is_reviewable_only_in_a_translated_majority(tmp_path):
    src = "Precision improved by 3.6 percent."
    out = "精确率提高了 9.6%。"
    stats, _, error = inspect(tmp_path, [(SOURCE, ZH), (src, out)], {"monolingual": [ZH, out]})
    assert error is None
    assert stats["uncertain_pages"] == []
    assert stats["verified_rows"] == 1
    stats["page_mapping"] = [dict(output_page=i, source_page=i) for i in [1, 2]]
    report = quality(stats, 5, 2)
    assert report.level == "review"
    assert report.reasons[0].code == "claim_direction"
    assert report.reasons[0].source_pages == [7]
    assert report.reasons[0].output_pages == [2]
    assert "9.6" not in report.model_dump_json()
    _, _, error = inspect(tmp_path, [(src, out)], {"monolingual": [out]})
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_repeated_headers_are_not_proof_of_a_page_number():
    assert _pages_for_fragment("Data overview", ["dataoverview", "dataoverview"]) == set()
    assert _pages_for_fragment(
        "a cross-column paragraph in the original document",
        ["anunrelatedblock", "acrosscolumnparagraphintheoriginaldocument"],
    ) == {2}


def test_identifier_warning_is_visible_in_selected_page_coordinates():
    stats = dict(
        tracked_pages=1,
        required_rows=7,
        verified_rows=7,
        page_mapping=[dict(source_page=1, output_page=1)],
        identifier_fidelity_pages=[1],
    )
    report = quality(stats, 42, 1)
    assert report.level == "review"
    assert report.reasons[0].code == "identifier_fidelity"
    assert report.reasons[0].source_pages == [43]
    stats["page_mapping"] = [dict(source_page=1, output_page=1)]
    with pytest.raises(ServiceError) as exc:
        quality(dict(stats, placeholder_errors=1), 42, 1)
    assert exc.value.code == "PROTECTED_CONTENT_MISMATCH"


@pytest.mark.parametrize("verified", [None, -1, 3, True, 0.1, 1])
def test_worker_must_support_its_coverage_claim(verified):
    metrics = dict(
        page_mapping=[dict(source_page=1, output_page=1)],
        required_rows=2,
        verified_rows=verified,
        tracked_pages=1,
    )
    with pytest.raises(ServiceError) as exc:
        quality(metrics, 8, 1)
    assert exc.value.code == "TRANSLATION_TRACKING_INCOMPLETE"
    assert metrics["page_mapping"][0]["source_page"] == 1


def test_template_damage_is_localized_and_reviewed_as_an_identifier(tmp_path):
    src = "Use {sample_weight} when comparing each pair."
    out = "请在比较每一对样本时使用权重。"
    stats, _, error = inspect(tmp_path, [(SOURCE, ZH), (src, out)], {"monolingual": [ZH, out]})
    assert error is None
    assert stats["identifier_fidelity_pages"] == [2]
    assert stats["verified_rows"] == 1
    stats["page_mapping"] = [dict(output_page=i, source_page=i) for i in [1, 2]]
    report = quality(stats, 11, 2)
    assert report.reasons[0].code == "identifier_fidelity"
    assert report.reasons[0].source_pages == [13]
    assert "sample_weight" not in report.model_dump_json()


def test_glossary_review_links_only_observed_disagreements_in_a_page_range(tmp_path):
    terms = [{"src": "kernel", "tgt": "核函数"}, {"src": "kernel size", "tgt": "卷积核尺寸"}]
    translated = [
        ("We compute the kernel.", "我们计算核函数。"),
        ("We use a smaller kernel size.", "我们采用较小的卷积核尺寸。"),
        (
            "The <style id='2'>kernel</style> is normalized.",
            "<style id='2'>内核</style>经过归一化。",
        ),
        ("We select another kernel.", "我们选择另一种核。"),
        ("We fit the kernel.", "我们拟合内核。"),
    ]
    coverage = DocumentCoverage()
    adherence = _glossary_adherence(terms, translated, differing_rows=coverage.terminology_rows)
    # Page 4 has the same source but different output. Page 5 is a repeat.
    # A cache entry alone gives us no page for the last translation.
    tracked = [*translated[:3], (translated[3][0], "我们选择另一个核函数。"), translated[2]]

    def visible(value):
        return value.replace("<style id='2'>", "").replace("</style>", "")

    pages = [
        {
            "paragraph": [
                {
                    "pdf_unicode": visible(src),
                    "input": src,
                    "output": dst,
                }
            ]
        }
        for src, dst in tracked
    ]
    (tmp_path / "translate_tracking.json").write_text(json.dumps({"page": pages}))
    stats, _, error = inspect_translation_tracking(
        tmp_path,
        required=True,
        expected_pages=5,
        coverage=coverage,
        final_translation_pages={"monolingual": [visible(dst) for _, dst in tracked]},
    )
    assert not error
    stats["glossary_adherence"] = adherence
    stats["page_mapping"] = [dict(output_page=i, source_page=i) for i in range(1, 6)]
    report = quality(stats, 10, 5)
    reason = next(r for r in report.reasons if r.code == "terminology_inconsistent")
    assert reason.output_pages == [3, 5] and reason.source_pages == [13, 15]
    (term,) = reason.terminology_terms
    assert (term.src, term.source_rows, term.rendered_rows) == ("kernel", 4, 1)
    assert "normalized" not in report.model_dump_json()


def test_a_cross_column_issue_without_a_location_is_not_assigned_a_page():

    coverage = DocumentCoverage()
    coverage.index(["Ambiguous", "Ambiguous"], [(1, []), (2, [])])
    assert coverage.locate("Ambiguous") == (None, False)
    coverage.flag(None, "Ambiguous", {}, "claim_direction", True)
    assert coverage.unlocated == {"claim_direction"}
    assert not coverage.locations["claim_direction"]
    stats = dict(
        tracked_pages=2,
        required_rows=2,
        verified_rows=2,
        page_mapping=[dict(source_page=i, output_page=i) for i in (1, 2)],
        unlocated_reasons=sorted(coverage.unlocated),
    )
    report = quality(stats, 5, 2)
    assert report.level == "review"
    assert report.reasons[0].code == "claim_direction"
    assert not report.reasons[0].source_pages and not report.reasons[0].output_pages


@pytest.mark.parametrize("short", ["monolingual", "bilingual"])
def test_a_missing_output_page_is_not_a_reviewable_text_gap(tmp_path, short):
    outputs = dict(monolingual=[ZH, SHORT], bilingual=[ZH, SHORT])
    outputs[short] = [ZH]
    _, _, error = inspect(tmp_path, [(SOURCE, ZH), (SMALL, SHORT)], outputs)
    assert error == "OUTPUT_COVERAGE_FAILED"


@pytest.mark.parametrize("section", ["cross_column", "cross_page"])
def test_exclusive_cross_fragments_belong_to_their_physical_pages(tmp_path, section):
    # The tracker logs these rows in exactly one group. Its index is unrelated
    # to the original page number, and the column order may differ on extraction.
    record = {
        "page": [{"paragraph": []}, {"paragraph": []}],
        section: [
            {
                "paragraph": [
                    {"pdf_unicode": SOURCE, "output": ZH},
                    {"pdf_unicode": SMALL, "output": None},
                ]
            }
        ],
    }

    def inspect_render(texts):
        (tmp_path / "translate_tracking.json").write_text(json.dumps(record))
        return inspect_translation_tracking(
            tmp_path,
            required=True,
            expected_pages=2,
            source_pages=[SMALL, SOURCE],
            final_translation_pages={"monolingual": texts, "bilingual": [SHORT, ZH]},
        )

    stats, _, err = inspect_render([SMALL, ZH])
    assert err is None
    assert (stats["required_rows"], stats["verified_rows"]) == (2, 1)
    assert stats["uncertain_pages"] == [1]
    record[section][0]["paragraph"][1]["output"] = SHORT
    good, _, err = inspect_render([SHORT, ZH])
    assert err is None
    assert (good["required_rows"], good["verified_rows"]) == (2, 2)
    assert not good["uncertain_pages"]
    assert inspect_render([SHORT, SOURCE])[2] == "OUTPUT_TRANSLATION_MISSING"


def test_repeated_cross_tracking_does_not_inflate_the_translated_majority(tmp_path):
    good = {"pdf_unicode": SOURCE, "output": ZH}
    missing = {"pdf_unicode": SOURCE + " " + SMALL, "output": ""}
    # The same tracked fragment cannot be credited through another grouping.
    text = "The conference evaluates these separate baseline results."
    loss = {"pdf_unicode": text, "output": ""}

    def verify(row):
        data = {"page": [{"paragraph": [good, row]}], "cross_page": [{"paragraph": [good]}]}
        (tmp_path / "translate_tracking.json").write_text(json.dumps(data))
        return inspect_translation_tracking(
            tmp_path,
            required=True,
            expected_pages=1,
            source_pages=[SOURCE + " " + row["pdf_unicode"]],
            final_translation_pages={"monolingual": [ZH]},
        )

    stats, _, error = verify(loss)
    assert not error
    assert (stats["required_rows"], stats["verified_rows"]) == (2, 1)
    assert verify(missing)[2] == "TRANSLATION_COVERAGE_FAILED"


def test_missing_short_translation_is_not_hidden_by_a_long_neighbour(tmp_path):
    data = {
        "page": [{"paragraph": [{"pdf_unicode": SOURCE, "output": ZH}]}],
        "cross_column": [{"paragraph": [{"pdf_unicode": SMALL, "output": SHORT}]}],
    }
    (tmp_path / "translate_tracking.json").write_text(json.dumps(data))
    stats, _, err = inspect_translation_tracking(
        tmp_path,
        required=True,
        expected_pages=1,
        source_pages=[SOURCE + " " + SMALL],
        final_translation_pages={"monolingual": [ZH], "bilingual": [ZH + SHORT]},
    )
    assert err is None
    assert stats["uncertain_pages"] == [1]
    assert stats["required_rows"] == 2 and stats["verified_rows"] == 1
    assert stats["final_pdf_translation_coverage"]["monolingual"][0]["han_bigram_coverage"] > 0.9


def test_an_incomplete_clause_can_preserve_every_link_and_still_need_review(tmp_path):
    src = "Trained weights and evaluation scripts will be released at https://example.org/code."
    out = "训练后的权重和评估脚本将在 https://example.org/code。"
    stats, _, error = inspect(tmp_path, [(SOURCE, ZH), (src, out)], {"monolingual": [ZH, out]})
    assert error is None
    stats["page_mapping"] = [dict(output_page=n, source_page=n) for n in (1, 2)]
    q = quality(stats, 6, 2)
    assert q.level == "review"
    assert q.reasons[0].code == "incomplete_clause"
    assert q.reasons[0].source_pages == [8] and q.reasons[0].output_pages == [2]
    assert "example.org" not in q.model_dump_json()


@pytest.mark.parametrize(
    ("marked", "replacement", "review"),
    [
        ("rarely", "极少", False),
        ("rarely", "  ", True),
        ("rarely", "", True),
        (" ", " ", False),
    ],
)
def test_empty_inline_emphasis_keeps_page_evidence_without_rewriting_prose(
    tmp_path, marked, replacement, review
):
    # A complete pair of tags can hide a lost qualifier. The final text
    # alone cannot distinguish this from emphasis moved into plain prose.
    src = f"We <style id='3'>{marked}</style> observe such a change under these conditions."
    output = f'在这些条件下，我们<style id="3">{replacement}</style>观察到这种变化。'
    visible = f"在这些条件下，我们{replacement}观察到这种变化。"
    stats, _, error = inspect(
        tmp_path, [(SOURCE, ZH), (src, output)], {"monolingual": [ZH, visible]}
    )
    assert error is None
    stats["page_mapping"] = [dict(output_page=n, source_page=n) for n in (1, 2)]
    report = quality(stats, 6, 2)
    issues = [issue for issue in report.reasons if issue.code == "incomplete_clause"]
    assert [(issue.source_pages, issue.output_pages) for issue in issues] == (
        [([8], [2])] if review else []
    )
    assert "rarely" not in report.model_dump_json()


def test_cross_group_with_unmapped_list_symbol_is_counted_once(tmp_path):
    label = "(cid:9) "
    row = {"pdf_unicode": label + SOURCE, "output": label + ZH}
    data = {"page": [{"paragraph": []}], "cross_page": [{"paragraph": [row, row]}]}
    (tmp_path / "translate_tracking.json").write_text(json.dumps(data))
    result, _, error = inspect_translation_tracking(
        tmp_path,
        required=True,
        expected_pages=1,
        source_pages=["◆ " + SOURCE],
        final_translation_pages={"monolingual": ["◆ " + ZH]},
    )
    assert error is None
    assert result["required_rows"] == result["verified_rows"] == 1
    _, _, error = inspect_translation_tracking(
        tmp_path,
        required=True,
        expected_pages=1,
        source_pages=["◆ " + SOURCE],
        final_translation_pages={"monolingual": ["◆ " + SOURCE]},
    )
    assert error == "OUTPUT_TRANSLATION_MISSING"
