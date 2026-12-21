import json

import pytest

from scisvc.content_classification import (
    BibliographyProvenance,
    DocumentVocabulary,
    FigureTextProvenance,
    _retention_evidence,
    bibliography_row_key,
    classify_row,
)
from scisvc.output_inspection import (
    _has_retained_english_annotation,
    _page_text_searchable,
    _restore_babeldoc_placeholders,
    _split_reference_blocks,
    _unchanged_english_run,
    identifier_fidelity_records,
    inspect_translation_tracking,
    rule_collision_pages,
)
from scisvc.translation_quality import _validate_preserved_numbers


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
        (work_dir / "translate_tracking.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        metrics, flags, error = inspect_translation_tracking(
            work_dir, required=True, expected_pages=1
        )
        assert error == expect_error, metrics
        assert flags == ([] if expect_error is None else ["translation_coverage_failed"])


def test_short_formula_bearing_algorithm_action_is_detected():
    source = (
        "1: Input: Mini-batches {Bi}m\n"
        "2: for i=1,...,N do\n"
        "3: Randomly sample Bi from {Bi}m\n"
        "4: end for"
    )

    assert _has_retained_english_annotation([source], [source])
    translated = source.replace("Input: Mini-batches {Bi}m", "输入：小批量 {Bi}m").replace(
        "Randomly sample Bi from {Bi}m", "从 {Bi}m 中随机采样 Bi"
    )
    assert not _has_retained_english_annotation([source], [translated])


def test_final_pdf_check_retains_formula_brace_annotation_for_review():
    # DPO p.5: the underbrace annotation is typeset inside the formula
    # region and never becomes a translation row, so the final PDF
    # necessarily keeps it in English. It must not fail the whole
    # translation; it is reported for human review instead.
    annotation = (
        "σ(ˆrθ(x, yl) −ˆrθ(x, yw))\n|\n{z\n}\n"
        "higher weight when reward estimate is wrong\n"
    )
    assert _unchanged_english_run([annotation], [annotation]) == (0, "", -1, -1)
    assert _has_retained_english_annotation([annotation], [annotation])
    translated = annotation.replace(
        "higher weight when reward estimate is wrong", "奖励估计错误时权重更高"
    )
    assert not _has_retained_english_annotation([annotation], [translated])

    # A body paragraph that merely contains a brace line is still
    # prose: sentence punctuation and paragraph length keep it under
    # the unchanged-English gate.
    paragraph = (
        "The estimator is consistent under the stated assumptions.\n"
        "{z\n"
        "We therefore conclude that the proposed objective recovers the "
        "optimal policy without an explicit reward model.\n"
    )
    assert _unchanged_english_run([paragraph], [paragraph])[0] > 0
    assert not _has_retained_english_annotation([paragraph], [paragraph])


def test_final_pdf_check_retains_wrapped_code_listing_block():
    # DPO p.20: extraction wraps the assignment so the continuation
    # line starts with "=", defeating assignment-line counting. Every
    # line carries retention evidence, so the block is code retained
    # by policy, not untranslated prose.
    listing = (
        "pi_logratios\n= pi_yw_logps - pi_yl_logps\n"
        "ref_logratios = ref_yw_logps - ref_yl_logps\n"
    )
    assert _unchanged_english_run([listing], [listing]) == (0, "", -1, -1)

    # A docstring paragraph inside the same listing is prose and
    # stays under the gate.
    docstring = (
        "Each pair of (yw_idxs[i], yl_idxs[i]) represents the\n"
        "indices of a single preference pair.\n"
    )
    assert _unchanged_english_run([docstring], [docstring])[0] > 0


def test_final_pdf_check_detects_long_unchanged_source_prose():
    source = (
        "for ‘temperatures’ T < 1, and demonstrate that approximate tempered "
        "posteriors outperform the Bayes posterior"
    )
    count, excerpt, block_index, word_offset = _unchanged_english_run([source], [source])
    assert (block_index, word_offset) == (0, 0)
    assert count == 10 and excerpt.startswith("for temperatures")
    assert (
        _unchanged_english_run(
            [source],
            ["对于温度 T < 1，研究表明，近似幂后验优于贝叶斯后验。"],
        )[0]
        == 0
    )
    # A retained bibliography entry stays English by policy. PyMuPDF
    # splits it into author/body blocks with no retention evidence on
    # either block, so the exemption comes from the retained row text;
    # uncovered prose on the same page still fails.
    reference = (
        "Alan Akbik, Duncan Blythe, and Roland Vollgraf. 2018. Contextual "
        "string embeddings for sequence labeling. In Proceedings of the "
        "27th International Conference on Computational Linguistics, "
        "pages 1638–1649."
    )
    body_block = (
        "2018. Contextual string embeddings for sequence labeling. In "
        "Proceedings of the 27th International Conference on Computational"
    )
    assert _unchanged_english_run([body_block], [body_block])[0] == 10
    assert _unchanged_english_run([body_block], [body_block], retained_texts={reference})[0] == 0
    assert (
        _unchanged_english_run(
            [body_block, source], [body_block, source], retained_texts={reference}
        )[0]
        == 10
    )
    # Glued retained rows ("Proceedingsof") share no 8-word window
    # with the spaced PDF block; the 36-character stream run still
    # exempts them, and only them.
    glued = reference.replace("Proceedings of", "Proceedingsof").replace(
        "Conference on", "Conferenceon"
    )
    assert _unchanged_english_run([body_block], [body_block], retained_texts={glued})[0] == 0
    assert (
        _unchanged_english_run([body_block, source], [body_block, source], retained_texts={glued})[
            0
        ]
        == 10
    )
    # Accent debris differs between the retained row and the PDF
    # block ("Rücklé" -> "ckl" vs "uckl"), breaking both the 8-word
    # window and the long shared stream; the author run is still
    # retained reference text (LoRA full-paper run, page 15). The
    # tracking layer can also fragment such an entry so no retained
    # row carries the whole author sequence at all; a name run with
    # one short lowercase debris fragment is not prose either way.
    author_reference = (
        "Jonas Pfeiffer, Aishwarya Kamath, Andreas Rücklé, Kyunghyun "
        "Cho, and Iryna Gurevych. AdapterFusion: Non-destructive task "
        "composition for transfer learning, 2021."
    )
    author_block = (
        "Jonas Pfeiffer, Aishwarya Kamath, Andreas uckl, Kyunghyun "
        "Cho, and Iryna Gurevych. AdapterFusion"
    )
    assert _unchanged_english_run([author_block], [author_block])[0] == 0
    assert (
        _unchanged_english_run([author_block], [author_block], retained_texts={author_reference})[0]
        == 0
    )


def test_final_pdf_check_detects_short_unchanged_prose_when_pdf_glues_words():
    source = "To derive a bound of the objective gap E[F(x_T) - F(x*)]"
    output = "为了推导目标间隙 Toderiveaboundoftheobjectivegap E[F(x_T) - F(x*)]"

    count, excerpt, block_index, word_offset = _unchanged_english_run([source], [output])

    assert count >= 5
    assert excerpt == "to derive a bound of the objective gap"
    assert (block_index, word_offset) == (0, 0)


def test_final_pdf_check_detects_one_common_residual_word_but_exempts_a_retained_title():
    source = "The model uses a robust estimator."
    output = "该模型 uses 鲁棒估计器。"

    assert _unchanged_english_run([source], [output]) == (1, "uses", 0, 2)
    assert _unchanged_english_run(
        [source, "The system uses another estimator."],
        [output, "该系统采用另一种估计器。"],
    ) == (1, "uses", 0, 2)
    assert _unchanged_english_run(
        ["The study follows A New Hope."],
        ["该研究遵循 A New Hope。"],
    ) == (0, "", -1, -1)


def test_final_pdf_check_detects_short_residual_in_a_han_free_output_block():
    source = "The model uses a robust estimator."

    assert _unchanged_english_run(
        [source],
        ["uses", "该模型采用了鲁棒估计器。"],
    ) == (1, "uses", 0, 2)

    # A retained title may occupy its own Han-free block. Math and acronym
    # blocks are also retained by policy and do not create tracked prose.
    assert _unchanged_english_run(
        ["The study follows A New Hope."],
        ["A New Hope", "该研究遵循这一作品。"],
    ) == (0, "", -1, -1)
    assert _unchanged_english_run(
        ["The AT method uses a robust estimator."],
        ["AT", "该方法采用了鲁棒估计器。"],
    ) == (0, "", -1, -1)
    assert _unchanged_english_run(
        ["The value at the index $M_{at}$ is 1."],
        ["$M_{at}$", "索引处的值为1。"],
    ) == (0, "", -1, -1)
    assert _unchanged_english_run(["x = 1", "SGD"], ["x = 1", "SGD"]) == (
        0,
        "",
        -1,
        -1,
    )


def test_final_pdf_check_does_not_borrow_a_residual_from_an_unrelated_title():
    source_blocks = ["The new model is effective.", "The New York Times"]
    output_blocks = ["该模型有效。", "The New York Times"]

    assert _unchanged_english_run(source_blocks, output_blocks) == (0, "", -1, -1)


def test_final_pdf_check_does_not_borrow_a_residual_from_a_title_merged_into_one_block():
    source_blocks = ["The new model is effective.", "The New York Times"]
    output_blocks = ["该模型有效。 The New York Times"]

    assert _unchanged_english_run(source_blocks, output_blocks) == (0, "", -1, -1)


def test_final_pdf_check_detects_a_known_residual_split_across_output_blocks():
    source = (
        "The model uses a robust estimator across all benchmark settings and multiple datasets."
    )

    unchanged_words, excerpt, block_index, word_offset = _unchanged_english_run(
        [source],
        ["该模型使用鲁棒估计器。", "use", "s†"],
    )

    assert unchanged_words == 1
    assert excerpt == "uses"
    assert (block_index, word_offset) == (0, 2)


def test_final_pdf_check_detects_short_prose_split_across_output_blocks():
    source = "The model predicts graph labels"
    count, excerpt, block_index, word_offset = _unchanged_english_run(
        [source],
        ["The model predicts", "graph labels"],
    )
    assert count >= 4
    assert "predicts" in excerpt
    assert (block_index, word_offset) == (0, 0)

    # None of these content words is in the short-residue vocabulary; the
    # source-backed phrase, rather than an allowlisted word, is the signal.
    assert (
        _unchanged_english_run(
            ["The model predicts graph labels"],
            ["The model predicts graph labels"],
        )[0]
        > 0
    )


def test_final_pdf_check_aligns_a_skewed_two_to_five_block_split():
    source_blocks = [
        (
            "The model predicts graph labels accurately across every benchmark dataset "
            "and generalizes well."
        ),
        "The New York Times",
    ]
    output_blocks = [
        "该模型准确预测图表标签。",
        "该模型适用于多个任务。",
        "所有基准数据集均能获得良好结果。",
        "predicts graph labels accurately across every benchmark dataset and generalizes well",
        "The New York Times",
    ]

    count, excerpt, block_index, word_offset = _unchanged_english_run(
        source_blocks,
        output_blocks,
    )

    assert count == 10
    assert excerpt == (
        "predicts graph labels accurately across every benchmark dataset and generalizes"
    )
    assert (block_index, word_offset) == (0, 2)


def test_final_pdf_check_uses_source_backed_residue_when_reordered_spans_overlap():
    prose = (
        "The model predicts graph labels accurately across every benchmark dataset "
        "and generalizes well to unseen examples."
    )
    retained_title = "The New York Times"

    count, excerpt, block_index, word_offset = _unchanged_english_run(
        [prose, retained_title],
        [retained_title, "predicts graph"],
        reference_blocks={1},
    )

    assert (count, excerpt, block_index, word_offset) == (2, "predicts graph", 0, 2)


def test_final_pdf_check_finds_a_reordered_short_unchanged_body_block():
    prose = (
        "The model learns useful representations from labeled examples and improves "
        "performance across diverse benchmark datasets by selecting an optimization "
        "strategy that generalizes reliably to unseen examples."
    )
    short_body = "The model uses SGD."
    translated_prose = (
        "该模型从有标签的训练样本中学习有效表示，并通过选择合适的优化策略提升多种基准数据集上的性能，"
        "从而可靠地泛化到未见样本并改善最终实验结果。"
    )

    count, excerpt, block_index, _word_offset = _unchanged_english_run(
        [prose, short_body],
        [short_body, translated_prose],
    )

    assert count > 0
    assert "uses" in excerpt
    assert block_index == 1


def test_final_pdf_check_uses_exact_anchors_when_an_output_block_was_inserted():
    prose = (
        "The model learns useful representations from labeled examples and improves "
        "performance across diverse benchmark datasets by selecting an optimization "
        "strategy that generalizes reliably to unseen examples."
    )
    short_body = "The model uses SGD."
    translated_prose = (
        "该模型从有标签的训练样本中学习有效表示，并通过选择合适的优化策略提升多种基准数据集上的性能，"
        "从而可靠地泛化到未见样本并改善最终实验结果。"
    )

    count, excerpt, block_index, _word_offset = _unchanged_english_run(
        [prose, short_body],
        ["额外的版面文字。", short_body, translated_prose],
    )

    assert count > 0
    assert "uses" in excerpt
    assert block_index == 1


def test_final_pdf_check_reports_partial_alignment_when_a_source_block_is_missing():
    prose = (
        "The model learns useful representations from labeled examples and improves "
        "performance across diverse benchmark datasets by selecting an optimization "
        "strategy that generalizes reliably to unseen examples."
    )
    retained_title = "The New York Times"
    alignment_status = {}

    count, _excerpt, block_index, _word_offset = _unchanged_english_run(
        [prose, retained_title],
        [retained_title],
        alignment_status=alignment_status,
    )

    assert (count, block_index) == (0, -1)
    assert alignment_status["alignment_unverified"]
    assert alignment_status["unverified_source_block_indices"] == [0]


def test_final_pdf_check_anchors_a_translated_title_with_shrunk_geometry():
    source = "A Bayesian Method for Robust Classification"
    translated = "一种用于稳健分类的贝叶斯方法"
    alignment_status = {}

    count, excerpt, block_index, _word_offset = _unchanged_english_run(
        [(source, 40.0, 27.8, 355.7, 49.8)],
        [(translated, 40.2, 29.9, 264.2, 52.9)],
        alignment_status=alignment_status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert alignment_status["geometry_anchor_count"] == 1
    assert not alignment_status["alignment_unverified"]

    heading_status = {}
    count, excerpt, block_index, _word_offset = _unchanged_english_run(
        [("Abstract", 42.0, 150.0, 90.7, 166.5)],
        [("摘要", 42.2, 152.4, 66.2, 169.7)],
        alignment_status=heading_status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert heading_status["geometry_anchor_count"] == 1
    assert not heading_status["alignment_unverified"]


_ALIGNMENT_PROSE = (
    "The model learns useful representations from labeled examples and improves "
    "performance across diverse benchmark datasets by selecting an optimization "
    "strategy that generalizes reliably to unseen examples."
)
_ALIGNMENT_PROSE_ZH = "该模型从有标签的样本中学习有用的表示，并通过选择优化策略提升性能。"


def test_alignment_verifies_fragmented_paragraph_by_geometry():
    # Extraction splits the translated paragraph into per-line blocks
    # inside the source box; counts differ from the source, which the
    # old interval logic abandoned as unverified.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [(_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 180.0)],
        [
            ("该模型从有标签的样本中", 50.0, 100.0, 300.0, 118.0),
            ("学习有用的表示，并通过", 50.0, 120.0, 300.0, 138.0),
            ("选择优化策略提升性能，", 50.0, 140.0, 300.0, 158.0),
            ("并可靠地泛化到未见样本。", 50.0, 160.0, 280.0, 178.0),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_fragment_anchors_do_not_veto_page_alignment():
    # Formula glyph fragments extract in arbitrary order: the tall
    # radical glyph and the neighbouring formula row swap extraction
    # positions between source and output, so their unique-geometry
    # anchors cross. Fragment anchors carry no reading-order identity
    # and must not abandon the whole page's alignment, which would
    # report every unanchored prose paragraph as unverified.
    middle = (
        "We evaluate the proposed method on regularized logistic regression "
        "using the standard benchmark dataset and compare against strong "
        "baselines under identical training conditions."
    )
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 160.0),
            ("p", 300.0, 180.0, 310.0, 220.0),
            (middle, 100.0, 230.0, 500.0, 290.0),
            ("θt −α · gt/", 100.0, 180.0, 200.0, 195.0),
            (
                "We optimize the network using stochastic gradient descent and "
                "report stable results across every training configuration.",
                100.0,
                310.0,
                500.0,
                370.0,
            ),
        ],
        [
            (_ALIGNMENT_PROSE_ZH, 100.0, 100.0, 500.0, 160.0),
            ("θt −α · t−1/2 · bmt/", 100.0, 175.0, 210.0, 200.0),
            ("我们在正则化逻辑回归上评估所提出的方法，", 100.0, 230.0, 500.0, 248.0),
            ("使用标准基准数据集，并在相同的训练条件下", 100.0, 250.0, 500.0, 268.0),
            ("与强基线进行比较。", 100.0, 270.0, 300.0, 288.0),
            ("lim bvt = θt −α · gt/", 290.0, 170.0, 420.0, 230.0),
            (
                "我们使用随机梯度下降优化网络，并报告每个训练配置下的稳定结果。",
                100.0,
                310.0,
                500.0,
                370.0,
            ),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_overlap_total_capped_at_block_area():
    # Neighbouring output boxes overlap the prose box and each other,
    # so pairwise intersections sum beyond the prose box's area. The
    # boundary penalty compared captured overlap against that
    # inflated total, fired for the correct group, and the DP skipped
    # translated blocks instead of grouping them.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            ("θt = θt−1 −α · gt", 100.0, 80.0, 500.0, 120.0),
            ("βt−1", 100.0, 60.0, 200.0, 75.0),
            ("βt−2", 210.0, 60.0, 310.0, 75.0),
            ("βt−3", 320.0, 60.0, 420.0, 75.0),
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 200.0),
        ],
        [
            ("θt = θt−1 −α · gt", 100.0, 90.0, 500.0, 140.0),
            ("βt−1", 100.0, 60.0, 200.0, 75.0),
            ("βt−2", 210.0, 60.0, 310.0, 75.0),
            ("βt−3", 320.0, 60.0, 420.0, 75.0),
            (
                "该模型从有标签的样本中学习有用的表示，并通过选择优化策略",
                100.0,
                100.0,
                500.0,
                170.0,
            ),
            ("提升性能，并可靠地泛化到未见样本。", 100.0, 130.0, 500.0, 200.0),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_crossing_prose_anchors_stay_unverified():
    # Retained prose paragraphs whose exact-identity anchors cross
    # mean extraction order is not reading order; the page stays
    # unverified instead of trusting a monotonic partition.
    other = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    middle = (
        "We evaluate the proposed method on regularized logistic regression "
        "using the standard benchmark dataset and compare against strong "
        "baselines under identical training conditions."
    )
    status = {}
    _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 160.0),
            (middle, 100.0, 180.0, 500.0, 240.0),
            (other, 100.0, 260.0, 500.0, 320.0),
        ],
        [
            (other, 100.0, 100.0, 500.0, 160.0),
            ("我们在正则化逻辑回归上评估所提出的方法，", 100.0, 180.0, 500.0, 198.0),
            ("使用标准基准数据集，并在相同的训练条件下", 100.0, 200.0, 500.0, 218.0),
            ("与强基线进行比较。", 100.0, 220.0, 300.0, 238.0),
            (_ALIGNMENT_PROSE, 100.0, 260.0, 500.0, 320.0),
        ],
        alignment_status=status,
    )

    assert status["alignment_unverified"]
    assert status["unverified_source_block_indices"] == [1]


def test_alignment_verifies_merged_output_block_by_geometry():
    second = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            (second, 50.0, 155.0, 300.0, 205.0),
        ],
        [(_ALIGNMENT_PROSE_ZH + "我们使用随机梯度下降优化网络。", 50.0, 100.0, 300.0, 205.0)],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_merges_caption_whose_translation_flows_into_body_block():
    # A caption merged into one semantic paragraph translates as a
    # continuous flow: its first output block also carries the start
    # of the following paragraph, so no partition boundary between
    # caption and body is identifiable from geometry. The DP must
    # choose the merged group the geometry can prove instead of the
    # split at the extraction boundary, whose per-group evidence
    # bonuses multiply but which can never verify (CLIP p.3: the
    # 58-character caption line stayed unverified on every run).
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (
                "Figure 2. CLIP is much more efficient at zero-shot transfer",
                54.9,
                233.2,
                289.6,
                242.2,
            ),
            (
                "than our image caption baseline. Although highly expressive, "
                "we found that transformer-based models generalize reliably "
                "to unseen datasets and improve performance across diverse "
                "benchmarks by selecting an optimization strategy that "
                "learns useful representations from labeled examples.",
                55.1,
                244.1,
                290.6,
                318.9,
            ),
        ],
        [
            (
                "图 2. CLIP 在零样本迁移上效率高得多，优于我们的图像描述基线。",
                55.0,
                230.0,
                288.6,
                251.9,
            ),
            (
                "尽管表达能力很强，我们发现基于变换器的模型能可靠地泛化到未见数据集，",
                55.3,
                252.3,
                287.7,
                274.7,
            ),
            (
                "并通过选择优化策略，从有标签样本中学习有用表示，提升性能。",
                55.3,
                275.2,
                289.2,
                309.0,
            ),
        ],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_verifies_fragmented_retained_block_by_exact_words():
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            ("Proceedings of the National Academy of Sciences", 50.0, 160.0, 300.0, 180.0),
        ],
        [
            (_ALIGNMENT_PROSE_ZH, 50.0, 100.0, 300.0, 150.0),
            ("Proceedings of the National", 50.0, 160.0, 300.0, 170.0),
            ("Academy of Sciences", 50.0, 170.0, 220.0, 180.0),
        ],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_reports_missing_source_and_extra_output():
    missing_status = {}
    _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            ("Abstract", 50.0, 160.0, 110.0, 176.0),
        ],
        [("摘要", 50.0, 160.0, 90.0, 176.0)],
        alignment_status=missing_status,
    )
    assert missing_status["alignment_unverified"]
    assert missing_status["unverified_source_block_indices"] == [0]

    extra_status = {}
    _unchanged_english_run(
        [(_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0)],
        [
            (_ALIGNMENT_PROSE_ZH, 50.0, 100.0, 300.0, 150.0),
            ("这是额外出现的版面文字。", 50.0, 400.0, 300.0, 430.0),
        ],
        alignment_status=extra_status,
    )
    assert extra_status["alignment_unverified"]
    assert extra_status["unverified_output_block_indices"] == [1]


def test_alignment_swapped_output_order_verifies_as_group_and_finds_residue():
    # Output blocks swapped against extraction order still form one
    # geometry-proven group, and source-backed residue in the
    # swapped block is reported through the group mapping.
    second = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            (second, 50.0, 200.0, 300.0, 250.0),
        ],
        [
            ("我们使用随机梯度下降优化网络并报告稳定结果。", 50.0, 200.0, 300.0, 250.0),
            ("该模型学习表示。 generalizes reliably", 50.0, 100.0, 300.0, 150.0),
        ],
        alignment_status=status,
    )

    assert count > 0
    assert "generalizes" in excerpt
    assert block_index == 0
    assert not status["alignment_unverified"]


def test_alignment_string_only_split_maps_but_stays_unverified():
    # Without geometry, order alone is not identity: the split still
    # maps for residue checks, but the page stays unverified.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [_ALIGNMENT_PROSE],
        ["该模型从有标签的样本中学习表示。", "generalizes reliably"],
        alignment_status=status,
    )

    assert count == 2
    assert excerpt == "generalizes reliably"
    assert block_index == 0
    assert status["alignment_unverified"]


def test_final_pdf_check_detects_short_residue_with_count_preserving_insert_delete():
    long_source = (
        "We optimize the model parameters using stochastic gradient descent across "
        "diverse training datasets."
    )
    short_source = "The result is good."
    short_residue = "\u7ed3\u679c is good\u3002"
    inserted_block = (
        "\u6b64\u5916\uff0c\u6211\u4eec\u8865\u5145\u4e86\u4e00\u6bb5\u7248\u9762\u8bf4\u660e\u3002"
    )

    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [long_source, short_source],
        [inserted_block, short_residue],
    )

    assert (count, excerpt, source_index) == (2, "is good", 1)


def test_final_pdf_check_detects_a_long_source_residue_after_unanchored_reordering():
    source_with_residue = (
        "The model predicts graph labels accurately across every benchmark dataset "
        "and generalizes well to unseen examples."
    )
    other_source = (
        "We optimize parameters with stochastic gradient descent across multiple "
        "training datasets and report stable results."
    )
    translated_other = (
        "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af"
        "\u5ea6\u4e0b\u964d\u4f18\u5316\u53c2\u6570\u5e76\u62a5"
        "\u544a\u7ed3\u679c\u3002"
    )
    output_with_residue = (
        "\u8be5\u6a21\u578b\u51c6\u786e\u9884\u6d4b\u56fe\u8868\u6807\u7b7e\u3002 predicts graph"
    )
    status = {}

    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [source_with_residue, other_source],
        [translated_other, output_with_residue],
        alignment_status=status,
    )

    assert (count, excerpt, source_index) == (2, "predicts graph", 0)
    assert status["alignment_unverified"]


def test_final_pdf_check_detects_long_residue_after_count_preserving_insert_delete():
    source_with_residue = (
        "The model predicts graph labels accurately across every benchmark dataset "
        "and generalizes well to unseen examples."
    )
    other_source = (
        "We optimize parameters with stochastic gradient descent across multiple "
        "training datasets and report stable results."
    )
    inserted_block = "\u8fd9\u662f\u4e00\u4e2a\u65b0\u589e\u7684\u7248\u9762\u7247\u6bb5\u3002"
    output_with_residue = (
        "\u8be5\u6a21\u578b\u51c6\u786e\u9884\u6d4b\u56fe\u8868\u6807\u7b7e\u3002 predicts graph"
    )

    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [source_with_residue, other_source],
        [inserted_block, output_with_residue],
    )

    assert (count, excerpt, source_index) == (2, "predicts graph", 0)


def test_final_pdf_check_finds_singleton_at_across_an_unanchored_mapping():
    source = "The method runs at scale."
    other_source = "We optimize model parameters."
    output_with_residue = "\u8be5\u65b9\u6cd5 at \u89c4\u6a21\u4e0a\u8fd0\u884c\u3002"
    translated_other = "\u6211\u4eec\u4f18\u5316\u6a21\u578b\u53c2\u6570\u3002"

    count, excerpt, source_index, word_offset = _unchanged_english_run(
        [source, other_source],
        [translated_other, output_with_residue],
    )

    assert (count, excerpt, source_index, word_offset) == (1, "at", 0, 3)


def test_final_pdf_heading_check_does_not_borrow_a_later_prose_phrase():
    source_blocks = [
        "3 Model Architecture",
        (
            "The method improves retrieval across benchmark tasks and uses the Model "
            "Architecture label for validation."
        ),
    ]
    output_blocks = [
        "3 模型架构",
        "该方法提高检索性能。",
        "The Model Architecture label",
        "适用于多种基准任务。",
        "并完成验证。",
    ]

    assert _unchanged_english_run(source_blocks, output_blocks) == (0, "", -1, -1)


def test_final_pdf_check_rejects_an_unchanged_short_numbered_heading():
    count, excerpt, block_index, word_offset = _unchanged_english_run(
        ["3 Model Architecture"],
        ["3 Model Architecture"],
    )

    assert count > 0
    assert excerpt == "3 Model Architecture"
    assert (block_index, word_offset) == (0, 0)


def test_final_pdf_check_does_not_flag_a_retained_title_in_its_own_block():
    assert _unchanged_english_run(
        ["We cite The Lord of the Rings."],
        ["The Lord of the Rings", "我们引用这部作品。"],
    ) == (0, "", -1, -1)


def test_final_pdf_check_exempts_figure_label_windows():
    labels = "Image Encoder ResNet Vision Transformer Text Encoder CBOW Text Transformer"
    assert _unchanged_english_run([labels], [labels])[0] == 0
    prose = "the image encoder and the vision transformer feed the text encoder during training"
    assert _unchanged_english_run([prose], [prose])[0] == 10
    # A flattened table row mixes lowercase qualifiers into the label
    # sequence; with no function words it is still not prose.
    table = "Diffusion original Gated PixelCNN Sparse Transformer PixelIQN EBM NCSNv NCSN"
    assert _unchanged_english_run([table], [table])[0] == 0
    # An author-name run kept by instruction inside a translated row
    # is capitalized but for the connector; it is not untranslated
    # prose, while a prose window with the same connector still is.
    authors = "Qiang Wang Bei Tong Xiao Jingbo Zhu Changliang Derek Wong and Lidia Chao"
    assert _unchanged_english_run([authors], [authors])[0] == 0
    prose_and = (
        "the authors and the reviewers agree that the method improves "
        "translation quality substantially"
    )
    assert _unchanged_english_run([prose_and], [prose_and])[0] == 10
    # Title-case prose is not a name run: a lowercase function word
    # is never accent debris, and two lowercase words break the run.
    title_prose = "Results on the Benchmark Improve Every Model and Generalize to New Domains"
    assert _unchanged_english_run([title_prose], [title_prose])[0] == 10
    two_lower = "Jonas Pfeiffer Aishwarya Kamath Andreas uckl Kyunghyun Cho and iryna Gurevych"
    assert _unchanged_english_run([two_lower], [two_lower])[0] == 10


def test_final_pdf_check_detects_unchanged_natural_prose_set_in_title_case():
    source = "Results On The Benchmark Improve Every Model And Generalize To Domains"

    count, excerpt, block_index, word_offset = _unchanged_english_run([source], [source])

    assert count > 0
    assert excerpt == source
    assert (block_index, word_offset) == (0, 0)
    assert (
        _unchanged_english_run(
            ["Attention Is All You Need"],
            ["Attention Is All You Need"],
        )[0]
        == 0
    )
    assert (
        _unchanged_english_run(
            ["Image Encoder ResNet Vision Transformer Text Encoder CBOW Text Transformer"],
            ["Image Encoder ResNet Vision Transformer Text Encoder CBOW Text Transformer"],
        )[0]
        == 0
    )


def test_final_pdf_check_detects_title_case_prose_with_three_connectors_and_partial_echo():
    source = "The Model Improves Robust Estimators Across Every Dataset."

    assert _unchanged_english_run([source], [source])[0] > 0
    assert (
        _unchanged_english_run(
            [source],
            ["该模型能够改进鲁棒估计器，并在每个数据集上保持良好表现。Improves Robust"],
        )[0]
        > 0
    )


def test_final_pdf_check_exempts_table_labels_split_across_retained_rows():
    rows = [
        "Ogbn-arxiv",
        "Flickr",
        "Ogbn-products",
        "Ogbn-papers",
        "acc↑",
        "acc↑",
        "acc↑",
        "acc↑",
    ]
    retained_rows = [(row,) for row in rows if not classify_row(row, "plain text").should_translate]
    source = "Method\n" + "\n".join(rows)
    translated = "方法\n" + "\n".join(rows)

    assert _unchanged_english_run([source], [translated], retained_texts=retained_rows)[0] == 0
    prose = "the " + source
    assert _unchanged_english_run([prose], [prose], retained_texts=retained_rows)[0] == 10


def test_final_pdf_check_classifies_untracked_rows_in_dense_table_blocks():
    table = "Method\nOgbn-arxiv\nFlickr\nOgbn-products\nOgbn-papers\nacc↑\nacc↑\nacc↑\nacc↑"
    translated_table = table.replace("Method", "方法", 1)

    assert _unchanged_english_run([table], [translated_table])[0] == 0

    prose = "The method improves accuracy and generalizes across unseen graph datasets."
    run = _unchanged_english_run([table, prose], [translated_table, prose])
    assert run[0] == 10
    assert run[2] == 1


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


def test_searchable_check_samples_han_runs_across_the_page():
    class FakePage:
        def search_for(self, text):
            return [object()] if text == "注意力机制"[:3] else []

    page_text = "词 元 问 题 段 落 " + " ".join(f"标签{index}" for index in range(30))
    page_text += " 注意力机制使模型能够关注不同位置的信息并完成翻译任务"
    assert _page_text_searchable(FakePage(), page_text)

    class UnsearchablePage:
        def search_for(self, text):
            return []

    assert not _page_text_searchable(UnsearchablePage(), page_text)

    # Layout can keep Han glyphs apart (justified spacing, line
    # breaks) while extraction joins them into runs, so no
    # trigram is searchable although the text layer is intact.
    # A shorter probe still proves searchability.
    class SpacedPage:
        def search_for(self, text):
            return [object()] if len(text) == 1 else []

    assert _page_text_searchable(SpacedPage(), page_text)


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


def test_final_english_check_exempts_only_blocks_inside_reference_span():
    prose = "This method does not establish causality under realistic data distributions."
    author = "He, H., Liu, Y., Shen, Z., and Wang, Z."
    reference = (
        "Fundamental limits of statistical watermarking for LLMs with fixed and optimizable "
        "common randomness, 2026. arXiv:2611.19305."
    )
    opening_page = [
        (30, 0, 210, 18, prose),
        (30, 20, 210, 32, "References"),
        (30, 40, 210, 52, author),
        (40, 54, 210, 80, reference),
    ]
    reference_blocks = _split_reference_blocks(opening_page, 9, [(9, 11)])
    assert reference_blocks == {2, 3}
    assert _split_reference_blocks(opening_page[1:], 10, [(9, 11)]) == {0, 1, 2}
    assert _split_reference_blocks(opening_page, 12, [(9, 11)]) == set()

    unchanged = _unchanged_english_run(
        [block[4] for block in opening_page],
        [prose, reference],
        reference_blocks=reference_blocks,
    )
    assert unchanged[0] == 10
    assert unchanged[2] == 0


def test_final_english_check_exempts_references_before_appendix_on_closing_page():
    author = "Changtong Zan and Keqin Peng."
    reference = "Vega-mt: The jd explore academy machine translation system for wmt22. In WMT."
    appendix_heading = "A\nAppendix"
    appendix_prose = (
        "This parameter analysis describes how the model behaves under several settings."
    )
    closing_page = [
        (30, 0, 210, 18, author),
        (30, 20, 210, 32, reference),
        (30, 40, 210, 52, appendix_heading),
        (30, 60, 210, 72, appendix_prose),
    ]

    reference_blocks = _split_reference_blocks(closing_page, 11, [(9, 11)])
    unchanged = _unchanged_english_run(
        [block[4] for block in closing_page],
        [author, reference],
        reference_blocks=reference_blocks,
    )

    assert reference_blocks == {0, 1}
    assert unchanged[0] == 0


def test_tracking_retained_texts_feed_final_pdf_exemption(tmp_path):
    # The final-PDF unchanged-English check exempts rows that stand
    # on retention evidence. Tracking inspection is the authority:
    # it returns those rows' source texts in memory (never in
    # metrics), so the exemption cannot depend on which rows the
    # translator happened to register while routing.
    reference = (
        "Mohammad Shoeybi, Mostofa Patwary, Raul Puri, Patrick "
        "LeGresley, Jared Casper, and Bryan Catanzaro. Megatron-LM: "
        "Training multi-billion parameter language models using "
        "model parallelism, 2020."
    )
    prose = (
        "Although the evidence remains uncertain, the result does "
        "not establish causality across the data distribution."
    )
    work_dir = tmp_path / "tracking-retained"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": reference,
                        "input": reference,
                        "output": reference,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": prose,
                        "input": prose,
                        "output": "尽管证据仍不确定，该结果并不能确立数据分布上的因果关系。",
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ]
    }
    paragraphs = record["page"][0]["paragraph"]
    record["page"] = [{"paragraph": [paragraphs[1]]}, {"paragraph": [paragraphs[0]]}]
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    retained: dict[int, list[tuple[str, ...]]] = {}
    metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=2, retained_texts=retained
    )
    assert error is None
    assert any(reference in row for row in retained[2])
    assert all(prose not in row for rows in retained.values() for row in rows)
    assert 1 not in retained
    shared = (
        "Training multi billion parameter language models using model parallelism on many devices"
    )
    for page, expected in [(1, 10), (2, 0)]:
        run = _unchanged_english_run([shared], [shared], retained_texts=retained.get(page, ()))
        assert run[0] == expected
    assert not any(reference[:20] in str(value) for value in metrics.values())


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
        "monolingual": ["我们观测该分布 0.5, 0.052。我们研究贝叶斯模型。"],
        "bilingual": ["我们观测该分布 0.5, 0.052。我们研究贝叶斯模型。"],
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

    missing_value_pages = {
        kind: ["我们观测该分布 0.5。我们研究贝叶斯模型。"] for kind in final_pages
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
            "cross_page": [
                {"paragraph": [{"pdf_unicode": entry, "output": entry}]}
            ],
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
        "cross_page": [
            {"paragraph": [{"pdf_unicode": entry, "output": entry}]}
        ],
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
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(seam_record), encoding="utf-8"
    )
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
        "Training a helpful and harmless assistant with reinforcement "
        "learning from human feedback"
    )
    whole_entry = f"{authors} {fragment}, 2022."

    def fragment_record(body_also_has_fragment):
        page_one = [{"pdf_unicode": body, "output": "我们研究对话系统。"}]
        if body_also_has_fragment:
            page_one.append({"pdf_unicode": fragment, "output": fragment})
        page_one.append({"pdf_unicode": "References", "output": "参考文献"})
        page_one.append({"pdf_unicode": whole_entry, "output": whole_entry})
        return {
            "cross_page": [
                {"paragraph": [{"pdf_unicode": fragment, "output": fragment}]}
            ],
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
            "cross_page": [
                {"paragraph": [{"pdf_unicode": long_entry, "output": long_entry}]}
            ],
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
        (work_dir / "translate_tracking.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=1,
            bibliography_provenance=provenance,
        )
        assert error == expected_error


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


def test_final_pdf_check_finds_a_generic_two_word_residue_in_long_source_prose():
    source = (
        "The model predicts graph labels accurately across every benchmark dataset "
        "and generalizes well to unseen examples."
    )
    output = "该模型准确预测图表标签，并在各基准数据集上表现良好。predicts graph"

    assert _unchanged_english_run([source], [output]) == (
        2,
        "predicts graph",
        0,
        2,
    )


def test_final_pdf_check_does_not_borrow_a_body_phrase_from_a_later_reference():
    source = (
        "The model predicts graph labels accurately across every benchmark dataset "
        "and generalizes well to unseen examples."
    )
    reference = (
        "Smith et al. (2020). A study of predicts graph on benchmark datasets. "
        "Journal of Graph Learning, 12(3), 44-58."
    )
    translated = (
        "该模型能够准确预测图表标签，并在每个基准数据集上表现良好，"
        "还可以很好地泛化到未见过的其他样例中。"
    )

    assert _unchanged_english_run(
        [source, reference],
        [translated, reference],
        reference_blocks={1},
    ) == (0, "", -1, -1)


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
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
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
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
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


def test_identifier_fidelity_flags_deformed_arxiv_and_doi():
    # Adam gen-1925: retained reference entries reached the final
    # PDF with the dot dropped from arXiv:1207.0580 and turned into
    # a space in arXiv:1206.1106; no check compared identifiers
    # against the source page.
    source = [
        "Hinton et al. arXiv preprint arXiv:1207.0580, 2012. "
        "Schaul et al. arXiv preprint arXiv:1206.1106, 2012. "
        "Graves arXiv:1308.0850. doi:10.1000/xyz123 and "
        "https://example.org/paper/42"
    ]
    damaged = [
        "Hinton et al. arXiv preprintarXiv:12070580, 2012. "
        "Schaul et al. arXiv preprint arXiv:1206 1106, 2012. "
        "Graves arXiv:1308\n.0850。 doi:10.1000/xyz123 与 "
        "https://example.org/paper/42"
    ]
    records = identifier_fidelity_records(source, {"monolingual": damaged})
    assert records == [
        {
            "pdf_output": "monolingual",
            "output_page": 1,
            "source_identifier_count": 5,
            "missing_identifier_count": 2,
        }
    ]

    # Intact identifiers, including one wrapped across lines, and
    # the bilingual translation region judged on its own, stay quiet.
    intact = [
        "Hinton 等 arXiv:1207.0580，Schaul 等 arXiv:1206.1106，"
        "Graves arXiv:1308.0850。doi:10.1000/xyz123 与 "
        "https://example.org/paper/42"
    ]
    assert identifier_fidelity_records(source, {"monolingual": intact}) == []
    assert identifier_fidelity_records(source, {"bilingual": damaged})[0][
        "pdf_output"
    ] == "bilingual"

    # A diacritic inside an identifier extracts detached on either
    # surface ("xyzä123" -> "xyz¨ a123"); that is the same identifier,
    # while its outright absence still flags.
    accented = ["doi:10.1000/xyzä123"]
    assert (
        identifier_fidelity_records(accented, {"monolingual": ["doi:10.1000/xyz¨ a123"]})
        == []
    )
    assert identifier_fidelity_records(accented, {"monolingual": ["参考文献"]})[0][
        "missing_identifier_count"
    ] == 1


def test_identifier_fidelity_ignores_ordinary_numbers_and_counts_repeats():
    # Years, decimals, percents, section numbers and digit-bearing
    # names are not high-confidence identifiers: their absence from
    # the output text layer is weak evidence and must not flag.
    source = ["In 2013 accuracy rose 0.5 points to 95% (Section 3.2, BERT-2019)."]
    assert identifier_fidelity_records(source, {"monolingual": ["2013 年准确率上升。"]}) == []

    # The same identifier twice on the source page and once in the
    # output is one missing occurrence, not a pass.
    repeated = ["arXiv:1207.0580 and again arXiv:1207.0580"]
    records = identifier_fidelity_records(
        repeated, {"monolingual": ["arXiv:1207.0580 仅一次"]}
    )
    assert records[0]["source_identifier_count"] == 2
    assert records[0]["missing_identifier_count"] == 1


def test_tracking_merged_unit_fragments_do_not_fail_placeholder_or_numeric_gates(tmp_path):
    # Adam theorem/cross-page shape: BabelDOC renumbers formula
    # placeholders per tracking row while each row's output is a slice
    # of the merged translation, so markers and prose numbers render
    # in sibling slices. Row-grain exact-once placeholder checks and
    # identifier/numeric validation killed the whole task after Save
    # PDF (ENGINE_WORKER_FAILED/ServiceError); integrity belongs to
    # the merged unit.
    restored = _restore_babeldoc_placeholders(
        "任意{v1}有界，{v2}，{v1}对于任意{v2}，{v3}，且",
        [
            {"type": "formula", "placeholder": "{v1}", "formula_chars": "θt"},
            {"type": "formula", "placeholder": "{v2}", "formula_chars": "D"},
        ],
    )
    assert "θt" in restored and "{v" not in restored
    assert (
        _restore_babeldoc_placeholders(
            "且{v4}满足条件",
            [{"type": "formula", "placeholder": "{v1}", "formula_chars": "θm"}],
        ).strip()
        == "且 满足条件"
    )

    work_dir = tmp_path / "fragment-tracking"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": (
                            "and distance between any generated point is bounded in 2010 for any"
                        ),
                        "input": "and distance between any {v1} is bounded, {v2}, in 2010 for any",
                        "output": (
                            "并且任意{v1}之间的距离有界，{v2}，{v1}对于任意{v2}，{v3}，且在2011年"
                        ),
                        "placeholders": [
                            {"type": "formula", "placeholder": "{v1}", "formula_chars": "θt"},
                            {"type": "formula", "placeholder": "{v2}", "formula_chars": "D"},
                        ],
                        "multi_paragraph_id": 27,
                        "multi_paragraph_index": 2,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": (
                            "parameter values and coefficients satisfy the condition in 2011"
                        ),
                        "input": "{v1} for any {v2} and {v3} satisfy {v4} in 2011",
                        "output": "且{v4}满足该条件，令其在2010年成立",
                        "placeholders": [
                            {"type": "formula", "placeholder": "{v1}", "formula_chars": "θm"},
                            {"type": "formula", "placeholder": "{v2}", "formula_chars": "θn"},
                            {"type": "formula", "placeholder": "{v3}", "formula_chars": "D∞"},
                            {"type": "formula", "placeholder": "{v4}", "formula_chars": "β1"},
                        ],
                        "multi_paragraph_id": 27,
                        "multi_paragraph_index": 3,
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    metrics, _flags, error = inspect_translation_tracking(work_dir, required=True, expected_pages=1)

    assert error is None, metrics
    assert metrics["placeholder_fragment_rows"] == 2
    assert metrics["tracking_fragment_integrity_deferred_to_unit"] >= 1


def test_tracking_merged_unit_still_fails_when_value_missing_from_every_slice(tmp_path):
    # The unit deferral is not a waiver: a number absent from all
    # slices of the merged unit still fails coverage.
    work_dir = tmp_path / "fragment-tracking-missing"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": "the bound was shown in 2010 for any generated point",
                        "input": "the bound was shown in 2010 for any {v1}",
                        "output": "该界对任意{v1}成立",
                        "placeholders": [
                            {"type": "formula", "placeholder": "{v1}", "formula_chars": "θt"}
                        ],
                        "multi_paragraph_id": 27,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": "and the coefficients satisfy the stated condition",
                        "input": "and the coefficients satisfy the stated condition",
                        "output": "且系数满足所述条件",
                        "placeholders": [],
                        "multi_paragraph_id": 27,
                        "multi_paragraph_index": 1,
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")

    _metrics, _flags, error = inspect_translation_tracking(
        work_dir, required=True, expected_pages=1
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"


# CLIP gen-0110 cross-column unit 33, verbatim tracking slices: the
# merged translation was complete (mono PDF read correctly), but the
# identifier-dense head slice holds 12 Han against the 17-Han floor
# its own 111 source characters imply, because the length-proportional
# split left the rest of its Han in the sibling slice.
_CLIP_HEAD_SOURCE = (
    "LM RN50 This is a multimodal model that uses an au- toregressive "
    "loss instead of a contrastive loss, whileusing"
)
_CLIP_HEAD_INPUT = f"<style id='1'>LM RN50 </style>{_CLIP_HEAD_SOURCE[len('LM RN50 '):]}"
_CLIP_HEAD_OUTPUT = "<style id='1'>LM\u00a0RN50 </style>这是一个多模态模型，采用自"
_CLIP_TAIL_SOURCE = (
    "the ResNet-50 architecture as in the smallest contrastive model. "
    "To do so, the output from the CNN is projected into four tokens, "
    "which are then fed as a prefix to a language model "
    "autoregressively predicting the text tokens. Apart from the "
    "training objective, the model was trained on the same dataset "
    "for the same number of epochs as other CLIP models."
)
_CLIP_TAIL_OUTPUT = (
    "回归损失而非对比损失，同时使用与最小型对比模型相同的 ResNet-50 架构。"
    "为此，CNN 的输出被投影为四个 token，然后作为前缀输入语言模型，"
    "由其以自回归方式预测文本 token。除了训练目标之外，该模型与其他 "
    "CLIP 模型使用相同的数据集训练了相同数量的轮次。"
)


def _clip_unit_record(head_output, tail_output, *, include_tail=True):
    paragraphs = [
        {
            "pdf_unicode": _CLIP_HEAD_SOURCE,
            "input": _CLIP_HEAD_INPUT,
            "output": head_output,
            "placeholders": [],
            "multi_paragraph_id": 33,
            "multi_paragraph_index": 0,
            "llm_translate_trackers": [],
        }
    ]
    if include_tail:
        paragraphs.append(
            {
                "pdf_unicode": _CLIP_TAIL_SOURCE,
                "input": _CLIP_TAIL_SOURCE,
                "output": tail_output,
                "placeholders": [],
                "multi_paragraph_id": 33,
                "multi_paragraph_index": 1,
                "llm_translate_trackers": [],
            }
        )
    return {
        "cross_column": [{"paragraph": paragraphs}],
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": "The model improves accuracy on the benchmark.",
                        "input": "The model improves accuracy on the benchmark.",
                        "output": "该模型提高了基准上的准确率。",
                        "placeholders": [],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ],
    }


def _inspect_record(tmp_path, name, record):
    work_dir = tmp_path / name
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    return inspect_translation_tracking(work_dir, required=True, expected_pages=1)


def test_tracking_merged_unit_han_volume_judged_at_unit_grain(tmp_path):
    # The 12/17 head slice passes only because the joined unit meets
    # the same completeness validation at semantic-unit grain.
    metrics, _flags, error = _inspect_record(
        tmp_path,
        "clip-unit",
        _clip_unit_record(_CLIP_HEAD_OUTPUT, _CLIP_TAIL_OUTPUT),
    )

    assert error is None, metrics
    assert metrics["tracking_completeness_deferred_to_unit"] == 1


def test_tracking_han_shortfall_without_unit_still_fails(tmp_path):
    # The same head slice alone keeps its 12/17 failure: the floor
    # itself is unchanged, only the grain of judgment moved.
    metrics, _flags, error = _inspect_record(
        tmp_path,
        "clip-single-slice",
        _clip_unit_record(_CLIP_HEAD_OUTPUT, "", include_tail=False),
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"
    assert metrics["failed_section"] == "cross_column"
    assert metrics["failed_details"] == {
        "han_characters": 12,
        "required_han_characters": 17,
        "retained_name_credit": 0,
    }


def test_tracking_merged_unit_still_fails_when_translation_truly_incomplete(tmp_path):
    # Both slices truncated to a summary: identifiers survive, but the
    # joined Han volume is far below the unit floor, so the deferral
    # does not rescue a genuinely incomplete translation.
    _metrics, _flags, error = _inspect_record(
        tmp_path,
        "clip-truncated-unit",
        _clip_unit_record(
            "<style id='1'>LM\u00a0RN50 </style>这是一个模型。",
            "使用 ResNet-50 架构。",
        ),
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_tracking_merged_unit_echoed_slice_still_fails(tmp_path):
    # An echoed head slice is provable at slice grain and never
    # defers, even with a fully translated sibling.
    metrics, _flags, error = _inspect_record(
        tmp_path,
        "clip-echoed-slice",
        _clip_unit_record(_CLIP_HEAD_INPUT, _CLIP_TAIL_OUTPUT),
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"
    assert metrics["failed_error_code"] == "MODEL_LANGUAGE_MISMATCH"


# CLIP gen-0423 cross-column unit 22, verbatim tracking slices: both
# slices number their style runs from id 1, the seam pair folds away
# in the adapter's joined source, and the proportional cut handed
# the second slice's id-3 pair to the first slice (source 1 pair,
# output 2 pairs at slice grain). The merged translation is complete
# and rendered correctly; only the unit-join serialization disagreed
# with the form the adapter validated.
_GROUP22_HEAD_INPUT = (
    "We emphasize that what is common across this line of work is not "
    "any of the details of the particular methods used but the "
    "appreciation of natural language as a trainingsignal. All these "
    "approaches are learning from <style id='1'>natural language super-</style>"
)
_GROUP22_HEAD_OUTPUT = (
    "我们强调，这一系列工作共同之处并不在于所用特定方法的任何细节，"
    "而在于认识到自然语言是一种训练信号。这些方法都在从"
    "<style id='1'> 自然语言监督 </style><style id='3'>中学习。"
    "早期工作使用主题模型和 n-gram 表示时，曾努力应对自然语言的复杂性；"
    "而深度上下文表示学习的进展表明，我们现在拥有有效利用这一丰富监督"
    "来源的工具 (</style>"
)
_GROUP22_TAIL_INPUT = (
    "<style id='1'>vision</style><style id='3'>. Although early work "
    "wrestled with the complexity of natural language when using topic "
    "model and n-gram representations, improvements in deep contextual "
    "represen- tation learning suggest we now have the tools to "
    "effectively leverage thisabundantsource of supervision (</style>"
    "<style id='5'>McCannet al.</style><style id='7'>,</style>"
    "<style id='9'>2017</style><style id='11'>).</style>"
)
_GROUP22_TAIL_OUTPUT = (
    "<style id='5'>McCann\u00a0et\u00a0al.</style><style id='7'>,</style> "
    "<style id='9'>2017</style><style id='11'>)。</style>"
)


def _group22_record(tail_output):
    return {
        "cross_column": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": _GROUP22_HEAD_INPUT.replace(
                            "<style id='1'>", ""
                        ).replace("</style>", ""),
                        "input": _GROUP22_HEAD_INPUT,
                        "output": _GROUP22_HEAD_OUTPUT,
                        "placeholders": [{"type": "rich_text", "id": 1}],
                        "multi_paragraph_id": 22,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [],
                    },
                    {
                        "pdf_unicode": (
                            "vision. Although early work wrestled with the "
                            "complexity of natural language when using topic "
                            "model and n-gram representations, improvements "
                            "in deep contextual represen- tation learning "
                            "suggest we now have the tools to effectively "
                            "leverage thisabundantsource of supervision "
                            "(McCannet al., 2017)."
                        ),
                        "input": _GROUP22_TAIL_INPUT,
                        "output": tail_output,
                        "placeholders": [
                            {"type": "rich_text", "id": style_id}
                            for style_id in (1, 3, 5, 7, 9, 11)
                        ],
                        "multi_paragraph_id": 22,
                        "multi_paragraph_index": 1,
                        "llm_translate_trackers": [],
                    },
                ]
            }
        ],
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": "The model improves accuracy on the benchmark.",
                        "input": "The model improves accuracy on the benchmark.",
                        "output": "该模型提高了基准上的准确率。",
                        "placeholders": [],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ],
    }


def test_tracking_unit_join_style_apparatus_does_not_veto_deferral(tmp_path):
    metrics, _flags, error = _inspect_record(
        tmp_path, "group22-unit", _group22_record(_GROUP22_TAIL_OUTPUT)
    )

    assert error is None, metrics
    assert metrics["tracking_fragment_integrity_deferred_to_unit"] >= 1


def test_tracking_unit_join_style_strip_keeps_content_gate(tmp_path):
    # Stripping style apparatus from the unit join is not a waiver:
    # a value missing from every slice (the citation year here)
    # still fails coverage.
    tail_without_year = _GROUP22_TAIL_OUTPUT.replace("2017", "")
    _metrics, _flags, error = _inspect_record(
        tmp_path, "group22-missing-year", _group22_record(tail_without_year)
    )

    assert error == "TRANSLATION_COVERAGE_FAILED"


def test_tracking_validation_reads_restored_source_serialization(tmp_path):
    # The same serialization rule at the coverage gate: the adapter validated
    # the BiT paragraph against the vocabulary-restored source
    # ("the ImageNet-1k"), so inspection reading the raw tracking
    # row ("theImageNet-1k") would extract a different identifier
    # and fail a correct translation. Inspection receives the
    # document vocabulary the adapter used and restores the same
    # serialization before validating.
    source = (
        "<style id='1'>Big Transfer (BiT) </style><style id='3'>We use "
        "BiT-S and BiT-M models (</style><style id='5'>Kolesnikov et al.</style>"
        "<style id='7'>, </style><style id='9'>2019</style><style id='11'>), "
        "trained on theImageNet-1k and ImageNet-21k datasets. The model "
        "weights for BiT-L is not publicly available.</style>"
    )
    output = (
        "<style id='1'>大迁移（BiT）</style><style id='3'>我们使用在 "
        "ImageNet-1k 和 ImageNet-21k 数据集上训练的 BiT-S 与 BiT-M 模型（</style>"
        "<style id='5'>Kolesnikov et al.</style><style id='7'>，</style>"
        "<style id='9'>2019</style><style id='11'>）。BiT-L 的模型权重"
        "未公开提供，基准评估结果保持稳定可靠。</style>"
    )
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": (
                            "Big Transfer (BiT) We use BiT-S and BiT-M models "
                            "(Kolesnikov et al., 2019), trained on "
                            "theImageNet-1k and ImageNet-21k datasets. The "
                            "model weights for BiT-L is not publicly available."
                        ),
                        "input": source,
                        "output": output,
                        "placeholders": [
                            {"type": "rich_text", "id": style_id}
                            for style_id in (1, 3, 5, 7, 9, 11)
                        ],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    work_dir = tmp_path / "glued-identifier-tracking"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    vocabulary = DocumentVocabulary.from_document_text(
        "trained on the ImageNet-1k and ImageNet-21k datasets; "
        "the model weights are not publicly available"
    )
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        document_vocabulary=vocabulary,
    )

    assert error is None, metrics


def _style_leak_record():
    return {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": (
                            "The model improves accuracy on the benchmark in 2011."
                        ),
                        "input": "The model improves accuracy on the benchmark in 2011.",
                        "output": "该模型在 2011 年提高了基准上的准确率。",
                        "placeholders": [],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }


def test_final_pdf_literal_style_tag_is_a_defect(tmp_path):
    # Defence in depth: engine style apparatus typeset literally
    # into the rendered PDF (CLIP gen-0423, four pages) must fail
    # inspection even if some future path delivers it, instead of
    # shipping as visible markup.
    work_dir = tmp_path / "style-leak"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(_style_leak_record()), encoding="utf-8"
    )
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={
            "monolingual": ["该模型在 2011 年提高了基准上的准确率。 <style id='7'>2011</style>"]
        },
        source_pages=["The model improves accuracy on the benchmark in 2011."],
    )

    assert error == "OUTPUT_INVALID"
    assert metrics["style_tag_leak_pages"] == [1]


def test_final_pdf_literal_style_tag_in_source_is_not_a_leak(tmp_path):
    # A paper that itself prints the literal tag (an HTML/CSS code
    # listing) keeps it legitimately: the gate counts output
    # occurrences beyond the source page's own.
    work_dir = tmp_path / "style-literal-source"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(_style_leak_record()), encoding="utf-8"
    )
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={
            "monolingual": ["该模型在 2011 年提高了基准上的准确率。 <style id='7'>2011</style>"]
        },
        source_pages=[
            "Listing: <style id='7'>2011</style> The model improves "
            "accuracy on the benchmark in 2011."
        ],
    )

    assert error is None


def test_retained_reference_glued_identifier_same_serialization_gate(tmp_path):
    # DDPM gen-0845: the retained [7] entry returned byte-identical
    # to its engine input, extraction glue and all
    # ("arXivpreprintarXiv:1904.10509" in one style run), yet the
    # coverage gate failed it: unchanged compared the return only
    # against pdf_unicode (spaced), so an integrity check ran, and
    # that check read the vocabulary-restored source (spaced)
    # against the raw-form output, manufacturing a missing
    # arXiv:1904.10509 / unexpected glued pair. The row exists in
    # two serializations -- raw engine input (retained and
    # hyphen-rejoined returns) and restored form (model-touched
    # rows) -- and integrity is exact preservation against either.
    # Tampering matches neither and still fails.
    pdf_unicode = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya Sutskever. "
        "Generating long sequences with sparse transformers. "
        "arXiv preprint arXiv:1904.10509, 2019."
    )
    engine_input = (
        "{v1}Rewon Child, Scott Gray, Alec Radford, and Ilya Sutskever. "
        "Generating long sequences with sparse trans- formers. "
        "<style id='2'>arXivpreprintarXiv:1904.10509</style>,2019."
    )
    rejoined = engine_input.replace("trans- formers", "transformers")
    cases = [
        ("byte-copy", engine_input, None),
        ("hyphen-rejoined-glue-kept", rejoined, None),
        (
            "spaced-output",
            rejoined.replace(
                "arXivpreprintarXiv:1904.10509",
                "arXiv preprint arXiv:1904.10509",
            ),
            None,
        ),
        (
            "tampered-digit",
            engine_input.replace("1904.10509", "1904.10510"),
            "TRANSLATION_COVERAGE_FAILED",
        ),
        (
            "dropped-identifier",
            engine_input.replace(
                "<style id='2'>arXivpreprintarXiv:1904.10509</style>,", ""
            ),
            "TRANSLATION_COVERAGE_FAILED",
        ),
        (
            "invented-identifier",
            engine_input.replace(",2019.", ", 2019. arXiv:2001.00001."),
            "TRANSLATION_COVERAGE_FAILED",
        ),
    ]
    vocabulary = DocumentVocabulary.from_document_text(
        "Generating long sequences with sparse transformers. "
        "arXiv preprint arXiv:1904.10509, 2019. References"
    )
    for name, output, expected_error in cases:
        paragraph = {
            "pdf_unicode": pdf_unicode,
            "input": engine_input,
            "output": output,
            "placeholders": [
                {"type": "formula", "id": 1, "placeholder": "{v1}",
                 "formula_chars": "[7]"},
                {"type": "rich_text", "id": 2},
            ],
            "llm_translate_trackers": [],
        }
        record = {
            "cross_page": [
                {"paragraph": [dict(paragraph, multi_paragraph_id=9,
                                    multi_paragraph_index=0)]}
            ],
            "page": [
                {"paragraph": [
                    {"pdf_unicode": "References", "input": "References",
                     "output": "参考文献", "placeholders": [],
                     "llm_translate_trackers": []},
                    paragraph,
                ]}
            ],
        }
        work_dir = tmp_path / name
        work_dir.mkdir()
        (work_dir / "translate_tracking.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=1,
            document_vocabulary=vocabulary,
        )
        assert error == expected_error, name


def test_rule_collision_pages_flags_rule_through_text_only():
    # A retained algorithm-box rule crossing a reflowed body line
    # (DDPM p4) is invisible to text checks; the geometry check
    # flags the page. Rules resting under a heading or just under
    # table-cell text, and fraction-length bars, do not flag.
    import pymupdf

    document = pymupdf.open()
    struck = document.new_page(width=612, height=792)
    struck.draw_line(pymupdf.Point(108, 178), pymupdf.Point(504, 178))
    for x, text in ((108, "方程表明"), (200, "必须在给定"), (320, "的情况下预测")):
        struck.insert_text((x, 184), text, fontsize=10, fontname="china-s")
    clean = document.new_page(width=612, height=792)
    clean.draw_line(pymupdf.Point(108, 84.4), pymupdf.Point(504, 84.4))
    clean.insert_text((108, 93.6), "Algorithm 1 Training", fontsize=10)
    clean.draw_line(pymupdf.Point(108, 97.96), pymupdf.Point(504, 97.96))
    clean.insert_text((108, 108), "1: repeat the update step", fontsize=9)
    # A short bar through text is a fraction bar, not a box rule.
    clean.draw_line(pymupdf.Point(108, 130), pymupdf.Point(140, 130))
    clean.insert_text((108, 138), "numerator over denominator", fontsize=10)
    assert rule_collision_pages(document) == [1]
