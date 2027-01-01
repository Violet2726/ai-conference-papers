from scisvc.inspection.annotations import _has_retained_english_annotation
from scisvc.inspection.english import _unchanged_english_run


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
        "σ(ˆrθ(x, yl) −ˆrθ(x, yw))\n|\n{z\n}\nhigher weight when reward estimate is wrong\n"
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
        "pi_logratios\n= pi_yw_logps - pi_yl_logps\nref_logratios = ref_yw_logps - ref_yl_logps\n"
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


def test_only_accounted_inline_text_is_excluded_from_the_rendered_prose_scan():
    from collections import Counter

    from scisvc.inspection.english import _mask_verbatim

    original = ["We use the phrase small red\nobjects to measure the difference."]
    output = ["我们使用 small", "red\u00a0objects 衡量差异。"]
    evidence = Counter(["small red objects"])
    masked = _mask_verbatim(original, output, evidence)
    assert [s.strip() for s in masked] == ["我们使用", "衡量差异。"]
    assert [len(s) for s in masked] == list(map(len, output))
    for uncertain in (
        output + ["small red objects"],
        ["small red"],
        ["small red objects2"],
        ["smaller red objects"],
    ):
        assert _mask_verbatim(original, uncertain, evidence) == uncertain
    untranslated = "We use the phrase small red objects to measure the difference."
    assert _unchanged_english_run(original, [untranslated], verbatim=evidence)[0] > 0


def test_quoted_inputs_need_the_same_complete_printed_tokens_on_both_pages():
    from collections import Counter

    from scisvc.inspection.english import _mask_verbatim
    from scisvc.literals import serialized_input

    value = "<DOC> winter rain <KEY> precipitation <VALUE> 13,670 mm <END>"
    source = ["We encode “<DOC> winter rain <KEY> precipi-\n", "tation <VALUE> 13,670 mm <END>”."]
    rendered = "“< DOC > winter\xa0rain < KEY> precipitation <VALUE >13 ,670 mm<END> ”"
    split = rendered.index("rain")
    output = ["编码为" + rendered[:split], rendered[split:] + "。"]
    evidence = Counter([value])
    assert not serialized_input("<X1> label < X1 > input < X1> output")
    masked = _mask_verbatim(source, output, evidence)
    assert list(map(len, masked)) == list(map(len, output))
    assert [s.strip() for s in masked] == ["编码为", "。"]
    for changed in (
        rendered.replace("13", "31"),
        rendered.replace("13 ,670", "13670"),
        rendered.replace("DOC", "Doc"),
        rendered.replace("winter\xa0rain", "winterrain"),
        rendered.replace("winter\xa0rain", "rain winter"),
        rendered.replace("precipitation", "precipi tation"),
        rendered.replace("precipitation", "precipi- tation"),
        rendered.replace("KEY", "FIELD"),
        rendered.replace("<END>", ""),
        rendered[:-1],
        rendered[1:],
        rendered + rendered,
    ):
        assert _mask_verbatim(source, [changed], evidence) == [changed]
    assert _mask_verbatim([value], output, evidence) == output
    assert _mask_verbatim(source * 2, output, evidence) == output
    assert _mask_verbatim(source, output, Counter([value] * 2)) == output
    assert _mask_verbatim(source, output, Counter()) == output
    assert _mask_verbatim(source * 2, output * 2, Counter([value] * 2)) == masked * 2


def test_quoted_input_does_not_exempt_surrounding_prose_or_unquoted_copies():
    from collections import Counter

    from scisvc.inspection.english import _mask_verbatim

    value = "[FIELD] surface density | area [UNIT] 16 | square miles [END]"
    sentence = "We obtain the following results from the first three rows."
    source = [f'{sentence} "{value}"']
    output = [f"{sentence} “{value.replace('[', '[ ')}” {value}"]
    masked = _mask_verbatim(source, output, Counter([value]))
    assert masked[0].strip().split() == (sentence + " " + value).split()
    assert _unchanged_english_run(source, output, verbatim=Counter([value]))[0] > 0


def test_a_script_name_needs_the_same_printed_attachment_in_each_output():
    from collections import Counter

    from scisvc.inspection.coverage import _scan_alignment
    from scisvc.inspection.pages import OutputPages, SourcePages

    text = "We use θnew to update the parameters in the next step."
    rendered = "我们使用 θnew 更新下一步的参数。"
    scripts = {1: Counter(["θnew"])}
    source = SourcePages(
        texts=[text],
        blocks=[[text]],
        geometry=[[(text, 0, 0, 100, 30)]],
        references=[set()],
        script_names=scripts,
    )
    output = OutputPages(
        texts=[rendered],
        blocks=[[rendered]],
        geometry=[[(rendered, 0, 0, 100, 30)]],
    )
    assert _scan_alignment(source, {"monolingual": output}, {})[0] == [1]
    output.script_names = scripts
    assert not _scan_alignment(source, {"monolingual": output}, {})[0]


def test_cited_dataset_names_require_the_same_identity_and_leave_prose_visible():
    from scisvc.inspection.english import _cited_identifiers

    names = [
        "Cardin",
        "GroundData",
        "Calibre",
        "SynthFace",
        "Atlas",
        "WestImages",
        "TargetSet",
        "Holder",
        "HillCrest",
        "Phantom",
        "Norstar",
        "Delft",
    ]
    listing = ", ".join(f"{name} [{i}]" for i, name in enumerate(names, 1))
    source = (
        "We use public datasets for our study, including "
        + listing
        + ". This comparison improves the quality of the predictions."
    )
    translated = "我们的研究使用以下公开数据集：" + listing + "。该对比改进了预测的质量。"
    assert _unchanged_english_run([source], [translated])[0] == 0
    assert _unchanged_english_run([source], [source])[0] > 0
    overlap = _cited_identifiers([source]) & _cited_identifiers(
        [translated.replace("GroundData [2]", "GroundData [16]")]
    )
    assert ("GroundData", "2") not in overlap
    assert ("TargetSet", "7") in overlap
    assert ("Cardin", "1") not in overlap


def test_only_matched_physical_indices_leave_the_prose_scan():
    from scisvc.inspection.pages import _prose_blocks

    blocks = [("At atbt at", 51, 15, 100, 30)]
    glyphs = [({"c": c, "origin": (55 + i * 4, 22)}, None) for i, c in enumerate("Atatbtat")]
    proven = {0: "At", 2: "at", 4: "bt"}
    assert _prose_blocks(blocks, glyphs, proven, 50)[0][0].strip() == "at"
    assert _prose_blocks(blocks, glyphs, {0: "ax"}, 50) == blocks
    assert _prose_blocks(blocks, glyphs, proven, 56) == blocks
    glyphs[2][0]["origin"] = (75, 42)
    assert _prose_blocks(blocks, glyphs, proven, 50)[0][0].split() == ["at", "at"]
