from types import SimpleNamespace

from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import bibliography_row_key
from scisvc.translation.grids import GRID_LAYOUT
from scisvc.translation.layout import TextBoxLayoutModel, keep_byline


def _source_region_model(blocks, words):
    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([100.0, 300.0, 200.0, 320.0], 0),
                Box([100.0, 100.0, 500.0, 200.0], 1),
            ]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), self.result

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind, *, flags=None):
            if kind == "blocks":
                return blocks
            if kind == "dict":
                return {"blocks": []}
            assert kind == "words"
            return words

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = Model()
    next(TextBoxLayoutModel(model).handle_document([], Document(), None, False))
    return [box for box in model.result.boxes if model.result.names[int(box.cls)] == "plain text"]


def test_overlapping_source_blocks_merge_into_one_text_region():
    # Formula-dense prose reaches PyMuPDF as mutually overlapping blocks
    # (each inline formula restarts a block mid-line). One detector box
    # per block splits words at block edges, so overlapping source
    # regions merge into a single text region.
    text_boxes = _source_region_model(
        blocks=[
            (100.0, 100.0, 500.0, 160.0, "The running average is initialized with zeros.", 0, 0),
            (100.0, 140.0, 500.0, 200.0, "All operations on vectors are element-wise here.", 1, 0),
        ],
        words=[
            (110.0, 110.0, 160.0, 120.0, "running", 0, 0, 0),
            (110.0, 180.0, 160.0, 190.0, "operations", 1, 0, 0),
        ],
    )
    assert len(text_boxes) == 1
    assert text_boxes[0].xyxy == [99.5, 99.5, 500.5, 200.5]


def test_source_regions_that_would_clip_detector_prose_keep_detector_box():
    # A continuation block mostly below the detector box contributes no
    # source region, but its lines inside the box are prose the detector
    # covered. Shrinking to the known regions would slice those lines
    # mid-glyph, so the detector box stays the single text region.
    text_boxes = _source_region_model(
        blocks=[
            (100.0, 100.0, 500.0, 150.0, "The bias correction term for the moment estimate.", 0, 0),
            (100.0, 140.0, 500.0, 260.0, "All operations on vectors are element-wise here.", 1, 0),
        ],
        words=[
            (110.0, 110.0, 160.0, 120.0, "correction", 0, 0, 0),
            (110.0, 165.0, 160.0, 175.0, "operations", 1, 0, 0),
        ],
    )
    assert len(text_boxes) == 1
    assert text_boxes[0].xyxy == [100.0, 100.0, 500.0, 200.0]


def test_layout_registers_figure_interior_lines_only():
    # The detector's figure box is the attribution evidence: lines
    # centred inside it register, lines a text box claims (caption,
    # body) do not even when the figure box overlaps them, and the
    # rotated axis label the engine never extracts registers too.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "figure", 1: "figure_caption", 2: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([100.0, 100.0, 460.0, 270.0], 0),
                Box([100.0, 285.0, 490.0, 307.0], 1),
                Box([380.0, 240.0, 490.0, 300.0], 2),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 5})()
            yield page, Result()

    def line(text, bbox):
        return {"bbox": bbox, "spans": [{"text": text, "size": 6.0, "origin": (bbox[0], bbox[3])}]}

    lines = [
        line("Adam+dropout", (300.0, 130.0, 360.0, 137.0)),
        # Enumerated panel heading inside the figure with no
        # caption box over it: caption prose, never registered.
        line("(2) Create dataset classifier", (300.0, 110.0, 440.0, 117.0)),
        line("training cost", (120.0, 170.0, 128.0, 230.0)),
        line("Figure 1: Training cost.", (110.0, 290.0, 480.0, 300.0)),
        line("Body text overlapping the figure box.", (390.0, 255.0, 485.0, 265.0)),
        line("Outside every box.", (110.0, 400.0, 300.0, 412.0)),
    ]

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind, *, flags=None):
            if kind == "blocks":
                return [
                    (
                        item["bbox"][0],
                        item["bbox"][1],
                        item["bbox"][2],
                        item["bbox"][3],
                        item["spans"][0]["text"],
                        index,
                        0,
                    )
                    for index, item in enumerate(lines)
                ]
            if kind == "dict":
                return {"blocks": [{"type": 0, "lines": lines}]}
            return []

    provenance = FigureTextProvenance()
    model = TextBoxLayoutModel(Model(), figure_rows=provenance)
    ((_, page_result),) = model.handle_document([], [DocumentPage()] * 6, None, False)
    assert page_result.names[page_result.boxes[0].cls] == GRID_LAYOUT
    assert any(
        page_result.names[b.cls] == "figure_caption" and b.xyxy[1] < 120 for b in page_result.boxes
    )

    assert provenance.retained_lines_by_page() == {5: ["Adam+dropout", "training cost"]}

    # The same page arriving as page 0 of a later engine part
    # (part PDFs renumber from zero) registers under its
    # absolute source page, resolved by line-inventory content
    # against the seeded document -- not under page 0, where it
    # would overwrite the first part's registration.
    class PartModel(Model):
        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 0})()
            yield page, Result()

    seeded = FigureTextProvenance(
        document_page_line_keys=[
            [bibliography_row_key("opening page body text")],
            [],
            [],
            [],
            [],
            [bibliography_row_key(item["spans"][0]["text"]) for item in lines],
        ]
    )
    part_model = TextBoxLayoutModel(PartModel(), figure_rows=seeded)
    list(part_model.handle_document([], [DocumentPage()], None, False))

    assert seeded.retained_lines_by_page() == {5: ["Adam+dropout", "training cost"]}


def test_embedded_image_titles_keep_their_coordinates_but_prose_and_captions_translate():
    import pymupdf

    from scisvc.translation.layout import register_figures

    with pymupdf.open() as doc, pymupdf.open() as drawing:
        panel = drawing.new_page(width=200, height=100)
        panel.insert_text((16, 16), "Group averages", fontname="helv")
        image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 8, 8))
        image.clear_with(90)
        panel.insert_image((16, 20, 96, 92), pixmap=image)
        page = doc.new_page(width=340, height=260)
        page.show_pdf_page(pymupdf.Rect(30, 42, 230, 142), drawing)
        page.insert_text((47, 37), "Results", fontname="tiro")
        page.insert_text((47, 156), "Figure 1. Means for each group.", fontname="tiro")
        result = SimpleNamespace(
            names={0: "figure", 1: "title", 2: "figure_caption"},
            boxes=[
                SimpleNamespace(cls=0, xyxy=[30, 33, 230, 151]),
                SimpleNamespace(cls=1, xyxy=[44, 25, 102, 40]),
                SimpleNamespace(cls=1, xyxy=[44, 44, 142, 60]),
                SimpleNamespace(cls=2, xyxy=[44, 144, 224, 162]),
            ],
        )
        register_figures(FigureTextProvenance(), page, 0, result)
        assert [result.names[b.cls] for b in result.boxes] == [
            "figure",
            "title",
            GRID_LAYOUT,
            "figure_caption",
        ]


def test_byline_needs_a_title_and_abstract_and_excludes_explanations():
    header = SimpleNamespace(cls=0, xyxy=[50, 20, 350, 42])
    names = SimpleNamespace(cls=1, xyxy=[50, 50, 350, 95])
    intro = SimpleNamespace(cls=1, xyxy=[50, 100, 350, 132])
    result = SimpleNamespace(boxes=[header, names, intro], names={0: "title", 1: "plain text"})
    blocks = [
        (62, 51, 300, 92, "Bo Wen, Ming Yan\nUniversity of Edinburgh\nhttps://example.org/study"),
        (
            62,
            101,
            310,
            130,
            "University of Edinburgh\nWe ran the study on three different machines.",
        ),
    ]
    keep_byline(result, blocks, height=800)
    assert names.cls == 1
    keep_byline(result, [*blocks, (60, 141, 150, 152, "Abstract")], height=800)
    assert result.names[names.cls] == GRID_LAYOUT
    assert intro.cls == 1


def test_opening_summary_keeps_authors_with_superscripts_but_not_body_lists():
    title = SimpleNamespace(cls=0, xyxy=[140, 72, 490, 98])
    names = SimpleNamespace(cls=1, xyxy=[140, 105, 480, 148])
    result = SimpleNamespace(names={0: "title", 1: "plain text"}, boxes=[title, names])
    byline = (144, 108, 475, 145, "Marta Reis¹, Lin Yu¹, Chris Park², and Hugo\nWeiß³,⁴")
    for heading in ("Summary of Results", "Abstract Syntax"):
        keep_byline(result, [byline, (143, 168, 250, 185, heading)], height=800)
        assert names.cls == 1
    keep_byline(result, [byline, (143, 470, 250, 485, "Summary")], height=800)
    assert names.cls == 1
    keep_byline(result, [byline, (143, 168, 250, 185, "SUMMARY\n")], height=800)
    assert result.names[names.cls] == GRID_LAYOUT
    assert title.cls == 0


def test_separate_diacritics_do_not_make_the_author_block_reflow():
    result = SimpleNamespace(
        names={0: "title", 1: "plain text"},
        boxes=[
            SimpleNamespace(cls=0, xyxy=[20, 15, 340, 33]),
            SimpleNamespace(cls=1, xyxy=[25, 42, 310, 88]),
        ],
    )
    blocks = [
        (30, 43, 299, 61, "Alison Doe1,2\nBoris Kovaˇci´c2\n"),
        (30, 62, 298, 84, "Tian Wu1\nJosé Paz2\n"),
        (125, 120, 207, 134, "Abstract"),
    ]
    keep_byline(result, blocks, height=800)
    assert result.names[result.boxes[1].cls] == GRID_LAYOUT


def test_wrapped_institutions_must_match_the_printed_author_indices():
    title = SimpleNamespace(cls=0, xyxy=[120, 24, 490, 43])
    authors = SimpleNamespace(cls=1, xyxy=[120, 51, 470, 78])
    names = (125, 54, 463, 74, "Liu Yu¹, Dana Shaw², and Boris Kovačič¹,²")
    abstract = (122, 138, 212, 156, "Abstract")
    for indices, suffix, expected in (
        ("1 2", "University of Technology", GRID_LAYOUT),
        ("1 3", "University of Technology", "plain text"),
        ("1 2", "University of Technology. The two sites share the same data.", "plain text"),
        ("1 2", "We compare these models using a random sample", "plain text"),
        ("1 2", "We use annotations from the local Research Institute", "plain text"),
    ):
        first, second = indices.split()
        authors.cls = 1
        addresses = SimpleNamespace(cls=1, xyxy=[120, 85, 489, 122])
        layout = SimpleNamespace(
            names={0: "title", 1: "plain text"}, boxes=[addresses, title, authors]
        )
        text = (
            f"{first} School of Economics in collaboration with the Institute for Policy\n"
            f"and the Faculty of Commerce {second} {suffix}"
        )
        # The extractor bundled the left column identifier into the same text block.
        block = (18, 87, 486, 120, text + "\nDOI: 10.0000/example")
        words = [(21, 109, 64, 120, "DOI:"), (66, 109, 105, 120, "10.0000/example")]
        words.extend((126, 87, 408, 119, word) for word in text.split())
        keep_byline(layout, [names, block, abstract], 800, words)
        assert layout.names[authors.cls] == GRID_LAYOUT
        assert layout.names[addresses.cls] == expected


def test_address_field_preserves_the_printed_order_without_exempting_prose():
    names = SimpleNamespace(cls=1, xyxy=[50, 49, 350, 101])
    header = SimpleNamespace(cls=0, xyxy=[56, 24, 295, 42])
    layout = SimpleNamespace(names={0: "title", 1: "plain text"}, boxes=[header, names])
    common = [
        (74, 53, 251, 65, "Liu Yu1\nMara Bose2"),
        (62, 67, 281, 80, "1School of Computer Science\n2Research Institute"),
        (165, 118, 245, 129, "Abstract"),
    ]
    keep_byline(
        layout,
        [*common, (74, 82, 289, 97, "Materials: Obtain the latest version from help@example.org.")],
        height=800,
    )
    assert names.cls == 1
    keep_byline(
        layout,
        [*common, (74, 82, 289, 97, "Contact: {mara,liu}@example.org, info@example.net")],
        height=800,
    )
    assert layout.names[names.cls] == GRID_LAYOUT


def test_only_a_title_inside_a_confirmed_byline_is_preserved():
    title = SimpleNamespace(cls=0, xyxy=[15, 23, 302, 39])
    nested = SimpleNamespace(cls=0, xyxy=[180, 52, 242, 62])
    names = SimpleNamespace(cls=1, xyxy=[60, 51, 246, 92])
    summary = SimpleNamespace(cls=0, xyxy=[20, 100, 92, 115])
    result = SimpleNamespace(
        names={0: "title", 1: "plain text"}, boxes=[title, nested, names, summary]
    )
    keep_byline(
        result,
        [
            (
                61,
                51,
                245,
                90,
                "Adele Perez\nMark Hu\nDepartment of Statistics, University of Washington",
            ),
            (23, 100, 95, 116, "Abstract"),
        ],
        height=800,
    )
    assert result.names[nested.cls] == result.names[names.cls] == GRID_LAYOUT
    assert title.cls == summary.cls == 0


def test_only_repeated_swatch_label_pairs_lock_one_chart_row():
    from scisvc.translation.callouts import compact_fills, reserve_legends

    blocks = [(12, 10, 160, 20, "type\nFirst\nSecond\nThird\n", 4)]
    words = [
        (x, 10, x + 16, 20, token, 4)
        for x, token in zip([12, 50, 94, 134], ["type", "First", "Second", "Third"], strict=True)
    ]
    marks = [("fill-path", (x, 12, x + 7, 18)) for x in [38, 82, 122]]

    def detected(signs):
        layout = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[11, 9, 161, 21])]
        )
        reserve_legends(layout, blocks, words, compact_fills(signs))
        return [layout.names[b.cls] for b in layout.boxes]

    assert detected(marks) == [GRID_LAYOUT]
    assert detected(marks[:-1]) == ["plain text"]
    assert detected(marks[:-1] + [("fill-path", (131, 12, 138, 18))]) == ["plain text"]
