"""A visible literal URL remains usable on both sides without covering other links."""

from pathlib import Path

import pymupdf
import pytest

from scisvc.links import restore_source_links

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
