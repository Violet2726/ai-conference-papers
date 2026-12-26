import pytest

from scisvc.classification.annotations import inline_annotation_parts
from scisvc.classification.decision import classify_row
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality.residual import (
    _untranslated_english_fragments,
)


@pytest.mark.parametrize(
    ("source", "partial", "translated", "residual"),
    [
        (
            "Δp ← LLM k-shot predictions(x,j) // Call",
            "Δp ← LLM k-shot predictions(x,j) // Call",
            "Δp ← LLM k-shot predictions(x,j) // 调用",
            "call",
        ),
        (
            "max_confidence ← confidence // Keep track",
            "max_confidence ← confidence // Keep 跟踪",
            "max_confidence ← confidence // 跟踪",
            "keep",
        ),
        (
            "max_confidence ← confidence // Keep track",
            "max_confidence ← confidence // 保持 track",
            "max_confidence ← confidence // 持续跟踪",
            "track",
        ),
    ],
)
def test_inline_pseudocode_comment_residue_is_translated_without_changing_code(
    source, partial, translated, residual
):
    classification = classify_row(source, "fallback_line")

    assert classification.evidence == "short_fragment"
    assert classification.should_translate
    with pytest.raises(ServiceError):
        validate_paragraph(source, source, layout_label="fallback_line")
    assert _untranslated_english_fragments(source, partial) == [residual]
    with pytest.raises(ServiceError):
        validate_paragraph(source, partial, layout_label="fallback_line")
    validate_paragraph(source, translated, layout_label="fallback_line")


def test_translating_inline_comment_preserves_pseudocode_expression():
    source = "max_confidence ← confidence // Keep track"
    changed_expression = "max_confidence ← confidence + 1 // 跟踪"

    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, changed_expression, layout_label="fallback_line")
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_parenthetical_annotation_is_translated_without_changing_expression():
    # The assignment is notation and stays verbatim; the trailing
    # parenthetical is prose and must translate -- the same
    # ownership the // comment shape already had.
    source = "m0 ←0 (Initialize 1st moment vector)"
    classification = classify_row(source, "plain text")
    assert classification.evidence == "short_fragment"
    assert classification.should_translate
    validate_paragraph(
        source, "m0 ←0 (初始化第 1 阶矩向量)", layout_label="plain text", required=True
    )
    with pytest.raises(ServiceError):
        validate_paragraph(source, source, layout_label="plain text", required=True)
    with pytest.raises(ServiceError):
        validate_paragraph(
            source,
            "m0 ←1 (初始化第 1 阶矩向量)",
            layout_label="plain text",
            required=True,
        )


@pytest.mark.parametrize(
    "text",
    [
        "<style id='1'>We evaluate </style>{v1}<style id='3'> again (using two runs)</style>",
        "We found no reduction at n = 5 (see our protocol)",
        "All reported bits/dim are test averages (excluding the baseline)",
    ],
)
def test_a_value_inside_prose_does_not_turn_the_final_parenthesis_into_a_comment(text):
    assert inline_annotation_parts(text) is None
    assert classify_row(text, "plain text").should_translate


def test_styled_caption_parenthetical_is_prose_not_inline_annotation():
    # The ``id=`` inside a style tag is layout apparatus, not an
    # assignment: a styled caption ending in a prose parenthetical
    # (CLIP Table 4) translates whole, and no faithful rendering can
    # keep an English "expression" prefix byte-identical. Operator
    # evidence is judged on the plain surface; a styled true
    # annotation and a placeholder-only prefix still isolate.
    source = (
        "<style id='1'>Table 4. </style>Percent accuracy on Race, Gender, andAge "
        "classification of images in FairFace categories ‘Black,’ ‘Indian,’ "
        "‘East Asian,’ ‘Southeast Asian,’ ‘Middle Eastern,’ and ‘Latino’ "
        "(grouped to- gether as FairFace category ‘Non-White’)"
    )
    classification = classify_row(source, "table_footnote")
    assert classification.should_translate
    assert classification.evidence != "short_fragment"
    validate_paragraph(
        source,
        "<style id='1'>表 4。</style>FairFace 类别‘Black’、‘Indian’、‘East Asian’、"
        "‘Southeast Asian’、‘Middle Eastern’和‘Latino’中图像的种族、性别和年龄"
        "分类准确率百分比（合并为 FairFace 类别‘Non-White’）",
        layout_label="table_footnote",
        required=True,
    )
    styled_annotation = "<style id='1'>m0 ←0</style> (Initialize 1st moment vector)"
    assert classify_row(styled_annotation, "plain text").evidence == "short_fragment"
    validate_paragraph(
        styled_annotation,
        "<style id='1'>m0 ←0</style> (初始化第 1 阶矩向量)",
        layout_label="plain text",
        required=True,
    )
    with pytest.raises(ServiceError):
        validate_paragraph(
            styled_annotation,
            "<style id='1'>m0 ←1</style> (初始化第 1 阶矩向量)",
            layout_label="plain text",
            required=True,
        )
    placeholder_prefix = "α {v1} (learning rate schedule for training)"
    assert classify_row(placeholder_prefix, "plain text").evidence == "short_fragment"
