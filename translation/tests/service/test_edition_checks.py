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
        if mutation == "printed":
            mono[0].insert_text((20, 65), "https://example.org/paper")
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


def navigation(folder, mutation=None):
    paths = editions(folder, mutation=mutation)
    for role, path in zip(("source", "mono", "both"), paths, strict=True):
        with pymupdf.open(path) as pdf:
            index = len(pdf) - 1
            page = pdf[index]
            if role != "both" or mutation != "bookmark":
                pdf.set_toc([[1, "Results", index + 1, 45]])
            for x in [0, 250.25] if role == "both" else [0]:
                change = mutation if role == "both" else None
                if change == "missing" and not x:
                    continue
                dest = 0 if change == "cross" else x
                page.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "from": pymupdf.Rect(20 + x, 32, 45 + x, 43 + (change == "hitbox")),
                        "page": index,
                        "to": pymupdf.Point(25 + dest, 30 + (change == "jump")),
                    }
                )
                if change == "extra" and x:
                    page.insert_link(
                        {
                            "kind": pymupdf.LINK_URI,
                            "from": pymupdf.Rect(10 + x, 20, 40 + x, 32),
                            "uri": "https://example.org/added",
                        }
                    )
                # A hyperlink behind a label stays clickable in the source
                # half and the standalone document. It has no printed URL.
                if not x:
                    altered = change == "target" or (role == "mono" and mutation == "mono_target")
                    page.insert_link(
                        {
                            "kind": pymupdf.LINK_URI,
                            "from": pymupdf.Rect(70, 32, 95, 45),
                            "uri": "https://example.org/" + ("other" if altered else "paper"),
                        }
                    )
            pdf.saveIncr()
    return paths


def test_navigation_compares_rectangles_and_relative_targets_and_counts_unmirrored_labels(tmp_path):
    checks = compare_editions(*navigation(tmp_path), first=2)
    assert editions_match(checks, range(2, 3))
    assert checks[0]["original"]["navigation"]["matched"] == 2
    translated = checks[0]["translation"]["navigation"]
    assert translated["matched"] == translated["unmirrored_labels"] == translated["bookmarks"] == 1
    assert "example.org" not in str(checks)


@pytest.mark.parametrize(
    "change",
    ["missing", "target", "mono_target", "printed", "hitbox", "cross", "jump", "extra", "bookmark"],
)
def test_visually_identical_pages_cannot_hide_broken_navigation(tmp_path, change):
    checks = compare_editions(*navigation(tmp_path, change), first=2)
    for side in ("original", "translation"):
        assert checks[0][side]["different_pixels"] == 0
        assert checks[0][side]["text_equal"]
    assert not editions_match(checks, range(2, 3))
