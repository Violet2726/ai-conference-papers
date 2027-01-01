"""A visible literal URL remains usable on both sides without covering other links."""

from pathlib import Path

import pymupdf
import pytest

from scisvc.links import restore_source_links
from scisvc.translation.reuse import DocumentTranslations

URI = "https://example.org/studies/29/1"
WIDTH = 400


def page_pair(tmp_path: Path, label: str, translated: list[str], conflict=False):
    source = tmp_path / "source.pdf"
    output = tmp_path / "bilingual.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH, height=500)
        page.insert_text((40, 100), label)
        page.insert_link({"kind": pymupdf.LINK_URI, "uri": URI, "from": page.search_for(label)[0]})
        doc.save(source)
    with pymupdf.open() as doc:
        page = doc.new_page(width=2 * WIDTH, height=500)
        page.insert_text((40, 100), label)
        for i, word in enumerate(translated):
            page.insert_text((WIDTH + 40, 120 + i * 35), word)
        if conflict:
            box = next(box for box in page.search_for(URI) if box.x0 >= WIDTH)
            page.insert_link(
                {"kind": pymupdf.LINK_URI, "uri": "https://other.example", "from": box}
            )
        doc.save(output)
    return source, output


@pytest.mark.parametrize("same", [True, False])
def test_rotated_version_stamp_requires_exact_target_and_source_evidence(tmp_path, same):
    label = "arXiv:2401.12345v2  [cs.AI]  12 Jan 2024"
    uri = "https://arxiv.org/abs/2401.12345v2"
    src, dst = tmp_path / "paper.pdf", tmp_path / "copy.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH, height=400)
        page.insert_text((38, 340), label, rotate=90)
        box = page.search_for(label)[0]
        box.x1 = box.x0 + box.width * 0.4
        page.insert_link({"from": box, "kind": pymupdf.LINK_URI, "uri": uri})
        doc.save(src)
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH * 2, height=400)
        page.insert_text((38, 340), label, rotate=90)
        page.insert_text((WIDTH + 38, 340), label if same else label.replace("v2", "v1"), rotate=90)
        doc.save(dst)
    for _ in range(2):
        restore_source_links(src, {"bilingual": dst}, first_source_page=0)
        with pymupdf.open(dst) as doc:
            hits = doc[0].get_links()
            assert len(hits) == (2 if same else 1)
            assert all(a["uri"] == uri for a in hits)


def test_reflowed_address_clickable_on_both_sides_at_most_once(tmp_path):
    src, dst = page_pair(tmp_path, URI, [URI, URI])
    for _ in range(2):
        metrics = restore_source_links(src, {"bilingual": dst}, first_source_page=0)["bilingual"]
        assert metrics["source_links"] == metrics["restored_links"] == 1
        with pymupdf.open(dst) as doc:
            links = sorted(doc[0].get_links(), key=lambda item: item["from"].x0)
            assert len(links) == 2
            assert links[0]["from"].x1 < WIDTH < links[1]["from"].x0
            assert 100 < links[1]["from"].y0 < 130
            for link in links:
                assert link["uri"] == doc[0].get_text(clip=link["from"]).strip() == URI


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (URI, URI + "2"),
        (URI, URI + "/data"),
        (URI, URI.replace("studies", "Studies")),
        ("open paper", "open paper"),
        ("https://other.example", URI),
    ],
)
def test_no_ambiguous_or_mismatched_url_mirrors(tmp_path, source, target):
    src, dst = page_pair(tmp_path, source, [target])
    restore_source_links(src, {"bilingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        links = doc[0].get_links()
        assert len(links) == 1 and links[0]["from"].x1 < WIDTH


def test_existing_right_hand_target_is_never_overwritten(tmp_path):
    src, dst = page_pair(tmp_path, URI, [URI], conflict=True)
    restore_source_links(src, {"bilingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        assert sorted(link["uri"] for link in doc[0].get_links()) == [URI, "https://other.example"]


def test_link_labels_use_printed_bullets_and_reject_disagreement_or_addresses():
    rows = DocumentTranslations(lambda text, _: text)
    rows.remember("{v1}Data", "plain text", "{v1}数据", {"{v1}": "•"})
    rows.remember("Home", "plain text", "https://other.example")
    rows.remember("{v1}Set", "plain text", "{v1}集合", {"{v1}": "∅"})
    assert rows.link_labels() == {"•Data": "数据"}
    rows.remember("{v2}Data", "plain text", "{v2}数据集", {"{v2}": "•"})
    assert not rows.link_labels()


@pytest.mark.parametrize(
    ("case", "restored"),
    [
        ("exact", True),
        ("no evidence", False),
        ("other wording", False),
        ("different bullet", False),
        ("ordinary prose", False),
        ("wrong color", False),
        ("moved", False),
        ("wider", False),
        ("overprint", False),
    ],
)
def test_external_label_requires_the_same_validated_row_and_printed_location(
    tmp_path, case, restored
):
    source, output = tmp_path / "source.pdf", tmp_path / "output.pdf"
    blue = (0, 0, 1)
    labels = {"Source code": "源代码"}
    if case == "no evidence":
        labels = {}
    if case == "different bullet":
        labels = {"•Source code": "源代码"}
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 100), "Source code", color=blue)
        box = page.search_for("Source code")[0]
        page.insert_link({"kind": pymupdf.LINK_URI, "uri": URI, "from": box})
        doc.save(source)
    with pymupdf.open() as doc:
        page = doc.new_page()
        label = "源代码"
        if case == "other wording":
            label = "代码库"
        if case == "ordinary prose":
            label += "已发布"
        if case == "wider":
            label = "查看源代码文件"
            labels = {"Source code": label}
        page.insert_text(
            (40, 120 if case == "moved" else 100),
            label,
            color=(0, 0, 0) if case == "wrong color" else blue,
            fontname="china-s",
        )
        if case == "overprint":
            page.insert_text((40, 100), "测试", fontname="china-s")
        page.insert_text((40, 200), "源代码", fontname="china-s", color=blue)
        doc.save(output)
    metrics = restore_source_links(
        source, {"monolingual": output}, first_source_page=0, labels=labels
    )["monolingual"]
    assert metrics["unmatched_links"] == int(not restored)
    with pymupdf.open(output) as doc:
        links = doc[0].get_links()
        assert len(links) == int(restored)
        if restored:
            assert links[0]["uri"] == URI
            assert abs(links[0]["from"].x1 - 73) < 0.01
            assert links[0]["from"].y1 < 104


def test_external_label_evidence_does_not_mirror_concealed_urls(tmp_path):
    source, output = tmp_path / "paper.pdf", tmp_path / "spread.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH)
        page.insert_text((40, 100), "Code", color=(0, 0, 1))
        page.insert_link({"kind": pymupdf.LINK_URI, "uri": URI, "from": page.search_for("Code")[0]})
        doc.save(source)
    with pymupdf.open() as doc:
        page = doc.new_page(width=2 * WIDTH)
        page.insert_text((40, 100), "Code", color=(0, 0, 1))
        page.insert_text((WIDTH + 40, 100), "代码", fontname="china-s", color=(0, 0, 1))
        doc.save(output)
    restore_source_links(
        source, {"bilingual": output}, first_source_page=0, labels={"Code": "代码"}
    )
    with pymupdf.open(output) as doc:
        (link,) = doc[0].get_links()
        assert link["from"].x1 < WIDTH


@pytest.mark.parametrize("kind", ["monolingual", "bilingual"])
def test_footnote_with_split_runs_matches_only_the_complete_url(tmp_path, kind):
    source, output = page_pair(tmp_path, "1" + URI, [])
    with pymupdf.open() as doc:
        offset = WIDTH if kind == "bilingual" else 0
        page = doc.new_page(width=WIDTH + offset, height=500)
        if offset:
            page.insert_text((40, 100), "1" + URI)
        for i, suffix in enumerate(("2", "/extra", "")):
            page.insert_text(
                (offset + 40, 120 + i * 35), "1 " + URI.replace("/29/", " / 29 / ") + suffix
            )
        doc.save(output)
    metrics = restore_source_links(source, {kind: output}, first_source_page=0)[kind]
    assert not metrics["unmatched_links"]
    with pymupdf.open(output) as doc:
        matches = [link for link in doc[0].get_links() if link["from"].x0 > offset]
        assert len(matches) == 1
        assert matches[0]["uri"] == URI
        rect = matches[0]["from"]
        assert 173 < rect.y0 < 190
        assert "".join(doc[0].get_text(clip=rect).split()) == URI


def test_preview_preserves_only_jumps_inside_its_page_range():
    from scisvc.preflight import _copy_selection_links

    with pymupdf.open() as original, pymupdf.open() as preview:
        for _ in range(4):
            original.new_page()
        for i in range(4):
            original[1].insert_link(
                dict(
                    kind=pymupdf.LINK_GOTO,
                    page=i,
                    to=pymupdf.Point(0, 0),
                    **{"from": pymupdf.Rect(10, 10 + i * 30, 30, 25 + i * 30)},
                )
            )
        with pymupdf.open(stream=original.tobytes(), filetype="pdf") as src:
            preview.insert_pdf(src, from_page=1, to_page=2, links=False)
            assert _copy_selection_links(src, preview, 1) == []
        with pymupdf.open(stream=preview.tobytes(), filetype="pdf") as out:
            assert sorted(dest["page"] for dest in out[0].get_links()) == [0, 1]


def test_footnote_marker_does_not_become_part_of_the_address(tmp_path):
    source, output = page_pair(tmp_path, "2" + URI, ["2" + URI])
    restore_source_links(source, {"bilingual": output}, first_source_page=0)
    with pymupdf.open(output) as doc:
        (mirror,) = [x for x in doc[0].get_links() if x["from"].x0 > WIDTH]
        assert doc[0].get_text(clip=mirror["from"]).strip() == mirror["uri"] == URI


def wrapped_pair(tmp_path, kind, lines, *, second_uri=URI, conflict=False, step=14):
    src, dst = tmp_path / "input.pdf", tmp_path / "result.pdf"
    fragments = ["https://example.org/", "studies/29/1"]
    original = "See 2" + "\n".join(fragments) + "."
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH, height=500)
        page.insert_text((40, 80), original)
        for label, uri in zip(fragments, (URI, second_uri), strict=True):
            page.insert_link(
                dict(kind=pymupdf.LINK_URI, uri=uri, **{"from": page.search_for(label)[0]})
            )
        doc.save(src)
    with pymupdf.open() as doc:
        offset = WIDTH if kind == "bilingual" else 0
        page = doc.new_page(width=WIDTH + offset, height=500)
        if offset:
            page.insert_text((40, 80), original)
        for i, line in enumerate(lines):
            page.insert_text((offset + 40, 115 + step * i), line)
        if conflict:
            box = next(r for r in page.search_for(lines[-1]) if r.x0 > offset)
            page.insert_link(
                {"kind": pymupdf.LINK_URI, "uri": "https://other.example", "from": box}
            )
        doc.save(dst)
    return src, dst, offset


@pytest.mark.parametrize("kind", ["monolingual", "bilingual"])
@pytest.mark.parametrize(
    "lines",
    [
        [URI],
        ["https://example.org/studies/", "29/1"],
        ["https:", "//example.org/", "studies/29/1."],
    ],
)
def test_reassign_complete_wrapped_url_to_new_line_breaks(tmp_path, kind, lines):
    src, dst, offset = wrapped_pair(tmp_path, kind, lines)
    for _ in range(2):
        metrics = restore_source_links(src, {kind: dst}, first_source_page=0)[kind]
        assert metrics["source_links"] == 2 and metrics["unmatched_links"] == 0
        with pymupdf.open(dst) as doc:
            page = doc[0]
            links = page.get_links()
            targets = sorted(
                [item["from"] for item in links if item["from"].x0 > offset], key=lambda r: r.y0
            )
            assert len(links) == len(lines) + (2 if offset else 0)
            assert len(targets) == len(lines)
            assert all(item["uri"] == URI for item in links)
            assert "".join(page.get_text(clip=r).strip() for r in targets) == URI


@pytest.mark.parametrize(
    ("tail", "options"),
    [
        ("studies/29/12", {}),
        ("studies/29/1/data", {}),
        ("Studies/29/1", {}),
        ("studies/29/1", {"step": 41}),
        ("studies/29/1", {"second_uri": "https://other.example"}),
        ("studies/29/1", {"conflict": True}),
    ],
)
def test_never_publish_partial_translated_address(tmp_path, tail, options):
    src, dst, offset = wrapped_pair(
        tmp_path, "bilingual", ["https://example.org/", tail], **options
    )
    restore_source_links(src, {"bilingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        assert [item["uri"] for item in doc[0].get_links() if item["from"].x0 > offset] == (
            ["https://other.example"] if options.get("conflict") else []
        )


def test_a_wrapped_address_needs_a_line_longer_than_the_original_column(tmp_path):
    from scisvc.translation.layout import _url_runs

    def segments(page):
        boxes = list(_url_runs(page, page.get_text("blocks")))
        return [page.get_text(clip=box + (-1, -1, 1, 1)).strip() for box in boxes]

    src, _, _ = wrapped_pair(tmp_path, "monolingual", [URI])
    with pymupdf.open(src) as doc:
        assert segments(doc[0]) == ["https://example.org/", "studies/29/1"]
    with pymupdf.open() as doc:
        page = doc.new_page(width=WIDTH, height=500)
        page.insert_text(
            (40, 80),
            "Download our reproducibility materials from https://example.org/\nstudies/29/1.",
        )
        assert not segments(page)


def test_reserve_the_complete_standalone_address_before_formula_parsing():
    from scisvc.translation.layout import _url_runs

    url = "https://example.org/model_archive/test_subset"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 40), "The training inputs are released at\n" + url + ".", fontsize=10)
        [rect] = _url_runs(page, page.get_text("blocks"))
        assert page.get_text(clip=rect + (-1, -1, 1, 1)).strip() == url
        # Do not use a copy of the address elsewhere as evidence.
        page.insert_text((60, 110), url, fontsize=9)
        assert not list(_url_runs(page, page.get_text("blocks")))
        other = doc.new_page()
        other.insert_text((40, 40), "The archive is at " + url + ".", fontsize=10)
        assert not list(_url_runs(other, other.get_text("blocks")))


def test_unsupported_links_report_their_page_inside_the_selected_range():
    from scisvc.preflight import _copy_selection_links

    with pymupdf.open() as doc, pymupdf.open() as selected:
        for _ in range(4):
            doc.new_page()
        for y in (80, 120):
            doc[2].insert_link(
                {
                    "kind": pymupdf.LINK_URI,
                    "uri": "mailto:reader@example.org",
                    "from": pymupdf.Rect(40, y, 80, y + 10),
                }
            )
        with pymupdf.open(stream=doc.tobytes(), filetype="pdf") as src:
            selected.insert_pdf(src, from_page=1, to_page=3, links=False)
            assert _copy_selection_links(src, selected, 1) == [2]
            assert not selected[1].get_links()


def test_parenthesized_address_survives_wrapping_and_a_fullwidth_closing_mark():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 82), "See (https://example.org/")
        page.insert_text((30, 96), "studies/29/1")
        x = page.search_for("studies/29/1")[0].x1
        page.insert_text((x, 96), "）。", fontname="china-s")
        hits = PageSearch(page, page.rect).url_boxes(URI)
        assert len(hits) == 1 and len(next(iter(hits))) == 2
        assert not PageSearch(page, page.rect).url_boxes(URI[:-2])


def test_url_can_end_before_a_chinese_sentence_but_not_inside_a_longer_path():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((10, 50), "主页：", fontname="china-s", fontsize=10)
        for y, tail in [(50, "。数据来源"), (74, ".csv"), (98, "/examples")]:
            page.insert_text((40, y), URI, fontsize=10)
            x = 40 + pymupdf.get_text_length(URI, fontsize=10)
            page.insert_text((x, y), tail, fontname="china-s" if y == 50 else "helv", fontsize=10)
        ((box,),) = PageSearch(page, page.rect).url_boxes(URI)
        assert box[1] < 50 < box[3]
        assert page.get_text(clip=box).strip() == URI


@pytest.mark.parametrize(
    "prefix,address,expected", [("8", URI, True), ("See ", URI, False), ("8", URI + "a", False)]
)
def test_letter_spaced_address_must_fill_a_block_and_match_its_link(prefix, address, expected):
    from scisvc.translation.document import DocumentContext

    with pymupdf.open() as doc:
        page = doc.new_page()
        label = prefix + "https : / / example . org / studies / 29 / 1"
        page.insert_text((40, 94), label)
        page.insert_link(
            {"kind": pymupdf.LINK_URI, "uri": address, "from": page.search_for(label)[0]}
        )
        page = doc.reload_page(page)
        ctx = DocumentContext.read(doc)
        assert (page.get_text("blocks")[0][:5] in ctx.vocabulary.fixed_layout) == expected
        assert (0 in ctx.source.fixed_blocks.get(1, ())) == expected
