import pymupdf
import pytest

from scisvc.inspection.coverage import _translation_coverage_status
from scisvc.inspection.english import _unchanged_english_run
from scisvc.inspection.pages import _pdf_text_block_with_geometry, _unrotated_page_width


@pytest.mark.parametrize(
    ("parse_only", "possible_pages", "expected"),
    (
        (True, [], "not_run"),
        (False, [], "passed"),
        (False, [11, 13], "partial"),
    ),
)
def test_translation_coverage_status_reports_suspected_pages(parse_only, possible_pages, expected):
    assert _translation_coverage_status(parse_only, possible_pages) == expected


def test_correct_unanchored_two_source_three_output_layout_is_partial_not_failed():
    sources = [
        "The model improves graph prediction quality across several datasets.",
        "We optimize the network using stochastic gradient descent for stability.",
    ]
    outputs = [
        "\u6a21\u578b\u5728\u591a\u4e2a\u6570\u636e\u96c6\u4e0a\u63d0\u9ad8\u4e86\u56fe\u8868\u9884\u6d4b\u8d28\u91cf\u3002",
        "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af\u5ea6\u4e0b\u964d\u6765\u4f18\u5316\u7f51\u7edc\u5e76\u4fdd\u6301\u7a33\u5b9a\u3002",
        "\u8fd9\u662f\u4e00\u4e2a\u989d\u5916\u7684\u7ffb\u8bd1\u5e03\u5c40\u7247\u6bb5\u3002",
    ]
    status = {}

    assert _unchanged_english_run(sources, outputs, alignment_status=status) == (
        0,
        "",
        -1,
        -1,
    )
    assert status["alignment_unverified"]
    # Alignment alone is a checker limit, not partial content coverage.
    assert _translation_coverage_status(False, []) == "passed"


def test_geometry_anchors_reordered_blocks_and_bilingual_half_page_offset():
    source_long = (
        "We optimize parameters using stochastic gradient descent across diverse training datasets."
    )
    source_short = "The result is good."
    translated_long = (
        "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af\u5ea6\u4e0b\u964d\u4f18\u5316\u53c2\u6570\u3002"
    )
    short_residue = "\u7ed3\u679c is good\u3002"
    source_blocks = [
        _pdf_text_block_with_geometry((40, 20, 300, 55, source_long, 0, 0)),
        _pdf_text_block_with_geometry((40, 80, 220, 110, source_short, 0, 0)),
    ]
    bilingual_translation_blocks = [
        _pdf_text_block_with_geometry((652, 80, 832, 110, short_residue, 0, 0)),
        _pdf_text_block_with_geometry((652, 20, 912, 55, translated_long, 0, 0)),
    ]
    status = {}

    assert _unchanged_english_run(
        source_blocks,
        bilingual_translation_blocks,
        output_x_offset=-612,
        alignment_status=status,
    ) == (2, "is good", 1, 2)
    assert status["geometry_anchor_count"] == 2
    assert not status["alignment_unverified"]


def test_geometry_anchors_preserve_a_correct_two_to_three_split_with_extra_output():
    source_blocks = [
        _pdf_text_block_with_geometry(
            (
                40,
                20,
                300,
                55,
                "The model improves graph prediction quality across several datasets.",
                0,
                0,
            )
        ),
        _pdf_text_block_with_geometry(
            (
                40,
                80,
                300,
                115,
                "We optimize the network using stochastic gradient descent for stability.",
                0,
                0,
            )
        ),
    ]
    output_blocks = [
        _pdf_text_block_with_geometry(
            (
                40,
                20,
                300,
                55,
                "\u56fe\u8868\u9884\u6d4b\u8d28\u91cf\u5f97\u5230\u4e86\u6539\u5584\u3002",
                0,
                0,
            )
        ),
        _pdf_text_block_with_geometry(
            (
                40,
                80,
                300,
                115,
                "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af\u5ea6\u4e0b\u964d\u4f18\u5316\u7f51\u7edc\u3002",
                0,
                0,
            )
        ),
        _pdf_text_block_with_geometry(
            (40, 150, 280, 175, "\u989d\u5916\u7684\u7248\u9762\u7247\u6bb5\u3002", 0, 0)
        ),
    ]
    status = {}

    assert _unchanged_english_run(
        source_blocks,
        output_blocks,
        alignment_status=status,
    ) == (0, "", -1, -1)
    assert status["geometry_anchor_count"] == 2
    assert status["alignment_unverified"]


@pytest.mark.parametrize("rotation", [90, 270])
def test_rotated_bilingual_pdf_uses_unrotated_text_coordinates_for_geometry(rotation):
    source_doc = pymupdf.open()
    source_page = source_doc.new_page(width=612, height=792)
    source_page.insert_text((40, 50), "The result is good.")
    source_page.set_rotation(rotation)

    bilingual_doc = pymupdf.open()
    bilingual_page = bilingual_doc.new_page(width=1224, height=792)
    bilingual_page.insert_text((40, 120), "The result is good.")
    bilingual_page.insert_text(
        (652, 50),
        "\u8be5\u7ed3\u679c\u8868\u73b0\u51fa\u7a33\u5b9a\u4e14\u826f\u597d\u7684\u6574\u4f53\u6027\u80fd\u5e76\u5728\u5b9e\u9a8c\u4e2d\u53d6\u5f97\u6210\u529f\u3002",
        fontname="china-s",
    )
    bilingual_page.set_rotation(rotation)

    assert source_page.rect.width == 792
    assert bilingual_page.rect.width == 792
    assert _unrotated_page_width(source_page) == 612
    assert _unrotated_page_width(bilingual_page) == 1224

    midpoint = _unrotated_page_width(bilingual_page) / 2
    translation_blocks = [
        block
        for block in bilingual_page.get_text("blocks")
        if (block[0] + block[2]) / 2 >= midpoint
    ]
    status = {}

    assert _unchanged_english_run(
        [_pdf_text_block_with_geometry(block) for block in source_page.get_text("blocks")],
        [_pdf_text_block_with_geometry(block) for block in translation_blocks],
        output_x_offset=-midpoint,
        alignment_status=status,
    ) == (0, "", -1, -1)
    assert status["geometry_anchor_count"] == 1
    assert not status["alignment_unverified"]

    source_doc.close()
    bilingual_doc.close()
