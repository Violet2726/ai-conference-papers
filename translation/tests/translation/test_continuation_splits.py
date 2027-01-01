import json
import re
from collections import Counter

import pytest

from scisvc.errors import ServiceError
from scisvc.text_shape import MARKER_PATTERN
from scisvc.translation.continuations import (
    _atomic_value_spans,
    _is_continuation_slice,
    _literal_seams,
    _split_continuation_translation,
    _strip_foreign_style_tags,
)
from tests.translation.support import _batch_prompt, _translator_with_completion


def test_continuation_slice_shape():
    merging = [
        ("We obtain an additional gain on", "ABC-2 compared with previous systems."),
        ("The results were measured with", "<style id='1'>ResNet50</style> using the same split."),
        ("The noise is applied to the features during", "training to prevent over-fitting."),
        ("The bound holds for every", "function in the hypothesis class."),
        ("We evaluate on a large", "dataset of held-out reviews."),
        ("The estimator of Smith et al.", "show that the bound is tight."),
        ("The accuracy reaches", "95% on the held-out set."),
        ("The loss decreases as the rate", ", and the gradient vanishes."),
        # A decimal cut in two by the layout: the full stop is the
        # decimal point, and the next slice opens with the hidden
        # fraction digit and a comma, or the digit itself.
        (
            "{v1}We used values of 2.8, 3.",
            "{v1}, {v2} and {v3} for the remaining devices in the study.",
        ),
        (
            "We used values of 2.8, 3.",
            "7, and the remaining values follow the same pattern here.",
        ),
        # The literal Attention slice: decimal points inside the
        # opening quantities are not sentence punctuation.
        (
            "{v1}We used values of 2.8, 3.",
            "7, 6.0 and 9.5 TFLOPS for K80, K40, M40 and P100",
        ),
    ]
    for previous, source in merging:
        assert _is_continuation_slice(previous, "plain text", source), (previous, source)
    not_merging = [
        ("This is the last experiment.", "ABC-2 improves the score."),
        ("We evaluate several systems", "GPU usage and latency"),
        ("The networks were evaluated on", "ABC-2 Results and Discussion"),
        ("We evaluate three models on", "Fig. 4 shows the scores."),
        # Ordinary neighbours: a finished sentence, or a new one.
        ("The model converged.", "training then stops for every run."),
        ("The noise is applied during", "Training prevents over-fitting."),
        ("The noise is applied during", "Results and Discussion"),
        # The preceding slice is not translatable prose.
        ("Google Brain", "researchers show that the bound holds."),
        # A slice opening with a citation is not merged on shape
        # alone; it keeps the preceding-context fallback.
        ("As suggested in", "(Wang & Manning, 2013), dropout noise helps."),
    ]
    for previous, source in not_merging:
        assert not _is_continuation_slice(previous, "plain text", source), (previous, source)


def test_continuation_split_keeps_values_and_words_atomic():
    translated = "正如(Wang & Manning, 2013)所建议，50%噪声可在训练期间施加于特征。"
    spans = _atomic_value_spans(translated, {"m1": "(Wang & Manning, 2013)", "m2": "50%"})
    # The weighted target falls inside the citation; the cut must
    # move out of it rather than split the protected value.
    parts = _split_continuation_translation(translated, [1, 3], spans)
    assert "".join(parts) == translated
    assert all(part.strip() for part in parts)
    assert "(Wang & Manning, 2013)" in parts[0] or "(Wang & Manning, 2013)" in parts[1]
    assert "50%" in parts[0] or "50%" in parts[1]

    wordy = "在训练期间施加dropout噪声以防止过拟合。"
    parts = _split_continuation_translation(wordy, [1, 1], [])
    assert "".join(parts) == wordy
    assert "dropout" in parts[0] or "dropout" in parts[1]

    numeric = "比例为50%时噪声生效于训练。"
    parts = _split_continuation_translation(numeric, [1, 2], [])
    assert "".join(parts) == numeric
    assert "50%" in parts[0] or "50%" in parts[1]

    styled = "该界在<style id='0'>所有训练运行</style>中均成立且保持紧致。"
    parts = _split_continuation_translation(styled, [1, 1], _atomic_value_spans(styled, {}))
    assert "".join(parts) == styled
    assert "<style id='0'>所有训练运行</style>" in parts[0] or (
        "<style id='0'>所有训练运行</style>" in parts[1]
    )


def test_protected_reference_survives_spacing_between_styled_runs():
    first = "<style id='1'>推导见 Sec</style><style id='3'>4.2</style>"
    second = " <style id='5'>。下文讨论该方法的局限性。</style>"
    marker = "Sec</style><style id='3'>4.2</style><style id='5'>"
    text = first + second
    parts = _split_continuation_translation(text, [1, 2], _atomic_value_spans(text, {"m": marker}))
    assert parts[0].rstrip() == first
    assert "".join(parts) == text


def test_continuation_split_keeps_placeholders_with_their_slice():
    # Adam gen-0100 Theorem 4.1: both slices carry engine
    # placeholders under colliding paragraph-local names ({v1},
    # {v2} in each). The proportional cut handed the second
    # slice's {v1}/{v2}/{v3} to the first slice, where BabelDOC
    # resolved them against the first paragraph's glyph clusters:
    # the bound duplicated and the second slice's own bound
    # vanished. A placeholder is an identity owned by one
    # paragraph, not a movable value, so the cut must leave each
    # slice holding exactly its own placeholders.

    translated = (
        "且生成的任意{v1}之间的距离有界，{v2}，{v1}对于任意{v2},{v3}，"
        "并且{v4},{v5}满足{v8}{v9}。令{v10}成立。"
    )
    counts = [
        Counter({"{v1}": 1, "{v2}": 1}),
        Counter(
            {
                "{v1}": 1,
                "{v2}": 1,
                "{v3}": 1,
                "{v4}": 1,
                "{v5}": 1,
                "{v8}": 1,
                "{v9}": 1,
                "{v10}": 1,
            }
        ),
    ]
    # Weights mirror the theorem slices: the first slice is
    # prose-heavy, so the unconstrained target falls well inside
    # the second slice's placeholders.
    parts = _split_continuation_translation(translated, [57, 33], [], counts)
    assert "".join(parts) == translated
    for part, expected in zip(parts, counts, strict=True):
        assert Counter(re.findall(r"\{[vf]\d+\}", part)) == expected

    # When protection welded both slices' placeholders into one
    # marker value across the seam ("{v2}, {v1}" in the theorem
    # pair), no cut can honour ownership: the pair fails and
    # BabelDOC's per-row fallback translates each slice on its
    # own instead of rendering duplicated glyph clusters.
    welded = "且任意{v1}之间的距离有界，{v2}, {v1}对于任意{v2},{v3}成立。"
    with pytest.raises(ServiceError):
        _split_continuation_translation(
            welded,
            [57, 33],
            _atomic_value_spans(welded, {"m": "{v2}, {v1}"}),
            [counts[0], Counter({"{v1}": 1, "{v2}": 1, "{v3}": 1})],
        )


def test_continuation_pair_with_placeholders_keeps_ownership(monkeypatch):
    # The same theorem shape end to end through the batch router:
    # one merged request, and each returned row holds exactly the
    # placeholders its own input carried.

    first = (
        "and the distance between any two iterates {v1}generated by the "
        "method over the whole run is bounded by {v2} and"
    )
    second = "the same bound {v1}holds for any {v2}in the set."
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(messages)
        markers = MARKER_PATTERN.findall(messages[-1]["content"])
        assert len(markers) == 4
        return (
            f"且该方法生成的任意{markers[0]}之间的距离有界，{markers[1]}，"
            f"并且同一界{markers[2]}对于任意{markers[3]}均成立。"
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt(
                [
                    {"id": 0, "input": first, "layout_label": "plain text"},
                    {"id": 1, "input": second, "layout_label": "plain text"},
                ]
            ),
            {"request_json_mode": True},
        )
    )

    assert len(requests) == 1
    for source, row in zip([first, second], result, strict=True):
        assert Counter(re.findall(r"\{[vf]\d+\}", row["output"])) == Counter(
            re.findall(r"\{[vf]\d+\}", source)
        )


def test_footnote_slices_merge_across_decimal_seam(monkeypatch):
    # Attention p.8 footnote arrived as three slices, the layout
    # cutting the decimal 3.7 between the first two: a fallback
    # line ending "values of 2.8, 3.", an abandon slice opening
    # "7, 6.0 and 9.5 TFLOPS for ...", and a ", respectively."
    # tail in the next batch. Per-slice classification reads the
    # tail as layout residue and the seam shape read the decimal
    # points as sentence punctuation, so pair merging never took
    # them and each fragment reached the model alone. The group
    # merges on seam shape plus the joined reading, in one
    # request, and each slice keeps its own placeholders.

    slices = [
        ("{v1}We used values of 2.8, 3.", "fallback_line"),
        ("7, 6.0 and 9.5 TFLOPS for K80, K40, M40 and P100", "abandon"),
        (", respectively.", "fallback_line"),
    ]
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(messages)
        user = messages[-1]["content"]
        markers = MARKER_PATTERN.findall(user)
        # The rejoined decimal is one protected value: footnote
        # marker, 2.8, 3.7, 6.0, 9.5, TFLOPS, and four device
        # names. A spaced seam ("3. 7") would protect 3 and 7 as
        # two values and hand the model a broken number.
        assert len(markers) == 10
        return "我们使用的数值分别为" + "、".join(markers) + "，分别如此。"

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt(
                [
                    {"id": index, "input": source, "layout_label": label}
                    for index, (source, label) in enumerate(slices)
                ]
            ),
            {"request_json_mode": True},
        )
    )

    assert len(requests) == 1
    user = requests[0][-1]["content"]
    assert "We used values of" in user and "respectively" in user
    for (source, _label), row in zip(slices, result, strict=True):
        assert Counter(re.findall(r"\{[vf]\d+\}", row["output"])) == Counter(
            re.findall(r"\{[vf]\d+\}", source)
        )
        assert row["output"].strip()


def test_continuation_split_strips_foreign_style_tags(monkeypatch):
    # CLIP gen-0423: the merged translation's style pairs are layout
    # apparatus owned by the slice whose input carried that id. The
    # proportional cut can hand a pair to the sibling slice; when
    # that slice has no placeholders of its own, BabelDOC typesets
    # the tag literally ("<style id='7'>2011</style>" printed on the
    # page). A foreign pair carries no glyph run in the receiving
    # paragraph, so the split strips the tags and keeps the inner
    # text, which is validated translation content.
    first = (
        "The method was evaluated on the benchmark <style id='1'>in</style> "
        "<style id='3'>2011</style> and the results were reported for the"
    )
    second = "following datasets with consistent gains across every split of the corpus."
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(messages)
        markers = MARKER_PATTERN.findall(messages[-1]["content"])
        assert len(markers) == 3
        return (
            "该方法在基准上进行了评估，报告的结果覆盖了语料的每一个划分，"
            "并且在所有划分上都取得了稳定一致的收益，结论在后续数据集中同样成立，"
            f"整体表现保持可靠{markers[0]}in{markers[1]} {markers[2]}。"
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt(
                [
                    {"id": 0, "input": first, "layout_label": "plain text"},
                    {"id": 1, "input": second, "layout_label": "plain text"},
                ]
            ),
            {"request_json_mode": True},
        )
    )

    assert len(requests) == 1
    parts = [row["output"] for row in result]
    # The style pairs landed in the second slice, which owns no
    # style ids: no tag survives there, but the inner text does.
    assert "<style" not in parts[1]
    assert "2011" in parts[1]
    assert all(part.strip() for part in parts)
    merged_plain = re.sub(r"</?style\b[^>]*>", "", "".join(parts))
    assert "2011" in merged_plain and "该方法在基准上进行了评估" in merged_plain


def test_strip_foreign_style_tags_keeps_own_and_inner_text():
    part = (
        "甲<style id='1'>乙</style>丙<style id='7'>丁<style id='3'>戊</style>己</style>庚</style>辛"
    )
    # Own pairs (1, 3) stay, the foreign pair (7) and the orphaned
    # closing tag go, every inner character survives.
    assert _strip_foreign_style_tags(part, {"1", "3"}) == (
        "甲<style id='1'>乙</style>丙丁<style id='3'>戊</style>己庚辛"
    )
    assert _strip_foreign_style_tags(part, set()) == "甲乙丙丁戊己庚辛"


def test_visible_length_controls_page_split_after_a_densely_styled_citation():
    prefix = "".join(f"<style id='{i}'>字</style>" for i in range(12))
    remaining = "<style id='15'>" + "研究观察" * 18 + "</style>"
    suffix = "结论" * 16
    full = prefix + remaining + suffix
    first, second = _split_continuation_translation(
        full, [3, 1], _atomic_value_spans(full, {}), [Counter(), Counter()]
    )
    assert remaining in first
    assert "研究观察" not in second
    assert first + second == full


def test_layout_cut_prefers_complete_glossary_terms_without_blocking_a_required_cut():
    from scisvc.translation.continuations import _weighted_cut
    from scisvc.translation.fragments import _term_interiors

    text = "分析多模态检索策略"
    inside = _term_interiors(text, [{"src": "multimodal", "tgt": "多模态"}])
    assert _weighted_cut(text, 3, 1, 6, [], term_interiors=inside) == 2
    assert _weighted_cut(text, 3, 3, 3, [], term_interiors=inside) == 3


def test_page_break_prefers_a_clause_and_keeps_the_formula_with_its_punctuation():
    prefix = "对于样本（{v1}），"
    suffix = "计算误差。"
    text = prefix + suffix
    spans = _atomic_value_spans(text, {"x": "{v1}"})
    assert _split_continuation_translation(
        text, [9, 7], spans, [Counter({"{v1}": 1}), Counter()]
    ) == [prefix, suffix]
    sentence = "共进行五次测试，所得均值如下。"
    assert _split_continuation_translation(sentence, [2, 3], []) == [
        "共进行五次测试，",
        "所得均值如下。",
    ]


def test_rendered_citation_keeps_its_brackets_across_columns():
    citation = "(<style id='2'>Smith\xa0et\xa0al.</style>, <style id='3'>2021</style>)"
    text = f"此前的多项工作已研究这一问题{citation}。后续研究的主要结论是{{v2}}。"
    values = {"m1": "(Smith et al., 2021)", "m2": "{v2}"}
    spans = _atomic_value_spans(text, values)
    start = text.index("(")
    assert (start, start + len(citation)) in spans
    parts = _split_continuation_translation(text, [2, 1], spans, [Counter(), Counter({"{v2}": 1})])
    assert "".join(parts) == text
    assert citation in parts[0]
    assert "{v2}" in parts[1]


def test_reference_number_stays_with_its_label_at_a_folded_style_boundary():
    rows = [
        {"input": "<style id='9'>In the original experi-</style>"},
        {"input": "<style id='1'>ment we refer to Table </style><style id='3'>6</style>"},
    ]
    text = (
        "<style id='9'>这次实验提高了准确率。具体而言，如表 </style>"
        "<style id='3'>6</style> 所示，结果超过基线。"
    )
    parts = _split_continuation_translation(
        text, [12, 14], _atomic_value_spans(text, {}), rows=rows
    )
    assert parts[0].endswith("。</style>")
    assert parts[1].startswith("<style id='1'>具体而言，如表 </style><style id='3'>6")


def test_plain_to_styled_continuation_does_not_split_a_word():
    rows = [
        {"input": "We update the mag-"},
        {"input": "<style id='1'>nitude and direction together. More text follows.</style>"},
    ]
    text = "我们调整模 <style id='1'>长和方向这两个分量。下一段继续讨论它们的意义和影响。</style>"
    a, b = _split_continuation_translation(text, [14, 18], _atomic_value_spans(text, {}), rows=rows)
    assert "模长" in a and "<style" not in a
    assert b.startswith("<style id='1'>") and b.endswith("</style>")


def test_colored_body_ending_in_plain_prose_keeps_values_on_the_printed_page():
    rows = [
        {
            "input": "We find {v7}<style id='6'>% faster convergence over the baseline, "
            "a difference of 17–23% across benchmarks. The underlying data are</style>"
        },
        {"input": "extremely diverse."},
    ]
    text = (
        "收敛速度提高了{v7}<style id='6'>%，在各项基准测试中相差 17–23%。"
        "各个数据集覆盖了不同的实验条件，因此底层数据的多样性极强。</style>"
    )
    values = {"m": "{v7}", "n": "17–23%"}
    a, b = _split_continuation_translation(
        text,
        [130, 18],
        _atomic_value_spans(text, values),
        [Counter({"{v7}": 1}), Counter()],
        rows=rows,
    )
    assert "{v7}<style id='6'>%" in a and "17–23%" in a
    assert a.endswith("</style>") and "<" not in b and 3 < len(b) < 14
    assert a.removesuffix("</style>") + b == text.removesuffix("</style>")


def test_folded_body_style_returns_to_both_columns_without_moving_math():
    rows = [
        {"input": "<style id='5'>One boundary crosses a hyphe-</style>"},
        {"input": "<style id='1'>nated word in another column</style>{v3}"},
    ]
    text = (
        "<style id='5'>这一段正文在两栏之间跨过了一个连字符。"
        "接下来通过数学式讨论参数的选取。</style>{v3}"
    )
    parts = _split_continuation_translation(
        text,
        [1, 1],
        _atomic_value_spans(text, {"m": "{v3}"}),
        [Counter(), Counter({"{v3}": 1})],
        rows=rows,
    )
    assert parts[0].endswith("。</style>")
    assert parts[1].startswith("<style id='1'>")
    assert parts[1].endswith("</style>{v3}")

    def strip(s):
        return re.sub(r"<[^<>]+>", "", s)

    assert strip("".join(parts)) == strip(text)


def test_joined_rows_do_not_delegate_fixed_outer_formatting_to_the_model(monkeypatch):
    from scisvc.translation.fragments import translate_continuation

    rows = [
        {"id": 3, "input": "<style id='1'>The baseline uses the output of</style>"},
        {"id": 8, "input": "<style id='9'>the original model to predict future values.</style>"},
    ]
    calls = []

    def complete(messages, **kwargs):
        calls.append(kwargs["request_kind"])
        text = messages[-1]["content"].split("Now translate the following text:")[-1].strip()
        assert text.startswith("The baseline uses") and text.endswith("future values.")
        edge = re.findall(r"\[\[V\d+\]\]", text)
        assert edge == ["[[V2]]", "[[V3]]"]
        return "基线使用" + "".join(edge) + "原始模型的输出来预测未来值。"

    actual = translate_continuation(_translator_with_completion(monkeypatch, complete), rows)
    assert calls == ["paragraph_continuation"]
    assert actual == {
        3: "<style id='1'>基线使用</style> ",
        8: "<style id='9'>原始模型的输出来预测未来值。</style>",
    }


def test_dropped_font_seam_preserves_the_joint_draft_and_all_names(monkeypatch):
    from scisvc.translation.fragments import translate_continuation

    rows = [
        {
            "id": 17,
            "input": (
                "<style id='2'>We compare QA with QA-NET. We use the results of QA "
                "to select useful examples for</style>"
            ),
        },
        {"id": 32, "input": "learning better representations in the next phase."},
    ]
    draft = (
        "我们将 QA 与 QA-NET 进行比较。"
        "我们利用 QA 的结果选择有用的示例，以便在下一阶段学习更好的表示。"
    )
    calls = []

    def complete(messages, **kwargs):
        calls.append(kwargs["request_kind"])
        return "[[V1]]" + draft

    result = translate_continuation(_translator_with_completion(monkeypatch, complete), rows)
    assert calls == ["paragraph_continuation"]
    assert result[17].startswith("<style id='2'>") and result[17].endswith("</style>")
    assert result[32].endswith("更好的表示。") and "<" not in result[32]
    assert re.sub(r"<[^<>]+>", "", "".join(result.values())) == draft


def test_font_seam_requires_one_owner_and_exactly_one_missing_pure_close():
    from scisvc.translation.continuations import close_layout_seam

    first = {"input": "<style id='3'>The method learns</style>"}
    last = {"input": "the distance."}
    markers = {"[[V1]]": "<style id='3'>", "[[V2]]": "</style>"}
    draft = "[[V1]]该方法学习距离。"
    assert close_layout_seam([first, last], draft, markers) == draft + "[[V2]]"
    for rows in (
        [first],
        [first, last, last],
        [first, {"input": "<style id='3'>the distance.</style>"}],
        [first, {"input": "the distance {v1}."}],
        [last, first],
    ):
        assert close_layout_seam(rows, draft, markers) == draft
    for bad in (draft + "[[V2]]", draft + "[[V1]]", draft + "</style>", "该方法学习距离。"):
        assert close_layout_seam([first, last], bad, markers) == bad
    mixed = {**markers, "[[V2]]": "10</style>"}
    assert close_layout_seam([first, last], draft, mixed) == draft


def test_closing_stop_is_not_stranded_at_the_top_of_the_next_column():
    from scisvc.translation.continuations import layout_slices

    first = {"input": "as shown in {v1}<style id='7'>. Although </style>"}
    second = {"input": "the next sentence continues here."}
    parts = ["如图{v1}", "<style id='7'>。尽管</style>条件不同，结果一致。"]
    assert layout_slices(parts, [first, second]) == ["如图{v1}。", "尽管条件不同，结果一致。"]
    # A style owned by the receiving block stays atomic. Neither a decimal
    # point nor punctuation belonging to a code literal should move.
    assert layout_slices(parts, [first, first]) == parts
    assert layout_slices(["值为{v1}", ".25"], [first, second]) == ["值为{v1}", ".25"]


def test_a_page_anchor_at_the_start_of_a_continuation_keeps_its_description():
    rows = [{"input": "The shared layers are shown"}, {"input": "in Figure 17 (c) in detail."}]
    text = "共享层如图 17 (c) 所示。"
    result = _split_continuation_translation(text, [10, 4], [], rows=rows)
    assert result == ["共享层", "如图 17 (c) 所示。"]
    # A visual target never overrides an engine placeholder's page.
    forced = text.replace("所示", "{v2}所示")
    result = _split_continuation_translation(
        forced, [10, 4], [], [Counter({"{v2}": 1}), Counter()], rows=rows
    )
    assert "{v2}" in result[0] and "".join(result) == forced


def test_a_cross_page_author_list_can_break_only_between_works():
    citation = "Baker et al. (2021); Young et al. (2022); Miller et al. (2023)"
    rows = [
        {"input": "As pointed out in Baker et al. (2021); Young et al. (2022); Miller"},
        {"input": "et al. (2023). Other authors also agree."},
    ]
    text = "文献 " + citation.replace(" ", "\xa0") + "。其他作者也赞同。"
    parts = _split_continuation_translation(
        text, [4, 1], _atomic_value_spans(text, {"x": citation}), rows=rows
    )
    assert parts[0].rstrip().endswith("(2022);") and parts[1].lstrip().startswith("Miller")
    assert "".join(parts) == text


def test_nearby_reference_stays_on_its_own_page_without_truncating_the_combined_reading():
    from scisvc.translation.continuations import _citation_cut, _visible_widths

    citation = "(Li et al., 2020; Smith, 2021)"
    first = "Several related prior works"
    second = "describe a similar approach " + citation + " in detail."
    text = "已有多篇研究描述了相似的方法 " + citation + "，下文将详细介绍。"
    rows = [{"input": first}, {"input": second}]
    cut = text.index("，")
    assert _citation_cut(rows, 0, text, cut, _visible_widths(text)) == text.index(citation)
    repeated = text + citation
    assert _citation_cut(rows, 0, repeated, cut, _visible_widths(repeated)) == cut
    rows[0]["input"] += citation
    assert _citation_cut(rows, 0, text, cut, _visible_widths(text)) == cut


def test_punctuation_crosses_a_seam_but_the_original_font_runs_do_not():
    from scisvc.translation.continuations import layout_slices

    a = "<style id='5'>we report changes</style>"
    b = "<style id='1'>in scale. Results follow.</style>"
    parts = ["<style id='5'>我们报告尺度的变化</style> ", "<style id='1'>。下文给出结果。</style>"]
    assert layout_slices(parts, [{"input": a}, {"input": b}]) == [
        "<style id='5'>我们报告尺度的变化。</style>",
        "<style id='1'>下文给出结果。</style>",
    ]


@pytest.mark.parametrize("swap", [True, False])
def test_bound_cannot_trade_places_with_an_event_even_if_local_indices_match(monkeypatch, swap):
    from scisvc.translation.fragments import translate_continuation

    rows = [
        dict(
            id=6,
            input="With probability at least {v1} the following",
            formula_placeholders_hint="{'{v1}':'1−δ'}",
        ),
        dict(
            id=8,
            input="inequality holds for {v1} over the training set.",
            formula_placeholders_hint="{'{v1}':'f(x)'}",
        ),
    ]

    def completion(messages, **kwargs):
        assert "1−δ" in messages[-1]["content"] and "f(x)" in messages[-1]["content"]
        assert "1−δ" not in messages[0]["content"]
        a, b = list(dict.fromkeys(MARKER_PATTERN.findall(messages[-1]["content"])))
        if swap:
            a, b = b, a
        return f"以至少为{a}的概率，下列不等式对训练集上的{b}成立。"

    session = _translator_with_completion(monkeypatch, completion)
    if swap:
        with pytest.raises(ServiceError, match="ownership"):
            translate_continuation(session, rows)
    else:
        result = translate_continuation(session, rows)
        assert all(row.count("{v1}") == 1 for row in result.values())
        assert "".join(result.values()) == "以至少为{v1}的概率，下列不等式对训练集上的{v1}成立。"


def test_a_wrapped_equation_uses_context_without_joining_its_two_physical_runs(monkeypatch):
    from scisvc.translation.routing import plan_batch

    rows = [
        dict(
            id=0,
            input="We construct a calibration set of independent samples {v1}",
            layout_label="plain text",
            formula_placeholders_hint="{'{v1}':'D ='}",
        ),
        dict(
            id=1,
            input="{v1}, where each observation is measured twice.",
            layout_label="plain text",
            formula_placeholders_hint="{'{v1}':'{X_i}'}",
        ),
    ]
    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail())
    plan = plan_batch(session, rows)
    assert plan.continuation_groups == []
    assert [row["id"] for row in plan.model_rows] == [0, 1]
    assert list(plan.model_rows[0]["notation"].values()) == ["D ="]
    assert list(plan.model_rows[1]["notation"].values()) == ["{X_i}"]


def test_one_verified_sentence_repair_preserves_the_rest_of_a_cross_column_paragraph(monkeypatch):
    from scisvc.translation.fragments import translate_continuation

    rows = [
        dict(
            id=13,
            input="We compare the responses of {v1} and {v2} at",
            formula_placeholders_hint="{'{v1}':'p', '{v2}':'q'}",
        ),
        dict(
            id=3,
            input="iteration {v1}. This difference is significant over all runs.",
            formula_placeholders_hint="{'{v1}':'s'}",
        ),
    ]
    calls = []

    def completion(messages, **kwargs):
        calls.append(kwargs["request_kind"])
        if len(calls) == 1:
            return (
                "我们在第 [[V3]] 次迭代比较 [[V1]] 和 [[V2]] 的响应。该差异在所有运行中都很显著。"
            )
        record = json.loads(messages[-1]["content"])
        assert "significant" not in record["source"] and "该差异" not in record["draft"]
        assert record["notation"] == {"V1": "p", "V2": "q", "V3": "s"}
        return "我们比较 [[V1]] 和 [[V2]] 在第 [[V3]] 次迭代时的响应。"

    session = _translator_with_completion(monkeypatch, completion)
    result = translate_continuation(session, rows)
    assert calls == ["paragraph_continuation", "paragraph_sentence_repair"]
    assert result[13].count("{v1}") == 1 and result[13].count("{v2}") == 1
    assert result[3].count("{v1}") == 1
    assert (
        "".join((result[13] + result[3]).split())
        == "我们比较{v1}和{v2}在第{v1}次迭代时的响应。该差异在所有运行中都很显著。"
    )


def test_ambiguous_or_damaged_repair_cannot_replace_the_original_merged_draft(monkeypatch):
    from scisvc.translation.fragments import _fit_sentence

    first = "The two models [[V1]] and [[V2]] are related."
    source = first + " They can also be tested on [[V3]]."
    markers = {"[[V1]]": "{v1}", "[[V2]]": "{v2}", "[[V3]]": "{v3}"}
    owners = {"{v1}": (5, "{v1}"), "{v2}": (4, "{v1}"), "{v3}": (4, "{v2}")}
    calls = []

    def bad(messages, **kwargs):
        calls.append(kwargs["request_kind"])
        return "两者相关 [[V1]]。"

    session = _translator_with_completion(monkeypatch, bad)
    for draft in (
        "[[V1]]与[[V2]]相关。还可用[[V3]]测试。",
        "[[V3]]与[[V1]]相关。还可用[[V2]]测试。",
        "[[V2]]与[[V1]]相关。还可用[[V3]]测试。",
    ):
        assert _fit_sentence(session, source, draft, markers, {}, owners) == draft
    assert calls == ["paragraph_sentence_repair"]


def test_a_line_broken_locator_retains_its_entire_styled_reference():
    rows = [
        {"input": "<style id='5'>We give the setup (Sec-</style>"},
        {
            "input": (
                "<style id='1'>tion </style><style id='3'>5.4</style>"
                "<style id='7'>) and the results.</style>"
            )
        },
    ]
    text = (
        "<style id='5'>这里给出设置（第 </style>"
        "<style id='3'>5.4</style><style id='7'> 节）以及实验结果。</style>"
    )
    parts = _split_continuation_translation(text, [7, 4], _atomic_value_spans(text, {}), rows=rows)
    assert parts[0] == "<style id='5'>这里给出设置</style>"
    assert parts[1].startswith("<style id='1'>（第 </style><style id='3'>5.4</style>")
    assert re.sub("<[^>]+>", "", "".join(parts)) == re.sub("<[^>]+>", "", text)

    # A literal can span the desirable seam. Never slice inside it.
    spans = _atomic_value_spans(text, {"x": "设置（第"})
    first, second = _split_continuation_translation(text, [7, 4], spans, rows=rows)
    assert "设置（第" in first or "设置（第" in second


def test_quoted_feature_sequence_can_return_to_its_exact_row_boundary():
    # Slots have unique ownership until the split completes. A number with a
    # unit belongs wholly to the second field, even if the target point falls
    # between its digits.
    rows = [
        {"input": "We serialize “{v1}BEGIN{v2}mass {v3}SEP{v4}"},
        {"input": "22,457 kg {v5}END{v6}”."},
    ]
    formulas = {f"{{v{i}}}": glyph for i, glyph in enumerate("<><><>", 1)}
    marker = "{v1} BEGIN {v2} mass {v3} SEP {v4} 22,457 kg {v5} END {v6}"
    source = " ".join(row["input"] for row in rows)
    target = f"我们序列化“{marker}”。"
    seams = _literal_seams(source, rows, formulas)
    assert seams == {"{v4}": " 22,457 kg {v5}"}
    inventory = [Counter(re.findall(r"\{v\d+\}", row["input"])) for row in rows]

    def split(text, value, edges):
        spans = _atomic_value_spans(text, {"m": value}, literal_seams=edges)
        return _split_continuation_translation(text, [4, 1], spans, inventory, rows=rows)

    left, right = split(target, marker, seams)
    assert left.endswith("{v4}") and right.startswith(" 22,457 kg {v5}")
    assert left + right == target
    with pytest.raises(ServiceError):
        split(target, marker, {})
    # Never split an indivisible formula, an altered field or a style run.
    assert not _literal_seams(source, rows, {**formulas, "{v4}": "a_i"})
    assert not _literal_seams(source.replace("“", ""), rows, formulas)
    for changed in (
        marker.replace("457", "458"),
        marker.replace("{v4}", "<style id='8'>{v4}").replace("{v5}", "{v5}</style>"),
        marker.replace("{v4}", "{v5}").replace("kg {v5}", "kg {v4}"),
    ):
        with pytest.raises(ServiceError):
            split(target.replace(marker, changed), changed, seams)


@pytest.mark.parametrize("stop", ["。", "？", "！”", "."])
@pytest.mark.parametrize("weights", [[100, 45], [145, 11]])
def test_final_stop_after_run_cannot_take_the_whole_continuation(stop, weights):
    rows = [
        {"input": "We obtain {v2}<style id='4'>% accuracy and our approach proves</style>"},
        {"input": "useful in practice."},
    ]
    text = (
        "达到{v2}<style id='4'>% 的准确率。我们的实验表明，这一方法在各种训练环境下"
        "均能提高性能，并在实践中得到验证</style>" + stop
    )
    left, right = _split_continuation_translation(
        text,
        weights,
        _atomic_value_spans(text, {"formula": "{v2}"}),
        [Counter({"{v2}": 1}), Counter()],
        rows=rows,
    )
    assert left.endswith("</style>") and left.startswith("达到{v2}")
    assert "<" not in right and right.endswith(stop) and re.search("[一-龥]{2}", right)
    assert left.removesuffix("</style>") + right == text.replace("</style>", "")
