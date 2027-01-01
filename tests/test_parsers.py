import pytest

from paperdata.pipeline.acquire import aaai, acl, proceedings, virtual
from paperdata.pipeline.acquire.http import FetchError
from paperdata.pipeline.acquire.text import clean, title_key
from paperdata.pipeline.schema import check_record

ACL_XML = b"""<?xml version='1.0' encoding='UTF-8'?>
<collection id="2024.acl">
  <volume id="long" ingest-date="2024-08-01">
    <meta><booktitle>Proceedings of ACL (Volume 1: Long Papers)</booktitle></meta>
    <paper id="0" type="frontmatter"><title>Front Matter</title></paper>
    <paper id="1">
      <title>Quantized <fixed-case>LLM</fixed-case> Tuning</title>
      <author><first>Ada</first><last>Lovelace</last><affiliation>Somewhere</affiliation></author>
      <author><last>Plato</last></author>
      <abstract>Line one.
        Line <b>two</b>.</abstract>
      <url hash="abc">2024.acl-long.1</url>
      <doi>10.18653/v1/2024.acl-long.1</doi>
    </paper>
  </volume>
  <volume id="short"><paper id="3"><title>Short One</title><url>2024.acl-short.3</url></paper></volume>
  <volume id="demos"><paper id="1"><title>A Demo</title></paper></volume>
</collection>"""


def test_acl_keeps_only_main_conference_volumes():
    records = acl.parse(ACL_XML, 2024)
    assert [r["id"] for r in records] == ["acl-2024-long.1", "acl-2024-short.3"]
    first = records[0]
    assert first["title"] == "Quantized LLM Tuning"
    assert first["authors"] == ["Ada Lovelace", "Plato"]
    assert first["abstract"] == "Line one. Line two."
    assert first["url"] == "https://aclanthology.org/2024.acl-long.1/"
    assert first["pdf_url"] == "https://aclanthology.org/2024.acl-long.1.pdf"
    assert records[1]["track"] == "Short" and records[1]["abstract"] is None
    assert all(check_record(r, "acl", 2024) == [] for r in records)


def test_acl_keeps_formula_boundaries_and_distinguishes_styled_prose():
    text = (
        rb"Use <b><tex-math>N_i \sum_{j} f_j</tex-math></b>."
        rb"<par/>Compare <tex-math>\textit{the full sentence}</tex-math> "
        rb"with <tex-math>\alpha</tex-math>-decay."
    )
    xml = ACL_XML.replace(b"Line one.\n        Line <b>two</b>.", text)
    assert acl.parse(xml, 2024)[0]["abstract"] == (
        r"Use \(N_i \sum_{j} f_j\). Compare \textit{the full sentence} with \(\alpha\)-decay."
    )


def test_aaai_section_classification():
    assert aaai.classify_section("AAAI Technical Track on Computer Vision VIII") == (
        "Main",
        "Computer Vision",
    )
    assert aaai.classify_section(
        "AAAI Technical Track on Data Mining &amp; Knowledge Management II"
    ) == ("Main", "Data Mining & Knowledge Management")
    assert aaai.classify_section("AAAI Technical Track on AI for Social Impact Track") == (
        "AI for Social Impact",
        None,
    )
    assert aaai.classify_section("AAAI Special Track on AI for Social Impact II") == (
        "AI for Social Impact",
        None,
    )
    assert aaai.classify_section("AAAI Technical Track on AI Alignment") == ("AI Alignment", None)
    assert aaai.classify_section("Intelligent Robots (ROB)") == ("Main", "Intelligent Robots")
    assert aaai.classify_section("AAAI Technical Track on Philosophy and Ethics of AI") == (
        "Main",
        "Philosophy and Ethics of AI",
    )
    for excluded in (
        "AAAI Journal Track",
        "New Faculty Highlights",
        "Senior Member Presentation: Blue Sky Papers",
        "Student Abstracts",
        "Demonstrations",
    ):
        assert aaai.classify_section(excluded) is None


ISSUE_HTML = """
<div class="sections"><div class="section">
  <h2>
    AAAI Technical Track on Game Theory and Economic Paradigms
  </h2>
  <div class="obj_article_summary"><h3 class="title">
    <a id="article-33519" href="https://ojs.aaai.org/index.php/AAAI/article/view/33519">
      (Almost Full) EFX for Three Types of Agents
    </a></h3>
    <div class="meta"><div class="authors">Pratik Ghosal, Vishwa Prakash  HV</div></div>
    <a class="obj_galley_link pdf" href="https://ojs.aaai.org/index.php/AAAI/article/view/33519/35674">PDF</a>
    <a class="obj_galley_link file" href="https://ojs.aaai.org/index.php/AAAI/article/view/33519/39257">Video</a>
  </div>
</div></div>
"""

OAI_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header><identifier>oai:ojs.aaai.org:article/33519</identifier><datestamp>2026-02-10T07:23:16Z</datestamp></header>
      <metadata>
        <oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>(Almost Full) EFX for Three Types of Agents</dc:title>
          <dc:creator>Ghosal, Pratik</dc:creator>
          <dc:creator>Prakash  HV, Vishwa</dc:creator>
          <dc:description>We study envy-free allocation.
            Second paragraph.</dc:description>
          <dc:identifier>https://ojs.aaai.org/index.php/AAAI/article/view/33519</dc:identifier>
          <dc:identifier>10.1609/aaai.v39i13.33519</dc:identifier>
        </oai_dc:dc>
      </metadata>
    </record>
    <resumptionToken completeListSize="2" cursor="0">tok123</resumptionToken>
  </ListRecords>
</OAI-PMH>"""


def test_aaai_issue_and_oai_parsing():
    articles = aaai.parse_issue(ISSUE_HTML)
    assert articles == [
        {
            "id": "33519",
            "title": "(Almost Full) EFX for Three Types of Agents",
            "section": "AAAI Technical Track on Game Theory and Economic Paradigms",
            "authors": "Pratik Ghosal, Vishwa Prakash HV",
            "pdf": "https://ojs.aaai.org/index.php/AAAI/article/view/33519/35674",
        }
    ]
    records, token, error = aaai.parse_oai_page(OAI_XML)
    assert token == "tok123" and error is None
    assert records["33519"]["authors"] == ["Pratik Ghosal", "Vishwa Prakash HV"]
    assert aaai._flip("Santos, Jr, Eugene") == "Eugene Santos Jr"
    assert aaai._flip("van der Linden, Jacobus G. M.") == "Jacobus G. M. van der Linden"
    assert aaai._flip("Mausam") == "Mausam"
    assert records["33519"]["abstract"] == "We study envy-free allocation. Second paragraph."
    assert records["33519"]["doi"] == "10.1609/aaai.v39i13.33519"


def test_aaai_discovers_technical_and_special_issues_from_the_official_volume():
    class FakeFetcher:
        def fetch(self, url, name, kind):
            assert url == "https://aaai.org/proceeding/aaai-40-2026/" and kind == "html"
            return b"""
<a href="https://ojs.aaai.org/index.php/AAAI/issue/view/683">AAAI-26 Technical Tracks 1</a>
<a href="https://ojs.aaai.org/index.php/AAAI/issue/view/729">AAAI-26 Journal Track and IAAI</a>
<a href="https://ojs.aaai.org/index.php/AAAI/issue/view/733">AAAI-26 Special Track on AI for Social Impact</a>
"""

    _, issues = aaai.discover_issues(FakeFetcher(), 2026)
    assert issues == {
        "https://ojs.aaai.org/index.php/AAAI/issue/view/683": "AAAI-26 Technical Tracks 1",
        "https://ojs.aaai.org/index.php/AAAI/issue/view/733": "AAAI-26 Special Track on AI for Social Impact",
    }


def test_aaai_oai_windows_isolate_a_broken_record(tmp_path):
    import datetime as dt
    from urllib.parse import parse_qs, urlparse

    from paperdata.pipeline.acquire.http import FetchError

    stamps = {"1": "2026-03-17T10:00:00Z", "2": "2026-03-17T12:00:00Z", "3": "2026-03-18T01:00:00Z"}
    broken = "2026-03-17T11:00:00Z"  # OJS fails on any page that would contain this record

    def page(ids):
        records = "".join(
            f"<record><header><identifier>oai:ojs.aaai.org:article/{i}</identifier></header><metadata>"
            f'<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Paper {i}</dc:title></oai_dc:dc>'
            f"</metadata></record>"
            for i in ids
        )
        body = f"<ListRecords>{records}</ListRecords>" if ids else '<error code="noRecordsMatch"/>'
        return f'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">{body}</OAI-PMH>'.encode()

    class FakeFetcher:
        offline = refresh = False
        calls = 0

        def path(self, name):
            return tmp_path / name

        def fetch(self, url, name, kind, **_):
            FakeFetcher.calls += 1
            query = parse_qs(urlparse(url).query)
            start, end = query["from"][0], query["until"][0]
            if start <= broken <= end:
                raise FetchError("HTTP 500")
            return page([i for i, t in stamps.items() if start <= t <= end])

    fetcher = FakeFetcher()
    start = dt.datetime(2026, 3, 1, tzinfo=dt.UTC)
    end = dt.datetime(2026, 3, 31, 23, 59, 59, tzinfo=dt.UTC)
    records = aaai._harvest_window(fetcher, start, end, log=lambda *_: None)
    assert sorted(records) == ["1", "2", "3"]
    assert len(list(tmp_path.rglob("skipped"))) == 1
    first_run = FakeFetcher.calls
    # A rerun follows the split/skip markers instead of re-requesting the broken windows.
    assert sorted(aaai._harvest_window(fetcher, start, end, log=lambda *_: None)) == ["1", "2", "3"]
    assert FakeFetcher.calls - first_run < first_run


def _event(
    event_id,
    name,
    kind="Poster",
    decision="Accept (poster)",
    paper_url="",
    source="Conference",
    **extra,
):
    event = {
        "id": event_id,
        "name": name,
        "eventtype": kind,
        "decision": decision,
        "paper_url": paper_url,
        "sourceurl": f"https://openreview.net/group?id=NeurIPS.cc/2025/{source}",
        "authors": [{"fullname": "Ada Lovelace"}, {"fullname": "Alan Turing"}],
        "abstract": "",
        "topic": None,
        "keywords": [],
        "eventmedia": [],
        "virtualsite_url": f"/virtual/2025/poster/{event_id}",
    }
    event.update(extra)
    return event


def test_publisher_identity_uses_authoritative_links_and_rejects_conflicts():
    forum = "https://openreview.net/forum?id=AbCdEfGhIj"
    paper = "https://proceedings.mlr.press/v235/turing24a.html"
    assert proceedings.openreview_id([forum + "&noteId=abcdefghij", forum]) == "AbCdEfGhIj"
    assert proceedings.openreview_id([forum + "&id=abcdefghij"]) is None
    assert proceedings.openreview_id(["https://notopenreview.net/forum?id=AbCdEfGhIj"]) is None
    assert proceedings.openreview_id(["https://example.org/?next=" + forum]) is None
    assert proceedings.pmlr_link(["https://example.org/?next=" + paper]) is None
    assert proceedings.pmlr_link([paper[:-5] + "/other.pdf"]) is None
    assert proceedings.pmlr_link([paper, paper[:-5] + "/turing24a.pdf"]) == ("v235", "turing24a")
    with pytest.raises(FetchError, match="OpenReview"):
        proceedings.openreview_id([forum, "https://openreview.net/pdf?id=abcdefghij"])
    with pytest.raises(FetchError, match="PMLR"):
        proceedings.pmlr_link([paper, "https://proceedings.mlr.press/v235/another.html"])


def test_pmlr_pdf_belongs_to_the_published_record():
    pdf = "https://raw.githubusercontent.com/mlresearch/v235/main/assets/turing24a/turing24a.pdf"
    url = "https://proceedings.mlr.press/v235/turing24a.html"
    entry = f"""
    <div class="paper">
      <p class="title">A paper</p>
      <a href="https://example.org/supplement.pdf">supplement</a>
      <a href="{url}">abs</a>
      <a href="{pdf}">Download PDF</a>
      <a href="https://openreview.net/forum?id=AbCdEfGhIj&amp;noteId=abcdefghij">discussion</a>
    </div>"""
    item = proceedings.parse_pmlr_index(entry, 2024)[url]
    assert item["pdf_url"] == pdf and item["openreview_id"] == "AbCdEfGhIj"
    mismatched = entry.replace(pdf, pdf.replace("turing24a", "other24"))
    assert proceedings.parse_pmlr_index(mismatched, 2024)[url]["pdf_url"] is None
    with pytest.raises(FetchError, match="duplicate"):
        proceedings.parse_pmlr_index(entry + entry, 2024)


def test_programme_follows_renamed_presentations_in_any_order():
    poster = _event(1, "New title", paper_pdf_url="https://proceedings.mlr.press/v235/turing24a.html")
    oral = _event(2, "Different talk title", kind="Oral", related_events_ids=[1])
    spotlight = _event(3, "Earlier title", kind="Spotlight", related_events_ids=[2])
    other = _event(4, "New title", paper_pdf_url="https://proceedings.mlr.press/v235/other24a.html")
    for events in ([poster, oral, spotlight, other], [other, spotlight, oral, poster]):
        groups = virtual.group_events(events)
        assert sorted(sorted(x["id"] for x in g) for g in groups) == [[1, 2, 3], [4]]


def test_programme_never_resolves_a_conflict_by_arrival_order():
    first = _event(1, "Same paper title", paper_url="https://openreview.net/forum?id=abcdefgh")
    second = _event(2, "Same paper title", paper_url="https://openreview.net/forum?id=ABCDEFGH")
    talk = _event(3, "Same paper title", kind="Oral")
    with pytest.raises(FetchError, match="ambiguous"):
        virtual.group_events([first, second, talk])
    with pytest.raises(FetchError, match="conflicting"):
        virtual.group_events([first, second, dict(talk, related_events_ids=[1, 2])])
    with pytest.raises(FetchError, match="duplicate"):
        virtual.group_events([first, dict(second, id=1)])
    with pytest.raises(FetchError, match="conflicting bylines"):
        virtual.group_events([first, dict(talk, authors=["Different Person"])])
    with pytest.raises(FetchError, match="ambiguous posters"):
        virtual.group_events([first, dict(talk, eventtype="Poster")])
    linked = dict(talk, related_events_ids=[2])
    groups = virtual.group_events([linked, first, second])
    assert sorted(sorted(x["id"] for x in g) for g in groups) == [[1], [2, 3]]


def test_published_title_cannot_override_conflicting_forum_identity():
    event = _event(1, "Same paper title", paper_url="https://openreview.net/forum?id=abcdefgh")
    programme = virtual.build_records("neurips", 2025, [event], {}, log=lambda *_: None)
    fields = dict(
        title=event["name"],
        authors=["Ada Lovelace"],
        openreview_id="ABCDEFGH",
        track="Main",
        pdf_url=None,
    )
    papers = {"https://proceedings.neurips.cc/paper_files/paper/2025/hash/abc.html": fields}
    with pytest.raises(FetchError, match="conflicting"):
        virtual.reconcile_proceedings("neurips", 2025, programme, papers)


def test_renamed_paper_needs_unique_abstract_and_byline_without_overwriting_publication():
    class Detail:
        def fetch(self, *_):
            return b'<p class="paper-abstract">The result was -0.75.</section>'

    paper = {
        "id": "published",
        "url": "https://proceedings.neurips.cc/article.html",
        "openreview_id": None,
        "authors": ["A. Smith", "B. Chen"],
        "abstract": None,
        "doi": None,
    }
    event = {
        "id": "programme",
        "authors": ["B. Chen", "A. Smith"],
        "openreview_id": "abcdefghij",
        "abstract": "The result was -0.75.",
        "topic": "Statistics",
        "presentation": "Poster",
    }

    def fill(rows, events):
        proceedings.fill_published_metadata("neurips", 2025, rows, events, Detail())
        return [r["id"] for r in rows]

    row = paper.copy()
    assert fill([row], [event]) == ["programme"]
    assert row["authors"] == paper["authors"] and row["openreview_id"] == event["openreview_id"]
    for candidate in (
        dict(event, abstract="The result was 0.75."),
        dict(event, authors=["Another Researcher"]),
    ):
        assert fill([paper.copy()], [candidate]) == ["published"]
    assert fill([dict(paper, openreview_id="0123456789")], [event]) == ["published"]
    assert fill([paper.copy()], [event, dict(event, id="other")]) == ["published"]
    assert fill([paper.copy(), dict(paper, id="another")], [event]) == ["published", "another"]
    existing = dict(paper, id="matched", abstract=event["abstract"])
    assert fill([existing], [dict(event, id="matched"), event]) == ["matched"]


def test_virtual_program_merging_and_filtering():
    program = {
        "results": [
            _event(
                1,
                "Agents That Plan",
                paper_url="https://openreview.net/forum?id=AbCdEfGhIj",
                topic="Deep Learning/Robustness",
                abstract="Planning agents.",
            ),
            # Oral event of the same paper with a placeholder OpenReview link.
            _event(
                2,
                "Agents that plan",
                kind="Oral",
                decision="Accept (oral)",
                paper_url="https://openreview.net/forum?id=2025-Oral--7534-a5745671",
            ),
            # A renamed paper's oral event: only related_events_ids ties it to the poster.
            _event(
                6,
                "Planning Agents, Renamed",
                kind="Oral",
                decision="Accept (oral)",
                paper_url="https://openreview.net/forum?id=2025-Oral--9999-0000aaaa",
                related_events_ids=[1],
            ),
            _event(
                3,
                "A Benchmark",
                decision="Accept (spotlight)",
                source="Datasets_and_Benchmarks_Track",
                paper_url="https://openreview.net/forum?id=-k7Lvk0GpB",
            ),
            _event(4, "Journal Paper", source="Journal_Track"),
            _event(5, "A Workshop Talk", kind="Talk"),
        ]
    }
    records = virtual.build_records(
        "neurips", 2025, program, {"3": "Benchmark abstract."}, log=lambda *_: None
    )
    by_title = {r["title"]: r for r in records}
    assert set(by_title) == {"Agents That Plan", "A Benchmark"}
    agents = by_title["Agents That Plan"]
    assert agents["id"] == "neurips-2025-AbCdEfGhIj"
    assert agents["presentation"] == "Oral"
    assert agents["topic"] == "Deep Learning->Robustness"
    assert agents["pdf_url"] == "https://openreview.net/pdf?id=AbCdEfGhIj"
    bench = by_title["A Benchmark"]
    assert bench["track"] == "Datasets and Benchmarks"
    assert bench["presentation"] == "Spotlight"
    assert bench["abstract"] == "Benchmark abstract."
    assert bench["id"] == "neurips-2025--k7Lvk0GpB"
    assert all(check_record(r, "neurips", 2025) == [] for r in records)


def test_program_reports_unresolved_title_prefix_for_publication_check():
    event = _event(
        4711,
        ": One LLM Token for Explicit Graph Structural Understanding",
        paper_url="https://openreview.net/forum?id=eXidGkRUFt",
        source="Conference",
    )
    event["sourceurl"] = "https://openreview.net/group?id=ICLR.cc/2026/Conference"
    records = virtual.build_records("iclr", 2026, {"results": [event]}, {}, log=lambda *_: None)
    assert len(records) == 1
    assert records[0]["id"] == "iclr-2026-eXidGkRUFt"
    from paperdata.pipeline.acquire.byline import needs_front_matter

    assert records[0]["title"] == event["name"]
    assert needs_front_matter(records[0])


def test_icml_pmlr_links_and_published_title():
    index = """
<div class="paper">
  <p class="title">Revenue Guarantees of No-Swap-Regret Dynamics</p>
  <p class="links">[<a href="https://proceedings.mlr.press/v235/turing24a.html">abs</a>]
     [<a href="https://raw.githubusercontent.com/mlresearch/v235/main/assets/turing24a/turing24a.pdf">Download PDF</a>]
     [<a href="https://openreview.net/forum?id=AbCdEfGhIj">OpenReview</a>]</p>
</div>
<div class="paper">
  <p class="title">Position: A $φ$-Divergence Benchmark</p>
  <p class="links">[<a href="https://proceedings.mlr.press/v235/lovelace24a.html">abs</a>]
     [<a href="https://openreview.net/forum?id=-k7Lvk0GpB">OpenReview</a>]</p>
</div>
<div class="paper">
  <p class="title">Proceedings-Only Paper</p>
  <span class="authors">Ada Lovelace,&nbsp;Alan Turing</span>
  <a href="https://proceedings.mlr.press/v235/published24.html">abs</a>
</div>
"""
    pmlr = proceedings.parse_pmlr_index(index, 2024)
    pdf = "https://raw.githubusercontent.com/mlresearch/v235/main/assets/turing24a/turing24a.pdf"
    assert pmlr["https://proceedings.mlr.press/v235/turing24a.html"]["pdf_url"] == pdf
    program = {
        "results": [
            _event(
                7,
                "Revenue Efficiency of Correlated Equilibria",
                paper_pdf_url="https://proceedings.mlr.press/v235/turing24a.html",
            ),
            _event(
                8, "Revenue Guarantees of No-Swap-Regret Dynamics", kind="Oral", related_events_ids=[7]
            ),
            _event(
                9,
                r"Position: A $\phi$-Divergence Benchmark",
                paper_pdf_url="https://proceedings.mlr.press/v235/lovelace24a.html",
            ),
            _event(10, "Only in the Programme"),
        ]
    }
    for event in program["results"]:
        event["sourceurl"] = "https://openreview.net/group?id=ICML.cc/2024/Conference"
        event["virtualsite_url"] = f"/virtual/2024/poster/{event['id']}"
    programme = virtual.build_records("icml", 2024, program, {}, log=lambda *_: None)
    records = virtual.reconcile_proceedings("icml", 2024, programme, pmlr, log=lambda *_: None)
    by_id = {r["id"]: r for r in records}
    assert by_id["icml-2024-7"]["title"] == "Revenue Guarantees of No-Swap-Regret Dynamics"
    assert by_id["icml-2024-7"]["pdf_url"] == pdf
    assert by_id["icml-2024-7"]["openreview_id"] == "AbCdEfGhIj"
    assert by_id["icml-2024-9"]["openreview_id"] == "-k7Lvk0GpB"
    assert by_id["icml-2024-9"]["track"] == "Position"
    assert by_id["icml-2024-published24"]["authors"] == ["Ada Lovelace", "Alan Turing"]
    assert by_id["icml-2024-published24"]["presentation"] is None
    assert "icml-2024-10" not in by_id


def test_neurips_proceedings_track_and_pdf():
    html = """
<li class="db" data-track="datasets_and_benchmarks">
  <div class="paper-content">
    <a title="paper title" href="/paper_files/paper/2023/hash/abc-Abstract-Datasets_and_Benchmarks.html">
        A Benchmark
    </a>
    <span class="paper-authors">Ada Lovelace, Alan Turing</span>
  </div>
</li>
<li class="ai" data-track="creative_ai_track">
  <div class="paper-content">
    <a title="paper title" href="/paper_files/paper/2023/hash/xyz-Abstract-Creative_AI_Track.html">Creative Art</a>
    <span class="paper-authors">Alan Turing</span>
  </div>
</li>
"""
    papers = proceedings.parse_book(html, proceedings.BOOK.format(slug="neurips", year=2023))
    assert len(papers) == 1
    record = next(iter(papers.values()))
    assert record["track"] == "Datasets and Benchmarks"
    assert record["pdf_url"] == (
        "https://proceedings.neurips.cc/paper_files/paper/2023/file/abc-Paper-Datasets_and_Benchmarks.pdf"
    )
    for link in ("https://elsewhere.example/hash/", "/paper_files/paper/2024/hash/"):
        with pytest.raises(FetchError, match="invalid article link"):
            proceedings.parse_book(
                html.replace("/paper_files/paper/2023/hash/", link),
                proceedings.BOOK.format(slug="neurips", year=2023),
            )


def test_neurips_dois_page_past_ambiguous_titles():
    import json
    from urllib.parse import parse_qs, urlparse

    works = [{"DOI": f"10.52202/test-{i}", "title": [f"Paper {i}"]} for i in range(1000)]
    last = {"DOI": "10.52202/test-1000", "title": ["Paper-0"]}

    class FakeFetcher:
        def fetch(self, url, name, kind):
            cursor = parse_qs(urlparse(url).query)["cursor"][0]
            assert cursor in {"*", "one+page"}
            items = works if cursor == "*" else [last]
            return json.dumps(
                {"message": {"items": items, "total-results": 1001, "next-cursor": "one+page"}}
            )

    dois, _ = proceedings.neurips_dois(2024, FakeFetcher())
    assert len(dois) == 999
    assert title_key("Paper 0") not in dois
    assert dois[title_key("Paper 999")] == "10.52202/test-999"


def test_text_helpers():
    assert clean("A &amp; B <em>bold</em>\n  claim") == "A & B bold claim"
    assert clean("keeps $a<b$ and $c>d$") == "keeps $a<b$ and $c>d$"
    source = (
        'A <a href="https://tracker.example/redirect?to=x">plain text</a>, '
        '<a href="https://urldefense.example/long-token">'
        "https://github.com/ielab/FeB4RAG</a>. &#38; $a<b$ and $c>d$."
    )
    assert clean(source) == "A plain text, https://github.com/ielab/FeB4RAG. & $a<b$ and $c>d$."
    assert title_key("Richt\\'{a}rik's {L}ipschitz") == title_key("Richtárik's Lipschitz")
