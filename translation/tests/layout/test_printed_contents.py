"""Translate the labels of a printed index separately from its physical navigation."""

from types import SimpleNamespace

import pymupdf as pdf

from scisvc.links import restore_source_links
from scisvc.translation.contents import contents_rows
from scisvc.translation.structure import split_contents


def entries(folios=(2, 2, 3, 4), dots=True):
    for i, page in enumerate(folios):
        y = 60 + 18 * i
        for x, right, word in [
            (24, 38, "A" if not i else f"A.{i}"),
            (47, 90, "Methods"),
            *([(j, j + 2, ".") for j in (100, 107, 114, 121)] if dots and i else []),
            (144, 150, str(page)),
        ]:
            yield (x, y, right, y + 10, word, i, 0, 0)


def test_printed_index_does_not_reflow_folios_or_consume_following_prose():
    words = list(entries())
    words.append((24, 134, 90, 142, "Abstract", 4, 0, 0))

    def regions():
        layout = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[22, 57, 160, 148])]
        )
        split_contents(layout, words)
        return [(layout.names[b.cls], b.xyxy) for b in layout.boxes]

    boxes = regions()
    assert [b for kind, b in boxes if kind == "title"] == [
        [47, 60 + 18 * i, 90, 70 + 18 * i] for i in range(4)
    ]
    assert any(kind == "plain text" and b[1] < 134 < b[3] for kind, b in boxes)
    assert not list(contents_rows(list(entries(dots=False))))
    assert not list(contents_rows(list(entries((2, 4, 3, 3)))))
    # A stray sentence in the gap cannot disappear into the non-reflowing layer.
    words.append((30, 90, 80, 94, "Note", 5, 0, 0))
    assert regions() == [("plain text", [22, 57, 160, 148])]


def test_index_jump_uses_translated_title_only_on_verified_row(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    for path in (source, output):
        with pdf.open() as doc:
            for _ in range(4):
                doc.new_page()
            p = doc[0]
            for i in range(3):
                y = 80 + i * 20
                p.insert_text((40, y), f"A.{i + 1}", fontsize=10)
                p.insert_text((68, y), "Methods" if path == source else "Modelle", fontsize=10)
                p.insert_text((119, y), ". . . . . . . . .", fontsize=10)
                page = i + 2 if path == source or i != 1 else 9
                p.insert_text((190, y), str(page), fontsize=10)
                if path == source:
                    edge = p.search_for("Methods")[-1]
                    p.insert_link(
                        {
                            "kind": pdf.LINK_GOTO,
                            "page": page - 1,
                            "from": pdf.Rect(39, y - 9, edge.x1 + 1, y + 1),
                            "to": pdf.Point(30, y),
                        }
                    )
            doc.save(path)
    with pdf.open(source) as doc:
        assert len(list(contents_rows(doc[0].get_text("words")))) == 3
    metrics = restore_source_links(source, {"monolingual": output}, first_source_page=0)
    assert metrics["monolingual"]["internal_links_not_restored"] == 1
    with pdf.open(output) as doc:
        links = doc[0].get_links()
        assert [link["page"] for link in links] == [1, 3]
        assert all(88 < link["from"].x1 < 119 for link in links)
