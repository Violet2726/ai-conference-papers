from types import SimpleNamespace

from scisvc.classification.figures import is_sentence_shaped_row
from scisvc.translation.diagram import add_panel, prose_panels


def test_only_connected_sentences_become_editable_diagram_panels():
    lines = [
        ((300, 20, 368, 32), "Regression comparison"),
        ((14, 22, 190, 32), "The model receives a list of"),
        ((14, 33, 186, 43), "documents and it ranks the results."),
        ((14, 86, 194, 96), "Loss per batch"),
        ((14, 97, 196, 107), "Accuracy per class"),
    ]
    assert list(prose_panels(lines)) == [("plain text", [13.6, 21.6, 190.4, 43.4])]
    assert not list(prose_panels([lines[1], (lines[2][0], "new labels per batch")]))
    assert not list(prose_panels([(r, "• " + t) for r, t in lines]))


def test_panels_respect_existing_text_regions_and_leave_the_original_figure():
    parent = SimpleNamespace(cls=1, xyxy=[4, 2, 206, 175])
    result = SimpleNamespace(names={1: "figure", 3: "plain text"}, boxes=[parent])
    text_bounds = [[14, 6, 160, 17]]
    add_panel(result, [20, 7, 101, 39], parent, text_bounds, "plain text")
    assert len(result.boxes) == 1
    add_panel(result, [20, 31, 101, 69], parent, text_bounds, "plain text")
    add_panel(result, [21, 34, 103, 70], parent, text_bounds, "plain text")
    assert [b.cls for b in result.boxes] == [1, 3]
    assert parent.xyxy == [4, 2, 206, 175]


def test_wrapped_caption_owns_its_continuation_but_not_the_following_panel():
    lines = [
        ((12, 35, 123, 43), "(a) Estimated average re-"),
        ((12, 45, 55, 53), "ward."),
        ((12, 55, 105, 63), "(b) Cumulative loss."),
    ]
    assert list(prose_panels(lines)) == [
        ("figure_caption", [11.6, 34.6, 123.4, 53.4]),
        ("figure_caption", [11.6, 54.6, 105.4, 63.4]),
    ]
    assert not list(prose_panels([(lines[0][0], "(a) Accuracy")]))


def test_justified_panel_heading_can_span_several_runs_on_one_baseline():
    parts = [
        ((11, 22, 23, 30), "(b)"),
        ((32, 22, 55, 30), "Mean"),
        ((65, 22, 110, 30), "retrieval"),
        ((11, 32, 49, 40), "error."),
    ]
    assert list(prose_panels(parts)) == [
        ("figure_caption", [10.6, 21.6, 110.4, 40.4]),
    ]
    assert not list(prose_panels([parts[0], ((60, 22, 111, 30), "Mean error.")]))


def test_a_short_sentence_is_not_an_axis_title():
    assert is_sentence_shaped_row("Begin with the distribution of labels.")
    for label in (
        "Distribution of train and test labels",
        "Vs. other methods.",
        "Upper and lower estimates",
    ):
        assert not is_sentence_shaped_row(label)


def test_emphasized_rows_split_only_inside_an_explanatory_panel():
    lines = [
        ((11, 12, 94, 21), "Query"),
        ((11, 23, 158, 32), "How many examples are in the dataset?"),
        ((11, 34, 165, 43), "Reasoning and"),
        ((11, 45, 139, 54), "answer"),
        ((11, 56, 132, 65), "We add both groups."),
    ]
    headings = {lines[i][0] for i in (0, 2, 3)}
    assert [(label, box[1], box[3]) for label, box in prose_panels(lines, headings)] == [
        ("title", 11.6, 21.4),
        ("plain text", 22.6, 32.4),
        ("title", 33.6, 54.4),
        ("plain text", 55.6, 65.4),
    ]
    assert not list(prose_panels(lines[2:4], headings))


def test_tiny_side_by_side_embedded_labels_do_not_become_prose():
    from scisvc.translation.layout import compact_artwork

    bounds = (20, 60, 420, 240)
    labels = [
        {
            "size": 5,
            "font": "Art",
            "bbox": (x, y, x + 80, y + 5),
            "text": "One dense drawing label.",
        }
        for x in (30, 170, 320)
        for y in (78, 95, 111, 132, 170)
    ]
    body = {
        "size": 10,
        "font": "Body",
        "text": "This is the original figure caption.",
        "bbox": (20, 250, 380, 264),
    }
    blocks = [{"lines": [{"spans": labels + [body]}]}]
    assert compact_artwork(blocks, [bounds], {"Art"}) == {bounds}
    assert not compact_artwork(blocks, [bounds], {"Foreign"})
    labels[1]["font"] = "Body"
    assert not compact_artwork(blocks, [bounds], {"Art"})
    labels[1]["font"] = "Art"
    for label in labels:
        label["size"] = 9
    assert not compact_artwork(blocks, [bounds], {"Art"})


def test_unpainted_ocr_is_not_a_second_captioned_figure_surface():
    import pymupdf

    from scisvc.translation.layout import overlay_figures

    frame = (28, 38, 330, 120)
    with pymupdf.open() as document:
        page = document.new_page()

        def classify():
            blocks = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
            return overlay_figures(blocks, [frame])

        # No caption means this might be a scanned page body.
        page.insert_text((50, 72), "These words belong to the picture.", render_mode=3)
        assert not classify()
        page.insert_text((45, 135), "Figure 4: Training examples.")
        assert classify() == {frame}
        # A real, printable explanatory paragraph is still translatable.
        page.insert_text((50, 94), "We applied this transformation to all records.")
        assert not classify()


def test_a_reference_picture_with_framed_outputs_requires_both_panels():
    from scisvc.translation.layout import compact_artwork

    bounds = (10, 40, 460, 244)
    cells = [("stroke-path", (x, 50, x + 134, 220)) for x in (20, 167, 314)]
    picture = ("fill-image", (24, 56, 150, 214))
    lines = [
        {"text": "An observed answer", "bbox": (x, y, x + 96, y + 5), "size": 5, "font": "Art"}
        for x in (174, 335)
        for y in (60, 72, 84, 96, 108, 120)
    ]
    labels = [
        {"text": "A translated caption", "bbox": (10, 266, 370, 278), "size": 10, "font": "Body"}
    ]
    blocks = [{"lines": [{"spans": lines + labels}]}]
    assert compact_artwork(blocks, [bounds], {"Art"}, [picture, *cells]) == {bounds}
    assert not compact_artwork(blocks, [bounds], {"Art"}, cells)
    assert not compact_artwork(blocks, [bounds], {"Art"}, [picture, *cells[:2]])
    lines[0]["font"] = "Body"
    assert not compact_artwork(blocks, [bounds], {"Art"}, [picture, *cells])


def test_embedded_prose_requires_exact_text_and_geometry_in_every_output():
    from scisvc.inspection.coverage import _verified_artwork
    from scisvc.inspection.pages import OutputPages, SourcePages

    data = [("Words in the example", 10, 35, 80, 55), ("Caption for translation", 10, 90, 100, 105)]
    primary = SourcePages(geometry=[data])
    mono = OutputPages(geometry=[data])
    dual = OutputPages(geometry=[[("Words in the example", 210, 35, 280, 55)]], widths=[400])
    outputs = {"monolingual": mono, "bilingual": dual}
    frames = {0: {(0, 20, 100, 72)}}
    assert _verified_artwork(primary, outputs, frames) == {1}
    assert mono.retained_overlays == dual.retained_overlays == {1: {0}}
    for entry in [
        ("Other words in example", 210, 35, 280, 55),
        ("Words in the example", 10, 35, 80, 55),
        ("Words in the example", 210, 39, 280, 59),
    ]:
        dual.geometry = [[entry]]
        mono.retained_overlays.clear()
        dual.retained_overlays.clear()
        assert not _verified_artwork(primary, outputs, frames)
        assert not mono.retained_overlays and not dual.retained_overlays
