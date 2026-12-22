import json

from scisvc.classification.decision import classify_row
from scisvc.inspection.annotations import _split_reference_blocks
from scisvc.inspection.english import _unchanged_english_run
from scisvc.inspection.tracking import inspect_translation_tracking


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
