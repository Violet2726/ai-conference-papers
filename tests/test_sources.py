"""Audit source evidence independently of the catalogue builder and any HTTP service."""

import json
from hashlib import sha256

import pytest

from paperdata.pipeline.acquire import acm_guide, byline, cvf, guide, ieee
from paperdata.pipeline.acquire.crossref import deposits
from paperdata.pipeline.acquire.fulltext import read_abstract
from paperdata.pipeline.acquire.http import Fetcher, FetchError, MissingResource
from paperdata.pipeline.acquire.text import author_name, clean
from paperdata.pipeline.volumes import published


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
    from paperdata.pipeline import volumes
    from paperdata.pipeline.acquire.acl import parse

    monkeypatch.setitem(volumes.VOLUMES, "acl/2025", pin)
    with pytest.raises(ValueError, match="unresolved article"):
        published(tmp_path, "acl/2025", parse(data, 2025))


def test_published_correction_changes_only_the_attested_span(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import pypdf

    from paperdata.pipeline.acquire.fulltext import from_pdf

    path = tmp_path / "evidence.pdf"
    path.write_bytes(b"fixture")
    url = "https://aclanthology.org/2026.acl-long.5.pdf"
    sentence = "We evaluate an English corpus in four different domains. "
    printed = (
        "Learning about Data\nAbstract\nThe price for Model-38B is $14. "
        + sentence * 5
        + "\n1 Introduction\n"
    )
    page = SimpleNamespace(extract_text=lambda: printed)
    monkeypatch.setattr(pypdf, "PdfReader", lambda _: SimpleNamespace(pages=[page]))
    record = dict(title="Learning about Data", pdf_url=url, abstract="The price for Model-3-8B is 14.")
    expected = "The price for Model-3-8B is $14."
    source = dict(
        url=url,
        sha256=sha256(path.read_bytes()).hexdigest(),
        abstract_sha256=sha256(expected.encode()).hexdigest(),
        corrections=[["is 14.", "is $14."]],
    )
    assert from_pdf(path, record, source) == expected
    for pair in [["is 14.", "is $15."], ["is 17.", "is $14."]]:
        with pytest.raises(ValueError, match="Unconfirmed"):
            from_pdf(path, record, dict(source, corrections=[pair]))
    with pytest.raises(ValueError, match="Conflicting"):
        from_pdf(path, record, dict(source, corrections=[]))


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


def _unpublished_text():
    from conftest import make_record

    from paperdata.pipeline.records import admit

    row = make_record(title="Ranking C++ Methods in Real Applications", abstract=None)
    return admit(row, "iclr/2025", {"observed_on": "2026-01-01", "status": "published"})


def _preprint(**overrides):
    return {
        "id": "2501.23456",
        "versions": [{"version": "v1"}, {"version": "v2"}],
        "title": "Ranking C++ Methods in Real Applications",
        "authors_parsed": [["Lovelace", "Ada", ""], ["Turing", "Alan", ""]],
        "abstract": "We examine how changes to the ranking affect the first page of results across multiple collections of papers.",
        **overrides,
    }


def test_preprint_identity_and_evidence_are_version_bound():
    from paperdata.pipeline.abstracts import arxiv
    from paperdata.verify import check_abstract

    item = _unpublished_text()
    arxiv([item], [_preprint()])
    credit = item["evidence"]["abstract"]
    assert item["abstract"] == _preprint()["abstract"]
    assert credit["provider"] == "arxiv" and credit["locator"] == "https://arxiv.org/abs/2501.23456v2"
    assert "abstract" not in item["evidence"]["missing"]
    check_abstract(item, synthetic=False)


@pytest.mark.parametrize(
    "changes",
    [
        {"comments": "We are withdrawing to revise the research plan."},
        {"comments": "Please withdraw this preprint."},
        {"comments": "The paper needs to be retracted."},
        {"comments": "Withdrawn by authors."},
        {"title": "Ranking C Methods in Real Applications"},
        {"title": "Ranking C# Methods in Real Applications"},
        {"authors_parsed": [["Turing", "Alan", ""], ["Lovelace", "Ada", ""]]},
        {"authors_parsed": [["Lovelace", "Andrew", ""], ["Turing", "Alex", ""]]},
        {"versions": []},
    ],
)
def test_preprint_must_match_the_paper_and_have_no_recall_notice(changes):
    from paperdata.pipeline.abstracts import arxiv

    item = _unpublished_text()
    arxiv([item], [_preprint(**changes)])
    assert item["abstract"] is None
    assert item["evidence"]["abstract"] is None


def test_review_surfaces_weak_positions_only_on_the_selected_preprint(monkeypatch):
    from paperdata.pipeline.abstracts import PINS, arxiv
    from paperdata.verify import check_abstract

    variant = _preprint(authors_parsed=[["Lovelace", "Ada", ""], ["Turing", "Alex", ""]])
    item = _unpublished_text()
    case = arxiv([item], [variant])[item["id"]]
    assert case["positions"] == [2] and case["action"] == "withhold"
    assert not item["abstract"] and item["evidence"]["missing"]["abstract"] == "ambiguous"
    check_abstract(item, synthetic=False)

    # Approval is specific to both bylines, their version and the text.
    pin = {
        "locator": case["locator"],
        "association_sha256": case["association_sha256"],
        "basis": "Both title pages checked",
        "publication": "https://papers.example.invalid/1",
        "reviewed_on": "2026-12-01",
    }
    monkeypatch.setitem(PINS["arxiv"]["byline_reviews"], item["id"], pin)
    assert arxiv([item], [variant])[item["id"]]["action"] == "reviewed"
    assert item["evidence"]["abstract"]["provider"] == "arxiv"
    check_abstract(item, synthetic=False)
    for change in [
        {"versions": [{"version": "v3"}]},
        {"abstract": variant["abstract"] + " We add a benchmark."},
        {"authors_parsed": [["Lovelace", "Ada", ""], ["Turing", "Amelia", ""]]},
    ]:
        fresh = _unpublished_text()
        assert arxiv([fresh], [{**variant, **change}])[fresh["id"]]["action"] == "withhold"
        assert not fresh["abstract"]
    renamed = _unpublished_text()
    renamed["authors"] = ["Ada Lovelace", "Alice Turing"]
    arxiv([renamed], [variant])
    assert not renamed["abstract"]

    # A second candidate invalidates the association and its review entry.
    item = _unpublished_text()
    assert arxiv([item], [variant, _preprint(id="2501.23457")]) == {}
    assert not item["abstract"]

    for spelling in ["A.", "Ad", "Ada B."]:
        partial = _preprint(authors_parsed=[["Lovelace", spelling, ""], ["Turing", "Alan", ""]])
        assert arxiv([item], [partial])[item["id"]]["positions"] == [1]
        assert not item["abstract"]


def test_review_link_does_not_replace_text_or_link_a_preprint_to_itself():
    from paperdata.pipeline.abstracts import archived, arxiv
    from paperdata.verify import check_abstract

    variant = _preprint(authors_parsed=[["Lovelace", "Ada", ""], ["Turing", "Alex", ""]])
    row = _unpublished_text()
    published = _preprint()["abstract"] + " The conference paper includes additional results."
    archived(row, {**row, "abstract": published}, "2026-12-01")
    case = arxiv([row], [variant])[row["id"]]
    assert case["positions"] == [2] and case["action"] == "link"
    assert row["abstract"] == published
    assert case["locator"] == row["evidence"]["preprint"]
    check_abstract(row, synthetic=False)

    row = _unpublished_text()
    arxiv([row], [_preprint()])
    arxiv([row], [_preprint()])
    assert "preprint" not in row["evidence"]
    check_abstract(row, synthetic=False)


def test_multiple_preprints_and_doi_conflicts_are_not_guessed():
    from paperdata.pipeline.abstracts import arxiv

    item = _unpublished_text()
    arxiv([item], [_preprint(), _preprint(id="2501.23457")])
    assert item["abstract"] is None
    item["doi"] = "10.1234/5678"
    arxiv([item], [_preprint(doi="10.1234/other")])
    assert item["abstract"] is None


def test_archived_abstract_needs_matching_identity_and_keeps_the_published_text():
    from paperdata.pipeline.abstracts import archived, arxiv
    from paperdata.verify import check_abstract

    row = _unpublished_text()
    old = {**row, "abstract": _preprint()["abstract"] + " The camera-ready text adds this result."}
    for field, bad in [
        ("title", "Ranking C Methods in Real Applications"),
        ("authors", ["Someone Else"]),
        ("openreview_id", "notTheForum"),
        ("id", "iclr-2025-other"),
    ]:
        with pytest.raises(ValueError, match="conflicting"):
            archived(row, {**old, field: bad}, "2026-12-01")
    archived(row, old, "2026-12-01")
    arxiv([row], [_preprint()])
    assert row["abstract"] == old["abstract"]
    assert row["evidence"]["preprint"].endswith("2501.23456v2")
    assert row["evidence"]["abstract"] == {
        "provider": "archive",
        "locator": old["url"],
        "observed_on": "2026-12-01",
        "transform": "normalized_plain_text",
    }
    check_abstract(row, synthetic=False)


def test_retracted_preprint_does_not_erase_a_separate_conference_abstract():
    from paperdata.pipeline.abstracts import archived, arxiv

    row = _unpublished_text()
    archived(row, {**row, "abstract": _preprint()["abstract"]}, "2026-12-01")
    arxiv([row], [_preprint(comments="Withdrawn after publication.")])
    assert row["abstract"] and "preprint" not in row["evidence"]


def test_inactive_papers_and_withdrawn_notes_cannot_restore_text():
    from paperdata.pipeline.abstracts import openreview

    row = _unpublished_text()
    note = {
        "id": row["openreview_id"],
        "title": row["title"],
        "status": "Poster",
        "author": "Ada Lovelace; Alan Turing",
        "abstract": _preprint()["abstract"],
    }
    row["status"] = "retracted"
    openreview([row], [note])
    assert row["abstract"] is None
    row["status"] = "published"
    openreview([row], [{**note, "status": "Withdrawn"}])
    assert row["abstract"] is None
    openreview([row], [note])
    assert row["evidence"]["abstract"]["provider"] == "openreview"


def test_abstract_boundaries_preserve_mathematical_comparisons_and_real_words():
    from paperdata.pipeline.acquire.text import clean_abstract

    body = "Abstract visual reasoning is evaluated at thresholds < 0.05 and > 0.8. " * 2
    assert clean_abstract(r"\begin{abstract}" + body + r"\end{abstract}") == body.strip()
    assert clean_abstract(r"\beginabstract " + body + r"\endabstract") == body.strip()
    assert clean_abstract("<em>Abstract</em>" + body[8:]) == body.strip()
    assert (
        clean_abstract(
            "WWW '26: The ACM Web Conference 2026, Dubai, United Arab Emirates, April 13 - 17, 2026"
        )
        is None
    )
    assert clean_abstract(body + "\x89") is None
    assert (
        read_abstract(
            "Inductive Patterns\nAbstract\n"
            + body * 3
            + "\nCode — https://example.org/a\nIntroduction\nReferences",
            "Inductive Patterns",
        )
        == (body * 3).strip()
    )
