from confpapers.build import aaai, acl, virtual
from confpapers.build.text import clean, title_key
from confpapers.schema import check_record

ACL_XML = b"""<?xml version='1.0' encoding='UTF-8'?>
<collection id="2024.acl">
  <volume id="long" ingest-date="2024-08-01">
    <meta><booktitle>Proceedings of ACL (Volume 1: Long Papers)</booktitle></meta>
    <frontmatter><url>2024.acl-long.0</url></frontmatter>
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


def test_aaai_section_classification():
    assert aaai.classify_section("AAAI Technical Track on Computer Vision VIII") == ("Main", "Computer Vision")
    assert aaai.classify_section("AAAI Technical Track on Data Mining &amp; Knowledge Management II") == (
        "Main", "Data Mining & Knowledge Management")
    assert aaai.classify_section("AAAI Technical Track on AI for Social Impact Track") == ("AI for Social Impact", None)
    assert aaai.classify_section("AAAI Special Track on AI for Social Impact II") == ("AI for Social Impact", None)
    assert aaai.classify_section("AAAI Technical Track on AI Alignment") == ("AI Alignment", None)
    assert aaai.classify_section("Intelligent Robots (ROB)") == ("Main", "Intelligent Robots")
    assert aaai.classify_section("AAAI Technical Track on Philosophy and Ethics of AI") == ("Main", "Philosophy and Ethics of AI")
    for excluded in ("AAAI Journal Track", "New Faculty Highlights", "Senior Member Presentation: Blue Sky Papers",
                     "Student Abstracts", "Demonstrations"):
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
    assert articles == [{
        "id": "33519", "title": "(Almost Full) EFX for Three Types of Agents",
        "section": "AAAI Technical Track on Game Theory and Economic Paradigms",
        "authors": "Pratik Ghosal, Vishwa Prakash HV",
        "pdf": "https://ojs.aaai.org/index.php/AAAI/article/view/33519/35674",
    }]
    records, token, error = aaai.parse_oai_page(OAI_XML)
    assert token == "tok123" and error is None
    assert records["33519"]["authors"] == ["Pratik Ghosal", "Vishwa Prakash HV"]
    assert aaai._flip("Santos, Jr, Eugene") == "Eugene Santos Jr"
    assert aaai._flip("van der Linden, Jacobus G. M.") == "Jacobus G. M. van der Linden"
    assert aaai._flip("Mausam") == "Mausam"
    assert records["33519"]["abstract"] == "We study envy-free allocation. Second paragraph."
    assert records["33519"]["doi"] == "10.1609/aaai.v39i13.33519"


def test_aaai_oai_windows_isolate_a_broken_record(tmp_path):
    import datetime as dt
    from urllib.parse import parse_qs, urlparse

    from confpapers.build.http import FetchError

    stamps = {"1": "2026-03-17T10:00:00Z", "2": "2026-03-17T12:00:00Z", "3": "2026-03-18T01:00:00Z"}
    broken = "2026-03-17T11:00:00Z"  # OJS fails on any page that would contain this record

    def page(ids):
        records = "".join(
            f'<record><header><identifier>oai:ojs.aaai.org:article/{i}</identifier></header><metadata>'
            f'<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Paper {i}</dc:title></oai_dc:dc>'
            f'</metadata></record>' for i in ids)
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
    start = dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc)
    end = dt.datetime(2026, 3, 31, 23, 59, 59, tzinfo=dt.timezone.utc)
    records = aaai._harvest_window(fetcher, start, end, log=lambda *_: None)
    assert sorted(records) == ["1", "2", "3"]
    assert len(list(tmp_path.rglob("skipped"))) == 1
    first_run = FakeFetcher.calls
    # A rerun follows the split/skip markers instead of re-requesting the broken windows.
    assert sorted(aaai._harvest_window(fetcher, start, end, log=lambda *_: None)) == ["1", "2", "3"]
    assert FakeFetcher.calls - first_run < first_run


def _event(event_id, name, kind="Poster", decision="Accept (poster)", paper_url="", source="Conference", **extra):
    event = {
        "id": event_id, "name": name, "eventtype": kind, "decision": decision, "paper_url": paper_url,
        "sourceurl": f"https://openreview.net/group?id=NeurIPS.cc/2025/{source}",
        "authors": [{"fullname": "Ada Lovelace"}, {"fullname": "Alan Turing"}],
        "abstract": "", "topic": None, "keywords": [], "eventmedia": [],
        "virtualsite_url": f"/virtual/2025/poster/{event_id}",
    }
    event.update(extra)
    return event


def test_virtual_program_merging_and_filtering():
    program = {"results": [
        _event(1, "Agents That Plan", paper_url="https://openreview.net/forum?id=AbCdEfGhIj",
               topic="Deep Learning/Robustness", abstract="Planning agents."),
        # Oral event of the same paper with a placeholder OpenReview link.
        _event(2, "Agents that plan", kind="Oral", decision="Accept (oral)",
               paper_url="https://openreview.net/forum?id=2025-Oral--7534-a5745671"),
        # A renamed paper's oral event: only related_events_ids ties it to the poster.
        _event(6, "Planning Agents, Renamed", kind="Oral", decision="Accept (oral)",
               paper_url="https://openreview.net/forum?id=2025-Oral--9999-0000aaaa", related_events_ids=[1]),
        _event(3, "A Benchmark", decision="Accept (spotlight)", source="Datasets_and_Benchmarks_Track",
               paper_url="https://openreview.net/forum?id=-k7Lvk0GpB"),
        _event(4, "Journal Paper", source="Journal_Track"),
        _event(5, "A Workshop Talk", kind="Talk"),
    ]}
    records = virtual.build_records("neurips", 2025, program, {"3": "Benchmark abstract."}, {}, log=lambda *_: None)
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


def test_icml_pmlr_links_and_published_title():
    bib = """
@InProceedings{pmlr-v235-turing24a,
  title = 	 {Revenue {G}uarantees of No-Swap-Regret Dynamics},
  author =       {Turing, Alan},
  url = 	 {https://proceedings.mlr.press/v235/turing24a.html},
}
"""
    pmlr = virtual.parse_pmlr_bib(bib)
    assert pmlr == {title_key("Revenue Guarantees of No-Swap-Regret Dynamics"): ("v235", "turing24a")}
    program = {"results": [
        {**_event(7, "Revenue Efficiency of Correlated Equilibria"), "sourceurl": "https://openreview.net/group?id=ICML.cc/2024/Conference"},
        {**_event(9, "Revenue Guarantees of No-Swap-Regret Dynamics", kind="Oral", decision="Accept (Oral)"),
         "sourceurl": "https://openreview.net/group?id=ICML.cc/2024/Conference"},
    ]}
    # Different titles, no OpenReview id: they stay separate unless the titles match.
    records = virtual.build_records("icml", 2024, program, {}, pmlr, log=lambda *_: None)
    linked = [r for r in records if r["url"].startswith("https://proceedings.mlr.press/")]
    assert len(linked) == 1
    assert linked[0]["pdf_url"] == "https://proceedings.mlr.press/v235/turing24a/turing24a.pdf"


def test_text_helpers():
    assert clean("A &amp; B <em>bold</em>\n  claim") == "A & B bold claim"
    assert clean("keeps $a<b$ and $c>d$") == "keeps $a<b$ and $c>d$"
    assert title_key("Richt\\'{a}rik's {L}ipschitz") == title_key("Richtárik's Lipschitz")
