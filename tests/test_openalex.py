import json
from urllib.parse import parse_qs, urlsplit

from confpapers.build.openalex import enrich_abstracts


def test_enrich_abstracts_requires_a_matching_doi_title_and_valid_positions():
    records = [
        {"doi": "10.1145/a", "title": "A paper", "abstract": None},
        {"doi": "10.1145/b", "title": "Other paper", "abstract": None},
        {"doi": "10.1145/c", "title": "Example paper", "abstract": None},
        {"doi": "10.1145/d", "title": "Existing paper", "abstract": "Keep this."},
        {"doi": "10.1145/e", "title": "Overlapping words", "abstract": None},
    ]
    items = [
        {"doi": "https://doi.org/10.1145/a", "title": "A Paper", "abstract_inverted_index": {"abstract.": [1], "An": [0]}},
        {"doi": "https://doi.org/10.1145/b", "title": "Different paper", "abstract_inverted_index": {"Wrong": [0]}},
        {"doi": "https://doi.org/10.1145/c", "title": "Example paper", "abstract_inverted_index": {"Broken": [0], "Index": [2]}},
        {"doi": "https://doi.org/10.1145/e", "title": "Overlapping words", "abstract_inverted_index": {"First": [0], "Second": [0]}},
    ]

    class Fetcher:
        def fetch(self, url, name, kind, **kwargs):
            assert parse_qs(urlsplit(url).query)["filter"] == ["doi:10.1145/a|10.1145/b|10.1145/c|10.1145/e"]
            assert name.startswith("openalex/") and kind == "json"
            return json.dumps({"meta": {"count": len(items)}, "results": items}).encode()

    assert len(enrich_abstracts(records, Fetcher())) == 1
    assert [record["abstract"] for record in records] == ["An abstract.", None, None, "Keep this.", None]
