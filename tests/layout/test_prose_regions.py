import pymupdf
import pytest

from scisvc.translation.geometry import (
    overlap_area,
)
from scisvc.translation.layout import TextBoxLayoutModel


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
        assert all(overlap_area(box.xyxy, text_boxes[0].xyxy) == 0 for box in formula_boxes)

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
    assert all(overlap_area(box.xyxy, prose_bounds) == 0 for box in formula_boxes)
    assert any(overlap_area(box.xyxy, separate_formula_bounds) > 0 for box in formula_boxes)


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
    assert all(overlap_area(box.xyxy, text_boxes[0].xyxy) == 0 for box in formula_boxes)
    assert any(overlap_area(box.xyxy, (152.0, 102.0, 170.0, 115.0)) > 0 for box in formula_boxes)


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
    assert all(overlap_area(box.xyxy, prose_bounds) == 0 for box in formula_boxes)
    assert any(overlap_area(box.xyxy, [440.0, 120.0, 460.0, 140.0]) > 0 for box in formula_boxes)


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
    assert overlap_area(prose[0].xyxy, function[:4]) >= (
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
