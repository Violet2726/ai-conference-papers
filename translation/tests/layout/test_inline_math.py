import os
from types import SimpleNamespace

import pymupdf
import pytest

from scisvc.inspection.pages import OutputPages
from scisvc.translation.document import DocumentContext
from scisvc.translation.formula_boxes import glyph_lines, protect_variable_groups
from scisvc.translation.layout import TextBoxLayoutModel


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


def mark_page(document, *, dual=False, loose=False):
    page = document.new_page(width=400 if dual else 200, height=230)
    for x in (0, 200) if dual else (0,):
        page.insert_text((20 + x, 25), "Quality measurements and feature vectors", fontsize=7)
        for y in (60, 90):
            dx = 47 if loose and y == 90 and (not dual or x) else 0
            page.insert_text((34 + x + dx, y - 3), "^", fontsize=11)
            page.insert_text((34 + x, y), "f", fontname="tiit", fontsize=11)
        page.insert_text((33 + x, 117), "´", fontsize=11)
        page.insert_text((33 + x, 120), "Avila", fontsize=11)
        page.insert_text((33 + x, 150), "x^k", fontsize=11)
        page.insert_text((33 + x, 177), "^", fontsize=11, render_mode=3)
        page.insert_text((33 + x, 180), "k", fontsize=11)
    return page


def test_keep_only_overprinted_variables_together():
    result = SimpleNamespace(
        names={1: "plain text"}, boxes=[SimpleNamespace(xyxy=[0, 0, 200, 200], cls=1)]
    )
    with pymupdf.open() as doc:
        protect_variable_groups(result, list(glyph_lines(mark_page(doc), ink=True)), [])
    assert [result.names[b.cls] for b in result.boxes] == ["plain text", "formula", "formula"]
    for box, y in zip(result.boxes[1:], (60, 90), strict=True):
        assert pymupdf.Point(35, y - 3) in pymupdf.Rect(box.xyxy)
        assert pymupdf.Point(35, y) in pymupdf.Rect(box.xyxy)


@pytest.mark.parametrize("kind", ["monolingual", "bilingual"])
def test_count_repeated_attached_marks_in_the_translated_half_only(tmp_path, kind):
    with pymupdf.open() as doc:
        mark_page(doc)
        source = DocumentContext.read(doc).source
    assert source.accents == {1: {("^", "f"): 2}}
    for loose in (False, True):
        path = tmp_path / f"{loose}.pdf"
        with pymupdf.open() as doc:
            mark_page(doc, dual=kind == "bilingual", loose=loose)
            doc.save(path)
        rendered = OutputPages.read(path, source, kind, False)
        assert rendered.unverified_accents == ([1] if loose else [])


def test_display_padding_never_takes_parentheses_from_a_neighbouring_sentence():
    from scisvc.translation.formula_boxes import separate_formulas
    from scisvc.translation.geometry import engine_bounds

    # Extraction joins prose to both neighbouring equations in one block.
    boxes = [
        SimpleNamespace(cls=0, xyxy=[5, 17.6, 40, 29]),
        SimpleNamespace(cls=1, xyxy=[15, 5, 60, 17.1]),
        SimpleNamespace(cls=1, xyxy=[15, 29.9, 60, 44]),
    ]
    words = [(6, 18.5, 19, 29, "For", 0), (21, 18.5, 38, 29, "f(x)", 0)]
    block = (5, 5, 60, 44, "a=b\nFor f(x)\nc=d", 0)
    result = SimpleNamespace(names={0: "plain text", 1: "isolate_formula"}, boxes=boxes)
    separate_formulas(result, [block], words, {0})
    upper, lower = [engine_bounds(b.xyxy) for b in result.boxes if b.cls == 1]
    assert 17 <= upper[3] <= 18.5
    assert 29 <= lower[1] <= 30


def test_reflow_binds_a_displaced_accent_in_reading_order_without_touching_other_letters(tmp_path):
    from scisvc.translation.rules import repair_reflow

    def write(path, *, detached=False, duplicate=False, shared=False):
        with pymupdf.open() as doc:
            p = doc.new_page(width=300, height=200)
            p.insert_font(fontname="helv")
            p.insert_font(fontname="tiit")
            body = (
                "BT /tiit 10 Tf 1 0 0 1 24 98 Tm <66> Tj "
                + ("/helv 10 Tf 1 0 0 1 72 120 Tm <5E> Tj " if detached else "")
                + "/helv 10 Tf 1 0 0 1 96 98 Tm <6266> Tj "
                + ("" if detached else "/helv 10 Tf 1 0 0 1 157 101 Tm <5E> Tj ")
                + "/tiit 10 Tf 1 0 0 1 157 98 Tm <66> Tj "
                + ("1 0 0 1 210 98 Tm <66> Tj " if duplicate else "")
                + "ET"
            )
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, body.encode())
            p.set_contents(stream)
            if shared:
                doc.copy_page(0)
            context = DocumentContext.read(doc).source
            doc.save(path)
            return context

    source = tmp_path / "paper.pdf"
    output = tmp_path / "translated.pdf"
    context = write(source)
    assert context.accents == {1: {("^", "f"): 1}}
    write(output, detached=True)
    assert repair_reflow(source, output, context) == 1
    assert repair_reflow(source, output, context) == 0
    with pymupdf.open(source) as ref, pymupdf.open(output) as doc:
        assert doc[0].get_pixmap().digest == ref[0].get_pixmap().digest
        assert doc[0].get_text() == ref[0].get_text()

    # Neither an extra candidate nor a stream used on another page can
    # support an unambiguous repair.
    for shared in (False, True):
        context = write(source, shared=shared)
        write(output, detached=True, duplicate=not shared, shared=shared)
        before = output.read_bytes()
        assert repair_reflow(source, output, context) == 0
        assert output.read_bytes() == before


def test_tall_vector_and_its_assignment_cannot_split_between_text_rows():
    from scisvc.translation.formula_boxes import reserve_matrices

    def piece(x, y, c):
        return ({"c": c, "origin": (x, y + 7), "bbox": (x, y, x + 4, y + 10)}, {})

    left = [[piece(54, i * 9 + 12, c)] for i, c in enumerate("⎡⎢⎢⎢⎣")]
    right = [[piece(72, i * 9 + 12, c)] for i, c in enumerate("\uf8f9\uf8fa\uf8fa\uf8fa\uf8fb")]
    rows = [[piece(45, 31, "=")], [piece(62, 54, "7")]]

    def regions(lines):
        result = SimpleNamespace(
            names={1: "plain text"}, boxes=[SimpleNamespace(xyxy=[12, 12, 120, 39], cls=1)]
        )
        reserve_matrices(result, lines, [pymupdf.Rect(30, 30, 43, 40)])
        return [r.xyxy for r in result.boxes if result.names[r.cls] == "isolate_formula"]

    assert regions(left + right + rows) == [[54, 12, 76, 64], [30, 30, 49, 41]]
    assert not regions(left + right[:-1] + rows)
    assert not regions(left + [[piece(72, i * 9 + 30, c)] for i, c in enumerate("⎤⎥⎥⎥⎦")] + rows)


def test_detached_accents_require_unchanged_formula_context_when_other_variables_reorder(
    monkeypatch,
):
    from scisvc.translation import accents

    def glyph(c, x):
        return accents.Glyph(("math", c), (x, 100), 10)

    m, a, n, b = glyph("^", 20), glyph("x", 20), glyph("~", 120), glyph("y", 120)
    suffix = [glyph(c, 26 + 5 * i) for i, c in enumerate("123")]
    x, y = glyph("x", 60), glyph("y", 80)
    source = [m, a, *suffix, x, y, n, b]
    target = [glyph("^", 5), a, *suffix, y, x, n, b]

    def pair(g):
        return ({"c": g.key[1], "origin": g.at}, {"font": g.key[0], "size": g.size})

    monkeypatch.setattr(accents, "_wide_pairs", lambda _: [])
    monkeypatch.setattr(accents, "glyph_lines", lambda _: [None])
    monkeypatch.setattr(
        accents, "accent_pairs", lambda _, left=0: [(pair(m), pair(a)), (pair(n), pair(b))]
    )
    monkeypatch.setattr(accents, "glyphs", lambda doc, *_: doc)
    assert accents.reattachments(source, target) == {target[0]: (a, a.at)}
    target[2] = glyph("5", 26)
    assert not accents.reattachments(source, target)
    # A reordered base at the accent itself has no trustworthy placement.
    uncertain = [glyph("^", 5), y, *suffix, x, a, n, b]
    assert not accents.reattachments(source, uncertain)


def test_fraction_arguments_keep_their_fences_across_extraction_lines():
    from scisvc.translation.formula_boxes import _fraction_arguments

    def glyph(c, x, y):
        return {"c": c, "origin": (x, y), "bbox": (x, y - 7, x + 4, y)}, {"size": 10}

    first = [glyph("(", 10, 20), glyph("1", 15, 16)]
    second = [glyph("2", 15, 24), glyph(",", 21, 20), glyph("0", 27, 20)]
    end = [glyph(")", 32, 20), glyph("a", 38, 20)]
    fractions = [pymupdf.Rect(15, 9, 19, 24)]
    lines = [first, second, end]
    assert list(_fraction_arguments(lines, fractions)) == [pymupdf.Rect(10, 9, 36, 24)]
    product = [first, [second[0], glyph("×", 21, 20), second[-1]], end]
    assert list(_fraction_arguments(product, fractions)) == [pymupdf.Rect(10, 9, 36, 24)]
    assert not list(_fraction_arguments(lines, [pymupdf.Rect(55, 9, 59, 24)]))
    assert not list(_fraction_arguments([first, second, [glyph(")", 32, 33)]], fractions))
    assert not list(_fraction_arguments([first, second, [glyph("a", 30, 20)], end], fractions))


def test_fraction_width_uses_attached_scripts_but_not_a_neighbouring_word():
    from scisvc.translation.formula_boxes import stacked_formulas

    def glyph(text, x, y, size, gap=False):
        char = {
            "c": text,
            "bbox": (x, y - size, x + size / 2, y),
            "origin": (x, y),
            "synthetic": gap,
        }
        return char, {"size": size}

    # The operator gap belongs to the index, unlike the gap before the base.
    numerator = [
        glyph("u", 5, 54, 10),
        glyph(" ", 10, 54, 8, True),
        glyph("P", 12, 50, 8),
        glyph("j", 16, 46, 5),
        glyph(" ", 18.5, 46, 5, True),
        glyph("+", 19.5, 46, 5),
        glyph("1", 22, 46, 5),
    ]
    bottom = [glyph("Q", 16.25, 59, 8)]
    rule = [(12, 24.5, 50)]
    assert list(stacked_formulas([numerator, bottom], rule)) == [pymupdf.Rect(12, 41, 24.5, 59)]
    assert not list(stacked_formulas([numerator], rule))
    # A subscript set on the right fence determines the denominator's width.
    for end in (")", "∥"):
        bottom = [glyph("Q", 12, 59, 8), glyph(end, 16, 59, 8), glyph("p", 20, 62, 5)]
        assert list(stacked_formulas([[glyph("x", 15, 50, 8)], bottom], [(12, 22.5, 50)])) == [
            pymupdf.Rect(12, 42, 22.5, 62)
        ]


def test_text_matrix_lookup_requires_a_unique_origin_across_rounding_boundaries():
    import pytest

    from scisvc.translation.graphics import _origin_lookup

    # A glyph drawn at x=63.115011 is reported at x=675.114990 in a
    # 612pt bilingual spread. Rounding each coordinate loses the match.
    origin = (675.114990 - 612, 316.974762)
    locate = _origin_lookup({origin: "d"})
    assert locate(63.115011, 316.974760) == "d"
    assert locate(63.117, 316.974760) is None
    conflict = _origin_lookup({origin: "d", (63.1155, 316.9748): "other"})
    with pytest.raises(ValueError, match="Ambiguous"):
        conflict(63.115011, 316.974760)


def test_cropped_page_rebinds_the_accent_and_moves_only_the_requested_run():
    from collections import Counter

    from scisvc.translation.graphics import (
        glyphs,
        move_glyph_runs,
        restore_accents,
        variable_accents,
    )

    def printed(document, x):
        page = document.new_page(width=300, height=200)
        page.set_cropbox(pymupdf.Rect(13, 11, 288, 181))
        page.insert_font(fontname="helv")
        ref = document.get_new_xref()
        document.update_object(ref, "<<>>")
        document.update_stream(
            ref,
            (
                f"BT /helv 12 Tf 1 0 0 1 {x} 143 Tm <5e> Tj "
                "/helv 12 Tf 1 0 0 1 64 140 Tm <58> Tj 1 0 0 1 120 140 Tm <41> Tj ET"
            ).encode(),
        )
        page.set_contents(ref)
        return page

    with pymupdf.open() as original, pymupdf.open() as reflow:
        source, page = printed(original, 64), printed(reflow, 35)
        uses = Counter(page.get_contents())
        expected = Counter(pair for pair, _ in variable_accents(source))
        assert expected == {("^", "X"): 1}
        assert not list(variable_accents(page))
        assert restore_accents(source, page, expected, uses) == 1
        assert glyphs(page) == glyphs(source)
        assert move_glyph_runs(page, [(pymupdf.Rect(105, 47, 111, 52), 3, 4)], uses) == 1
        first, second, last = glyphs(source)
        assert glyphs(page) == [first, second, last._replace(at=(110, 53))]
        assert page.cropbox == source.cropbox


def test_tex_wide_hat_needs_an_embedded_name_and_a_math_base(monkeypatch):
    from scisvc.translation import accents

    def span(face, c, gid, x, y, w):
        return {"font": face, "size": 10, "chars": [(ord(c), gid, (x, y), (x, y - 10, x + w, y))]}

    seen = [span("MSBM10", "\ufffd", 3, 126, 114, 23), span("CMSY10", "∇", 24, 108, 120, 8)]
    page = SimpleNamespace(
        get_fonts=lambda: [(8, "pfa", "Type1", "ABCDEF+MSBM10", "F64", "")],
        get_texttrace=lambda: seen,
        parent=SimpleNamespace(extract_font=lambda ref: ("", "", "", b"embedded")),
    )
    monkeypatch.setattr(accents.pdf, "Font", lambda **kw: SimpleNamespace(this=None, glyph_count=5))
    monkeypatch.setattr(
        accents.mupdf, "fz_get_glyph_name2", lambda f, gid: "hatwider" if gid == 3 else "sum"
    )
    assert accents.wide_accents(page) == {("\ufffd", "∇"): 1}
    assert not accents.wide_accents(page, 200)
    seen[1] = span("CMSY10", "∇", 24, 350, 130, 8)
    assert not accents.wide_accents(page)
    seen[1] = span("CMSY10", "∇", 24, 108, 120, 8)
    seen[0] = span("MSBM10", "\ufffd", 1, 126, 114, 23)
    assert not accents.wide_accents(page)


def test_wide_accents_follow_complete_reordered_runs_without_guessing():
    from scisvc.translation.accents import Glyph, _accent_moves

    def glyph(c, x, y=60):
        return Glyph(("font", c), (x, y), 10)

    def group(text, x):
        return [glyph(c, x + 6 * i) for i, c in enumerate(text)]

    p, q = glyph("^", 60, 54), glyph("^", 132, 54)
    a, b = group("∇zLQ1", 50), group("LQ123", 123)
    old = [glyph("(", 45), p, *a, glyph("(", 118), q, *b]
    v, w = glyph("^", 9, 40), glyph("^", 29, 40)
    c, d = group("∇zLQ1", 220), group("LQ123", 110)
    pairs = [(p, a[0]), (q, b[0])]
    new = [v, w, glyph("(", 105), *d, glyph("(", 215), *c]
    assert _accent_moves(old, new, pairs, None, True) == {
        v: (c[0], (230, 54)),
        w: (d[0], (119, 54)),
    }
    assert not _accent_moves(old, new + [glyph("(", 310), *group("LQ123", 315)], pairs, None, True)
    broken = [*new[:-1], glyph("1", 246)]
    assert not _accent_moves(old, broken, pairs, None, True)


def test_fenced_math_keeps_its_separators_across_script_lines():
    from scisvc.translation.formula_boxes import argument_groups

    # The last subscript is on a new extraction line, but on the same
    # printed baseline. Text after the second argument must stay editable.
    math = {"size": 10, "font": "STIXMath"}
    roman = {"size": 10, "font": "Times"}
    small = {"size": 7, "font": "STIXMath"}

    def run(x, y, value, face):
        return [
            (
                {
                    "c": ch,
                    "origin": (x + 5 * i, y),
                    "bbox": (x + 5 * i, y - 7, x + 5 * i + 5, y + 1),
                },
                face,
            )
            for i, ch in enumerate(value)
        ]

    left = (
        run(10, 20, "(", roman)
        + run(15, 20, "f", math)
        + run(20, 20, "(x)", math)
        + run(35, 20, ",", roman)
        + run(40, 20, "g", math)
        + run(45, 17, "2", small)
    )
    right = run(45, 22, "k", small) + run(50, 20, ") which remains", roman)
    inner, box = argument_groups([left, right])
    assert (27, 18) in inner and (37, 18) not in inner
    assert (37, 18) in box and (48, 19) in box and (57, 18) not in box
    assert list(argument_groups([left, run(45, 33, "k)", math)])) == [inner]
    assert not list(argument_groups([run(10, 20, "(training, testing)", roman)]))
    multi = (
        run(10, 20, "(transform(", roman)
        + run(65, 20, "x", math)
        + run(70, 20, "), rank(", roman)
        + run(110, 20, "p", math)
        + run(115, 20, "))", roman)
    )
    [outer] = argument_groups([multi])
    assert (121, 18) in outer and (28, 18) in outer
    assert not list(argument_groups([run(10, 20, "(A, 2025)", roman)]))
    assert len(list(argument_groups([run(10, 20, "[-1, -0.5, 0, 1]", roman)]))) == 1
    assert list(argument_groups([left, run(120, 20, "k)", math)])) == [inner]


def test_a_synthetic_gap_must_still_have_an_attached_script():
    from scisvc.translation.formula_boxes import script_groups

    body = {"size": 10, "flags": 0}
    small = {"size": 7, "flags": 0}
    base = {"origin": (20, 50), "c": "K", "bbox": (20, 42, 28, 51)}
    gap = {"origin": (28, 50), "c": " ", "bbox": (28, 48, 30, 51), "synthetic": True}
    index = {"origin": (30, 52), "c": "j", "bbox": (30, 46, 34, 53)}

    def matched(gap, index):
        return [name for _, name, _ in script_groups([(base, body), (gap, small), (index, small)])]

    assert matched(gap, index) == ["Kj"]
    assert not matched(dict(gap, synthetic=False), index)
    assert not matched(gap, dict(index, bbox=(40, 46, 43, 53)))
    assert not matched(gap, dict(index, origin=(30, 50)))


def test_extension_font_cannot_reserve_the_instruction_below():
    from scisvc.translation.formula_boxes import protect_variable_groups

    mark = {"origin": (20, 46), "c": "\ufffd", "bbox": (20, 43, 28, 61)}
    base = {"origin": (20, 50), "c": "A", "bbox": (20, 42, 28, 51)}
    font = {"font": "MathItalic", "size": 10, "flags": 2}
    row = [(mark, dict(font, font="Extension")), (base, font)]
    result = SimpleNamespace(
        names={0: "list_item"}, boxes=[SimpleNamespace(cls=0, xyxy=[10, 37, 200, 52])]
    )
    protect_variable_groups(result, [row], [])
    (box,) = [b.xyxy for b in result.boxes if result.names[b.cls] == "formula"]
    assert box[1] <= 40 and box[3] <= 51


def test_nested_arguments_keep_math_evidence_past_numbers_and_ellipsis():
    from scisvc.translation.formula_boxes import argument_groups

    text = "(x, Φ(x), ···, Φ(y), 0)"
    roman = {"font": "Times", "size": 10}
    line = [
        ({"c": c, "origin": (x, 25), "bbox": (x, 17, x + 4, 27)}, roman)
        for x, c in zip(range(0, len(text) * 4, 4), text, strict=True)
    ]
    *_, outer = list(argument_groups([line]))
    assert outer.x0 == 1 and outer.x1 == 4 * len(text) - 1


def test_rebind_only_an_ordered_index_with_identical_relative_geometry():
    from collections import Counter

    from scisvc.translation.accents import Glyph, _scripted_accents

    def element(c, x, y, size=10):
        return Glyph(("font", c), (x, y), size)

    mark = element("ˆ", 20, 18)
    first = element("A", 20, 20)
    index = element("k", 26, 22, 7)
    bare = element("A", 85, 20)
    other = element("ˆ", 15, 38)
    z = element("z", 15, 40)
    old = [mark, first, index, bare, other, z]
    floating = element("ˆ", 5, 10)
    a = element("A", 50, 20)
    new_index = element("k", 56, 22, 7)
    assigned = [(mark, first), (other, z)]
    lost = Counter({("ˆ", "A"): 1})

    def match(*cluster):
        return _scripted_accents(old, [other, z, floating, *cluster], assigned, [(other, z)], lost)

    assert match(a, new_index) == {floating: (a, (50, 18))}
    assert not match(a, element("k", 56, 18, 7))
    assert not match(a, element("l", 56, 22, 7))
    assert not match(a, new_index, first, index)


def test_a_reordered_intact_accent_cannot_be_loaned_to_a_different_variable(monkeypatch):
    from scisvc.translation import accents as m

    def g(c, x, y=30, size=10):
        return m.Glyph(("math", c), (x, y), size)

    first, base, index = g("^", 20, 28), g("q", 20), g("i", 26, 32, 7)
    second, z = g("^", 60, 28), g("z", 60)
    old = [first, base, index, second, z]
    floating, q, i = g("^", 82, 23), g("q", 98), g("i", 104, 32, 7)
    new = [second, z, floating, q, i]
    monkeypatch.setattr(m, "glyphs", lambda page, *_: page)
    monkeypatch.setattr(m, "_wide_pairs", lambda _: [])
    monkeypatch.setattr(
        m, "_pairs", lambda page, *_: [(first, base), (second, z)] if page is old else [(second, z)]
    )
    assert m.reattachments(old, new, {("^", "q")}) == {floating: (q, (98, 28))}
    assert not m.reattachments(old, new[:-1] + [g("j", 104, 32, 7)], {("^", "q")})


def test_a_cited_numeric_name_keeps_its_suffix_but_not_a_footnote_or_count():
    from scisvc.translation.formula_boxes import _cited_names

    def names(word, raised=False):
        label = word + " [13]"
        line = [
            (
                {
                    "c": c,
                    "origin": (i * 5, 12 - (4 if raised and c.isdigit() else 0)),
                    "bbox": (5 * i, 4, 5 * i + 5, 13),
                },
                {"size": 9},
            )
            for i, c in enumerate(label)
        ]
        return list(_cited_names(line))

    for word in ("ExampleNet3", "M3Dv5", "Track-420"):
        (box,) = names(word)
        assert (box.x0, box.x1) == (0.5, 5 * len(word) - 0.5)
    for word in ("rate 10", "name2", "Sample", "a-12"):
        assert not names(word)
    assert not names("Tools3", True)


def test_terminal_operand_and_adjacent_prose_keep_one_set_of_formula_ids():
    from scisvc.translation.formula_boxes import _split_math_wraps

    def boxes(first, second):
        model = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[10, 10, 213, 50])]
        )

        def row(source, x, y):
            return [
                (
                    {
                        "c": c,
                        "origin": (x + 5 * i, y),
                        "bbox": (x + 5 * i, y - 8, x + 5 * i + 5, y + 2),
                    },
                    {"font": "CMMI10", "size": 10},
                )
                for i, c in enumerate(source)
            ]

        _split_math_wraps(model, [row(first, 174, 23), row(second, 13, 36)])
        return len(model.boxes)

    assert boxes("F(X=t+", "s) is defined") == 2
    assert boxes("P(X=", "z) and text") == 1
    assert boxes("P(X=", "z+1) and text") == 2


def test_identical_marked_calls_can_wrap_but_unmarked_duplicates_are_ambiguous():
    from scisvc.translation.accents import Glyph, _context_accents

    def g(c, x, y):
        return Glyph(("font", c), (x, y), 10)

    mark, base = g("^", 12, 18), g("F", 10, 20)
    old = [mark, base, g("(", 16, 20), g("x", 20, 20)]
    loose, b = g("^", 65, 31), g("F", 100, 40)
    new = [loose, b, g("(", 106, 40), g("x", 12, 53)]

    def match(before, after):
        return _context_accents(before, after, [(mark, base)], [], {("^", "F")})

    assert match(old, new) == {loose: (b, (102, 38))}
    assert not match(old, new[:-1] + [g("y", 12, 53)])
    assert not match(old, new + [g("^", 20, 30)])
    plain = [g("F", 40, 50), g("(", 46, 50), g("x", 50, 50)]
    assert not match(old + plain, new + plain)


def test_overlapping_display_detections_expose_only_separated_prose_runs():
    from scisvc.translation.grids import GRID_LAYOUT
    from scisvc.translation.structure import recover_display_prose

    def classify(tokens):
        model = SimpleNamespace(
            names={0: "isolate_formula"},
            boxes=[
                SimpleNamespace(cls=0, xyxy=[50, 10, 270, 115]),
                SimpleNamespace(cls=0, xyxy=[51, 35, 270, 115]),
            ],
        )
        words = [(55 + 25 * i, 12, 76 + 25 * i, 21, t, 0, 0, i) for i, t in enumerate(tokens)]
        words += [
            (55 + 25 * i, 22, 76 + 25 * i, 31, t, 1, 0, i)
            for i, t in enumerate(["λ", "Now", "we", "evaluate"])
        ]
        recover_display_prose(model, words)
        return [model.names[b.cls] for b in model.boxes]

    assert classify(["Using", "these", "facts", "x", "="]) == [
        GRID_LAYOUT,
        "isolate_formula",
        "plain text",
        "plain text",
    ]
    assert classify(["Using", "these", "facts", "x"]) == ["isolate_formula", "isolate_formula"]
    assert classify(["log", "exp", "max", "="]) == [GRID_LAYOUT, "isolate_formula", "plain text"]


def test_stacked_variable_marks_are_counted_and_reserved_at_the_top():
    from scisvc.translation.formula_boxes import accent_pairs

    first = {"size": 10, "font": "math", "flags": 0}
    base = {**first, "font": "variable"}

    def ch(c, y):
        return {"c": c, "origin": (15, y), "bbox": (15, y - 8, 21, y + 2)}

    row = [(ch("ˆ", 17), first), (ch("˜", 20), first), (ch("w", 20), base)]
    assert [(a["c"], b["c"]) for (a, _), (b, _) in accent_pairs(row)] == [("˜", "w"), ("ˆ", "˜")]
    model = SimpleNamespace(
        names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[10, 3, 150, 26])]
    )
    protect_variable_groups(model, [row], [])
    assert any(box.xyxy[1] <= 9 and model.names[box.cls] == "formula" for box in model.boxes)
    row[0][0]["origin"] = (8, 17)
    assert len(list(accent_pairs(row))) == 1


def test_repeated_overprints_are_separated_only_with_ink_and_ownership_proof(monkeypatch):
    import numpy as np

    from scisvc.translation import accents as a

    # The detector supplies numeric arrays. A missing embedding, an
    # unaccented copy, a second shape, or another glyph under the cut
    # all make this layout intervention unsafe.
    bounds = [np.array([10, 16, 170, 42], dtype=np.float32)]

    def glyph(font, token, x, y):
        return a.Glyph((font, token), (x, y), 10)

    pairs = [(glyph("cap", "\ufffd", x + 1, 26), glyph("var", "F", x, 28)) for x in (16, 96)]
    trace = {g: i + 3 for pair in pairs for i, g in enumerate(pair)}
    fonts = {"cap": {b"marks"}, "var": {b"variables"}}
    assert a._uniform_marks(trace, pairs, fonts) == {("var", "F")}
    assert not a._uniform_marks({**trace, glyph("var", "F", 121, 28): 4}, pairs, fonts)
    assert not a._uniform_marks({**trace, pairs[1][0]: 7}, pairs, fonts)
    assert not a._uniform_marks(trace, pairs, {**fonts, "cap": set()})

    def item(g, top, bot):
        x, y = g.at
        return (
            {"c": g.key[1], "origin": (x, y), "bbox": (x, top, x + 5, bot)},
            dict(font=g.key[0], size=g.size),
        )

    row = [c for m, b in pairs for c in [item(m, 17.2, 18.6), item(b, 20, 28)]]
    monkeypatch.setattr(a, "_pairs", lambda page: pairs)
    monkeypatch.setattr(a, "traced_glyphs", lambda page: trace.items())
    monkeypatch.setattr(a, "_programs", lambda page, pairs: fonts)
    ink = [row]
    monkeypatch.setattr(a, "measured_lines", lambda page: [row])
    previous = pymupdf.TOOLS.unset_quad_corrections()
    assert len(list(a.floating_marks(None, ink, bounds))) == 2
    assert pymupdf.TOOLS.unset_quad_corrections() == previous
    assert not list(a.floating_marks(None, ink, []))
    ink.append([item(glyph("text", "B", 17, 18), 15, 18)])
    monkeypatch.setattr(a, "measured_lines", lambda page: ink)
    assert not list(a.floating_marks(None, ink, bounds))


def test_scale_of_a_fixed_mark_requires_the_original_glyph_and_font(monkeypatch):
    from scisvc.translation import accents as a

    mark = a.Glyph(("cap", "\ufffd"), (15, 26), 10)
    base = a.Glyph(("math", "T"), (14, 28), 10)
    new = base._replace(at=(34, 24), size=8)
    trace = {mark: 42, base: 6}
    target = {mark: 42, new: 6}
    fonts = {"cap": {b"head"}, "math": {b"base"}}
    monkeypatch.setattr(a, "traced_glyphs", lambda doc, *args: doc.items())
    monkeypatch.setattr(a, "_programs", lambda page, pairs: fonts)

    def moves():
        return a._encoded_accents(trace, target, [(mark, base)], [], {("\ufffd", "T")})

    assert moves() == {mark: (new, (34.8, 22.4))}
    target[mark] = 41
    assert not moves()
    target[mark] = 42
    monkeypatch.setattr(
        a, "_programs", lambda page, pairs: fonts if page is trace else {**fonts, "cap": {b"other"}}
    )
    assert not moves()


def test_clear_gap_lets_a_wrapped_relation_keep_its_prose_and_operands_together(monkeypatch):
    from scisvc.translation import formula_boxes as boxes

    def glyph(c, x, y):
        return (
            {"c": c, "origin": (x, y), "bbox": (x, y - 7, x + 5, y + 2)},
            {"font": "CMMI10", "size": 10},
        )

    upper = [glyph("x", 180, 30), glyph("∈", 189, 30)]
    lower = [glyph("V", 14, 42)]
    page = object()
    lines = [upper, lower]

    def count():
        model = SimpleNamespace(
            names={1: "plain text"}, boxes=[SimpleNamespace(cls=1, xyxy=[10, 15, 200, 46])]
        )
        boxes._split_math_wraps(model, lines, page=page)
        return len(model.boxes)

    monkeypatch.setattr(boxes, "measured_lines", lambda page: lines)
    assert count() == 1
    # An isolated tall script anywhere in this box can merge the
    # physical rows. A mark in a neighbouring column cannot.
    script = glyph("j", 254, 36)
    monkeypatch.setattr(boxes, "measured_lines", lambda page: [*lines, [script]])
    assert count() == 1
    script[0]["bbox"] = (82, 30, 89, 37)
    assert count() == 2
    monkeypatch.setattr(boxes, "measured_lines", lambda page: lines)
    upper[1][0]["c"] = "±"
    assert count() == 2


def test_a_fraction_at_a_measured_gap_is_not_a_pair_of_scripts():
    import pymupdf

    from scisvc.translation.formula_boxes import script_groups

    regular = {"size": 10, "flags": 0}
    small = {"size": 7, "flags": 0}
    chars = [
        ({"c": "a", "origin": (15, 30), "bbox": (15, 22, 20, 31)}, regular),
        ({"c": " ", "synthetic": True, "origin": (20, 30), "bbox": (20, 24, 23, 31)}, small),
        ({"c": "M", "origin": (23, 27), "bbox": (23, 21, 26, 28)}, small),
        ({"c": "K", "origin": (23, 34), "bbox": (23, 28, 26, 35)}, small),
    ]
    assert [name for _, name, _ in script_groups(chars)] == ["aMK"]
    assert not list(script_groups(chars, [pymupdf.Rect(23, 21, 26, 35)]))


def test_named_roman_quantity_and_lower_index_remain_one_printed_expression():
    from scisvc.translation.formula_boxes import script_groups

    def reading(dy, gap=0, stacked=()):
        with pymupdf.open() as doc:
            page = doc.new_page()
            text = "We report Gain"
            x = 34 + pymupdf.get_text_length(text, fontname="tiro", fontsize=11)
            page.insert_text((34, 50), text, fontname="tiro", fontsize=11)
            page.insert_text((x + gap, 50 + dy), "rel", fontname="tiro", fontsize=7)
            chars = [pair for line in glyph_lines(page) for pair in line]
            return [
                (name, chars[start][0]["c"]) for rect, name, start in script_groups(chars, stacked)
            ]

    assert reading(2) == [("Gainrel", "G")]
    assert not reading(-2)
    assert not reading(0)
    assert not reading(2, gap=4)
    assert not reading(2, stacked=[pymupdf.Rect(60, 35, 125, 57)])
