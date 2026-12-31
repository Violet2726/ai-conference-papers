import json

import pytest

from paperdata.pipeline.acquire import acm, acm_metadata
from paperdata.pipeline.schema import check_record


def test_acm_toc_uses_published_volume_and_tracks():
    html = """
    <h2>SESSION: Keynotes</h2>
    <h3><a class="DLtitleLink" href="https://dl.acm.org/doi/10.1145/3774904.100">Keynote</a></h3>
    <h2>SESSION: Short Papers</h2>
    <h3><a class="DLtitleLink" href="https://dl.acm.org/doi/10.1145/3774904.101">Paper &amp; Data</a></h3>
    <ul class="DLauthors"><li>Ada Lovelace</li><li>Grace Hopper</li></ul>
    <div class="DLabstract"><div><p>First.</p><p>Second, <a href="https://tracker.example/redirect">plain link text</a>, <a href="https://urldefense.example/long-token">https://github.com/ielab/FeB4RAG</a>.</p></div></div>
    <h3><a class="DLtitleLink" href="https://dl.acm.org/doi/10.1145/3774905.101">Different book</a></h3>
    """
    records = acm.parse_toc(html, "www", 2026, "3774904")
    assert list(records) == ["10.1145/3774904.101"]
    paper = next(iter(records.values()))
    assert paper["id"] == "www-2026-3774904.101"
    assert paper["title"] == "Paper & Data"
    assert paper["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert paper["abstract"] == "First. Second, plain link text, https://github.com/ielab/FeB4RAG."
    assert paper["track"] == "Short"
    assert check_record(paper, "www", 2026) == []


def test_kdd_published_roster_omits_withdrawn_entries():
    class FakeFetcher:
        def fetch(self, url, name, kind):
            assert url == acm._KDD2026 and kind == "html"
            papers = [
                {
                    "track": "ads",
                    "title": "Applied",
                    "url": "https://doi.org/10.1145/3770855.101",
                    "authors": "Ada Lovelace (Research); Grace Hopper (Engineering)",
                },
                {
                    "track": "ads",
                    "title": "**WITHDRAWN/New submission",
                    "url": "https://doi.org/10.1145/3770855.102",
                    "authors": "Grace Hopper (Engineering)",
                },
            ]
            return f"const cycle2Papers = {json.dumps(papers)}.map(paper => paper);".encode()

    roster, sources = acm._kdd_roster(2026, FakeFetcher())
    assert roster == {"10.1145/3770855.101": ("Applied Data Science", ["Ada Lovelace", "Grace Hopper"])}
    assert sources == [acm._KDD2026]


def test_sigir_program_keeps_the_talk_topic_across_a_second_poster_appearance():
    text = "We evaluate retrieval on a collection of multilingual image captions and compare two approaches for finding rare subjects."
    html = f"""
    <div id="tab-oral">
      <div class="sessblock"><span class="sname">Language &amp; Vision</span>
        <div class="paper">
          <a class="ptitle" href="https://doi.org/10.1145/3805712.101">Oral paper</a>
          <div class="abstxt"><em>{text}</em></div>
        </div>
      </div>
      <div class="sessblock ind"><span class="sname">Industry Session II</span>
        <div class="paper"><a class="ptitle" href="https://doi.org/10.1145/3805712.102">Talk</a></div>
      </div>
    </div>
    <div id="tab-poster"><span class="sname">Poster Session 1</span>
      <div class="paper" data-board="P001">
        <a class="ptitle" href="https://doi.org/10.1145/3805712.101">Poster</a>
        <div class="abstxt">{text}</div>
      </div>
      <div class="paper"><a class="ptitle" href="https://doi.org/10.1145/3805712.103">Short</a></div>
    </div>
    """
    assert acm.sigir_program(html) == {
        "10.1145/3805712.101": (text, "Oral", "Language & Vision"),
        "10.1145/3805712.102": (None, "Oral", None),
        "10.1145/3805712.103": (None, "Poster", None),
    }
    with pytest.raises(acm.FetchError, match="inconsistent program"):
        acm.sigir_program(html.replace("multilingual", "bilingual", 1))


def test_dblp_preserves_signature_order_without_disambiguation_suffixes():
    class FakeFetcher:
        def fetch(self, url, name, kind):
            assert kind == "json"
            fields = ("doi", "title", "page", "ordinal", "name")
            rows = [
                ("https://doi.org/10.1145/3774904.101", "Paper.", "7-18", "2", "Grace Hopper 0003"),
                ("https://doi.org/10.1145/3774904.101", "Paper.", "7-18", "1", "Ada Lovelace"),
            ]
            return json.dumps(
                {
                    "results": {
                        "bindings": [
                            {field: {"value": value} for field, value in zip(fields, row, strict=True)}
                            for row in rows
                        ]
                    }
                }
            ).encode()

    records, _ = acm_metadata.dblp_records("3774904", FakeFetcher())
    paper = acm_metadata.from_metadata(records["10.1145/3774904.101"], "www", 2026, "Main")
    assert paper["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert paper["title"] == "Paper"
