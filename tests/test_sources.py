"""Audit source evidence independently of the catalogue builder and any HTTP service."""

import json
from hashlib import sha256

import pytest

from tools.acquire import acm_guide, byline, cvf, guide, ieee
from tools.acquire.crossref import deposits
from tools.acquire.fulltext import read_abstract
from tools.acquire.http import Fetcher, FetchError, MissingResource
from tools.acquire.text import author_name, clean
from tools.volumes import published


def test_entities_and_controls_are_not_part_of_author_names():
    assert author_name("\u202aO&amp;#x27;Connor\u202c") == "O'Connor"
    assert author_name("Tina Blank") == "Tina Blank"
    assert author_name("A. M. O’Neil;") == "A. M. O’Neil"
    assert clean("all \u200cpotential <SEG> labels") == "all potential <SEG> labels"
    assert clean("نام\u200cخانوادگی") == "نام\u200cخانوادگی"


def test_byline_uses_unambiguous_author_neighbors():
    names = ["Anna Smith", "S", "Eli Brown"]
    assert byline._missing_author(names, 1, "Anna Smith1, Mark Zhao2, Eli Brown") == "Mark Zhao"
    with pytest.raises(ValueError):
        byline._missing_author(names, 1, "Anna Smith1,2 Institute of Science, Eli Brown")
    with pytest.raises(ValueError):
        byline._missing_author(names, 1, "Anna Smith1, Mark Zhao2, Anna Smith3, Eli Brown")


def test_math_prefix_requires_typesetting_evidence():
    parts = [("<", 40, 18), ("SIG", 40, 18), ("n", 37, 11), (">", 40, 18)]
    assert byline._prefix(parts, ": An example") == "$<SIG_n>$: An example"
    with pytest.raises(ValueError):
        byline._prefix(parts[:-1], ": An example")


def test_abstract_requires_title_body_and_unambiguous_boundaries():
    body = ("We study multiple independent procedures using a test collec-\ntion. " * 7).strip()
    text = f"Learning about Data\nAbstract\n{body}\n1 Introduction\nUnrelated."
    result = read_abstract(text, "Learning about Data")
    assert "Unrelated" not in result and "collection." in result
    for bad in [
        text.replace("Introduction", "Methods"),
        text.replace("Data", "Cows"),
        text + "\nAbstract\n",
        text.replace(".\n1", "\n1"),
    ]:
        with pytest.raises(ValueError):
            read_abstract(bad, "Learning about Data")


def test_unregistered_abstract_evidence_cannot_enter_another_volume(tmp_path, monkeypatch):
    data = b'<collection><volume id="long"><paper id="1"><title>One</title><author><last>Writer</last></author></paper></volume></collection>'
    folder = tmp_path / "evidence"
    folder.mkdir()
    (folder / "volume.xml").write_bytes(data)
    pin = dict(
        file="volume.xml",
        sha256=sha256(data).hexdigest(),
        articles=[dict(url="https://aclanthology.org/2025.acl-long.2.pdf")],
    )
    from tools import volumes
    from tools.acquire.acl import parse

    monkeypatch.setitem(volumes.PINS, "acl/2025", pin)
    with pytest.raises(ValueError, match="unresolved article"):
        published(tmp_path, "acl/2025", parse(data, 2025))


class Cursor:
    def __init__(self, second):
        self.pages = iter(
            [
                {"total-results": 2, "items": [{"DOI": "10.1/a"}], "next-cursor": "A +/="},
                second,
            ]
        )
        self.urls = []

    def fetch(self, url, *args, **kw):
        self.urls.append(url)
        return json.dumps({"message": next(self.pages)}).encode()


def test_cursor_preserves_server_position():
    client = Cursor({"total-results": 2, "items": [{"DOI": "10.1/b"}]})
    rows, origin = deposits(client, "x", "prefix:10.1", "DOI")
    assert len(rows) == 2 and origin == client.urls[0]
    assert "cursor=A+%2B%2F%3D" in client.urls[1]
    assert "offset=" not in origin


@pytest.mark.parametrize(
    "page",
    [
        {"total-results": 2, "items": [{"DOI": "10.1/A"}]},
        {"total-results": 3, "items": [{"DOI": "10.1/b"}]},
        {"total-results": 2, "items": []},
    ],
)
def test_ambiguous_deposit_stops_assembly(page):
    with pytest.raises(FetchError):
        deposits(Cursor(page), "x", "prefix:10.1", "DOI")


def test_publisher_links_require_a_real_missing_page(tmp_path, monkeypatch):
    url = "https://openaccess.thecvf.com/content/2026/html/Test.html"
    cover = "https://cvpr.thecvf.com/virtual/2026/poster/1234"
    raw = '<dt class="ptitle"><a href="https://arxiv.org/abs/2501.12345">arXiv</a>'
    record = dict(id="sample", doi=None, url=url, pdf_url=url)
    fetcher = Fetcher(tmp_path)

    def missing(*args):
        raise MissingResource("openaccess.thecvf.com", 404)

    def temporary(*args):
        raise FetchError("handshake failed")

    monkeypatch.setattr(fetcher, "_download", temporary)
    with pytest.raises(FetchError, match="handshake"):
        cvf.publication_links([record], raw, {"sample": cover}, fetcher)
    assert record["url"] == url
    monkeypatch.setattr(fetcher, "_download", missing)
    cvf.publication_links([record], raw, {"sample": cover}, fetcher)
    assert record["url"] == cover and record["pdf_url"] == "https://arxiv.org/pdf/2501.12345"
    record["url"] = url
    cvf.publication_links([record], raw, {"sample": cover}, Fetcher(tmp_path, offline=True))
    assert record["url"] == cover


def test_volume_byline_and_title_must_identify_one_paper():
    title = "A Small Reproducible Study of Search Efficiency"
    row = {"id": "one", "title": title, "authors": ["Alice Kim", "Kai Lee"]}
    deposit = {
        "DOI": "10.1109/abc",
        "title": [title],
        "author": [dict(given="K.", family="Alice"), dict(given="L.", family="Kai")],
    }
    assert ieee.associate([row], [deposit]) == {"one": deposit}
    assert not ieee.associate([row, dict(row, id="two")], [deposit])
    assert not ieee.associate([row], [deposit, dict(deposit, DOI="10.1109/def")])
    assert not ieee.associate(
        [row], [dict(deposit, author=[dict(name="Unrelated Writer")])], lambda _: title
    )
    missing = dict(deposit, author=[])
    assert not ieee.associate([row], [missing])
    assert ieee.associate([row], [missing], lambda _: title + " Alice Kim") == {"one": missing}


def test_guide_preserves_oral_and_rejects_misattributed_title():
    items = [
        dict(id="1", authors=["A. Alice"], title="Visual Modeling"),
        dict(id="2", authors=["Bob Li"], title="Measured Search"),
    ]
    pages = [
        "Poster Session 2\n1 Measured Search,\u2002 Bob Li",
        "Oral Session 1A: Learning\n🏆 - Award candidate paper\n1 Visual Modeling,\u2002 A. Alice\n"
        "Poster Session 1\n1 Visual Modeling,\u2002 A. Alice\n2 ❉ Measured Search,\u2002 Somebody Else",
    ]
    guide.apply(items, pages)
    assert [r["presentation"] for r in items] == ["Oral", None]


def test_mm_matches_only_registered_papers():
    rows = [dict(id="a", authors=["Cora Wu"], title="Testing Methods")]
    slots = [
        "• Poster-Mo-A3 Testing Methods Cora Wu (Institute)\n• Oral-TmII-1 · 11:20–11:35 Testing Methods Cora Wu (Institute)\n• Poster-9 Another Problem"
    ]
    assert acm_guide.presentations(rows, slots) == {"a": "Oral"}
