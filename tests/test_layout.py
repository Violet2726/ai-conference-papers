import os

import pymupdf
import pytest

from scisvc.babeldoc_adapter import (
    TextBoxLayoutModel,
    _document_labels,
    _drop_literal_marker_duplicates,
    _duplicated_literals,
    _render_dotted_leaders,
)
from scisvc.content_classification import FigureTextProvenance, bibliography_row_key
from scisvc.errors import ServiceError
from scisvc.output_inspection import _unchanged_english_run
from scisvc.protection import restore
from scisvc.translation_quality import _validate_preserved_numbers
from scisvc.worker import (
    _EngineErrorCapture,
    _merge_part_outputs,
    _pdf_text_block_with_geometry,
    _translation_coverage_status,
    _unrotated_page_width,
    restore_source_links,
)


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


def test_text_box_layout_prefers_source_prose_over_an_overlapping_formula_box():
    class Box:
        def __init__(self, cls):
            self.xyxy = [90.0, 90.0, 410.0, 150.0]
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [Box(0), Box(1)]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 0})()
            yield page, self.result

    class DocumentPage:
        rect = type("Rect", (), {"width": 612.0})()
        cropbox = type("Rect", (), {"width": 612.0})()

        def __init__(self, text):
            self.text = text

        def get_text(self, kind):
            if kind == "blocks":
                return [(110.0, 105.0, 390.0, 130.0, self.text, 0, 0)]
            assert kind == "words"
            return [(110.0, 105.0, 390.0, 130.0, self.text, 0, 0, 0)]

    class Document:
        def __init__(self, text):
            self.page = DocumentPage(text)

        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return self.page

    source_sentence = (
        "• (ii) If gi is non-smooth, ALEXR with the same setting of eta, "
        "tau, and theta leads to iteration complexity."
    )

    def assert_prose_owns_only_its_source_region(text):
        model = Model()
        next(TextBoxLayoutModel(model).handle_document([], Document(text), None, False))
        text_boxes = [
            box for box in model.result.boxes if model.result.names[int(box.cls)] == "plain text"
        ]
        formula_boxes = [
            box
            for box in model.result.boxes
            if model.result.names[int(box.cls)] == "isolate_formula"
        ]
        assert len(text_boxes) == 1
        assert text_boxes[0].xyxy == [109.5, 104.5, 390.5, 130.5]
        assert formula_boxes
        assert all(
            TextBoxLayoutModel._overlap_area(box.xyxy, text_boxes[0].xyxy) == 0
            for box in formula_boxes
        )

    assert_prose_owns_only_its_source_region(source_sentence)

    mixed_math_sentence = (
        "• (ii) If gi is non-smooth, ALEXR with the same setting of η, τ, "
        "and θ = 1 − O(ε) leads to iteration complexity."
    )
    assert_prose_owns_only_its_source_region(mixed_math_sentence)

    model = Model()
    next(TextBoxLayoutModel(model).handle_document([], Document("x = 1"), None, False))
    assert [model.result.names[int(box.cls)] for box in model.result.boxes] == [
        "isolate_formula",
        "plain text",
    ]


def test_source_prose_box_does_not_erase_a_separate_formula_block():
    class Box:
        def __init__(self, cls):
            self.xyxy = [316.38, 427.47, 543.71, 517.63]
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [Box(0), Box(1)]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), self.result

    prose = (
        "• (ii) If gi is non-smooth, ALEXR with the same setting of η, τ, "
        "and θ = 1 − O(ε) leads to iteration complexity."
    )

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (318.9, 480.2, 541.44, 502.18, prose, 45, 0, 0),
                    (330.0, 440.0, 530.0, 460.0, "argmax(x)", 46, 0, 0),
                ]
            assert kind == "words"
            return [
                (370.0, 480.0, 420.0, 490.0, "non-smooth,", 45, 0, 0),
                (490.0, 480.0, 511.0, 490.0, "setting", 45, 0, 1),
                (463.0, 492.0, 497.0, 502.0, "iteration", 45, 1, 0),
                (499.0, 492.0, 541.0, 502.0, "complexity", 45, 1, 1),
                (330.0, 440.0, 390.0, 450.0, "argmax(x)", 46, 0, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = Model()
    next(TextBoxLayoutModel(model).handle_document([], Document(), None, False))
    formula_boxes = [
        box for box in model.result.boxes if model.result.names[int(box.cls)] == "isolate_formula"
    ]
    text_boxes = [
        box for box in model.result.boxes if model.result.names[int(box.cls)] == "plain text"
    ]
    assert formula_boxes
    assert len(text_boxes) == 1
    prose_bounds = [318.9 - 0.5, 480.2 - 0.5, 541.44 + 0.5, 502.18 + 0.5]
    separate_formula_bounds = [330.0, 440.0, 390.0, 450.0]
    assert text_boxes[0].xyxy == prose_bounds
    assert all(
        TextBoxLayoutModel._overlap_area(box.xyxy, prose_bounds) == 0 for box in formula_boxes
    )
    assert any(
        TextBoxLayoutModel._overlap_area(box.xyxy, separate_formula_bounds) > 0
        for box in formula_boxes
    )


def test_short_source_prose_words_can_own_text_without_erasing_adjacent_formula():
    class Box:
        def __init__(self, label_id, bounds):
            self.cls = label_id
            self.xyxy = list(bounds)

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box(0, (100.0, 100.0, 180.0, 120.0)),
                Box(1, (99.0, 99.0, 151.0, 121.0)),
            ]

    class Model:
        stride = 32

        def __init__(self):
            self.result = Result()

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), self.result

    class Rect:
        width = 612.0

    class DocumentPage:
        rect = Rect()
        cropbox = Rect()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (100.0, 100.0, 150.0, 120.0, "For all x,", 0, 0),
                    (150.0, 100.0, 180.0, 120.0, "x ≤ 1", 1, 0),
                ]
            assert kind == "words"
            return [
                (100.0, 102.0, 118.0, 115.0, "For", 0, 0, 0),
                (120.0, 102.0, 135.0, 115.0, "all", 0, 1, 0),
                (140.0, 102.0, 145.0, 115.0, "x", 0, 2, 0),
                (152.0, 102.0, 158.0, 115.0, "x", 1, 0, 0),
                (160.0, 102.0, 164.0, 115.0, "≤", 1, 1, 0),
                (166.0, 102.0, 170.0, 115.0, "1", 1, 2, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = Model()
    next(TextBoxLayoutModel(model).handle_document([], Document(), None, False))

    text_boxes = [
        box for box in model.result.boxes if model.result.names[int(box.cls)] == "plain text"
    ]
    formula_boxes = [
        box for box in model.result.boxes if model.result.names[int(box.cls)] == "isolate_formula"
    ]
    assert len(text_boxes) == 1
    assert text_boxes[0].xyxy == [99.5, 99.5, 150.5, 120.5]
    assert formula_boxes
    assert all(
        TextBoxLayoutModel._overlap_area(box.xyxy, text_boxes[0].xyxy) == 0 for box in formula_boxes
    )
    assert any(
        TextBoxLayoutModel._overlap_area(box.xyxy, (152.0, 102.0, 170.0, 115.0)) > 0
        for box in formula_boxes
    )


@pytest.mark.parametrize(
    "text_bounds",
    [
        pytest.param([180.0, 180.0, 280.0, 220.0], id="small-nested"),
        pytest.param([100.0, 100.0, 420.0, 300.0], id="exactly-eighty-percent"),
    ],
)
def test_nested_prose_bounds_text_and_carves_formula_by_source_block(text_bounds):
    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}
        boxes = [
            Box([100.0, 100.0, 500.0, 300.0], 0),
            Box(text_bounds, 1),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (180.0, 180.0, 280.0, 220.0, "Readable meaning persists.", 0, 0),
                    (440.0, 120.0, 460.0, 140.0, "argmax(x) = y", 1, 0),
                ]
            assert kind == "words"
            return [
                (185.0, 190.0, 220.0, 200.0, "Readable", 0, 0, 0),
                (225.0, 190.0, 255.0, 200.0, "meaning", 0, 0, 1),
                (258.0, 190.0, 275.0, 200.0, "persists.", 0, 0, 2),
                (440.0, 120.0, 450.0, 130.0, "argmax(x)", 1, 0, 0),
                (452.0, 120.0, 455.0, 130.0, "=", 1, 0, 1),
                (457.0, 120.0, 460.0, 130.0, "y", 1, 0, 2),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))[1]
    formula_boxes = [box for box in result.boxes if result.names[int(box.cls)] == "isolate_formula"]
    text_boxes = [box for box in result.boxes if result.names[int(box.cls)] == "plain text"]
    assert text_boxes == [result.boxes[-1]]
    prose_bounds = [179.5, 179.5, 280.5, 220.5]
    assert text_boxes[0].xyxy == prose_bounds
    assert formula_boxes
    assert all(
        TextBoxLayoutModel._overlap_area(box.xyxy, prose_bounds) == 0 for box in formula_boxes
    )
    assert any(
        TextBoxLayoutModel._overlap_area(box.xyxy, [440.0, 120.0, 460.0, 140.0]) > 0
        for box in formula_boxes
    )


def test_inline_formula_inside_oversized_prose_detection_uses_prose_region():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    source_page.insert_text(
        (80.0, 200.0),
        "We evaluate log(x) for each parameter.",
        fontsize=12.0,
        render_mode=3,  # Simulate an OCR text layer over a scanned page.
    )
    block = next(
        block for block in source_page.get_text("blocks") if "We evaluate log(x)" in block[4]
    )
    function = next(word for word in source_page.get_text("words") if word[4] == "log(x)")

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            # Both detector classes cover the complete prose sentence.
            self.boxes = [Box(block[:4], 0), Box(block[:4], 1)]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    formulas = [box for box in result.boxes if result.names[int(box.cls)] == "isolate_formula"]
    prose = [box for box in result.boxes if result.names[int(box.cls)] == "plain text"]
    assert formulas == []
    assert len(prose) == 1
    assert prose[0].xyxy == [
        float(block[0]) - 0.5,
        float(block[1]) - 0.5,
        float(block[2]) + 0.5,
        float(block[3]) + 0.5,
    ]
    # The inline expression stays in its source-backed prose paragraph rather
    # than being separately overlaid by an intersecting formula detector.
    assert TextBoxLayoutModel._overlap_area(prose[0].xyxy, function[:4]) >= (
        (function[2] - function[0]) * (function[3] - function[1])
    )


def test_partial_source_word_overlap_is_not_enough_to_carve_formula_box():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    source_page.insert_text(
        (80.0, 200.0),
        "This prose sentence includes log(x) and more context.",
        fontsize=12.0,
    )
    block = next(
        block
        for block in source_page.get_text("blocks")
        if "This prose sentence includes" in block[4]
    )
    first_word = next(word for word in source_page.get_text("words") if word[4] == "This")
    formula_bounds = [float(value) for value in block[:4]]
    text_bounds = [
        float(first_word[0]),
        float(first_word[1]),
        float(first_word[0]) + (float(first_word[2]) - float(first_word[0])) * 0.25,
        float(first_word[3]),
    ]

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [Box(formula_bounds, 0), Box(text_bounds, 1)]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    formulas = [box for box in result.boxes if result.names[int(box.cls)] == "isolate_formula"]
    prose = [box for box in result.boxes if result.names[int(box.cls)] == "plain text"]
    assert len(formulas) == len(prose) == 1
    assert formulas[0].xyxy == formula_bounds
    assert prose[0].xyxy == text_bounds


def test_image_only_page_without_ocr_words_keeps_detector_boxes_unchanged():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 612, 792), False)
    image.clear_with(255)
    source_page.insert_image(source_page.rect, pixmap=image)
    formula_bounds = [100.0, 100.0, 500.0, 300.0]
    text_bounds = [180.0, 180.0, 280.0, 220.0]

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [Box(formula_bounds, 0), Box(text_bounds, 1)]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        assert source_page.get_text("words") == []
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert [box.xyxy for box in result.boxes] == [formula_bounds, text_bounds]
    assert [result.names[int(box.cls)] for box in result.boxes] == [
        "isolate_formula",
        "plain text",
    ]


def test_enumerated_rows_split_into_per_item_bands():
    # Pseudocode steps merged into one plain-text box reflow as prose and
    # overprint retained formula glyphs; consecutive enumerated rows with
    # aligned left edges split into bands tiling the original box.
    lines = [
        (111.8, 101.1, 147.5, 110.2, "1: repeat"),
        (111.8, 111.2, 118.8, 120.2, "2:"),
        (127.7, 110.9, 171.1, 120.8, "x0 sample"),
        (111.8, 121.1, 224.8, 130.1, "3: draw t uniformly"),
        (111.8, 131.1, 233.5, 140.1, "4: update the parameters"),
        (127.7, 141.1, 200.0, 150.0, "with the gradient"),
    ]
    bands = TextBoxLayoutModel._line_structured_row_bands([111.3, 100.6, 234.0, 150.5], lines)
    assert bands is not None and len(bands) == 4
    assert bands[0][1] == 100.6 and bands[-1][3] == 150.5
    assert all(band[0] == 111.3 and band[2] == 234.0 for band in bands)
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # The continuation row stays inside the last item's band.
    assert bands[-1][1] < 141.1


def test_line_structured_row_bands_reject_weak_evidence():
    bounds = [100.0, 100.0, 400.0, 160.0]

    def row(y, text, left=100.0):
        return (left, y, left + 180.0, y + 10.0, text)

    # Ordinary prose lines never split, even with numbers inside.
    prose = [
        row(100, "The rate is 1:2 in 3 cases"),
        row(112, "and 4:5 in others"),
        row(124, "as shown earlier."),
        row(136, "More prose follows here."),
    ]
    assert TextBoxLayoutModel._line_structured_row_bands(bounds, prose) is None
    # Non-consecutive markers are not a row structure.
    skipped = [row(100, "1: first"), row(112, "2: second"), row(124, "4: fourth")]
    assert TextBoxLayoutModel._line_structured_row_bands(bounds, skipped) is None
    # Fewer than three items stay merged.
    pair = [row(100, "1: first"), row(112, "2: second")]
    assert TextBoxLayoutModel._line_structured_row_bands(bounds, pair) is None
    # Ragged left edges (nested or accidental numbering) stay merged.
    ragged = [row(100, "1: first"), row(112, "2: second", left=130.0), row(124, "3: third")]
    assert TextBoxLayoutModel._line_structured_row_bands(bounds, ragged) is None
    # Prose before the first marker means the box is not purely the list.
    led = [
        row(100, "The steps are as follows."),
        row(112, "1: first"),
        row(124, "2: second"),
        row(136, "3: third"),
    ]
    assert TextBoxLayoutModel._line_structured_row_bands(bounds, led) is None


def test_enumerated_bands_absorb_leading_formula_fragments():
    # DDPM Algorithm 2 rows 4-6 reach the splitter as one box starting
    # at the tall formula row: fraction numerators and oversized
    # brackets extract as fragment rows above the "4:" baseline, so
    # the first marker is not the first row. The fragments belong to
    # item 4; without absorbing them the three rows stay one glued
    # paragraph, reflow wraps the formula tail onto the "5:" line,
    # and "5:"/"6:" merge into it. Geometry is the real page's.
    lines = [
        (311.8, 138.2, 318.7, 147.2, "4:", 145.0, 0.0),
        (327.7, 138.0, 355.8, 148.0, "xt\u22121 =", 145.0, 0.0),
        (364.8, 136.7, 368.4, 142.7, "1", 141.3, 0.0),
        (359.5, 139.5, 373.1, 150.3, "\u221a\u03b1t", 148.1, 0.0),
        (376.4, 134.5, 381.9, 143.5, "\x10", 135.1, 0.0),
        (406.3, 136.5, 423.3, 143.5, "1\u2212\u03b1t", 141.2, 0.0),
        (467.7, 138.0, 490.3, 147.3, "+ \u03c3tz", 145.0, 0.0),
        (311.8, 151.1, 350.6, 160.2, "5: end for", 158.0, 0.0),
        (311.8, 161.0, 359.3, 170.3, "6: return x0", 168.0, 0.0),
    ]
    bands = TextBoxLayoutModel._line_structured_row_bands([311.3, 136.0, 490.8, 170.8], lines)
    assert bands is not None and len(bands) == 3
    assert bands[0][1] == 136.0 and bands[-1][3] == 170.8
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # Each numbered row's baseline sits inside its own band.
    for band, baseline in zip(bands, (145.0, 158.0, 168.0), strict=True):
        assert band[1] < baseline < band[3]


def test_algorithm_body_splits_into_per_line_bands():
    # An unnumbered algorithm body in one plain-text box: Require
    # labels and control lines anchor the pseudocode reading, ragged
    # right edges distinguish it from justified prose, and each
    # visual row becomes its own band so instructions and
    # annotations translate in place instead of the whole body
    # being retained as one glued paragraph.
    texts = [
        "Require: α: Stepsize",
        "Require: β1, β2: Exponential decay rates for the moment estimates",
        "m0 ← 0 (Initialize moment vector)",
        "while θt not converged do",
        "gt ← gradient (Get gradients)",
        "end while",
        "return θt (Resulting parameters)",
    ]
    lines = [
        (110.0, 100.0 + index * 11.0, 110.0 + len(text) * 4.0, 109.0 + index * 11.0, text)
        for index, text in enumerate(texts)
    ]
    bands = TextBoxLayoutModel._line_structured_row_bands([108.0, 98.0, 420.0, 180.0], lines)
    assert bands is not None and len(bands) == len(texts)
    assert bands[0][1] == 98.0 and bands[-1][3] == 180.0
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # Justified prose that merely mentions the same anchors is not
    # line-structured and stays one paragraph.
    prose_texts = [
        "We require: the stepsize decays while training proceeds and we",
        "return the final parameters when the loss has converged fully",
        "while noting that end while markers appear in the listing and",
        "the input: a minibatch. The output: probabilities for scoring.",
    ]
    prose = [
        (110.0, 100.0 + index * 11.0, 418.0, 109.0 + index * 11.0, text)
        for index, text in enumerate(prose_texts)
    ]
    assert TextBoxLayoutModel._line_structured_row_bands([108.0, 98.0, 420.0, 150.0], prose) is None


def test_row_band_boundary_keeps_hat_glyph_with_its_row():
    # Adam's algorithm rows sit on a 10.7pt pitch; the hat over the
    # next row's leading m reaches 7.5pt above its baseline (top at
    # 304.1 for the 311.6 baseline), while the row above keeps its
    # subscript anchors within 1.5pt below its 300.9 baseline. A
    # midway boundary (306.3) hands the hat to the row above, where
    # it becomes a trailing placeholder, defeats annotation
    # isolation, and the re-typeset row overprints its neighbours.
    # The boundary must sit below the subscript anchors and above
    # the hat top so each glyph stays in its own row's band.
    rows = [
        ("Require: α: Stepsize", 279.6),
        ("while θt not converged do", 290.3),
        ("vt ← β2 · vt−1 + (1 − β2) · g2t (Update biased second raw moment estimate)", 300.9),
        ("bmt ← mt/(1 − βt1) (Compute bias-corrected first moment estimate)", 311.6),
        ("bvt ← vt/(1 − βt2) (Compute bias-corrected second raw moment estimate)", 322.3),
        ("end while", 333.0),
    ]
    lines = [
        (124.3, baseline - 8.9, 124.3 + len(text) * 3.6, baseline + 3.2, text, baseline, 0.0)
        for text, baseline in rows
    ]
    bands = TextBoxLayoutModel._line_structured_row_bands([103.2, 268.0, 489.3, 340.0], lines)
    assert bands is not None and len(bands) == len(rows)
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    boundary = bands[2][3]
    assert 300.9 + 1.5 < boundary < 304.1


def test_italic_statement_block_splits_into_per_line_bands():
    # A theorem-style statement (italic prose, inline mathematics,
    # justified rows) reaches BabelDOC as one paragraph whose first
    # two visual lines merge into one IL line; formula grouping then
    # collects every formula glyph of the merged line into the first
    # placeholder and the statement loses its conditions. One band
    # per visual row keeps each formula with its own placeholder.
    texts = [
        "Theorem 4.1. Assume that the function ft has bounded ∥∇ft(θ)∥2 ≤ G,",
        "for all θ ∈ Rd and distance between any θt is bounded, ∥θn − θm∥2 ≤ D,",
        "and β1, β2 ∈ [0, 1) satisfy the stated bound for every step.",
        "Adam achieves the following guarantee, for all T ≥ 1.",
    ]

    def lines(italic):
        return [
            (
                105.0,
                100.0 + index * 11.0,
                490.0,
                109.0 + index * 11.0,
                text,
                108.0 + index * 11.0,
                italic,
            )
            for index, text in enumerate(texts)
        ]

    bands = TextBoxLayoutModel._line_structured_row_bands([102.0, 98.0, 494.0, 146.0], lines(0.95))
    assert bands is not None and len(bands) == len(texts)
    assert bands[0][1] == 98.0 and bands[-1][3] == 146.0
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # The same mathematics in roman prose is an ordinary paragraph:
    # its lines do not merge and it must keep reflowing as one row.
    assert (
        TextBoxLayoutModel._line_structured_row_bands([102.0, 98.0, 494.0, 146.0], lines(0.05))
        is None
    )
    # A statement cut by a page break can leave only its first two
    # rows on the page; those are exactly the rows that merge, so
    # two rows already qualify.
    two = lines(0.95)[:2]
    bands = TextBoxLayoutModel._line_structured_row_bands([102.0, 98.0, 494.0, 124.0], two)
    assert bands is not None and len(bands) == 2
    # Italic prose without inline mathematics (a quotation) also
    # stays one paragraph.
    quoted = [
        (105.0, 100.0 + index * 11.0, 490.0, 109.0 + index * 11.0, text, 108.0 + index * 11.0, 0.95)
        for index, text in enumerate(
            [
                "the method is straightforward to implement and is",
                "computationally efficient, has little memory use,",
                "and is well suited for problems with large data.",
            ]
        )
    ]
    assert (
        TextBoxLayoutModel._line_structured_row_bands([102.0, 98.0, 494.0, 135.0], quoted) is None
    )


def test_layout_model_splits_enumerated_text_box_on_real_page():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    for index, text in enumerate(
        ["1: repeat", "2: sample the input", "3: update the model", "4: until done"]
    ):
        source_page.insert_text((111.8, 110.0 + index * 10.0), text, fontsize=9)
    source_page.insert_text((111.8, 200.0), "Ordinary prose stays one paragraph.", fontsize=10)

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([111.3, 100.6, 300.0, 142.0], 0),
                Box([111.3, 190.0, 400.0, 205.0], 0),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert len(result.boxes) == 5
    bands = [box.xyxy for box in result.boxes[:4]]
    assert bands[0][1] == 100.6 and bands[-1][3] == 142.0
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    assert result.boxes[4].xyxy == [111.3, 190.0, 400.0, 205.0]


def test_source_prose_elsewhere_in_oversized_text_box_does_not_remove_formula():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([100.0, 100.0, 140.0, 120.0], 0),
                Box([80.0, 80.0, 300.0, 150.0], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                # The broad block rectangle covers the formula, but its only
                # word geometry is elsewhere inside the text detector box.
                return [(80.0, 80.0, 300.0, 150.0, "A separate prose sentence.", 0, 0)]
            assert kind == "words"
            return [(200.0, 110.0, 290.0, 125.0, "separate", 0, 0, 0)]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))

    assert [result.names[int(box.cls)] for box in result.boxes] == [
        "isolate_formula",
        "plain text",
    ]


def test_formula_carving_keeps_other_translatable_blocks_in_a_broad_text_detection():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([130.0, 100.0, 180.0, 120.0], 0),
                Box([80.0, 80.0, 300.0, 150.0], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (80.0, 80.0, 150.0, 150.0, "The theorem statement gives x.", 0, 0),
                    (200.0, 80.0, 300.0, 150.0, "A second prose passage.", 1, 0),
                ]
            assert kind == "words"
            return [
                (135.0, 105.0, 145.0, 115.0, "states", 0, 0, 0),
                (210.0, 105.0, 230.0, 115.0, "second", 1, 0, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))
    text_boxes = [box for box in result.boxes if result.names[int(box.cls)] == "plain text"]
    formula_boxes = [box for box in result.boxes if result.names[int(box.cls)] == "isolate_formula"]
    expected_prose_regions = {
        (79.5, 79.5, 150.5, 150.5),
        (199.5, 79.5, 300.5, 150.5),
    }

    assert {tuple(box.xyxy) for box in text_boxes} == expected_prose_regions
    assert formula_boxes
    assert all(
        TextBoxLayoutModel._overlap_area(box.xyxy, (79.5, 79.5, 150.5, 150.5)) == 0
        for box in formula_boxes
    )


def test_formula_suppression_requires_source_words_under_both_detector_boxes():
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([100.0, 100.0, 140.0, 120.0], 0),
                Box([80.0, 80.0, 300.0, 150.0], 1),
                Box([350.0, 100.0, 450.0, 150.0], 0),
                Box([380.0, 105.0, 420.0, 130.0], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "blocks":
                return [
                    (80.0, 80.0, 300.0, 150.0, "A prose block surrounding another region.", 0, 0),
                    (
                        350.0,
                        100.0,
                        450.0,
                        150.0,
                        "Text elsewhere inside a large formula box.",
                        1,
                        0,
                    ),
                ]
            assert kind == "words"
            # First block text is away from its formula. The second has a
            # word under the formula, but outside the detector's prose box.
            return [
                (200.0, 110.0, 290.0, 125.0, "surrounding", 0, 0, 0),
                (430.0, 110.0, 445.0, 120.0, "elsewhere", 1, 0, 0),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    _page, result = next(TextBoxLayoutModel(Model()).handle_document([], Document(), None, False))

    assert [result.names[int(box.cls)] for box in result.boxes] == [
        "isolate_formula",
        "plain text",
        "isolate_formula",
        "plain text",
    ]


def test_formula_suppression_uses_real_pymupdf_word_geometry():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    source_page.insert_text(
        (80.0, 110.0),
        "Readable prose continues as ordinary language.",
        fontsize=12.0,
    )
    source_page.insert_text(
        (80.0, 160.0),
        "Let x be the parameter in this expression.",
        fontsize=12.0,
    )
    words = source_page.get_text("words")
    readable_word = next(word for word in words if word[4] == "Readable")
    first_block = next(
        block for block in source_page.get_text("blocks") if "Readable prose" in block[4]
    )
    second_block = next(
        block for block in source_page.get_text("blocks") if "Let x be the parameter" in block[4]
    )
    line_words = sorted(
        (word for word in words if word[5] == readable_word[5] and word[6] == readable_word[6]),
        key=lambda word: word[7],
    )
    gap_pair = max(
        zip(line_words[:-1], line_words[1:], strict=True),
        key=lambda pair: float(pair[1][0]) - float(pair[0][2]),
    )
    gap_width = float(gap_pair[1][0]) - float(gap_pair[0][2])
    assert gap_width > 2.0
    gap_middle = (float(gap_pair[0][2]) + float(gap_pair[1][0])) / 2
    gap_formula_box = [
        gap_middle - 1.0,
        float(readable_word[1]),
        gap_middle + 1.0,
        float(readable_word[3]),
    ]
    variable_word = next(word for word in words if word[4] == "x")
    # The first detector pair overlaps an actual prose word and should
    # suppress a duplicate formula label. The gap formula lies inside the
    # real text block's bounds, but no word occupies the gap. The final
    # variable is part of a source-backed prose paragraph and belongs to that
    # text region rather than an overlapping formula detector.
    word_box = [
        float(readable_word[0]) - 0.5,
        float(readable_word[1]) - 0.5,
        float(readable_word[2]) + 0.5,
        float(readable_word[3]) + 0.5,
    ]

    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box(word_box, 0),
                Box(word_box, 1),
                Box(gap_formula_box, 0),
                Box(first_block[:4], 1),
                Box(
                    [
                        float(variable_word[0]) - 0.5,
                        float(variable_word[1]) - 0.5,
                        float(variable_word[2]) + 0.5,
                        float(variable_word[3]) + 0.5,
                    ],
                    0,
                ),
                Box(second_block[:4], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return len(document)

        def __getitem__(self, index):
            return document[index]

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert [result.names[int(box.cls)] for box in result.boxes] == [
        "plain text",
        "isolate_formula",
        "plain text",
        "plain text",
    ]


def test_inline_math_inside_source_prose_stays_in_text_regions():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    font_candidates = [
        os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "cambria.ttc"),
        os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    math_font = next(
        (
            path
            for path in font_candidates
            if os.path.isfile(path)
            and all(
                pymupdf.Font(fontfile=path).has_glyph(codepoint)
                for codepoint in (0x2212, 0x2264, 0x2260, 0x2297, 0x2081, 0x00B2)
            )
        ),
        None,
    )
    if not math_font:
        pytest.skip(
            "A system font containing the required Unicode math glyphs is required "
            "for this PDF geometry case."
        )
    source_page.insert_text(
        (80.0, 200.0),
        "We compute log p(y|x) before comparison.",
        fontsize=12.0,
    )
    source_page.insert_text(
        (80.0, 240.0),
        "We compare log x − y with baseline.",
        fontsize=12.0,
        fontname="MinusFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 280.0),
        "We compare log x ≤ y with baseline.",
        fontsize=12.0,
        fontname="MinusFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 320.0),
        "We compare log x ≠ y with baseline.",
        fontsize=12.0,
        fontname="MinusFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 360.0),
        "I earned an A+ grade on the test.",
        fontsize=12.0,
    )
    source_page.insert_text(
        (80.0, 400.0),
        "We compare log x ≤ −y with baseline.",
        fontsize=12.0,
        fontname="MinusFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 440.0),
        "We compare log x ⊗ (y) with baseline.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 480.0),
        "We compare log (x) ⊗ y with baseline.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 520.0),
        f"We compare log x{chr(0x2081)} {chr(0x2297)} y with baseline.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 560.0),
        f"We compare log x1 {chr(0x2297)} y with baseline.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 600.0),
        f"We compare log x{chr(0x00B2)} {chr(0x2297)} y with baseline.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 640.0),
        f"A {chr(0x2212)}3 {chr(0x00B0)}C change was observed.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 680.0),
        f"The temperature was {chr(0x2212)}3 {chr(0x00B0)}C, and it changes seasonally.",
        fontsize=12.0,
        fontname="MathFont",
        fontfile=math_font,
    )
    source_page.insert_text(
        (80.0, 720.0),
        f"We compare log x{chr(0x2212)}y with baseline.",
        fontsize=12.0,
        fontname="MinusFont",
        fontfile=math_font,
    )
    words = source_page.get_text("words")
    blocks = source_page.get_text("blocks")
    expression_block = next(block for block in blocks if "We compute log" in block[4])
    minus_block = next(
        block for block in blocks if "We compare log" in block[4].replace("\u00a0", " ")
    )
    inequality_block = next(block for block in blocks if "≤" in block[4])
    not_equal_block = next(block for block in blocks if "≠" in block[4])
    grade_block = next(block for block in blocks if "A+ grade" in block[4])
    signed_inequality_block = next(block for block in blocks if "−y" in block[4])
    grouped_operator_block = next(block for block in blocks if "⊗" in block[4])
    grouped_left_operator_block = next(
        block for block in blocks if "(x) ⊗ y" in block[4].replace("\u00a0", " ")
    )
    subscript_operator_block = next(
        block
        for block in blocks
        if f"x{chr(0x2081)} {chr(0x2297)} y" in block[4].replace("\u00a0", " ")
    )
    ascii_index_operator_block = next(
        block for block in blocks if f"x1 {chr(0x2297)} y" in block[4].replace("\u00a0", " ")
    )
    superscript_operator_block = next(
        block
        for block in blocks
        if f"x{chr(0x00B2)} {chr(0x2297)} y" in block[4].replace("\u00a0", " ")
    )
    article_negative_block = next(
        block for block in blocks if f"A {chr(0x2212)}3" in block[4].replace("\u00a0", " ")
    )
    prose_negative_block = next(
        block for block in blocks if "temperature was" in block[4].replace("\u00a0", " ")
    )
    compact_minus_block = next(
        block for block in blocks if f"x{chr(0x2212)}y" in block[4].replace("\u00a0", " ")
    )
    expression_words = [word for word in words if word[5] == expression_block[5]]
    minus_words = [word for word in words if word[5] == minus_block[5]]
    operator = next(word for word in expression_words if word[4] == "log")
    expression = next(word for word in expression_words if word[4] == "p(y|x)")
    minus_operator = next(word for word in minus_words if word[4] == "log")
    minus_expression_words = [word for word in minus_words if word[4] in {"x", "−", "y"}]
    assert [word[4] for word in minus_expression_words] == ["x", "−", "y"]
    inequality_words = [word for word in words if word[5] == inequality_block[5]]
    inequality_operator = next(word for word in inequality_words if word[4] == "log")
    inequality_expression_words = [word for word in inequality_words if word[4] in {"x", "≤", "y"}]
    assert [word[4] for word in inequality_expression_words] == ["x", "≤", "y"]
    not_equal_words = [word for word in words if word[5] == not_equal_block[5]]
    not_equal_operator = next(word for word in not_equal_words if word[4] == "log")
    not_equal_expression_words = [word for word in not_equal_words if word[4] in {"x", "≠", "y"}]
    assert [word[4] for word in not_equal_expression_words] == ["x", "≠", "y"]
    grade_words = [word for word in words if word[5] == grade_block[5]]
    grade_start = next(word for word in grade_words if word[4] == "A+")
    grade_end = next(word for word in grade_words if word[4] == "grade")
    signed_inequality_words = [word for word in words if word[5] == signed_inequality_block[5]]
    signed_inequality_operator = next(word for word in signed_inequality_words if word[4] == "log")
    signed_inequality_expression = [
        word for word in signed_inequality_words if word[4] in {"x", "≤", "−y"}
    ]
    assert [word[4] for word in signed_inequality_expression] == ["x", "≤", "−y"]
    grouped_operator_words = [word for word in words if word[5] == grouped_operator_block[5]]
    grouped_operator = next(word for word in grouped_operator_words if word[4] == "log")
    grouped_expression = [word for word in grouped_operator_words if word[4] in {"x", "⊗", "(y)"}]
    assert [word[4] for word in grouped_expression] == ["x", "⊗", "(y)"]
    grouped_left_words = [word for word in words if word[5] == grouped_left_operator_block[5]]
    grouped_left_operator = next(word for word in grouped_left_words if word[4] == "log")
    grouped_left_expression = [word for word in grouped_left_words if word[4] in {"(x)", "⊗", "y"}]
    assert [word[4] for word in grouped_left_expression] == ["(x)", "⊗", "y"]
    subscript_words = [word for word in words if word[5] == subscript_operator_block[5]]
    subscript_operator = next(word for word in subscript_words if word[4] == "log")
    subscript_expression = [
        word for word in subscript_words if word[4] in {f"x{chr(0x2081)}", "⊗", "y"}
    ]
    assert [word[4] for word in subscript_expression] == [f"x{chr(0x2081)}", "⊗", "y"]
    ascii_index_words = [word for word in words if word[5] == ascii_index_operator_block[5]]
    ascii_index_operator = next(word for word in ascii_index_words if word[4] == "log")
    ascii_index_expression = [word for word in ascii_index_words if word[4] in {"x1", "⊗", "y"}]
    assert [word[4] for word in ascii_index_expression] == ["x1", "⊗", "y"]
    superscript_words = [word for word in words if word[5] == superscript_operator_block[5]]
    superscript_operator = next(word for word in superscript_words if word[4] == "log")
    superscript_expression = [
        word for word in superscript_words if word[4] in {f"x{chr(0x00B2)}", "⊗", "y"}
    ]
    assert [word[4] for word in superscript_expression] == [f"x{chr(0x00B2)}", "⊗", "y"]
    article_negative_words = [word for word in words if word[5] == article_negative_block[5]]
    article_word = next(word for word in article_negative_words if word[4] == "A")
    article_negative_value = next(
        word for word in article_negative_words if word[4].startswith(chr(0x2212))
    )
    prose_negative_words = [word for word in words if word[5] == prose_negative_block[5]]
    prose_negative_left = next(word for word in prose_negative_words if word[4] == "was")
    prose_negative_value = next(
        word for word in prose_negative_words if word[4].startswith(chr(0x2212))
    )
    compact_minus_words = [word for word in words if word[5] == compact_minus_block[5]]
    compact_minus_operator = next(word for word in compact_minus_words if word[4] == "log")
    compact_minus_expression = next(
        word for word in compact_minus_words if word[4] == f"x{chr(0x2212)}y"
    )
    formula_boxes = [
        [
            float(operator[0]),
            float(operator[1]),
            float(expression[2]),
            float(expression[3]),
        ],
        [
            float(minus_operator[0]),
            float(minus_operator[1]),
            float(minus_expression_words[-1][2]),
            float(minus_expression_words[-1][3]),
        ],
        [
            float(inequality_operator[0]),
            float(inequality_operator[1]),
            float(inequality_expression_words[-1][2]),
            float(inequality_expression_words[-1][3]),
        ],
        [
            float(not_equal_operator[0]),
            float(not_equal_operator[1]),
            float(not_equal_expression_words[-1][2]),
            float(not_equal_expression_words[-1][3]),
        ],
        [
            float(grade_start[0]),
            float(grade_start[1]),
            float(grade_end[2]),
            float(grade_end[3]),
        ],
        [
            float(signed_inequality_operator[0]),
            float(signed_inequality_operator[1]),
            float(signed_inequality_expression[-1][2]),
            float(signed_inequality_expression[-1][3]),
        ],
        [
            float(grouped_operator[0]),
            float(grouped_operator[1]),
            float(grouped_expression[-1][2]),
            float(grouped_expression[-1][3]),
        ],
        [
            float(grouped_left_operator[0]),
            float(grouped_left_operator[1]),
            float(grouped_left_expression[-1][2]),
            float(grouped_left_expression[-1][3]),
        ],
        [
            float(subscript_operator[0]),
            float(subscript_operator[1]),
            float(subscript_expression[-1][2]),
            float(subscript_expression[-1][3]),
        ],
        [
            float(ascii_index_operator[0]),
            float(ascii_index_operator[1]),
            float(ascii_index_expression[-1][2]),
            float(ascii_index_expression[-1][3]),
        ],
        [
            float(superscript_operator[0]),
            float(superscript_operator[1]),
            float(superscript_expression[-1][2]),
            float(superscript_expression[-1][3]),
        ],
        [
            float(article_word[0]),
            float(article_word[1]),
            float(article_negative_value[2]),
            float(article_negative_value[3]),
        ],
        [
            float(prose_negative_left[0]),
            float(prose_negative_left[1]),
            float(prose_negative_value[2]),
            float(prose_negative_value[3]),
        ],
        [
            float(compact_minus_operator[0]),
            float(compact_minus_operator[1]),
            float(compact_minus_expression[2]),
            float(compact_minus_expression[3]),
        ],
    ]

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box(formula_boxes[0], 0),
                Box(expression_block[:4], 1),
                Box(formula_boxes[1], 0),
                Box(minus_block[:4], 1),
                Box(formula_boxes[2], 0),
                Box(inequality_block[:4], 1),
                Box(formula_boxes[3], 0),
                Box(not_equal_block[:4], 1),
                Box(formula_boxes[4], 0),
                Box(grade_block[:4], 1),
                Box(formula_boxes[5], 0),
                Box(signed_inequality_block[:4], 1),
                Box(formula_boxes[6], 0),
                Box(grouped_operator_block[:4], 1),
                Box(formula_boxes[7], 0),
                Box(grouped_left_operator_block[:4], 1),
                Box(formula_boxes[8], 0),
                Box(subscript_operator_block[:4], 1),
                Box(formula_boxes[9], 0),
                Box(ascii_index_operator_block[:4], 1),
                Box(formula_boxes[10], 0),
                Box(superscript_operator_block[:4], 1),
                Box(formula_boxes[11], 0),
                Box(article_negative_block[:4], 1),
                Box(formula_boxes[12], 0),
                Box(prose_negative_block[:4], 1),
                Box(formula_boxes[13], 0),
                Box(compact_minus_block[:4], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert len(result.boxes) == 14
    assert all(result.names[int(box.cls)] == "plain text" for box in result.boxes)


def test_parenthetical_plural_does_not_count_as_formula_syntax():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    source_page.insert_text(
        (80.0, 200.0),
        "The method(s) in this section use the same settings.",
        fontsize=12.0,
    )
    source_page.insert_text(
        (80.0, 240.0),
        "We verify the address(es) for each case.",
        fontsize=12.0,
    )
    source_page.insert_text(
        (80.0, 280.0),
        "We group the category(ies) by topic.",
        fontsize=12.0,
    )
    words = source_page.get_text("words")
    method_block = next(
        block for block in source_page.get_text("blocks") if "The method(s)" in block[4]
    )
    address_block = next(
        block for block in source_page.get_text("blocks") if "address(es)" in block[4]
    )
    category_block = next(
        block for block in source_page.get_text("blocks") if "category(ies)" in block[4]
    )
    method = next(word for word in words if word[4] == "method(s)")
    address = next(word for word in words if word[4] == "address(es)")
    category = next(word for word in words if word[4] == "category(ies)")
    formula_boxes = [
        [float(method[0]), float(method[1]), float(method[2]), float(method[3])],
        [float(address[0]), float(address[1]), float(address[2]), float(address[3])],
        [float(category[0]), float(category[1]), float(category[2]), float(category[3])],
    ]

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [
                Box(formula_boxes[0], 0),
                Box(method_block[:4], 1),
                Box(formula_boxes[1], 0),
                Box(address_block[:4], 1),
                Box(formula_boxes[2], 0),
                Box(category_block[:4], 1),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert [result.names[int(box.cls)] for box in result.boxes] == [
        "plain text",
        "plain text",
        "plain text",
    ]


def test_inline_function_call_is_not_overlaid_on_its_source_prose():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    source_page.insert_text(
        (80.0, 200.0),
        "We evaluate log(x) for each parameter.",
        fontsize=12.0,
    )
    words = source_page.get_text("words")
    block = next(
        block for block in source_page.get_text("blocks") if "We evaluate log(x)" in block[4]
    )
    function = next(word for word in words if word[4] == "log(x)")
    formula_box = [
        float(function[0]),
        float(function[1]),
        float(function[2]),
        float(function[3]),
    ]

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "isolate_formula", 1: "plain text"}

        def __init__(self):
            self.boxes = [Box(formula_box, 0), Box(block[:4], 1)]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert [result.names[int(box.cls)] for box in result.boxes] == ["plain text"]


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


def test_pdf_link_restore_maps_duplicate_anchor_text_to_source_positions(tmp_path):
    source = pymupdf.open()
    source.new_page()
    source.new_page()
    first = source[0]
    first.insert_text((72, 72), "See paper and paper.")
    first.insert_text((72, 100), "Appendix A")
    first_paper, second_paper = first.search_for("paper")
    first.insert_link(
        {"kind": pymupdf.LINK_URI, "from": first_paper, "uri": "https://a.example/paper"}
    )
    first.insert_link(
        {"kind": pymupdf.LINK_URI, "from": second_paper, "uri": "https://b.example/paper"}
    )
    source[1].insert_text((72, 72), "Appendix A")
    appendix = first.search_for("Appendix A")[0]
    first.insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": appendix, "page": 1, "to": pymupdf.Point(72, 72)}
    )
    source_path = tmp_path / "source-links.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page()
    output.new_page()
    page = output[0]
    page.insert_text((72, 72), "See paper and paper.")
    page.insert_text((72, 100), "Appendix A")
    page.insert_text((72, 120), "查看论文并查看论文。")
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": page.search_for("paper")[0],
            "uri": "https://a.example/paper",
        }
    )
    output_path = tmp_path / "output-links.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"bilingual": output_path},
        first_source_page=0,
    )["bilingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert sorted(link["uri"] for link in links if link["kind"] == pymupdf.LINK_URI) == [
        "https://a.example/paper",
        "https://b.example/paper",
    ]
    # The output page is not a preserved-source bilingual geometry, so
    # the internal link is located by its anchor text like the URIs.
    internal = [link for link in links if link["kind"] == pymupdf.LINK_GOTO]
    assert len(internal) == 1
    assert internal[0]["page"] == 1
    assert metrics["restored_links"] == 2
    assert metrics["internal_links_restored"] == 1
    assert metrics["internal_links_not_restored"] == 0
    assert metrics["skipped_links"] == 0
    assert metrics["unmatched_links"] == 0


def test_bilingual_pdf_restores_page_mapped_internal_links(tmp_path):
    source = pymupdf.open()
    source.new_page(width=612, height=792)
    source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "Cover")
    source[1].insert_text((72, 72), "See Appendix A and [12]")
    source.new_page(width=612, height=792)
    source[2].insert_text((72, 72), "Appendix A")
    source[1].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[1].search_for("Appendix A")[0],
            "page": 2,
            "to": pymupdf.Point(72, 72),
        }
    )
    source[1].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[1].search_for("[12]")[0],
            "page": 2,
            "to": pymupdf.Point(72, 100),
        }
    )
    source_path = tmp_path / "internal-link-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page(width=1224, height=792)
    output.new_page(width=1224, height=792)
    first, second = output[0], output[1]
    first.insert_text((72, 72), "See Appendix A and [12]")
    first.insert_text((684, 72), "查看附录 A")
    second.insert_text((72, 72), "Appendix A")
    second.insert_text((684, 72), "附录 A")
    output_path = tmp_path / "internal-link-bilingual.pdf"
    output.save(output_path)
    output.close()
    monolingual = pymupdf.open()
    monolingual.new_page(width=612, height=792)
    monolingual.new_page(width=612, height=792)
    monolingual[0].insert_text((72, 72), "参见附录 A 与 [12]", fontname="china-s")
    monolingual[1].insert_text((72, 72), "附录 A", fontname="china-s")
    monolingual_path = tmp_path / "internal-link-monolingual.pdf"
    monolingual.save(monolingual_path)
    monolingual.close()

    metrics = restore_source_links(
        source_path,
        {"bilingual": output_path, "monolingual": monolingual_path},
        first_source_page=1,
    )
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    with pymupdf.open(monolingual_path) as translated:
        monolingual_links = translated[0].get_links()

    assert len(links) == 2
    assert all(link["kind"] == pymupdf.LINK_GOTO for link in links)
    assert {link["page"] for link in links} == {1}
    # The monolingual text reflowed, so its internal links are located
    # by anchor text: the citation marker survives translation and is
    # restored with the selected-page destination mapping, while the
    # translated-away "Appendix A" anchor is reported, not pasted onto
    # unrelated text.
    assert len(monolingual_links) == 1
    assert monolingual_links[0]["kind"] == pymupdf.LINK_GOTO
    assert monolingual_links[0]["page"] == 1
    assert tuple(monolingual_links[0]["to"]) == (72.0, 100.0)
    assert metrics["bilingual"]["internal_links_restored"] == 2
    assert metrics["bilingual"]["internal_links_not_restored"] == 0
    assert metrics["monolingual"]["internal_links_restored"] == 1
    assert metrics["monolingual"]["internal_links_not_restored"] == 1
    assert metrics["monolingual"]["skipped_links"] == 0


def test_monolingual_internal_links_match_fullwidth_anchors_one_to_one(tmp_path):
    # Translated text renders equation references with full-width
    # parentheses, and the same marker can point at different targets
    # from different positions; occurrences are pooled across
    # punctuation spellings and assigned one-to-one by position.
    source = pymupdf.open()
    for _ in range(3):
        source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "Eq. (5) and later Eq. (5) again")
    first, second = source[0].search_for("(5)")
    source[0].insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": first, "page": 1, "to": pymupdf.Point(72, 72)}
    )
    source[0].insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": second, "page": 2, "to": pymupdf.Point(72, 72)}
    )
    source_path = tmp_path / "fullwidth-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    for _ in range(3):
        output.new_page(width=612, height=792)
    output[0].insert_text((72, 72), "式（5）与后文式（5）", fontname="china-s")
    output_path = tmp_path / "fullwidth-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(source_path, {"monolingual": output_path}, first_source_page=0)[
        "monolingual"
    ]
    with pymupdf.open(output_path) as restored:
        links = sorted(restored[0].get_links(), key=lambda link: link["from"].x0)
    assert [link["page"] for link in links] == [1, 2]
    assert metrics["internal_links_restored"] == 2
    assert metrics["internal_links_not_restored"] == 0


def test_monolingual_weak_fragment_internal_link_is_not_pasted_across_the_page(tmp_path):
    # The source rect covers only the fragment "4)" of "(Section 4)".
    # The sole occurrence in the translation is the equation number
    # "(4)" in the far corner, a different referent; a weak fragment
    # is only trusted near its source position, so the link is
    # reported unrestored instead of pasted onto the equation.
    source = pymupdf.open()
    source.new_page(width=612, height=792)
    source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "See (Section 4) for details")
    source[0].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[0].search_for("4)")[0],
            "page": 1,
            "to": pymupdf.Point(72, 72),
        }
    )
    source_path = tmp_path / "weak-fragment-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page(width=612, height=792)
    output.new_page(width=612, height=792)
    output[0].insert_text((500, 720), "(4)")
    output_path = tmp_path / "weak-fragment-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(source_path, {"monolingual": output_path}, first_source_page=0)[
        "monolingual"
    ]
    with pymupdf.open(output_path) as restored:
        assert not restored[0].get_links()
    assert metrics["internal_links_restored"] == 0
    assert metrics["internal_links_not_restored"] == 1


def test_source_toc_is_restored_page_mapped_only_when_output_has_none(tmp_path):
    source = pymupdf.open()
    for _ in range(4):
        source.new_page(width=612, height=792)
    source.set_toc(
        [
            [1, "1 Introduction", 1],
            [2, "1.1 Detail", 2],
            [1, "2 Method", 3],
            [1, "3 Results", 4],
        ]
    )
    source_path = tmp_path / "toc-source.pdf"
    source.save(source_path)
    source.close()

    # Selected pages 2-3 of the source: entries outside the selection
    # are dropped and the surviving sub-entry's level is clamped.
    monolingual = pymupdf.open()
    monolingual.new_page(width=612, height=792)
    monolingual.new_page(width=612, height=792)
    monolingual_path = tmp_path / "toc-monolingual.pdf"
    monolingual.save(monolingual_path)
    monolingual.close()

    bilingual = pymupdf.open()
    bilingual.new_page(width=1224, height=792)
    bilingual.new_page(width=1224, height=792)
    bilingual.set_toc([[1, "Existing outline", 1]])
    bilingual_path = tmp_path / "toc-bilingual.pdf"
    bilingual.save(bilingual_path)
    bilingual.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": monolingual_path, "bilingual": bilingual_path},
        first_source_page=1,
    )
    with pymupdf.open(monolingual_path) as restored:
        assert restored.get_toc() == [[1, "1.1 Detail", 1], [1, "2 Method", 2]]
    with pymupdf.open(bilingual_path) as restored:
        assert restored.get_toc() == [[1, "Existing outline", 1]]
    assert metrics["monolingual"]["toc_entries_restored"] == 2
    assert metrics["bilingual"]["toc_entries_restored"] == 0


def test_pdf_link_restore_does_not_spread_one_link_over_all_matching_text(tmp_path):
    source = pymupdf.open()
    source_page = source.new_page()
    source_page.insert_text((72, 72), "See paper and paper.")
    source_page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": source_page.search_for("paper")[0],
            "uri": "https://example.org/paper",
        }
    )
    source_path = tmp_path / "one-source-link.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output_page = output.new_page()
    output_page.insert_text((72, 72), "See paper and paper.")
    output_path = tmp_path / "two-visible-anchors.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": output_path},
        first_source_page=0,
    )["monolingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert [link["uri"] for link in links] == ["https://example.org/paper"]
    assert metrics["restored_links"] == 1
    assert metrics["unmatched_links"] == 0


def test_pdf_link_restore_anchor_ignores_text_outside_link_rect(tmp_path):
    # Real link rects can overlap the line above; the anchor text must
    # come from inside the rect only, or the search in the translated
    # PDF (where that neighbouring text differs) never matches.
    source = pymupdf.open()
    source_page = source.new_page()
    source_page.insert_text((72, 72), "Previous line words here")
    source_page.insert_text((72, 100), "See https://example.com/faq now")
    url_rect = source_page.search_for("https://example.com/faq")[0]
    tall_rect = pymupdf.Rect(url_rect.x0, url_rect.y0 - 15, url_rect.x1, url_rect.y1)
    source_page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": tall_rect, "uri": "https://example.com/faq"}
    )
    source_path = tmp_path / "tall-link-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output_page = output.new_page()
    output_page.insert_text((72, 72), "完全不同的上一行文字")
    output_page.insert_text((72, 100), "见 https://example.com/faq 说明")
    output_path = tmp_path / "tall-link-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": output_path},
        first_source_page=0,
    )["monolingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert [link["uri"] for link in links] == ["https://example.com/faq"]
    assert metrics["restored_links"] == 1
    assert metrics["unmatched_links"] == 0


def test_literal_duplicate_beside_marker_is_dropped_not_repaired():
    markers = {"⟪SVC1⟫": "ResNet-50", "⟪SVC2⟫": "4"}
    # A literal copy glued to its marker occupies the slot the marker
    # restores, so removing it cannot change the sentence. This used
    # to fail the identifier gate and burn repair requests on dense
    # paragraphs (CLIP generalization).
    assert _drop_literal_marker_duplicates("使用 ResNet-50⟪SVC1⟫ 模型", markers) == (
        "使用 ⟪SVC1⟫ 模型"
    )
    assert _drop_literal_marker_duplicates("使用⟪SVC1⟫ ResNet-50 模型", markers) == (
        "使用⟪SVC1⟫ 模型"
    )
    assert _drop_literal_marker_duplicates("第⟪SVC2⟫4 页", markers) == "第⟪SVC2⟫ 页"
    # Parenthesised copies beside the marker are the same slot too,
    # including hyphen-free spellings and multiplier suffixes.
    assert _drop_literal_marker_duplicates("训练⟪SVC1⟫（ResNet-50）模型", markers) == (
        "训练⟪SVC1⟫模型"
    )
    assert _drop_literal_marker_duplicates("训练 ResNet50（⟪SVC1⟫）模型", markers) == (
        "训练 ⟪SVC1⟫模型"
    )
    assert _drop_literal_marker_duplicates("效率提升⟪SVC2⟫（4x）", markers) == "效率提升⟪SVC2⟫"
    # A distant copy carries its own semantic role: deleting it to
    # satisfy a count check leaves a dangling fragment ("即  的四倍
    # 模型", "效率提升 x") while the gate passes. It stays in place,
    # the numeric/identifier gate rejects the restored text, and the
    # bounded repair is told which literals to remove by rewriting.
    distant = "训练⟪SVC1⟫，即 ResNet-50 的四倍模型"
    assert _drop_literal_marker_duplicates(distant, markers, "train ⟪SVC1⟫") == distant
    assert _duplicated_literals(distant, markers, "train ⟪SVC1⟫") == ["ResNet-50"]
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "train the ResNet-50 model",
            restore(distant, markers),
        )
    multiplier = "⟪SVC2⟫X 效率提升 4x"
    assert _drop_literal_marker_duplicates(multiplier, markers, "⟪SVC2⟫X efficiency") == multiplier
    assert _duplicated_literals(multiplier, markers, "⟪SVC2⟫X efficiency") == ["4x"]
    # An unprotected literal in the source is real text: never
    # dropped and never named as duplication.
    kept = "ResNet-50 与⟪SVC1⟫"
    assert _drop_literal_marker_duplicates(kept, markers, "ResNet-50 and ⟪SVC1⟫") == kept
    assert _duplicated_literals(kept, markers, "ResNet-50 and ⟪SVC1⟫") == []
    # Tagged originals are layout, never stripped as literals.
    tagged = {"⟪SVC3⟫": "<style>ResNet-50</style>"}
    assert _drop_literal_marker_duplicates("⟪SVC3⟫ResNet-50", tagged) == "⟪SVC3⟫ResNet-50"


def test_mathematical_ellipses_are_not_expanded_as_contents_leaders():
    source = "Let X = (x1, x2, . . . , xn) and H = (h1, h2, . . . , hn)."
    translated = "令 X = (x1, x2, . . . , xn)，H = (h1, h2, . . . , hn)。"

    assert _render_dotted_leaders(source, translated) == translated


def test_circled_stage_numbers_are_not_parsed_as_contents_page_numbers():
    source = (
        "<style id='1'>2.1 Method</style><style id='3'>❶</style>"
        "<style id='5'>2.2 Stage</style><style id='7'>2</style>"
        "<style id='9'>2.3 Training</style><style id='11'>3</style>"
    )
    translated = (
        source.replace("2.1 Method", "2.1 方法")
        .replace("2.2 Stage", "2.2 阶段")
        .replace("2.3 Training", "2.3 训练")
    )

    assert _render_dotted_leaders(source, translated) == translated


def test_detached_author_requires_affiliation_in_original_block():
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 100), "Feng Liu\nThe University of Melbourne")
        page.insert_text((60, 210), "Related Work\nThe University of Melbourne")
        page.insert_text((60, 310), "John Doe")
        assert _document_labels(document) == {"feng liu"}


def test_failed_split_merge_recovers_from_part_outputs(tmp_path):
    # Real DPO run: BabelDOC's split merger logged its exception and
    # returned None for one output after a complete 27-page
    # translation, and the task failed OUTPUT_MISSING with no
    # evidence. The part PDFs are complete on disk; concatenating
    # them rebuilds the merged output.
    work = tmp_path / "work" / "source"
    for index, pages in ((0, 20), (1, 7)):
        part_dir = work / f"part_{index}_output"
        part_dir.mkdir(parents=True)
        name = (
            f"input.part{index}.zh-CN.mono.pdf"
            if index == 0
            else f"input.part{index}.no_watermark.zh-CN.mono.pdf"
        )
        with pymupdf.open() as document:
            for page_number in range(pages):
                page = document.new_page()
                page.insert_text((60, 100), f"part {index} page {page_number}")
            document.save(part_dir / name)
    merged = _merge_part_outputs(
        tmp_path / "work", tmp_path / "output", "monolingual", "source", "zh-CN"
    )
    assert merged is not None and merged.name == "source.zh-CN.mono.pdf"
    with pymupdf.open(merged) as document:
        assert document.page_count == 27
        assert "part 0 page 0" in document[0].get_text()
        assert "part 1 page 6" in document[26].get_text()
    # A kind with no part files, and a single-part layout, do not
    # fabricate an output.
    assert (
        _merge_part_outputs(tmp_path / "work", tmp_path / "output", "bilingual", "source", "zh-CN")
        is None
    )


def test_engine_error_capture_keeps_babeldoc_error_records():
    import logging

    capture = _EngineErrorCapture()
    logger = logging.getLogger("babeldoc.test_capture")
    logger.addHandler(capture)
    try:
        logger.error("Error merging monolingual PDFs: boom")
        logger.warning("not an error")
    finally:
        logger.removeHandler(capture)
    assert capture.records == ["Error merging monolingual PDFs: boom"]


def _run_worker_with_engine_error(tmp_path, monkeypatch, capsys, *, with_parts):
    # Controlled engine: yields the merge-stage error event the real
    # DPO run produced at Save PDF 99.1%, after logging through the
    # babeldoc logger. parse_only keeps provider/translator out; the
    # recovery and evidence paths under test are shared.
    import asyncio
    import json
    import logging

    import scisvc.worker as worker

    job = tmp_path / "job"
    (job / "output").mkdir(parents=True)
    (job / "work").mkdir()
    with pymupdf.open() as document:
        for _ in range(3):
            page = document.new_page()
            page.insert_text((60, 100), "Source page text for the worker test.")
        document.save(job / "source.pdf")
    if with_parts:
        for index, pages in ((0, 2), (1, 1)):
            part_dir = job / "work" / "source" / f"part_{index}_output"
            part_dir.mkdir(parents=True)
            with pymupdf.open() as document:
                for _ in range(pages):
                    page = document.new_page()
                    page.insert_text((60, 100), "Translated part page.")
                document.save(part_dir / f"input.part{index}.zh-CN.mono.pdf")

    class FakeConfig:
        def __init__(self, **kwargs):
            pass

        @staticmethod
        def create_max_pages_per_part_split_strategy(pages):
            return None

    async def fake_translate(config):
        logging.getLogger("babeldoc").error("Error merging monolingual PDFs: boom")
        yield {"type": "error", "error": "merge failed"}

    monkeypatch.setattr(worker, "TrackingTranslationConfig", FakeConfig)
    monkeypatch.setattr(worker.DocLayoutModel, "load_onnx", staticmethod(lambda: object()))
    monkeypatch.setattr(worker, "async_translate", fake_translate)
    payload = {
        "job_dir": str(job),
        "source_path": str(job / "source.pdf"),
        "output_dir": str(job / "output"),
        "work_dir": str(job / "work"),
        "max_pdf_bytes": 10_000_000,
        "max_pdf_pages": 100,
        "max_output_bytes": 10_000_000,
        "source_language": "en",
        "target_language": "zh-CN",
        "outputs": ["monolingual"],
        "parse_only": True,
    }
    exit_code = asyncio.run(worker.run(payload))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return exit_code, events[-1]


def test_engine_error_recovers_from_complete_part_outputs(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_engine_error(tmp_path, monkeypatch, capsys, with_parts=True)
    assert exit_code == 0
    assert event["type"] == "complete"
    metrics = event["metrics"]
    assert metrics["output_recovered_from_parts"] == ["monolingual"]
    assert metrics["recovered_after_engine_failure"] == "TRANSLATION_FAILED"
    assert metrics["engine_error"] == "merge failed"
    assert metrics["engine_error_log"] == ["Error merging monolingual PDFs: boom"]


def test_engine_error_without_parts_keeps_error_evidence(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_engine_error(
        tmp_path, monkeypatch, capsys, with_parts=False
    )
    assert exit_code == 2
    assert event["type"] == "failed"
    assert event["code"] == "TRANSLATION_FAILED"
    # Evidence collected inside the engine try must reach the failure
    # event; collecting only in finally lost it to the snapshot order.
    assert event["metrics"]["engine_error"] == "merge failed"
    assert event["metrics"]["engine_error_log"] == ["Error merging monolingual PDFs: boom"]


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

        def get_text(self, kind):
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
        boxes = [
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

        def get_text(self, kind):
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
    list(model.handle_document([], [DocumentPage()] * 6, None, False))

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


def test_snap_edges_recovers_hanging_indent_entry_and_identifier():
    # Adam bibliography geometry: entry box left edge at the
    # continuation margin (107.8) cuts "Kingma," (105.0-135.3); the
    # right edge cuts "arXiv:1206.1106," (428.8-490.3). Both edges
    # snap to the word boundary; untouched edges stay put.
    words = [
        (105.0, 569.8, 135.3, 580.3, "Kingma,", 19, 0, 0),
        (114.7, 580.0, 200.0, 590.0, "continuation", 19, 1, 0),
        (428.8, 171.2, 490.3, 181.7, "arXiv:1206.1106,", 5, 0, 0),
    ]
    left, right = TextBoxLayoutModel._snap_edges((107.8, 565.0, 492.5, 595.0), words, [], 595.0)
    assert left == 104.5
    assert right == 492.5
    left, right = TextBoxLayoutModel._snap_edges((102.4, 165.0, 470.0, 190.0), words, [], 595.0)
    assert left == 102.4
    assert right == 490.8


def test_snap_edges_ignores_neighbour_tip_far_word_and_other_row():
    box = (317.0, 279.0, 446.0, 292.0)
    words = [
        # Neighbouring column word tipping 3pt across the edge: less
        # than a third inside, never captured.
        (260.0, 282.0, 320.0, 291.0, "prediction", 0, 0, 0),
        # A word on another row does not move this box's edge.
        (300.0, 320.0, 340.0, 330.0, "elsewhere", 1, 0, 0),
        # Expansion beyond the cap is not an edge correction.
        (280.0, 282.0, 340.0, 291.0, "wideword", 2, 0, 0),
    ]
    assert TextBoxLayoutModel._snap_edges(box, words, [], 612.0) == (317.0, 446.0)
    # No words, no correction.
    assert TextBoxLayoutModel._snap_edges(box, [], [], 612.0) == (317.0, 446.0)


def test_snap_edges_stops_at_column_gutter_midpoint():
    # Even a qualifying cut word cannot pull the edge past the
    # midpoint toward a disjoint neighbouring text box.
    words = [(295.0, 102.0, 335.0, 112.0, "crossing", 0, 0, 0)]
    left, right = TextBoxLayoutModel._snap_edges(
        (317.0, 100.0, 446.0, 114.0), words, [(52.0, 100.0, 296.0, 114.0)], 612.0
    )
    assert left == (296.0 + 317.0) / 2
    assert right == 446.0


def _dedupe_entries(*specs):
    return [(bounds, conf) for bounds, conf in specs]


def test_dedupe_deletes_container_when_entries_cover_its_words():
    # Bibliography page shape: whole-region box plus one box per
    # entry covering the region's words between them.
    entries = _dedupe_entries(
        ((102.0, 332.0, 494.0, 751.0), 0.48),
        ((104.0, 336.0, 491.0, 450.0), 0.65),
        ((104.0, 457.0, 491.0, 620.0), 0.62),
        ((104.0, 624.0, 491.0, 748.0), 0.58),
    )
    words = [
        (110.0, 340.0, 160.0, 350.0, "Amari,", 0, 0, 0),
        (110.0, 500.0, 160.0, 510.0, "Hinton,", 1, 0, 0),
        (110.0, 700.0, 160.0, 710.0, "Pascanu,", 2, 0, 0),
    ]
    assert TextBoxLayoutModel._dedupe_plain_text_boxes(entries, words) == [1, 2, 3]


def test_dedupe_deletes_contained_boxes_when_coverage_is_partial():
    # Region box plus a few entry boxes: the entries cover only part
    # of the words, so they would only steal glyphs (the identifier
    # dot) from the region paragraph.
    entries = _dedupe_entries(
        ((102.0, 114.0, 492.0, 356.0), 0.74),
        ((102.0, 144.0, 490.0, 165.0), 0.38),
        ((102.0, 170.0, 490.0, 191.0), 0.31),
    )
    words = [
        (110.0, 150.0, 160.0, 160.0, "Roux,", 0, 0, 0),
        (428.0, 171.0, 490.0, 181.0, "arXiv:1206.1106,", 1, 0, 0),
        (110.0, 240.0, 160.0, 250.0, "Schaul,", 2, 0, 0),
        (110.0, 320.0, 160.0, 330.0, "Zeiler,", 3, 0, 0),
    ]
    assert TextBoxLayoutModel._dedupe_plain_text_boxes(entries, words) == [0]


def test_dedupe_keeps_single_inset_and_disjoint_boxes():
    entries = _dedupe_entries(
        ((100.0, 100.0, 490.0, 300.0), 0.95),
        ((120.0, 120.0, 200.0, 140.0), 0.40),
        ((100.0, 320.0, 490.0, 500.0), 0.96),
    )
    assert TextBoxLayoutModel._dedupe_plain_text_boxes(entries, []) == [0, 1, 2]


def test_dedupe_near_duplicate_keeps_higher_confidence():
    entries = _dedupe_entries(
        ((104.5, 728.2, 491.3, 748.3), 0.408),
        ((103.2, 728.2, 490.8, 748.3), 0.333),
        ((104.5, 624.9, 490.8, 665.5), 0.585),
    )
    assert TextBoxLayoutModel._dedupe_plain_text_boxes(entries, []) == [0, 2]


def _hanging_entry_lines():
    lines = []
    baseline = 130.0
    for entry in range(5):
        lines.append(
            (
                105.0,
                baseline - 9.0,
                490.0,
                baseline + 2.0,
                f"Author{entry}, A. A reference entry title here.",
                baseline,
                0.0,
            )
        )
        lines.append(
            (114.7, baseline + 0.7, 300.0, baseline + 11.7, "Venue, 2012.", baseline + 9.7, 0.0)
        )
        baseline += 27.0
    return lines


def test_hanging_indent_entries_split_into_entry_bands():
    bands = TextBoxLayoutModel._line_structured_row_bands(
        (102.0, 114.0, 492.0, 356.0), _hanging_entry_lines()
    )
    assert bands is not None
    assert len(bands) == 5
    # Bands tile the original box.
    assert bands[0][1] == 114.0
    assert bands[-1][3] == 356.0
    for upper, lower in zip(bands, bands[1:], strict=False):
        assert upper[3] == lower[1]


def test_body_prose_paragraph_is_not_hanging_indent_bands():
    # First-line indent is the opposite pattern; uniform margin with
    # no entry gaps is ordinary prose. Neither splits.
    lines = [
        (114.7, 110.0, 490.0, 121.0, "First line of a body paragraph here.", 119.0, 0.0),
    ] + [
        (
            105.0,
            120.0 + 10.6 * index,
            490.0,
            131.0 + 10.6 * index,
            "Continuation of the same body paragraph text.",
            129.6 + 10.6 * index,
            0.0,
        )
        for index in range(8)
    ]
    assert (
        TextBoxLayoutModel._line_structured_row_bands((102.0, 104.0, 492.0, 220.0), lines) is None
    )


def test_caption_slices_merge_only_across_an_open_sentence():
    # A caption sliced after its first line (source-region
    # shrinking over per-block regions, CLIP Figure 2 / Table 1)
    # rejoins when the text shows one open sentence across the
    # boundary. A complete one-line caption above a body paragraph
    # the detector box over-extended over (CLIP Figure 6) stays
    # separate, as do panel headings and side-by-side captions.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    names = {0: "figure_caption", 1: "table_caption", 2: "plain text"}
    boxes = [
        Box([54.4, 232.7, 290.1, 242.7], 0),
        Box([54.6, 243.6, 291.1, 319.4], 0),
        # Panel heading caption box inside the figure, far above.
        Box([56.3, 68.6, 137.3, 76.3], 0),
        # Table caption sliced mid-word, remainder listed first.
        Box([54.9, 145.5, 291.1, 188.4], 1),
        Box([54.4, 134.6, 291.4, 144.6], 1),
        # Complete caption over a body paragraph: no merge.
        Box([54.9, 305.7, 291.0, 314.7], 0),
        Box([55.4, 316.8, 289.6, 391.5], 0),
        # Side-by-side captions in two columns never merge.
        Box([54.0, 450.0, 290.0, 480.0], 0),
        Box([306.0, 450.0, 542.0, 480.0], 0),
    ]
    blocks = [
        (
            54.9,
            233.0,
            290.0,
            242.0,
            "Figure 2. CLIP is much more efficient at zero-shot transfer",
            0,
            0,
        ),
        (
            55.4,
            245.0,
            290.0,
            318.0,
            "than our image caption baseline. Although highly expressive,",
            1,
            0,
        ),
        (56.3, 68.6, 137.3, 76.3, "(1) Contrastive pre-training", 2, 0),
        (
            55.4,
            146.0,
            290.0,
            187.0,
            "fication results. CLIP improves performance on all datasets.",
            3,
            0,
        ),
        (
            54.9,
            135.0,
            290.0,
            144.0,
            "Table 1. Comparing CLIP to prior zero-shot image classi-",
            4,
            0,
        ),
        (
            54.9,
            305.7,
            291.0,
            314.7,
            "Figure 6. Zero-shot CLIP outperforms few-shot linear probes.",
            5,
            0,
        ),
        (
            55.4,
            316.8,
            289.6,
            391.5,
            "Zero-shot CLIP matches the average performance of a probe.",
            6,
            0,
        ),
        (54.0, 452.0, 290.0, 478.0, "Figure 7. Left panel shows the", 7, 0),
        (306.0, 452.0, 542.0, 478.0, "accuracy of the right panel.", 8, 0),
    ]
    merged = TextBoxLayoutModel._merge_caption_boxes(boxes, names, blocks)
    figure = [box.xyxy for box in merged if box.cls == 0]
    table = [box.xyxy for box in merged if box.cls == 1]
    assert [54.4, 232.7, 291.1, 319.4] in figure
    assert [56.3, 68.6, 137.3, 76.3] in figure
    assert [54.9, 305.7, 291.0, 314.7] in figure
    assert [55.4, 316.8, 289.6, 391.5] in figure
    assert [54.0, 450.0, 290.0, 480.0] in figure
    assert [306.0, 450.0, 542.0, 480.0] in figure
    assert len(figure) == 6
    assert table == [[54.4, 134.6, 291.4, 188.4]]


def test_shrunk_caption_slices_rejoin_before_paragraph_building():
    # End to end through handle_document: the detector bounds the
    # caption as one box, source-region shrinking slices it at the
    # extraction-block boundary after the lead-in line, and the
    # slices rejoin into one caption box.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "figure_caption", 1: "isolate_formula", 2: "plain text"}
        boxes = [
            Box([54.0, 230.0, 291.0, 320.0], 0),
            Box([54.0, 100.0, 291.0, 130.0], 1),
            Box([54.0, 340.0, 291.0, 420.0], 2),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 0})()
            yield page, Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "words":
                return [
                    (54.0, 232.0, 120.0, 242.0, "Figure", 0, 0, 0),
                    (125.0, 232.0, 290.0, 242.0, "transfer", 0, 0, 1),
                    (54.0, 244.0, 120.0, 254.0, "than", 1, 0, 0),
                    (125.0, 244.0, 290.0, 318.0, "baseline.", 1, 0, 1),
                    (54.0, 345.0, 290.0, 415.0, "Body", 2, 0, 0),
                ]
            assert kind == "blocks"
            return [
                (
                    54.0,
                    232.0,
                    290.0,
                    242.0,
                    "Figure 2. The model transfers much more efficiently",
                    0,
                    0,
                ),
                (
                    54.0,
                    244.0,
                    290.0,
                    318.0,
                    "than the caption baseline on every dataset here.",
                    1,
                    0,
                ),
                (
                    54.0,
                    345.0,
                    290.0,
                    415.0,
                    "Body prose that continues the discussion of results.",
                    2,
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
    _page, result = next(model.handle_document(["p"], Document(), None, False))
    captions = [box.xyxy for box in result.boxes if box.cls == 0]
    assert len(captions) == 1
    assert captions[0][1] <= 232.0 and captions[0][3] >= 318.0


def _run_worker_with_post_engine_failure(tmp_path, monkeypatch, capsys, failure):
    # Controlled engine that finishes, then a post-engine step raises:
    # the Adam shape, where tracking inspection threw after Save PDF
    # and the task read as an opaque ENGINE_WORKER_FAILED.
    import asyncio
    import json

    import scisvc.worker as worker

    job = tmp_path / "job"
    (job / "output").mkdir(parents=True)
    (job / "work").mkdir()
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 100), "Source page text for the worker test.")
        document.save(job / "source.pdf")
        document.save(job / "output" / "source.zh-CN.mono.pdf")

    class FakeConfig:
        def __init__(self, **kwargs):
            pass

        @staticmethod
        def create_max_pages_per_part_split_strategy(pages):
            return None

    class FakeResult:
        mono_pdf_path = str(job / "output" / "source.zh-CN.mono.pdf")
        dual_pdf_path = None
        peak_memory_usage = 0

    async def fake_translate(config):
        yield {"type": "finish", "translate_result": FakeResult()}

    def failing_restore(*args, **kwargs):
        raise failure

    monkeypatch.setattr(worker, "TrackingTranslationConfig", FakeConfig)
    monkeypatch.setattr(worker.DocLayoutModel, "load_onnx", staticmethod(lambda: object()))
    monkeypatch.setattr(worker, "async_translate", fake_translate)
    monkeypatch.setattr(worker, "restore_source_links", failing_restore)
    payload = {
        "job_dir": str(job),
        "source_path": str(job / "source.pdf"),
        "output_dir": str(job / "output"),
        "work_dir": str(job / "work"),
        "max_pdf_bytes": 10_000_000,
        "max_pdf_pages": 100,
        "max_output_bytes": 10_000_000,
        "source_language": "en",
        "target_language": "zh-CN",
        "outputs": ["monolingual"],
        "parse_only": True,
    }
    exit_code = asyncio.run(worker.run(payload))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return exit_code, events[-1]


def test_post_engine_service_error_reports_code_stage_and_safe_details(
    tmp_path, monkeypatch, capsys
):
    import json

    failure = ServiceError(
        "PROTECTED_CONTENT_MISMATCH",
        "The PDF engine changed a protected formula placeholder.",
        422,
        details={
            "missing_numeric_tokens": {"2010": 1},
            "failed_source_sample": "paper text that must not persist",
        },
    )
    exit_code, event = _run_worker_with_post_engine_failure(tmp_path, monkeypatch, capsys, failure)
    assert exit_code == 2
    assert event["type"] == "failed"
    # The defined terminal code survives instead of collapsing into
    # ENGINE_WORKER_FAILED, with stage and numeric-only details.
    assert event["code"] == "PROTECTED_CONTENT_MISMATCH"
    assert event["error_type"] == "ServiceError"
    worker_failure = event["metrics"]["worker_failure"]
    assert worker_failure["stage"] == "link_restore"
    assert worker_failure["exception_type"] == "ServiceError"
    assert worker_failure["error_code"] == "PROTECTED_CONTENT_MISMATCH"
    assert worker_failure["error_details"] == {"missing_numeric_tokens": {"2010": 1}}
    assert "paper text that must not persist" not in json.dumps(event)


def test_post_engine_unexpected_error_reports_stage(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_post_engine_failure(
        tmp_path, monkeypatch, capsys, RuntimeError("boom with paper text")
    )
    assert exit_code == 2
    assert event["code"] == "ENGINE_WORKER_FAILED"
    assert event["error_type"] == "RuntimeError"
    worker_failure = event["metrics"]["worker_failure"]
    assert worker_failure["stage"] == "link_restore"
    assert worker_failure["exception_type"] == "RuntimeError"
    assert "boom" not in str(event)
