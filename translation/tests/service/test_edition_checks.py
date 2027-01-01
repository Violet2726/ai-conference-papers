"""Verify visual and text parity independently for each physical PDF half."""

import pymupdf
import pytest
from scripts.edition_checks import compare_editions, editions_match
from scripts.live_acceptance import evaluate_pdf


def editions(folder, *, mutation=None):
    paths = [folder / f"{name}.pdf" for name in ("source", "mono", "both")]
    with pymupdf.open() as source, pymupdf.open() as mono, pymupdf.open() as spread:
        for label in ["unselected", "reference"]:
            source.new_page(width=250.25, height=200).insert_text((20, 40), label)
        mono.new_page(width=250.25, height=200).insert_text((20, 40), "结论", fontname="china-s")
        page = spread.new_page(width=500.5, height=200)
        left, right = page.rect, page.rect
        left.x1 = right.x0 = 250.25
        page.show_pdf_page(left, source, 0 if mutation == "source" else 1)
        if mutation != "blank":
            page.show_pdf_page(right, mono, 0)
        if mutation == "invisible":
            page.draw_rect(right, color=None, fill=(1, 1, 1))
        if mutation == "missing_plot":
            mono[0].draw_rect((20, 90, 150, 130), color=(0, 0.7, 0.1), width=0.6)
        if mutation == "stray_ink":
            page.draw_line((20, 50), (21, 50), color=(0.7, 0.1, 0.1), width=0.25)
        for pdf, path in zip([source, mono, spread], paths, strict=True):
            pdf.save(path)
    return paths


def test_paired_halves_are_measured_from_the_first_selected_source_page(tmp_path):
    paths = editions(tmp_path)
    (result,) = compare_editions(*paths, first=2)
    assert result["source_page"] == 2
    assert editions_match([result], range(2, 3))
    assert not editions_match([result], range(1, 2))
    assert not editions_match([result], range(2, 4))
    assert not editions_match([], range(2, 3))
    for side in ("original", "translation"):
        assert result[side]["text_equal"] and result[side]["word_boundaries_equal"]
        assert result[side]["different_pixels"] == 0
        assert not result[side]["blank"]
    quality = {"page_mapping": [{"source_page": 2, "output_page": 1}]}
    (target,) = evaluate_pdf(paths[2].read_bytes(), quality, range(2, 3), "bilingual")
    assert target["han"] == 2 and target["characters"] < len("reference")
    with pytest.raises(ValueError, match="source range"):
        compare_editions(*paths, first=3)


@pytest.mark.parametrize("mutation", ["source", "blank", "invisible"])
def test_a_valid_other_half_or_an_invisible_text_layer_cannot_mask_damage(tmp_path, mutation):
    paths = editions(tmp_path, mutation=mutation)
    (result,) = compare_editions(*paths, first=2)
    assert not editions_match([result], range(2, 3))
    if mutation == "source":
        assert not result["original"]["text_equal"]
        assert result["translation"]["text_equal"]
    else:
        assert result["translation"]["text_equal"] == (mutation == "invisible")
        assert result["translation"]["blank"] and result["translation"]["different_pixels"] > 0
        quality = {"page_mapping": [{"source_page": 2, "output_page": 1}]}
        with pytest.raises(AssertionError):
            evaluate_pdf(paths[2].read_bytes(), quality, range(2, 3), "bilingual")


@pytest.mark.parametrize(
    ("mutation", "side"), [("missing_plot", "translation"), ("stray_ink", "original")]
)
def test_visible_damage_with_unchanged_text_fails_parity(tmp_path, mutation, side):
    (result,) = compare_editions(*editions(tmp_path, mutation=mutation), first=2)
    assert result[side]["text_equal"] and not result[side]["blank"]
    assert result[side]["max_channel_delta"] >= 16
    assert not editions_match([result], range(2, 3))


def test_subpixel_raster_noise_is_bounded_per_pixel_and_across_the_whole_page(tmp_path):
    checks = compare_editions(*editions(tmp_path), first=2)
    side = checks[0]["translation"]
    side.update(max_channel_delta=9, sum_pixel_delta=128)
    assert editions_match(checks, range(2, 3))
    for maximum, total in [(16, 16), (1, 255)]:
        side.update(max_channel_delta=maximum, sum_pixel_delta=total)
        assert not editions_match(checks, range(2, 3))
