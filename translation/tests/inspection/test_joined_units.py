import json

from scisvc.inspection.rows import _restore_babeldoc_placeholders
from scisvc.inspection.tracking import inspect_translation_tracking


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


_CLIP_HEAD_INPUT = f"<style id='1'>LM RN50 </style>{_CLIP_HEAD_SOURCE[len('LM RN50 ') :]}"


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
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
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
                        "pdf_unicode": _GROUP22_HEAD_INPUT.replace("<style id='1'>", "").replace(
                            "</style>", ""
                        ),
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


def test_split_quoted_input_needs_both_rendered_halves_and_an_adjacent_unit():
    from scisvc.inspection.rows import SequencePart, split_sequence_values

    first = "{v1}TITLE{v2}Lake clear water {v3}COL{v4}area {v5}VAL{v6}"
    second = "42 sq mi {v1}END{v2}"
    rows = _clip_unit_record("", "")["cross_column"][0]["paragraph"]
    for row, piece, prefix, suffix in zip(
        rows, (first, second), ("Here is “", ""), ("", "”."), strict=True
    ):
        row["input"] = prefix + piece + suffix
        row["placeholders"] = [
            {"type": "formula", "placeholder": f"{{v{i}}}", "formula_chars": "<" if i % 2 else ">"}
            for i in range(1, 7 if not suffix else 3)
        ]
    rows[0]["output"] = "示例为“" + first.replace("TITLE", " TITLE ").replace(" ", "\xa0")
    rows[1]["output"] = " " + second + "”。"
    whole = "<TITLE>Lake clear water <COL>area <VAL> 42 sq mi <END>"
    assert split_sequence_values(rows, None) == {
        0: [SequencePart(first, whole)],
        1: [SequencePart(second, None)],
    }
    for change in (
        {"multi_paragraph_id": 32},
        {"multi_paragraph_index": 2},
        {"input": second},
        {"output": rows[1]["output"].replace("42", "43")},
        {"output": rows[1]["output"].replace("END", "ROW")},
        {"output": rows[1]["output"].replace("{v1}", "")},
    ):
        assert not split_sequence_values([rows[0], rows[1] | change], None)


def test_separate_measurements_rendered_as_a_range_need_review_even_in_formula_slots(tmp_path):
    row = {
        "pdf_unicode": "The measured delays of the two systems differ by ∼ 18 and ∼ 25 ms.",
        "input": "The measured delays of the two systems differ by {v2} and {v3} ms.",
        "output": "两个系统的实测延迟相差{v2}至{v3}毫秒。",
        "placeholders": [
            {"type": "formula", "placeholder": "{v2}", "formula_chars": "∼ 18"},
            {"type": "formula", "placeholder": "{v3}", "formula_chars": "∼ 25"},
        ],
    }

    def review_pages(**overrides):
        tracking = {"page": [{"paragraph": [row | overrides]}]}
        (tmp_path / "translate_tracking.json").write_text(json.dumps(tracking))
        stats, _, error = inspect_translation_tracking(tmp_path, required=True, expected_pages=1)
        assert error is None
        assert stats["verified_rows"] == stats["required_rows"] == 1
        return stats["claim_direction_pages"]

    assert review_pages() == [1]
    assert review_pages(output="两个系统的实测延迟分别相差{v2}和{v3}毫秒。") == []
    assert review_pages(
        multi_paragraph_id=7,
        multi_paragraph_index=0,
        input="The measured delays of two systems differ by{v2}and{v3}ms.",
    ) == [1]
    # A third slot from an adjacent fragment invalidates row ownership.
    assert (
        review_pages(
            output="两个系统的实测延迟相差{v2}至{v3}毫秒。{v4}",
            multi_paragraph_id=7,
            multi_paragraph_index=0,
        )
        == []
    )
