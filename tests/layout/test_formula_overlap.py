import pymupdf

from scisvc.translation.geometry import (
    engine_bounds,
    overlap_area,
)
from scisvc.translation.layout import TextBoxLayoutModel


def test_finite_definition_below_fraction_keeps_denominator_out_of_prose():
    from types import SimpleNamespace

    from scisvc.translation.formula_boxes import split_display_leads

    words = [
        (10, 60, 35, 70, "where"),
        (38, 60, 45, 70, "s"),
        (47, 60, 54, 70, "="),
        (56, 60, 65, 70, "∑"),
        (65, 65, 110, 72, "c∈{A,B}"),
        (111, 60, 130, 70, "p(c)."),
        (134, 60, 152, 70, "For"),
        (154, 60, 195, 70, "additional"),
        (10, 73, 58, 83, "examples,"),
        (64, 73, 109, 83, "consider"),
    ]
    formula = pymupdf.Rect(58, 36, 151, 59)

    def regions(rows, stack):
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[9, 60, 200, 84])]
        )
        split_display_leads(result, rows, stack)
        return [(result.names[r.cls], engine_bounds(r.xyxy)) for r in result.boxes]

    boxes = regions(words, [formula])
    assert len(boxes) == 4
    math = next(rect for kind, rect in boxes if kind == "isolate_formula")
    assert not overlap_area(math, formula)
    for x, y, r, b, value in words:
        hits = [
            kind
            for kind, box in boxes
            if box[0] < (x + r) / 2 < box[2] and box[1] < (y + b) / 2 < box[3]
        ]
        assert hits == ["isolate_formula" if 38 <= x <= 111 and y < 73 else "plain text"], value
    assert len(regions(words, [])) == 1
    assert len(regions(words, [pymupdf.Rect(58, 35, 151, 50)])) == 1
    assert len(regions([*words[:4], (65, 60, 110, 70, "c∈{A,B}"), *words[5:]], [formula])) == 1
    assert len(regions([*words[:4], (65, 65, 110, 72, "word"), *words[5:]], [formula])) == 1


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
        overlap_area(engine_bounds(box.xyxy), (79.5, 79.5, 150.5, 150.5)) == 0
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


def test_detached_equation_number_recovers_only_unclaimed_multilevel_display():
    from types import SimpleNamespace

    from scisvc.translation.formula_boxes import recover_numbered_displays

    def boxes(number="(7)", operator="=", occupied=False, stacked=True):
        result = SimpleNamespace(
            names={0: "plain text", 1: "formula_caption"},
            boxes=[
                SimpleNamespace(cls=0, xyxy=[10, 20, 220, 50]),
                SimpleNamespace(cls=1, xyxy=[205, 64, 220, 74]),
                SimpleNamespace(cls=0, xyxy=[10, 90, 220, 130]),
            ],
        )
        if occupied:
            result.boxes.append(SimpleNamespace(cls=0, xyxy=[50, 66, 102, 74]))
        words = [
            (55, 65, 88, 73, "score"),
            (92, 65, 102, 73, operator),
            (113, 65, 130, 73, "X"),
            (205, 64, 220, 74, number),
        ]
        if stacked:
            words.extend([(118, 57, 123, 63, "N"), (115, 75, 128, 82, "k=1")])
        recover_numbered_displays(result, words)
        recover_numbered_displays(result, words)
        return [b.xyxy for b in result.boxes if result.names[b.cls] == "isolate_formula"]

    assert boxes() == [[55, 57, 130, 82]]
    assert not boxes(number="A")
    assert not boxes(operator="by")
    assert not boxes(occupied=True)
    assert not boxes(stacked=False)
