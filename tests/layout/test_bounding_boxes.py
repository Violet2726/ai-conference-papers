import pymupdf
import pytest

from scisvc.translation.layout import TextBoxLayoutModel


def test_clipped_running_line_is_reunited_only_with_document_evidence():
    from types import SimpleNamespace

    from scisvc.translation.layout import align_text_boxes

    words = [
        (10, 35, 35, 45, "DPN:", 0, 0, 0),
        (39, 35, 87, 45, "Decoupling", 0, 0, 1),
        (91, 35, 120, 45, "Route", 0, 0, 2),
        (124, 35, 170, 45, "Problems", 0, 0, 3),
    ]
    header = SimpleNamespace(cls=0, xyxy=[17, 34, 164, 46])
    boxes = SimpleNamespace(names={0: "abandon", 1: "title"}, boxes=[header])
    align_text_boxes(boxes, words, {1}, 200, {"another title"})
    assert header.xyxy == [17, 34, 164, 46]
    align_text_boxes(boxes, words, {1}, 200, {"dpn: decoupling route problems"})
    assert header.xyxy[0] <= 10 and header.xyxy[2] >= 170


def test_text_boxes_widen_only_when_source_text_supports_edge_correction():
    # Source text geometry justifies title/caption/prose corrections.
    # Missing or unrelated source blocks must never trigger blind widening.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {
            0: "title",
            1: "table_caption",
            2: "figure_caption",
            3: "plain text",
            4: "plain text",
        }
        boxes = [
            Box([114.7, 40.0, 485.4, 57.0], 0),
            Box([108.0, 80.0, 504.0, 102.0], 1),
            Box([108.0, 120.0, 504.0, 141.2], 2),
            Box([107.0, 150.0, 505.0, 180.0], 3),
            Box([200.0, 200.0, 400.0, 220.0], 4),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 0})()
            yield page, Result()

    class DocumentPage:
        rect = type("Rect", (), {"width": 612.0})()
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "words":
                # Edge words the detector boxes cut through.
                return [
                    (100.9, 40.0, 150.0, 57.0, "A", 0, 0, 0),
                    (440.0, 40.0, 496.0, 57.0, "line", 0, 0, 1),
                    (100.0, 80.0, 160.0, 102.0, "Table", 1, 0, 0),
                    (460.0, 80.0, 512.0, 102.0, "samples", 1, 0, 1),
                    (100.0, 120.0, 160.0, 141.2, "Figure", 2, 0, 0),
                    (460.0, 120.0, 512.0, 141.2, "overview", 2, 0, 1),
                    (100.0, 150.0, 160.0, 162.0, "This", 3, 0, 0),
                    (460.0, 168.0, 512.0, 180.0, "text.", 3, 1, 0),
                ]
            assert kind == "blocks"
            return [
                (100.9, 40.0, 496.0, 57.0, "A complete title line", 0, 0),
                (100.0, 80.0, 512.0, 102.0, "Table 1: Relevant samples", 1, 0),
                (100.0, 120.0, 512.0, 141.2, "Figure 2: Model overview", 2, 0),
                (
                    100.0,
                    150.0,
                    512.0,
                    180.0,
                    "This full-width source paragraph has edge text.",
                    3,
                    0,
                ),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = TextBoxLayoutModel(Model())
    assert model.stride == 32
    _page, result = next(model.handle_document(["p"], Document(), None, False))
    # Edges snap to the cut word's boundary plus a half-point pad.
    assert result.boxes[0].xyxy == [100.4, 40.0, 496.5, 57.0]
    assert result.boxes[1].xyxy == [99.5, 80.0, 512.5, 102.0]
    assert result.boxes[2].xyxy == [99.5, 120.0, 512.5, 141.2]
    assert result.boxes[3].xyxy == [99.5, 150.0, 512.5, 180.0]
    assert result.boxes[4].xyxy == [200.0, 200.0, 400.0, 220.0]


def test_multicolumn_title_box_does_not_expand_into_neighboring_prose():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "plain text", 1: "title"}
        boxes = [
            Box([52.0, 279.0, 296.0, 292.0], 0),
            Box([317.0, 279.0, 446.0, 292.0], 1),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class SourcePage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            assert kind == "blocks"
            # A body line ends at x=294 while the adjacent-column heading
            # starts at x=318. Detector boxes and PyMuPDF blocks share the
            # same top-left point coordinate frame inside this wrapper.
            return [
                (53.0, 282.0, 294.0, 291.0, "where the prediction ... the", 0, 0),
                (318.0, 279.0, 421.0, 291.0, "1 INTRODUCTION", 1, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return SourcePage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))

    assert result.boxes[0].xyxy == [52.0, 279.0, 296.0, 292.0]
    assert result.boxes[1].xyxy == [317.0, 279.0, 446.0, 292.0]
    assert result.boxes[1].xyxy[0] > 294.0


def test_wide_multicolumn_text_box_does_not_expand_without_full_span_source():
    class Box:
        def __init__(self, xyxy):
            self.xyxy = list(xyxy)
            self.cls = 0

    class Result:
        names = {0: "plain text"}
        boxes = [Box([90.0, 100.0, 510.0, 112.0])]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class SourcePage:
        cropbox = type("Rect", (), {"width": 600.0})()

        def get_text(self, kind):
            assert kind == "blocks"
            # Two adjacent columns cover the wide detector box only in two
            # separate halves. Neither is evidence that this is one full-width
            # text block eligible for an edge correction.
            return [
                (90.0, 100.0, 300.0, 112.0, "Left-column source text.", 0, 0),
                (330.0, 100.0, 510.0, 112.0, "Right-column source text.", 1, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return SourcePage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))

    assert result.boxes[0].xyxy == [90.0, 100.0, 510.0, 112.0]


def test_rotated_page_boxes_use_unrotated_cropbox_width():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "title", 1: "plain text"}
        boxes = [
            Box([400.0, 100.0, 600.0, 120.0], 0),
            Box([100.0, 150.0, 500.0, 162.0], 1),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class DocumentPage:
        rect = type("Rect", (), {"width": 792.0})()
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "words":
                return [
                    (390.0, 100.0, 450.0, 120.0, "A", 0, 0, 0),
                    (550.0, 100.0, 620.0, 120.0, "heading", 0, 0, 1),
                    (76.0, 150.0, 140.0, 162.0, "Source", 1, 0, 0),
                    (460.0, 150.0, 524.0, 162.0, "edges.", 1, 0, 1),
                ]
            assert kind == "blocks"
            return [
                (390.0, 100.0, 620.0, 120.0, "A wide section heading", 0, 0),
                (76.0, 150.0, 524.0, 162.0, "Source text at unrotated page edges.", 1, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))

    assert result.boxes[0].xyxy == [389.5, 100.0, 612.0, 120.0]
    assert result.boxes[1].xyxy == [75.5, 150.0, 524.5, 162.0]


def test_rotated_pymupdf_page_keeps_source_blocks_in_unrotated_frame():
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((460, 162), "Source text near right edge.")
    page.set_rotation(90)
    source_block = page.get_text("blocks")[0]
    rotated_page_width = page.rect.width
    assert page.rect.width == 792
    assert page.cropbox.width == 612
    assert source_block[2] < page.cropbox.width
    detector_right = source_block[2] + 20
    assert page.cropbox.width < detector_right < page.rect.width

    class Box:
        def __init__(self, xyxy):
            self.xyxy = list(xyxy)
            self.cls = 0

    class Result:
        names = {0: "title"}

        def __init__(self):
            self.boxes = [
                Box(
                    [
                        source_block[0],
                        source_block[1],
                        detector_right,
                        source_block[3],
                    ]
                )
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class SourceDocument:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], SourceDocument(), None, False)
        )
    finally:
        document.close()

    assert result.boxes[0].xyxy[:2] == pytest.approx(source_block[:2])
    assert result.boxes[0].xyxy[2] == 612
    assert result.boxes[0].xyxy[2] < rotated_page_width


def test_multicolumn_body_boxes_extend_to_source_bounds_without_crossing_columns_or_page():
    class Box:
        def __init__(self, xyxy):
            self.xyxy = list(xyxy)
            self.cls = 0

    class Result:
        names = {0: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([100.0, 100.0, 296.0, 112.0]),
                Box([330.0, 100.0, 496.0, 112.0]),
                Box([100.0, 150.0, 200.0, 162.0]),
                Box([300.0, 200.0, 600.0, 212.0]),
            ]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), self.result

    class DocumentPage:
        rect = type("Rect", (), {"width": 600.0})()
        cropbox = type("Rect", (), {"width": 600.0})()

        def get_text(self, kind):
            if kind == "words":
                return [
                    (260.0, 100.0, 300.0, 112.0, "continues.", 0, 0, 0),
                    (460.0, 100.0, 500.0, 112.0, "continues.", 1, 0, 0),
                    # A word extending far past the box is not an edge
                    # correction: expansion beyond the cap never snaps.
                    (170.0, 150.0, 270.0, 162.0, "paragraph", 2, 0, 0),
                    (280.0, 200.0, 340.0, 212.0, "This", 3, 0, 0),
                    (560.0, 200.0, 600.98, 212.0, "continues.", 3, 0, 1),
                ]
            assert kind == "blocks"
            return [
                (100.0, 100.0, 300.0, 112.0, "This left-column body sentence continues.", 0, 0),
                (330.0, 100.0, 500.0, 112.0, "This right-column body sentence continues.", 1, 0),
                (
                    100.0,
                    150.0,
                    270.0,
                    162.0,
                    "A wider source paragraph is not a detector-edge correction.",
                    2,
                    0,
                ),
                (280.0, 200.0, 600.98, 212.0, "This right-edge body sentence continues.", 3, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = Model()
    _page, result = next(TextBoxLayoutModel(model).handle_document([], Document(), None, False))

    assert result.boxes[0].xyxy == [100.0, 100.0, 300.5, 112.0]
    assert result.boxes[1].xyxy == [330.0, 100.0, 500.5, 112.0]
    assert result.boxes[2].xyxy == [100.0, 150.0, 200.0, 162.0]
    assert result.boxes[3].xyxy == [279.5, 200.0, 600.0, 212.0]
    assert result.boxes[0].xyxy[2] < result.boxes[1].xyxy[0]


def test_multicolumn_widening_prunes_a_new_formula_overlap():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([80.0, 100.0, 115.0, 112.0], 0),
                Box([100.0, 100.0, 296.0, 112.0], 1),
            ]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), self.result

    class DocumentPage:
        rect = type("Rect", (), {"width": 612.0})()
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (80.0, 100.0, 300.0, 112.0, "This left-column body sentence continues.", 0, 0)
                ]
            assert kind == "words"
            # The first word crosses the text box's left edge, so the
            # edge snaps out over the formula detection.
            return [(80.0, 100.0, 118.0, 112.0, "This", 0, 0, 0)]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = Model()
    _page, result = next(TextBoxLayoutModel(model).handle_document([], Document(), None, False))

    assert len(result.boxes) == 1
    assert result.boxes[0].cls == 1
    assert result.boxes[0].xyxy == pytest.approx([79.5, 99.5, 296.5, 112.5])
