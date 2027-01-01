"""Protect rows of measurements and keep their descriptive captions editable."""

from types import SimpleNamespace

from scisvc.translation.grids import align_tables, caption_bounds, numeric_grid

BOUNDS = [0, 0, 210, 60]


def cells():
    return [
        (x, y, x + 26, y + 8, text)
        for y in (5, 24)
        for x, text in zip(
            (0, 40, 80, 120, 160), ("Head", "0.52", "88.2%", "5†", "−1.2"), strict=True
        )
    ]


def test_superscript_near_two_numbered_caption_rows_separates_only_those_rows():
    from scisvc.translation.grids import split_caption_numbers

    def line(y, text, raised=False):
        items = [
            ({"c": char, "origin": (2 + n * 4, y)}, {"size": 9}) for n, char in enumerate(text)
        ]
        if raised:
            items.append(({"c": "†", "origin": (178, y - 4)}, {"size": 6}))
        return items

    def bands(lines, kind):
        layout = SimpleNamespace(
            names={0: kind}, boxes=[SimpleNamespace(cls=0, xyxy=BOUNDS.copy())]
        )
        split_caption_numbers(layout, lines)
        return [b.xyxy for b in layout.boxes]

    a = line(14, "The 7B and 13B models of Lee, 2024")
    b = line(25, "Their 8B models were used in 2025", True)
    c = line(36, "with fewer parameters.")
    assert bands([a, b, c], "table_caption") == [[0, 0, 210, 16.75], [0, 16.75, 210, 60]]
    assert bands([a, b, c], "plain text") == [BOUNDS]
    assert bands([a, b[:-1], c], "figure_caption") == [BOUNDS]
    assert bands([a, c], "table_caption") == [BOUNDS]
    top = line(14, "Table 7. Detection on Example-640 [1,")
    end = line(25, "2]. We show mean recall.")
    assert len(bands([top, end], "table_caption")) == 2
    assert bands([top, c], "table_caption") == [BOUNDS]
    assert bands([top, end], "plain text") == [BOUNDS]


def test_grid_requires_numeric_density_and_aligned_rows_inside_the_detector_box():
    assert numeric_grid(BOUNDS, cells())
    assert not numeric_grid([0, 0, 210, 22], cells())
    assert not numeric_grid(BOUNDS, cells() + [(4, 5, 35, 11, "word")] * 16)
    column = [(10, y, 30, y + 2, "17") for y in range(0, 60, 5)]
    assert not numeric_grid(BOUNDS, column)
    staggered = [
        (x + 9 if y > 10 else x, y, X + 9 if y > 10 else X, Y, t) for x, y, X, Y, t in cells()
    ]
    assert not numeric_grid(BOUNDS, staggered)


def test_indicators_and_totals_share_a_grid_but_not_a_checklist():
    rows = [
        (x, y, x + 8, y + 9, value)
        for y in (15, 28, 41)
        for x, value in ((6, "Places365"), (78, "✓"), (108, "✗"), (137, "Stereo"), (175, "115K"))
    ]
    header = [
        (10, 2, 36, 11, "Dataset"),
        (60, 2, 88, 11, "Indoor"),
        (94, 2, 125, 11, "Outdoor"),
        (136, 2, 155, 11, "Label"),
        (165, 2, 201, 11, "Images"),
    ]
    assert numeric_grid(BOUNDS, header + rows)
    assert not numeric_grid(BOUNDS, [w for w in rows if w[0] not in {108, 175}])
    caption = SimpleNamespace(xyxy=[40, 70, 180, 92], cls=2)
    table = SimpleNamespace(xyxy=BOUNDS.copy(), cls=1)
    layout = SimpleNamespace(names={1: "table", 2: "table_caption"}, boxes=[table, caption])
    align_tables(layout, header + rows, [])
    assert layout.names[table.cls] == "form_or_table_hybrid" and caption.cls == 2


def test_inline_fractions_do_not_turn_a_proof_into_a_table():
    # Three short stacked fractions, with a wider denominator in the middle.
    words = [(2, 9, 36, 18, "Hence")]
    fractions = []
    for x, bottom in ((45, "8"), (85, "128"), (125, "2")):
        width = 2 * len(bottom)
        words.extend([(x - 2, 6, x + 2, 13, "5"), (x - width, 14, x + width, 21, bottom)])
        fractions.append((x - width, 6, x + width, 21))
    assert numeric_grid(BOUNDS, words)
    assert not numeric_grid(BOUNDS, words, fractions)
    layout = SimpleNamespace(
        names={1: "table", 2: "plain text"},
        boxes=[SimpleNamespace(cls=i, xyxy=BOUNDS.copy()) for i in (1, 2)],
    )
    align_tables(layout, words, [], fractions)
    assert [layout.names[b.cls] for b in layout.boxes] == ["form_or_table_hybrid", "plain text"]
    assert numeric_grid(BOUNDS, words + cells(), fractions)


def test_caption_expands_only_with_unambiguous_source_evidence():
    caption = [52, 68, 125, 85]
    first = (9, 71, 206, 84, "Table 3: Test set scores")
    assert caption_bounds(caption, [first]) == [9, 68, 206, 85]
    assert caption_bounds(caption, [first, (30, 70, 111, 83, "Fig. 3: Runs")]) == caption
    assert caption_bounds(caption, [(36, 70, 182, 83, "Table rows are aligned.")]) == caption
    assert caption_bounds(caption, [(30, 78, 207, 98, "Table 7: Far below")]) == caption


def test_measurement_grid_excludes_fallback_lines_and_keeps_caption_separate():
    table = SimpleNamespace(xyxy=BOUNDS.copy(), cls=1)
    text = SimpleNamespace(xyxy=BOUNDS.copy(), cls=2)
    caption = SimpleNamespace(xyxy=[44, 70, 180, 90], cls=3)
    layout = SimpleNamespace(
        names={0: "figure", 1: "table", 2: "plain text", 3: "table_caption"},
        boxes=[table, text, caption],
    )
    align_tables(layout, cells(), [(10, 70, 202, 90, "Table II. Comparison")])
    assert layout.names[table.cls] == "form_or_table_hybrid" and table.xyxy == BOUNDS
    assert text.cls == table.cls and text.xyxy == BOUNDS
    assert caption.cls == 3 and caption.xyxy == [10, 70, 202, 90]


def test_compact_numeric_units_belong_to_the_grid():
    words = [
        (x, y, x + 25, y + 8, item)
        for y in (4, 21, 40)
        for x, item in zip((0, 40, 80, 120), ("Model", "80K", "9.1+0.3", "1.21x"), strict=True)
    ]
    assert numeric_grid(BOUNDS, words)
    # A single cell may pair elapsed time with an iteration count.
    paired = [(*w[:4], "13(42)") if w[4] != "Model" else w for w in words]
    assert numeric_grid(BOUNDS, paired)


def test_algorithm_table_keeps_the_code_column_separate_from_comments():
    def table(words):
        layout = SimpleNamespace(
            names={0: "figure", 1: "table"}, boxes=[SimpleNamespace(xyxy=BOUNDS.copy(), cls=1)]
        )
        align_tables(layout, words, [])
        return [(b.cls, b.xyxy) for b in layout.boxes]

    rows = [
        (1, 0, 9, 8, "1:"),
        (10, 0, 55, 8, "Input:"),
        (1, 12, 9, 20, "2:"),
        (10, 12, 50, 20, "total"),
        (52, 12, 99, 20, "←max(x)"),
        (128, 12, 190, 20, "▷Compute"),
        (1, 24, 9, 32, "3:"),
        (10, 24, 50, 32, "scale"),
        (52, 24, 111, 32, "←total/n"),
        (120, 24, 200, 32, "▷Rescale"),
    ]
    assert table(rows) == [(0, [0, 0, 120, 60]), (1, [120, 0, 210, 60])]
    assert table(rows[:6]) == [(1, BOUNDS)]
    # A comment cannot be split into its own column if other code overlaps it.
    assert table(rows + [(119, 0, 151, 8, "value")]) == [(0, BOUNDS)]


def test_unclaimed_captions_need_an_adjacent_graphic_and_an_empty_text_region():
    graphic = SimpleNamespace(xyxy=[23, 14, 244, 100], cls=0)
    body = SimpleNamespace(xyxy=[250, 12, 401, 123], cls=3)
    layout = SimpleNamespace(
        names={0: "figure", 1: "figure_caption", 2: "table_caption", 3: "plain text"},
        boxes=[graphic, body],
    )
    blocks = [
        (24, 109, 194, 119, "Figure 2: Summary statistics."),
        (24, 158, 194, 168, "Figure 3. A distant mention."),
        (253, 108, 373, 118, "Table I: Existing text."),
        (13, 3, 150, 13, "Figure 6 shows the results."),
    ]
    align_tables(layout, [], blocks)
    align_tables(layout, [], blocks)
    assert [box.cls for box in layout.boxes] == [0, 3, 1]
    assert layout.boxes[-1].xyxy == [24, 109, 194, 119]


def test_text_cells_follow_printed_gutters_and_block_boundaries():
    def table(rows):
        result = SimpleNamespace(
            names={0: "figure", 1: "table"},
            boxes=[SimpleNamespace(cls=1, xyxy=BOUNDS.copy())],
        )
        align_tables(result, rows, [])
        return [box.xyxy for box in result.boxes if result.names[box.cls] == "table_cell"]

    # Two wrapped columns in separate text blocks. The second pair of
    # cells occupies a single block but has the same column boundaries.
    rows = []
    for block, line, x, y in [
        (0, 0, 5, 4),
        (0, 1, 5, 14),
        (1, 0, 114, 4),
        (1, 1, 114, 14),
        (2, 0, 5, 37),
        (2, 1, 114, 37),
    ]:
        for index, word in enumerate(["one", "two", "three"]):
            a = x + index * 20
            rows.append((a, y, a + 16, y + 8, word, block, line, index))
    assert table(rows) == [[5, 4, 61, 22], [114, 4, 170, 22], [5, 37, 61, 45], [114, 37, 170, 45]]
    assert not table(rows[:12])
    assert not table(rows + [(45, 50, 118, 57, "spanning", 3, 0, 0)])


def test_open_reference_table_keeps_complete_attributions_and_hanging_lists():
    from scisvc.translation.grids import GRID_LAYOUT

    def word(x, y, text, block, line=0):
        return (x, y, x + 4 * len(text), y + 8, text, block, line, 0)

    # A single PDF line contains multiple column headers. The first
    # author list and first wrapped description cross block boundaries.
    header = [word(5, 3, "Tool", 0), word(57, 3, "Citation", 0), word(148, 3, "Scope", 0)]
    rows = [
        word(5, 20, "rowMap", 1),
        word(57, 20, "König", 1, 1),
        word(57, 31, "et al.", 2),
        word(86, 30, "(2017)", 2),
        word(145, 20, "•", 2, 1),
        word(154, 20, "Detects", 2, 1),
        word(154, 31, "regions", 3),
        word(145, 42, "•", 3, 1),
        word(154, 42, "Training", 3, 1),
        word(5, 59, "variant", 4),
        word(57, 59, "Le, Wu, and", 4, 1),
        word(57, 70, "Souza (2024)", 4, 2),
        word(145, 59, "•", 4, 3),
        word(154, 59, "Rescoring", 4, 3),
    ]
    rules = [(0, 210, y) for y in (0, 15, 83)]

    def run(words, glyphs=()):
        table = SimpleNamespace(cls=1, xyxy=[0, 0, 210, 83])
        result = SimpleNamespace(names={1: "table"}, boxes=[table])
        align_tables(result, words, [], rules=rules, glyphs=glyphs)
        return [b.xyxy for b in result.boxes[1:]] if result.names[table.cls] == GRID_LAYOUT else []

    def printed(text, y, face):
        return [({"c": c, "origin": (5, y)}, {"font": face}) for c in text]

    glyphs = [printed(name, y, "accent") for name, y in (("rowMap", 26), ("variant", 65))]
    for text in ("rowMap", "variant"):
        glyphs.append(printed("See ", 97, "roman") + printed(text, 97, "accent"))
    regions = run(header + rows, glyphs)
    assert len(regions) == 6
    assert [154, 20, 182, 39] in regions and [154, 42, 186, 50] in regions
    assert all(x >= 154 for x, y, _, _ in regions if y > 15)
    assert len(run(header + rows)) == 8  # no separate evidence for the labels
    # An orphan bullet, a spanning header, a non-citation or an
    # incomplete final cell leaves the ordinary detector in charge.
    assert not run(header + rows[:5] + rows[6:])
    assert not run([word(5, 3, "Overlapping heading", 0), *header[1:]] + rows)
    assert not run(header + rows + [word(31, 27, "Across", 7)])
    assert not run(header + rows[:-2] + [word(57, 70, "only a label", 4, 2), *rows[-2:]])
    assert not run(header + rows[:-1])


def test_a_value_column_requires_a_table_and_must_not_swallow_descriptions():
    def layout(values, name="table"):
        result = SimpleNamespace(
            names={0: name}, boxes=[SimpleNamespace(cls=0, xyxy=BOUNDS.copy())]
        )
        words = []
        for i, (label, value) in enumerate(zip(("Method", "A", "B", "C"), values, strict=True)):
            y = 2 + 12 * i
            words.extend([(4, y, 40, y + 8, label, i, 0, 0), (86, y, 124, y + 8, value, i, 1, 0)])
        align_tables(result, words, [])
        return result.names[result.boxes[0].cls]

    values = ("Steps", "100", "75", "120")
    assert layout(values) == "form_or_table_hybrid"
    assert layout(values, "plain text") == "plain text"
    assert layout(("Notes", "100", "Use the same training split.", "120")) == "table"


def test_multicolor_quoted_evidence_stays_attached_to_its_source_spans():
    import pymupdf

    from scisvc.translation.grids import reserve_annotated_tables

    def region(*, wide=False, same=False, framed=True, captioned=True):
        with pymupdf.open() as doc:
            page = doc.new_page(width=380, height=390)
            for y, text in [(70, "An unmodified text sample"), (105, "Different source text here")]:
                page.insert_text((52, y), text, fontsize=10)
            words = page.get_text("words")
            for x0, y0, x1, y1, *_ in words:
                fill = (1, 0.7, 0.8) if same or y0 < 80 else (0.7, 0.8, 1)
                page.draw_rect(
                    (x0, y0, x1 + (6 if wide else 0), y1), fill=fill, color=None, overlay=False
                )
            a, b = [
                SimpleNamespace(cls=1, xyxy=xy) for xy in [[50, 41, 296, 137], [50, 144, 296, 187]]
            ]
            detected = SimpleNamespace(names={1: "plain text"}, boxes=[a, b])
            rules = [(49, 297, y) for y in (40, 140, 190)] if framed else []
            blocks = [(46, 197, 298, 224, "Table 1: Examples")] if captioned else []
            reserve_annotated_tables(detected, page, words, blocks, rules)
            assert detected.names[b.cls] == "plain text"
            return detected.names[a.cls]

    assert region() == "form_or_table_hybrid"
    for missing in ({"wide": True}, {"same": True}, {"framed": False}, {"captioned": False}):
        assert region(**missing) == "plain text"


def test_a_ruled_table_separates_calls_and_their_wrapped_descriptions():
    from scisvc.translation.grids import GRID_LAYOUT, ruled_cells

    result = SimpleNamespace(names={0: "table"}, boxes=[SimpleNamespace(cls=0, xyxy=BOUNDS.copy())])
    horizontal = [(0, 210, edge) for edge in (0, 20, 60)]
    dividers = [
        ("stroke-path", (x, y, x + 0.4, b)) for x in (0, 96, 210) for y, b in [(20, 60), (0, 20)]
    ]
    words = [
        (15, 2, 67, 15, "Procedure"),
        (110, 2, 189, 15, "Descriptions"),
        (6, 32, 91, 44, "obj.merge_paths(a,b)"),
        (117, 24, 172, 34, "Return"),
        (113, 40, 195, 52, "the merged path."),
    ]
    [regions] = list(ruled_cells(result, words, horizontal, dividers))
    assert regions[0] == (GRID_LAYOUT, BOUNDS)
    assert regions[-1] == ("table_cell", [113, 21, 195, 59])
    assert len(regions) == 4
    # A merged header, a separator gap, or text across a boundary
    # invalidates the inferred grid. Leave the whole detector untouched.
    for i in range(len(dividers)):
        assert not list(ruled_cells(result, words, horizontal, dividers[:i] + dividers[i + 1 :]))
    assert not list(
        ruled_cells(result, [*words, (85, 25, 120, 34, "Across")], horizontal, dividers)
    )


def test_wrapped_prose_follows_labelled_rows_even_when_pdf_blocks_break_mid_sentence():
    # Each right-hand line comes from a different extraction block. The
    # label shares a baseline only with the first line of its answer.
    rows = []
    for i, y in enumerate((6, 37, 68)):
        rows.append((6, y, 42, y + 8, f"R{i}", 3 * i, 0, 0))
        for j, words in enumerate(("First part of", "the same cell")):
            for k, word in enumerate(words.split()):
                x, v = 66 + 38 * k, y + 10 * j
                rows.append((x, v, x + 30, v + 8, word, 3 * i + j + 1, 0, k))

    rules = [(2, 210, y) for y in (4, 35, 66, 97)]

    def cells(words=rows, lines=rules):
        layout = SimpleNamespace(
            names={1: "table"}, boxes=[SimpleNamespace(cls=1, xyxy=[2, 0, 210, 100])]
        )
        align_tables(layout, words, [], rules=lines)
        return [b.xyxy for b in layout.boxes if layout.names[b.cls] == "table_cell"]

    expected = [[66, y, 172, y + 18] for y in (6, 37, 68)]
    assert cells() == expected
    # An unruled header above the grid must not erase its row separators.
    header = [(6, -13, 42, -3, "Name", 81, 0, 0), (66, -13, 135, -3, "Explanation", 81, 1, 0)]
    open_grid = SimpleNamespace(
        names={1: "table"}, boxes=[SimpleNamespace(cls=1, xyxy=[2, -16, 210, 100])]
    )
    align_tables(open_grid, header + rows, [], rules=rules)
    assert [b.xyxy for b in open_grid.boxes if open_grid.names[b.cls] == "table_cell"] == expected
    assert cells(rows[7:14] + rows[:7] + rows[14:]) == expected
    # Missing separator, spanning title, additional label or ragged
    # short items cannot prove which row owns a line.
    assert not cells(lines=rules[:1] + rules[2:])
    assert not cells([*rows, (12, 9, 90, 17, "Header", 95, 0, 0)])
    assert not cells([*rows, (6, 16, 45, 24, "Other", 99, 0, 0)])
    assert not cells([w for w in rows if w[1] in (6, 37, 68)])


def test_a_measurement_pair_stays_in_the_grid_and_no_glyph_leaks_into_its_caption():
    from scisvc.translation.geometry import engine_bounds
    from scisvc.translation.grids import clear_table_edges

    words = [
        (24, 12, 62, 19.6, "Description"),
        (24, 20.5, 69, 29.5, "Method"),
        (99, 20.5, 188, 29.5, "Time"),
    ]
    rows = [
        (x, y, x + 9, y + 9, value)
        for y in (31, 41)
        for x, value in ((24, "Model"), (117, "12.4"), (151, "±"), (170, "0.5"))
    ]
    table = SimpleNamespace(cls=1, xyxy=[20, 19.8, 192, 51])
    caption = SimpleNamespace(cls=2, xyxy=[10, 9, 202, 20.07])
    duplicate = SimpleNamespace(cls=3, xyxy=list(caption.xyxy))
    result = SimpleNamespace(
        boxes=[table, caption, duplicate], names={1: "table", 2: "table_caption", 3: "plain text"}
    )
    assert not numeric_grid(table.xyxy, words + rows)
    align_tables(result, words + rows, [])
    assert result.names[table.cls] == "form_or_table_hybrid"
    assert engine_bounds(caption.xyxy)[-1] > 20.5
    clear_table_edges(result, words + rows)
    for box in (caption, duplicate):
        assert 19.6 <= engine_bounds(box.xyxy)[-1] < 20.5
    caption.xyxy[-1] = 20.07
    clear_table_edges(result, [*words, *rows, (38, 13, 70, 20.7, "overlap")])
    assert caption.xyxy[-1] == 20.07


def test_a_typeset_template_requires_matching_declarations_and_a_separate_frame():
    from scisvc.translation.structure import documented_templates

    body = "An original prompt.\nFrom {source_text} produce {label}."
    caption = "Table 8: Template. {source_text} is the example. {label} is the prediction."
    blocks = [(10, 18, 205, 78, body), (9, 88, 212, 101, caption)]
    bounds = [(10, 210, 12), (10, 210, 81)]
    ((box, rows),) = documented_templates(blocks, bounds)
    assert box == [10, 12, 210, 81] and rows == tuple(body.splitlines())
    assert not list(documented_templates(blocks, bounds[1:]))
    for variant in (
        caption.replace("Table", "See"),
        caption.replace("label", "wrong"),
        "Table 8: {source_text}",
    ):
        assert not list(documented_templates([blocks[0], (9, 88, 212, 101, variant)], bounds))


def test_named_field_reserves_the_letters_beside_an_underscore_in_a_different_font():
    from scisvc.translation.formula_boxes import _field_boxes

    def run(text):
        return [
            (
                {"c": c, "origin": (x * 5, 24), "bbox": (x * 5, 18, x * 5 + 5, 25)},
                {"font": "code" if c == "_" else "roman", "size": 10},
            )
            for x, c in enumerate(text)
        ]

    line = run("Use {first_value} here.")
    (box,) = _field_boxes(line)
    assert box.x0 > 19 and box.x1 < 86 and box.width > 60
    assert not list(_field_boxes(run("Not {v12} or {i}.")))
    line[9][0]["origin"] = (35, 10)
    assert not list(_field_boxes(line))


def test_physical_cells_take_priority_over_coincident_illustration_predictions():
    from scisvc.translation.grids import ruled_cells

    result = SimpleNamespace(
        names={1: "figure", 2: "table"},
        boxes=[SimpleNamespace(cls=i, xyxy=[18, 14, 385, 430]) for i in (1, 2)],
    )
    horizontal = [(18, 385, y) for y in (22, 38, 228, 425)]
    strokes = [
        ("stroke-path", (x, y, x + 0.4, b))
        for x in (18, 158, 385)
        for y, b in [(22, 38), (38, 228), (228, 425)]
    ]
    pictures = [("fill-image", (167, 40, 381, 219)), ("fill-image", (167, 236, 381, 415))]
    words = [
        (24, 27, 105, 35, "Setting"),
        (24, 62, 135, 71, "Comparisons between trials"),
        (24, 78, 140, 88, "and their error distributions."),
        (24, 267, 136, 280, "A different experiment."),
        (191, 60, 235, 70, "Retained axis"),
    ]
    [layers] = list(ruled_cells(result, words, horizontal, strokes + pictures))
    assert len(layers) == 4
    assert layers[2] == ("table_cell", [24, 39, 140, 227])
    assert layers[3] == ("table_cell", [24, 229, 136, 424])
    assert all(box[2] < 158 for _, box in layers[1:])
    for damaged in (
        strokes[1:] + pictures,
        strokes + pictures[:1],
        strokes + [pictures[0], ("fill-image", (110, 200, 361, 385))],
    ):
        assert not list(ruled_cells(result, words, horizontal, damaged))


def test_template_requires_independent_fields_in_a_separate_filled_panel():
    import pymupdf

    from scisvc.translation.structure import documented_templates

    body = "Compare the following two items.\nFirst: <item_a>\nSecond: <item_b>\nChoose [a,b]."
    entry = (25, 25, 238, 115, body)
    with pymupdf.open() as doc:
        page = doc.new_page()
        assert not list(documented_templates([entry], [], page))
        page.draw_rect((20, 20, 248, 122), color=None, fill=(0.9, 0.9, 0.9))
        ((box, lines),) = documented_templates([entry], [], page)
        assert box == [20, 20, 248, 122] and lines == tuple(body.splitlines())
        # A background behind inline notation, a repeated mention, or
        # another text block cannot establish the scope of a specimen.
        for text in (
            body.replace("item_b", "item_a"),
            body.replace("Second: ", ""),
            body.replace("Second:", "First:"),
            body.replace("<item_a>", "<x>"),
        ):
            assert not list(documented_templates([(*entry[:4], text)], [], page))
        assert not list(
            documented_templates([entry, (26, 119, 222, 134, "An explanation.")], [], page)
        )


def test_paired_rows_use_the_same_baseline_only_when_both_grids_match():
    import pymupdf

    from scisvc.translation.rules import _paired_baselines

    with pymupdf.open() as src, pymupdf.open() as out:
        original, translated = src.new_page(), out.new_page()
        for p in [original, translated]:
            p.draw_line((90, 20), (90, 80), width=0.4)
            for y in (20, 35, 50, 65, 80):
                p.draw_line((30, y), (205, y), width=0.4)
        for x, y, word in [
            (36, 32, "名称"),
            (98, 29, "表中字段的说明"),
            (36, 47, "布局"),
            (98, 44, "另一行文字"),
        ]:
            translated.insert_text((x, y), word, fontname="china-s", fontsize=10)
        translated.insert_link(
            {
                "kind": pymupdf.LINK_URI,
                "from": pymupdf.Rect(38, 38, 55, 46),
                "uri": "https://example.org/",
            }
        )
        translated = out.reload_page(translated)

        def moves():
            return list(_paired_baselines(original, translated, 0, translated.get_drawings()))

        first, second = moves()
        assert first[0].y0 == 20 and second[0].y0 == 20
        assert abs(32 + first[2] - 29 - second[2]) < 0.01
        translated.draw_line((148, 20), (148, 80), width=0.4)
        assert not moves()
