import json

from scisvc.classification.surface import DocumentVocabulary
from scisvc.inspection.rendered import _page_text_searchable, rule_collision_pages
from scisvc.inspection.tracking import inspect_translation_tracking


def test_searchable_check_samples_han_runs_across_the_page():
    class FakePage:
        def search_for(self, text, *, clip=None):
            return [object()] if text == "注意力机制"[:3] else []

    page_text = "词 元 问 题 段 落 " + " ".join(f"标签{index}" for index in range(30))
    page_text += " 注意力机制使模型能够关注不同位置的信息并完成翻译任务"
    assert _page_text_searchable(FakePage(), page_text)

    class UnsearchablePage:
        def search_for(self, text, *, clip=None):
            return []

    assert not _page_text_searchable(UnsearchablePage(), page_text)

    # Layout can keep Han glyphs apart (justified spacing, line
    # breaks) while extraction joins them into runs, so no
    # trigram is searchable although the text layer is intact.
    # A shorter probe still proves searchability.
    class SpacedPage:
        def search_for(self, text, *, clip=None):
            return [object()] if len(text) == 1 else []

    assert _page_text_searchable(SpacedPage(), page_text)


def test_tracking_validation_reads_restored_source_serialization(tmp_path):
    # The same serialization rule at the coverage gate: the adapter validated
    # the BiT paragraph against the vocabulary-restored source
    # ("the ImageNet-1k"), so inspection reading the raw tracking
    # row ("theImageNet-1k") would extract a different identifier
    # and fail a correct translation. Inspection receives the
    # document vocabulary the adapter used and restores the same
    # serialization before validating.
    source = (
        "<style id='1'>Big Transfer (BiT) </style><style id='3'>We use "
        "BiT-S and BiT-M models (</style><style id='5'>Kolesnikov et al.</style>"
        "<style id='7'>, </style><style id='9'>2019</style><style id='11'>), "
        "trained on theImageNet-1k and ImageNet-21k datasets. The model "
        "weights for BiT-L is not publicly available.</style>"
    )
    output = (
        "<style id='1'>大迁移（BiT）</style><style id='3'>我们使用在 "
        "ImageNet-1k 和 ImageNet-21k 数据集上训练的 BiT-S 与 BiT-M 模型（</style>"
        "<style id='5'>Kolesnikov et al.</style><style id='7'>，</style>"
        "<style id='9'>2019</style><style id='11'>）。BiT-L 的模型权重"
        "未公开提供，基准评估结果保持稳定可靠。</style>"
    )
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": (
                            "Big Transfer (BiT) We use BiT-S and BiT-M models "
                            "(Kolesnikov et al., 2019), trained on "
                            "theImageNet-1k and ImageNet-21k datasets. The "
                            "model weights for BiT-L is not publicly available."
                        ),
                        "input": source,
                        "output": output,
                        "placeholders": [
                            {"type": "rich_text", "id": style_id}
                            for style_id in (1, 3, 5, 7, 9, 11)
                        ],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }
    work_dir = tmp_path / "glued-identifier-tracking"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    vocabulary = DocumentVocabulary.from_document_text(
        "trained on the ImageNet-1k and ImageNet-21k datasets; "
        "the model weights are not publicly available"
    )
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        document_vocabulary=vocabulary,
    )

    assert error is None, metrics


def _style_leak_record():
    return {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": ("The model improves accuracy on the benchmark in 2011."),
                        "input": "The model improves accuracy on the benchmark in 2011.",
                        "output": "该模型在 2011 年提高了基准上的准确率。",
                        "placeholders": [],
                        "llm_translate_trackers": [],
                    }
                ]
            }
        ]
    }


def test_final_pdf_literal_style_tag_is_a_defect(tmp_path):
    # Defence in depth: engine style apparatus typeset literally
    # into the rendered PDF (CLIP gen-0423, four pages) must fail
    # inspection even if some future path delivers it, instead of
    # shipping as visible markup.
    work_dir = tmp_path / "style-leak"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(_style_leak_record()), encoding="utf-8"
    )
    metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={
            "monolingual": ["该模型在 2011 年提高了基准上的准确率。 <style id='7'>2011</style>"]
        },
        source_pages=["The model improves accuracy on the benchmark in 2011."],
    )

    assert error == "OUTPUT_INVALID"
    assert metrics["style_tag_leak_pages"] == [1]


def test_final_pdf_literal_style_tag_in_source_is_not_a_leak(tmp_path):
    # A paper that itself prints the literal tag (an HTML/CSS code
    # listing) keeps it legitimately: the gate counts output
    # occurrences beyond the source page's own.
    work_dir = tmp_path / "style-literal-source"
    work_dir.mkdir()
    (work_dir / "translate_tracking.json").write_text(
        json.dumps(_style_leak_record()), encoding="utf-8"
    )
    _metrics, _flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={
            "monolingual": ["该模型在 2011 年提高了基准上的准确率。 <style id='7'>2011</style>"]
        },
        source_pages=[
            "Listing: <style id='7'>2011</style> The model improves "
            "accuracy on the benchmark in 2011."
        ],
    )

    assert error is None


def test_retained_reference_glued_identifier_same_serialization_gate(tmp_path):
    # DDPM gen-0845: the retained [7] entry returned byte-identical
    # to its engine input, extraction glue and all
    # ("arXivpreprintarXiv:1904.10509" in one style run), yet the
    # coverage gate failed it: unchanged compared the return only
    # against pdf_unicode (spaced), so an integrity check ran, and
    # that check read the vocabulary-restored source (spaced)
    # against the raw-form output, manufacturing a missing
    # arXiv:1904.10509 / unexpected glued pair. The row exists in
    # two serializations -- raw engine input (retained and
    # hyphen-rejoined returns) and restored form (model-touched
    # rows) -- and integrity is exact preservation against either.
    # Tampering matches neither and still fails.
    pdf_unicode = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya Sutskever. "
        "Generating long sequences with sparse transformers. "
        "arXiv preprint arXiv:1904.10509, 2019."
    )
    engine_input = (
        "{v1}Rewon Child, Scott Gray, Alec Radford, and Ilya Sutskever. "
        "Generating long sequences with sparse trans- formers. "
        "<style id='2'>arXivpreprintarXiv:1904.10509</style>,2019."
    )
    rejoined = engine_input.replace("trans- formers", "transformers")
    cases = [
        ("byte-copy", engine_input, None),
        ("hyphen-rejoined-glue-kept", rejoined, None),
        (
            "spaced-output",
            rejoined.replace(
                "arXivpreprintarXiv:1904.10509",
                "arXiv preprint arXiv:1904.10509",
            ),
            None,
        ),
        (
            "tampered-digit",
            engine_input.replace("1904.10509", "1904.10510"),
            "TRANSLATION_COVERAGE_FAILED",
        ),
        (
            "dropped-identifier",
            engine_input.replace("<style id='2'>arXivpreprintarXiv:1904.10509</style>,", ""),
            "TRANSLATION_COVERAGE_FAILED",
        ),
        (
            "invented-identifier",
            engine_input.replace(",2019.", ", 2019. arXiv:2001.00001."),
            "TRANSLATION_COVERAGE_FAILED",
        ),
    ]
    vocabulary = DocumentVocabulary.from_document_text(
        "Generating long sequences with sparse transformers. "
        "arXiv preprint arXiv:1904.10509, 2019. References"
    )
    for name, output, expected_error in cases:
        paragraph = {
            "pdf_unicode": pdf_unicode,
            "input": engine_input,
            "output": output,
            "placeholders": [
                {"type": "formula", "id": 1, "placeholder": "{v1}", "formula_chars": "[7]"},
                {"type": "rich_text", "id": 2},
            ],
            "llm_translate_trackers": [],
        }
        record = {
            "cross_page": [
                {"paragraph": [dict(paragraph, multi_paragraph_id=9, multi_paragraph_index=0)]}
            ],
            "page": [
                {
                    "paragraph": [
                        {
                            "pdf_unicode": "References",
                            "input": "References",
                            "output": "参考文献",
                            "placeholders": [],
                            "llm_translate_trackers": [],
                        },
                        paragraph,
                    ]
                }
            ],
        }
        work_dir = tmp_path / name
        work_dir.mkdir()
        (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
        _metrics, _flags, error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=1,
            document_vocabulary=vocabulary,
        )
        assert error == expected_error, name


def test_rule_collision_pages_flags_rule_through_text_only():
    # A retained algorithm-box rule crossing a reflowed body line
    # (DDPM p4) is invisible to text checks; the geometry check
    # flags the page. Rules resting under a heading or just under
    # table-cell text, and fraction-length bars, do not flag.
    import pymupdf

    document = pymupdf.open()
    struck = document.new_page(width=612, height=792)
    struck.draw_line(pymupdf.Point(108, 178), pymupdf.Point(504, 178))
    for x, text in ((108, "方程表明"), (200, "必须在给定"), (320, "的情况下预测")):
        struck.insert_text((x, 184), text, fontsize=10, fontname="china-s")
    clean = document.new_page(width=612, height=792)
    clean.draw_line(pymupdf.Point(108, 84.4), pymupdf.Point(504, 84.4))
    clean.insert_text((108, 93.6), "Algorithm 1 Training", fontsize=10)
    clean.draw_line(pymupdf.Point(108, 97.96), pymupdf.Point(504, 97.96))
    clean.insert_text((108, 108), "1: repeat the update step", fontsize=9)
    # A short bar through text is a fraction bar, not a box rule.
    clean.draw_line(pymupdf.Point(108, 130), pymupdf.Point(140, 130))
    clean.insert_text((108, 138), "numerator over denominator", fontsize=10)
    assert rule_collision_pages(document) == [1]


def test_searchable_bilingual_text_cannot_borrow_hits_from_the_source_half():
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page(width=800, height=400)
        page.insert_text((30, 100), "因果关系", fontname="china-s", fontsize=11)
        right = pymupdf.Rect(400, 0, 800, 400)
        assert _page_text_searchable(page, "因果关系")
        assert not _page_text_searchable(page, "因果关系", clip=right)
        assert not _page_text_searchable(page, "因", clip=right)
        page.insert_text((440, 100), "因果关系", fontname="china-s", fontsize=11)
        assert _page_text_searchable(page, "因果关系", clip=right)
        assert _page_text_searchable(page, "因", clip=right)


def _rule_example(path, *, reflow=False, bilingual=False, obstacle=False, crowded=False):
    import pymupdf as pdf

    with pdf.open() as doc:
        page = doc.new_page(width=580 if bilingual else 290, height=380)
        for offset in [0, 290] if bilingual else [0]:
            page.insert_text(
                (offset + 30, 66 if crowded else 61),
                "The preceding paragraph ends here.",
                fontsize=10,
            )
            page.draw_line((offset + 32, 72), (offset + 102, 72), width=0.4)
            if obstacle:
                page.draw_line((offset + 32, 66), (offset + 32, 85), width=0.4)
            translated = reflow and (not bilingual or offset)
            page.insert_text(
                (offset + 28, 77 if translated else 85),
                "A text span crossing multiple words.",
                fontsize=10,
            )
            page.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "from": pdf.Rect(offset + 31, 110, offset + 85, 120),
                    "uri": "https://example.org/record",
                }
            )
        doc.save(path)


def test_single_span_and_short_rule_are_verified_after_reflow(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source = tmp_path / "source.pdf"
    _rule_example(source)
    paths = {kind: tmp_path / (kind + ".pdf") for kind in ("monolingual", "bilingual")}
    for kind, p in paths.items():
        _rule_example(p, reflow=True, bilingual=kind == "bilingual")
        with pdf.open(p) as d:
            assert rule_collision_pages(d) == [1]
    assert repair_reflow(source, paths) == 2
    assert repair_reflow(source, paths) == 0
    with pdf.open(source) as original:
        for kind, p in paths.items():
            with pdf.open(p) as out:
                assert rule_collision_pages(out) == []
                assert (
                    out[0].get_text().count("A text span")
                    == len(out[0].get_links())
                    == (2 if kind == "bilingual" else 1)
                )
                if kind == "bilingual":
                    assert (
                        out[0].get_pixmap(clip=original[0].rect).digest
                        == original[0].get_pixmap().digest
                    )


def test_table_bottom_requires_glyph_evidence_and_a_clear_gap(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    def table(path, *, translated=False, bilingual=False, obstacle=None, ruled=True):
        with pdf.open() as doc:
            page = doc.new_page(width=500 if bilingual else 250, height=260)
            for x in [0, 250] if bilingual else [0]:
                changed = translated and (not bilingual or x)
                page.insert_text((x + 30, 42), "Name               Scope", fontsize=10)
                page.insert_text((x + 30, 96), "Model", fontsize=10)
                if changed:
                    page.insert_text((x + 128, 101), "检测", fontsize=10, fontname="china-s")
                else:
                    page.insert_text((x + 128, 96), "Detection", fontsize=10)
                if ruled:
                    for y in [30, 48, 100]:
                        page.draw_line((x + 25, y), (x + 225, y), width=0.6)
                if obstacle == "link":
                    page.insert_link(
                        {
                            "kind": pdf.LINK_URI,
                            "uri": "https://example.org/item",
                            "from": pdf.Rect(x + 28, 101, x + 82, 114),
                        }
                    )
                if obstacle == "text":
                    page.insert_text((x + 30, 111), "Below", fontsize=10)
                if obstacle == "grid":
                    page.draw_line((x + 25, 30), (x + 25, 100), width=0.6)
            doc.save(path)

    source = tmp_path / "source.pdf"
    table(source)
    paths = {kind: tmp_path / (kind + ".pdf") for kind in ("monolingual", "bilingual")}
    for kind, p in paths.items():
        table(p, translated=True, bilingual=kind == "bilingual")
        with pdf.open(p) as doc:
            assert rule_collision_pages(doc, bilingual=kind == "bilingual") == [1]
    assert repair_reflow(source, paths) == 2
    assert repair_reflow(source, paths) == 0
    for kind, p in paths.items():
        with pdf.open(p) as doc, pdf.open(source) as original:
            assert doc[0].get_text().count("检测") == 1
            assert not rule_collision_pages(doc, bilingual=kind == "bilingual")
            if kind == "bilingual":
                assert (
                    doc[0].get_pixmap(clip=original[0].rect).digest
                    == original[0].get_pixmap().digest
                )

    for obstacle in ("link", "text", "grid", "no-original-rule"):
        if obstacle == "no-original-rule":
            table(source, ruled=False)
        output = tmp_path / f"{obstacle}.pdf"
        table(output, translated=True, obstacle=obstacle)
        before = output.read_bytes()
        assert repair_reflow(source, {"monolingual": output}) == 0
        assert output.read_bytes() == before
        with pdf.open(output) as doc:
            assert rule_collision_pages(doc) == [1]


def test_a_table_bottom_cannot_move_above_an_overflowing_last_row(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source, target = tmp_path / "source.pdf", tmp_path / "out.pdf"
    for path in (source, target):
        with pdf.open() as doc:
            page = doc.new_page(width=250, height=220)
            for y in (28, 44, 100):
                page.draw_line((24, y), (224, y), width=0.6)
            page.insert_text((30, 39), "Description", fontsize=10)
            page.insert_text((30, 84), "First row", fontsize=10)
            if path == source:
                page.insert_text((30, 96), "Second row of results", fontsize=10)
            else:
                page.insert_text((30, 105), "第二行的实验结果", fontsize=10, fontname="china-s")
            page.insert_text((30, 115), "Caption below the table", fontsize=10)
            doc.save(path)
    before = target.read_bytes()
    assert repair_reflow(source, {"monolingual": target}) == 0
    assert target.read_bytes() == before
    with pdf.open(target) as doc:
        assert rule_collision_pages(doc) == [1]


def test_intersecting_artwork_is_left_intact_for_review(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source, dest = tmp_path / "source.pdf", tmp_path / "output.pdf"
    _rule_example(source, obstacle=True)
    _rule_example(dest, reflow=True, obstacle=True)
    before = dest.read_bytes()
    assert repair_reflow(source, {"monolingual": dest}) == 0
    assert dest.read_bytes() == before
    with pdf.open(dest) as out:
        assert rule_collision_pages(out) == [1]


def test_no_space_between_lines_means_no_layout_change(tmp_path):
    from scisvc.translation.rules import repair_reflow

    source, dest = tmp_path / "source.pdf", tmp_path / "output.pdf"
    _rule_example(source)
    _rule_example(dest, reflow=True, crowded=True)
    before = dest.read_bytes()
    assert repair_reflow(source, {"monolingual": dest}) == 0
    assert dest.read_bytes() == before


def test_reflow_clears_only_displaced_inline_backgrounds(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    def create(path, *, translated=False, dual=False):
        with pdf.open() as doc:
            page = doc.new_page(width=660 if dual else 330, height=200)
            for offset in [0, 330] if dual else [0]:
                moved = translated and (not dual or offset)
                x = 25 + offset
                label = "Labelled cells show "
                text = "-0.01"
                left = x + pdf.get_text_length(label, fontsize=11)
                right = left + pdf.get_text_length(text, fontname="hebo", fontsize=11)
                box = pdf.Rect(left - 1, 47, right + 1, 64)
                color = (0.4, 0.9, 0.6)
                if moved:
                    page.insert_text((left, 60), "-0.02", fontsize=11)
                page.draw_rect(box, color=None, fill=color)
                if not moved:
                    page.insert_text((x, 60), label, fontsize=11)
                    page.insert_text((left, 60), text, fontname="hebo", fontsize=11)
                    page.insert_text((right, 60), " or a greater loss.", fontsize=11)
                # A highlighted number in a separate table cell is not inline prose.
                page.draw_rect(box + (0, 60, 0, 60), color=None, fill=color)
                page.insert_text((left, 120), text, fontname="hebo", fontsize=11)
            doc.save(path)

    source = tmp_path / "original.pdf"
    create(source)
    paths = {key: tmp_path / f"{key}.pdf" for key in ("bilingual", "monolingual")}
    for name, path in paths.items():
        create(path, translated=True, dual=name == "bilingual")
    assert repair_reflow(source, paths) == 2
    assert repair_reflow(source, paths) == 0
    for name, path in paths.items():
        with pdf.open(path) as out, pdf.open(source) as original:
            page = out[0]
            assert "-0.02" in page.get_text()
            assert len(page.get_drawings()) == (3 if name == "bilingual" else 1)
            if name == "bilingual":
                assert (
                    page.get_pixmap(clip=original[0].rect).digest == original[0].get_pixmap().digest
                )


def test_reflow_keeps_numeric_emphasis_and_drops_only_an_orphan_prose_underline(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    def render(path, *, reflow):
        with pdf.open() as doc:
            p = doc.new_page(width=410, height=200)
            for i, word in enumerate(("scale jitter", "fixed label", "0.899")):
                y = 42 + 38 * i
                line = f"Examples include {word} in the next column."
                if reflow and i != 1:
                    line = "The paragraph has moved to the left."
                p.insert_text((30, y), line, fontsize=10)
                x = 30 + pdf.get_text_length("Examples include ", fontsize=10)
                p.draw_line(
                    (x, y + 2), (x + pdf.get_text_length(word, fontsize=10), y + 2), width=0.45
                )
            p.insert_text((30, 166), "Unchanged text with literal PDF operators S f* Q n")
            doc.save(path)

    source = tmp_path / "source.pdf"
    path = tmp_path / "translated.pdf"
    render(source, reflow=False)
    render(path, reflow=True)
    with pdf.open(path) as doc:
        data = doc[0].get_text()
    assert repair_reflow(source, {"monolingual": path}) == 1
    with pdf.open(path) as doc:
        assert doc[0].get_text() == data
        assert [round(d["rect"].y0) for d in doc[0].get_drawings()] == [82, 120]
    assert repair_reflow(source, {"monolingual": path}) == 0


def test_reflow_does_not_edit_a_form_shared_across_pages(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    src, moved, output = (tmp_path / name for name in ("src.pdf", "moved.pdf", "output.pdf"))
    _rule_example(src)
    _rule_example(moved, reflow=True)
    for old, name in [(src, tmp_path / "original.pdf"), (moved, output)]:
        with pdf.open(old) as part, pdf.open() as doc:
            for _ in range(2):
                pg = doc.new_page(width=290, height=380)
                pg.show_pdf_page(pg.rect, part, 0)
            doc.save(name)
    data = output.read_bytes()
    assert repair_reflow(tmp_path / "original.pdf", {"monolingual": output}) == 0
    assert output.read_bytes() == data


def test_reflow_keeps_a_footnote_rule_close_to_its_note_across_a_wider_gap(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source, target = tmp_path / "source.pdf", tmp_path / "out.pdf"
    _rule_example(source)
    with pdf.open() as doc:
        page = doc.new_page(width=290, height=380)
        page.insert_text((30, 40), "The preceding paragraph ends earlier.", fontsize=10)
        page.draw_line((32, 72), (102, 72), width=0.4)
        page.insert_text((28, 77), "A text span crossing multiple words.", fontsize=10)
        doc.save(target)

    assert repair_reflow(source, {"monolingual": target}) == 1
    with pdf.open(target) as doc:
        assert rule_collision_pages(doc) == []
        assert abs(doc[0].get_drawings()[0]["rect"].y0 - 64) < 0.1


def test_a_displaced_underline_cannot_also_become_a_movable_separator(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source, target = tmp_path / "source.pdf", tmp_path / "out.pdf"
    for path in (source, target):
        with pdf.open() as doc:
            p = doc.new_page(width=320, height=160)
            phrase = "several important words"
            p.insert_text(
                (24, 60 if path == source else 52),
                "Note " + phrase + " here." if path == source else "A different line of prose.",
                fontsize=10,
            )
            x = 24 + pdf.get_text_length("Note ", fontsize=10)
            p.draw_line((x, 63.5), (x + pdf.get_text_length(phrase, fontsize=10), 63.5), width=0.4)
            p.insert_text(
                (24, 75 if path == source else 68),
                "This new line occupies the full column.",
                fontsize=10,
            )
            doc.save(path)
    with pdf.open(target) as doc:
        assert rule_collision_pages(doc) == [1]
    assert repair_reflow(source, {"monolingual": target}) == 1
    with pdf.open(target) as doc:
        assert not doc[0].get_drawings()


def _write_type3(path, rows):
    # Like a TeX Type 3 bitmap, this asymmetric glyph is drawn downwards.
    import pymupdf as pdf

    with pdf.open() as doc:
        shape = doc.get_new_xref()
        doc.update_object(shape, "<<>>")
        doc.update_stream(shape, b"6 0 0 -7 5 0 d1 0 0 1 -7 re 1 -7 4 1 re 1 -4 3 1 re f")
        font = doc.get_new_xref()
        doc.update_object(
            font,
            f"""<< /Type /Font /Subtype /Type3
            /FontMatrix [1 0 0 -1 0 0] /FontBBox [0 -7 5 0]
            /Encoding << /Type /Encoding /Differences [70 /F] >>
            /CharProcs << /F {shape} 0 R >> /FirstChar 70 /LastChar 70 /Widths [6] >>""",
        )
        for signs in rows:
            page = doc.new_page(width=96 * len(signs), height=64)
            doc.xref_set_key(page.xref, "Resources", f"<< /Font << /Script {font} 0 R >> >>")
            text = " ".join(
                f"BT /Script 3 Tf 1 0 0 {d} {22 + 96 * i} 35 Tm (F) Tj ET"
                for i, d in enumerate(signs)
            )
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, text.encode())
            page.set_contents(stream)
        doc.save(path)


def test_reflow_recovers_reflected_type3_only_with_consistent_source_evidence(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.rules import repair_reflow

    source = tmp_path / "source.pdf"
    target = tmp_path / "target.pdf"
    _write_type3(source, [[-1], [-1]])
    _write_type3(target, [[1], [1]])
    paths = {"monolingual": target}
    assert repair_reflow(source, paths) == 1
    assert repair_reflow(source, paths) == 0
    with pdf.open(source) as original, pdf.open(target) as output:
        for ref, page in zip(original, output, strict=True):
            assert ref.get_pixmap().digest == page.get_pixmap().digest
            assert ref.get_text() == page.get_text()

    # Reused by a correct page or the original half of a bilingual sheet.
    for kind, rows in (("monolingual", [[1], [-1]]), ("bilingual", [[-1, 1], [-1, 1]])):
        _write_type3(target, rows)
        unchanged = target.read_bytes()
        assert repair_reflow(source, {kind: target}) == 0
        assert unchanged == target.read_bytes()


def test_oblique_labels_follow_nested_form_coordinates_without_copying_the_page(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.document import DocumentContext
    from scisvc.translation.rules import repair_reflow

    source = tmp_path / "source.pdf"
    dest = tmp_path / "mono.pdf"
    with pdf.open() as chart, pdf.open() as paper, pdf.open() as output:
        plot = chart.new_page(width=180, height=160)
        # One text object removed before a diagonal run. Its glyph advances
        # must not change the position of the next text matrix.
        plot.insert_text((20, 30), "BT (body) ET")
        origin = pdf.Point(65, 122)
        plot.insert_text(origin, "axis-label", morph=(origin, pdf.Matrix(41)), color=(0, 0, 1))
        plot.draw_line((0, 90), (180, 90))
        page = paper.new_page(width=420, height=220)
        for dx in (0, 211):
            page.show_pdf_page(pdf.Rect(dx + 12, 22, dx + 192, 182), chart, 0)
        paper.save(source)
        expected = DocumentContext.read(paper).source
        output.new_page(width=420, height=220).insert_text((10, 15), "Existing output")
        output.save(dest)
        positions = [r.tl for r in page.search_for("axis-label")]
    assert repair_reflow(source, {"monolingual": dest}, expected) == 2
    assert repair_reflow(source, {"monolingual": dest}, expected) == 0
    with pdf.open(dest) as rendered:
        page = rendered[0]
        assert page.get_text().splitlines() == ["Existing output", "axis-label", "axis-label"]
        assert len(positions) == 2
        for point, rect in zip(positions, page.search_for("axis-label"), strict=True):
            assert abs(point - rect.tl) < 0.02
        assert not page.get_drawings()


def test_hidden_oblique_text_is_never_revealed_by_reflow(tmp_path):
    import pymupdf as pdf

    from scisvc.translation.document import DocumentContext
    from scisvc.translation.rules import repair_reflow

    source, target = tmp_path / "source.pdf", tmp_path / "target.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        point = pdf.Point(180, 220)
        page.insert_text(point, "concealed", morph=(point, pdf.Matrix(-40)))
        page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
        other = pdf.Point(72, 100)
        page.insert_text(
            other, "Long visible text on the same chart", morph=(other, pdf.Matrix(20))
        )
        expected = DocumentContext.read(doc).source
        assert expected.oblique
        doc.save(source)
    with pdf.open() as doc:
        doc.new_page().insert_text((30, 30), "Translated body")
        doc.save(target)
    original = target.read_bytes()
    assert repair_reflow(source, {"monolingual": target}, expected) == 0
    assert target.read_bytes() == original


def test_horizontal_connectors_behind_label_backgrounds_do_not_strike_through_text():
    import pymupdf as pdf

    with pdf.open() as doc:
        for variant in ("opaque", "translucent", "gap", "front"):
            page = doc.new_page(width=400, height=300)

            def connector(p=page):
                p.draw_rect((20, 91, 380, 92), color=None, fill=(0.36, 0.38, 0.4))

            if variant != "front":
                connector()
            rect = (80, 78, 300, 86 if variant == "gap" else 108)
            page.draw_rect(
                rect,
                color=None,
                fill=(0.1, 0.55, 0.8),
                fill_opacity=0.65 if variant == "translucent" else 1,
            )
            page.insert_text((95, 98), "Diagram annotation", fontsize=14, color=(1, 1, 1))
            if variant == "front":
                connector()
        assert rule_collision_pages(doc) == [2, 3, 4]


def test_bilingual_review_only_counts_new_rules_in_the_translated_half():
    import pymupdf as pdf

    with pdf.open() as doc:
        for dx in (0, 400):
            page = doc.new_page(width=800, height=300)
            page.draw_line((20 + dx, 91), (380 + dx, 91))
            page.insert_text((45 + dx, 97), "A crossed sentence.", fontsize=14)
        assert rule_collision_pages(doc) == [1, 2]
        assert rule_collision_pages(doc, bilingual=True) == [2]


def test_wrapped_instruction_needs_a_numbered_row_and_free_space_before_the_rule():
    import pymupdf as pdf

    from scisvc.translation.rules import _wrapped_labels

    with pdf.open() as doc:
        for _ in range(3):
            doc.new_page()
        source, output, plain = doc[0], doc[1], doc[2]
        source.insert_text((20, 98), "7: final step", fontsize=10)
        output.insert_text((34, 98), "另一个", fontsize=8, fontname="china-s")
        output.insert_text((34, 110), "字", fontsize=8, fontname="china-s")
        output.draw_line((18, 106), (251, 106))
        assert not list(_wrapped_labels(plain, output, 0, output.get_drawings()))
        [(box, right, dy)] = _wrapped_labels(source, output, 0, output.get_drawings())
        assert right > 20 and dy == -12 and (35, 106) in box
        output.draw_rect((61, 93, 65, 96), fill=(0, 0, 0))
        assert not list(_wrapped_labels(source, output, 0, output.get_drawings()))


def test_ocr_overlay_requires_the_same_unpainted_text_in_the_output(tmp_path):
    import pymupdf

    from scisvc.inspection.pages import OutputPages
    from scisvc.translation.document import DocumentContext

    path = tmp_path / "overlay.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((48, 55), "One hidden line", render_mode=3)
        page.insert_text((48, 90), "A second line", render_mode=3)
        page.insert_text((48, 130), "Figure ", fontname="helv")
        page.insert_text((80, 130), "8: A figure with a search layer", fontname="hebo")
        source = DocumentContext.read(doc).source
        assert len(source.overlays[1]) == 2
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((48, 55), "One hidden line", render_mode=3)
        page.insert_text((48, 90), "A second line")
        doc.save(path)
    output = OutputPages.read(path, source, "monolingual", False)
    assert output.retained_overlays == {1: {0}}


def test_only_the_same_strike_through_the_same_text_can_match_an_annotated_example():
    from collections import Counter

    import pymupdf

    from scisvc.inspection.rendered import example_strikes

    with pymupdf.open() as doc:

        def example(text, *, offset=0, rule=True):
            page = doc.new_page(width=300, height=300)
            page.insert_text((62, 74), text, fontsize=10)
            if rule:
                page.draw_line((62, 71 + offset), (141, 71 + offset), width=0.5)
            return page

        original = example("incorrect example")
        marks = Counter(example_strikes(original, (55, 50, 165, 98)))
        assert sum(marks.values()) == 1
        example("another example")
        example("incorrect example", offset=0.3)
        example("incorrect example", rule=False)
        assert rule_collision_pages(doc) == [1, 2, 3]
        assert rule_collision_pages(doc, strikes={i: marks for i in range(1, 5)}) == [2, 3, 4]
