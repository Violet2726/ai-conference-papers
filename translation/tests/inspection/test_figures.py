import json

from scisvc.classification.decision import classify_row
from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import bibliography_row_key
from scisvc.inspection.english import _unchanged_english_run
from scisvc.inspection.tracking import inspect_translation_tracking


def test_acm_recommended_citation_requires_complete_block():
    title = (
        "In-Context Learning or How I learned to stop worrying "
        "and love Applied Information Retrieval"
    )
    citation = (
        f"ACM Reference Format:\nA. Author. 2024. {title}. In Proceedings of the Conference "
        "on Information Retrieval. ACM, New York, 12 pages. https:\n//doi.org/10.1145/123.456"
    )
    detached = citation.replace(
        "ACM Reference Format:\nA. Author.", "Jane Doe, Lee Wu, and Sam Kim∗."
    ).replace("123.456", "123. 456")
    assert classify_row(detached, "plain text").preserve
    assert _unchanged_english_run([detached], [title])[0] == 0
    assert _unchanged_english_run([detached + " More prose"], [title])[0] > 0
    assert _unchanged_english_run([citation], [title])[0] == 0
    assert _unchanged_english_run([citation + "\nMore prose"], [title])[0] > 0
    assert _unchanged_english_run([title, citation], [title])[0] > 0


def test_figure_region_rows_pass_coverage_and_are_counted(tmp_path):
    # Routing retains geometry-proven figure rows; the gate exempts
    # them on the same detector evidence and counts them under
    # figure_region, while the caption must still be translated.
    # Without the registry the unchanged legend is untranslated
    # prose and fails, so the exemption cannot come from the text
    # shape classification alone.
    legend = "iterations over entire dataset"
    caption = "Figure 1: Training cost on the full dataset."
    body = "We evaluate the optimizer on the full training set."
    rows = [
        {"id": 0, "input": legend, "layout_label": "fallback_line"},
        {"id": 1, "input": caption, "layout_label": "figure_caption"},
        {"id": 2, "input": body, "layout_label": "plain text"},
    ]
    prompt = "Role.\n## Here is the input:\n" + json.dumps(rows)

    def paragraph(index, source, output):
        return {
            "pdf_unicode": source,
            "input": source,
            "output": output,
            "multi_paragraph_id": 1,
            "multi_paragraph_index": index,
            "llm_translate_trackers": [{"input": prompt}],
        }

    record = {
        "page": [
            {
                "paragraph": [
                    paragraph(0, legend, legend),
                    paragraph(1, caption, "图 1：完整数据集上的训练成本。"),
                    paragraph(2, body, "我们在完整训练集上评估该优化器。"),
                ]
            }
        ]
    }
    keys = [bibliography_row_key(line) for line in (legend, caption, body)]
    provenance = FigureTextProvenance(keys, "\n".join(keys))
    provenance.register_page(5, [legend])

    work_dir = tmp_path / "figure-region"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    retained_texts = {}
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        retained_texts=retained_texts,
        figure_provenance=provenance,
    )
    assert error is None, metrics
    assert metrics["retained_source_rows"] == {"figure_region": 1}
    assert retained_texts == {1: [(legend,)]}

    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1
    )
    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_figure_region_gate_is_page_scoped(tmp_path):
    # The gate reads the same page-scoped proof as routing, with
    # the tracking record supplying the page: a label repeated as
    # a whole line on other pages is exempt on its figure page,
    # where document scope alone would fail coverage.
    label = "HatefulMemes"
    caption = "Figure 5. Zero-shot CLIP is competitive with a probe."
    body = "We evaluate the model on every dataset in this section."
    rows = [
        {"id": 0, "input": label, "layout_label": "fallback_line"},
        {"id": 1, "input": caption, "layout_label": "figure_caption"},
        {"id": 2, "input": body, "layout_label": "plain text"},
    ]
    prompt = "Role.\n## Here is the input:\n" + json.dumps(rows)

    def paragraph(index, source, output):
        return {
            "pdf_unicode": source,
            "input": source,
            "output": output,
            "multi_paragraph_id": 1,
            "multi_paragraph_index": index,
            "llm_translate_trackers": [{"input": prompt}],
        }

    record = {
        "page": [
            {"paragraph": [paragraph(2, body, "我们在本节的每个数据集上评估该模型。")]},
            {
                "paragraph": [
                    paragraph(0, label, label),
                    paragraph(1, caption, "图 5。零样本 CLIP 与探针方法相当。"),
                ]
            },
        ]
    }
    provenance = FigureTextProvenance(
        document_page_line_keys=[
            [bibliography_row_key(line) for line in (label, body)],
            [bibliography_row_key(line) for line in (label, caption)],
            [bibliography_row_key(label)],
        ]
    )
    provenance.register_page(1, [label])

    work_dir = tmp_path / "figure-region-page"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=2,
        figure_provenance=provenance,
    )
    assert error is None, metrics
    assert metrics["retained_source_rows"] == {"figure_region": 1}


def test_retained_figure_label_block_is_not_unchanged_english():
    # The retained-row exemption reaches short blocks: a four-word
    # axis label retained by figure policy must not fail the final
    # PDF check, and without the retained evidence it still does.
    axis = "iterations over entire dataset"
    body = "We evaluate the optimizer on the full training set."
    translated_body = "我们在完整训练集上评估该优化器。"

    words, _excerpt, _block, _offset = _unchanged_english_run(
        [axis, body],
        [axis, translated_body],
        retained_texts=[(axis,)],
    )
    assert words == 0

    words, _excerpt, _block, _offset = _unchanged_english_run(
        [axis, body],
        [axis, translated_body],
    )
    assert words == 4
