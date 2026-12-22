import json

from tools.acquire import acm, acm_metadata
from tools.schema import check_record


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


def test_sigir_official_program_extracts_paper_abstracts_and_presentation():
    html = """
    <div id="tab-oral"><div class="paper">
      <a class="ptitle" href="https://doi.org/10.1145/3805712.101">Oral paper</a>
      <details class="pabs"><summary>Abstract</summary><div class="abstxt">A <b>result</b>.</div></details>
    </div></div>
    <div id="tab-poster"><div class="paper" data-board="P001">
      <a class="ptitle" href="https://doi.org/10.1145/3805712.102">Poster paper</a>
    </div></div>
    """
    assert acm._sigir2026_metadata(html) == {
        "10.1145/3805712.101": ("A result.", "Oral"),
        "10.1145/3805712.102": (None, "Poster"),
    }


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
