"""A pasted title has word boundaries, not query syntax."""

from urllib.parse import parse_qs, urlsplit

import pytest

from confpapers import Catalog, InvalidQuery, Query
from confpapers.native import scalar
from confpapers.query import identifier, words


@pytest.mark.parametrize(
    "raw",
    [
        "A* vs Q* and ScanNet++ with QuIP#",
        "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork",
        'Why "x" OR -title:"y" (a* b) and abstract:text?',
        "C++\nand\tC# *without* accidental:filters",
        'A*B and ab"cd vs γ – variants',
        "doi:10.1145/123.333",
        "-graph OR /title/ /author/",
        "文献检索：为什么 ２ 个词能改变结果？",
        " ".join(["unchanged"] * 28),
        "https://openreview.net/forum?id=AbCdEfGhIj",
        'a" OR abstract:"unintended',
        "＂Beyond＂ contrastive learning＊",
    ],
)
def test_for_title_preserves_one_literal_atom_and_all_original_terms(raw):
    query = Query.for_title(raw, years=[2024], expand=True)
    assert query.years == (2024,) and query.expand
    assert not identifier(query.q)
    result = scalar("parse", query=query.json())
    [[atom]] = result["groups"]
    assert not result["excluded"] and atom["fields"] == 1
    assert not atom["alias"] and not atom["prefix"]
    assert tuple(atom["terms"]) == words(raw)
    assert Query.parse(query.json()) == query


@pytest.mark.parametrize(
    "value", ["", "***", '"""', None, 7, "\n()*\t", "\0test", "abc\ud800", "x" * 505]
)
def test_reject_invalid_titles_without_widening_the_search(value):
    with pytest.raises(InvalidQuery) as error:
        Query.for_title(value)
    assert error.value.details["field"] == "title"


def test_query_controls_are_exclusive_and_the_standard_parser_is_unchanged():
    assert len(Query.for_title("a" * 504).q) == 512
    with pytest.raises(InvalidQuery):
        Query.for_title("graph", q="outside")
    with pytest.raises(InvalidQuery):
        Query.for_title("graph", surprise=1)
    with pytest.raises(InvalidQuery):
        Query.parse({"title": "graph"})
    with pytest.raises(InvalidQuery):
        scalar("parse", query={"q": "Something: More things"})
    assert len(scalar("parse", query={"q": "graph OR rag"})["groups"]) == 2


def test_real_titles_round_trip_links_and_use_normal_scope():
    ids = (
        "aaai-2023-25070",
        "aaai-2025-34892",
        "acl-2026-long.426",
        "neurips-2026-nkjdb8wfBD",
        "sigir-2024-3626772.3657872",
    )
    from confpapers.snapshot import PIN

    with Catalog.open(snapshot=PIN["snapshot"]) as db:
        for pid in ids:
            title = db.get(pid, ["title"]).title
            phrase = Query.for_title(title)
            results = db.search(phrase, limit=10, fields=["match"])
            assert pid in [r.id for r in results.items]
            url = db.review_link(phrase, paper=pid)
            args = parse_qs(urlsplit(url).fragment.partition("?")[2])
            assert args["q"] == [phrase.q] and args["paper"] == [pid]
        assert db.search(Query.for_title("Ad Hoc Teamwork", years=[2023])).total >= 1


def test_whole_title_precedes_extensions_only_for_relevance():
    from confpapers.snapshot import PIN

    with Catalog.open(snapshot=PIN["snapshot"]) as db:
        pid = "iccv-2023-Kirillov_Segment_Anything_ICCV_2023_paper"
        literal = Query.for_title("Segment Anything")
        first = db.search(literal, limit=1)
        assert first.items[0].id == pid and first.next_cursor
        second = db.search(literal, limit=1, cursor=first.next_cursor)
        assert second.items[0].id != pid
        assert db.search(Query("Segment Anything"), limit=1).items[0].id == pid
        latest = db.search(Query.for_title("Segment Anything", sort="year"))
        assert latest.total == first.total and latest.items[0].year > 2023


def test_complete_title_lookup_preserves_longer_matches_and_token_equivalence():
    from confpapers.query import title_postings

    assert title_postings(
        ["β–Models", "beta model", "A Survey of β Models", "Model β", "Beta model, beta model"]
    ) == {
        "title:β–models": [0, 1, 2, 4],
        "title:beta model": [0, 1, 2, 4],
        "title:a survey of β models": [2],
        "title:model β": [3, 4],
        "title:beta model, beta model": [4],
    }


def test_ambiguous_title_must_be_attested_and_pass_author_and_scope_filters():
    from confpapers.snapshot import PIN

    with Catalog.open(snapshot=PIN["snapshot"]) as db:
        for pid in ("acl-2024-long.585", "icml-2023-25126", "aaai-2023-25070"):
            paper = db.get(pid)
            raw = Query(paper.title)
            phrase = Query.for_title(paper.title)
            hits = db.search(raw, fields=["match"])
            assert hits.items[0].id == pid
            assert hits.query["q"] == paper.title
            assert hits.items == db.search(phrase, fields=["match"]).items
            assert hits.items[0].match[0]["field"] == "title"
            assert db.search(Query(paper.title, author=paper.authors[0])).items[0].id == pid
            assert db.search(Query(paper.title, author="UnknownCandidateXYZ")).total == 0
            assert db.search(Query(paper.title, years=[2026])).total == 0
        with pytest.raises(InvalidQuery):
            db.search(Query("Not a Known Title: This Must Remain Invalid"))
        assert db.search(Query("RAG OR diffusion")).total > db.search(Query("RAG")).total
