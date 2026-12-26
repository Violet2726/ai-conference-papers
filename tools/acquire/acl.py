"""ACL: main-conference long and short papers from the ACL Anthology XML.

Findings, demos, the student research workshop, industry track and tutorials
are separate volumes and are not CCF-A main-conference papers, so they are skipped.
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from .http import Fetcher
from .text import clean, clean_or_none, paper_record, xml_text

ANTHOLOGY_XML = "https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/{year}.acl.xml"
VOLUMES = {"long": "Long", "short": "Short"}


def parse(xml: bytes, year: int) -> list[dict]:
    root = ET.fromstring(xml)
    records = []
    for volume in root.iter("volume"):
        track = VOLUMES.get(volume.get("id", ""))
        if track is None:
            continue
        for paper in volume.findall("paper"):
            number = paper.get("id", "")
            if (
                not number.isdigit()
                or paper.get("type") == "frontmatter"
                or paper.find("removed") is not None
                or paper.find("retracted") is not None
            ):
                continue
            anthology_id = clean(paper.findtext("url"))
            if not re.fullmatch(rf"{year}\.acl-{volume.get('id')}\.\d+", anthology_id):
                anthology_id = f"{year}.acl-{volume.get('id')}.{int(number)}"
            authors = []
            for author in paper.findall("author"):
                name = " ".join(
                    part
                    for part in (xml_text(author.find("first")), xml_text(author.find("last")))
                    if part
                )
                if name:
                    authors.append(name)
            records.append(
                paper_record(
                    id=f"acl-{year}-{anthology_id.split('.acl-', 1)[1]}",
                    venue="ACL",
                    year=year,
                    title=xml_text(paper.find("title")),
                    authors=authors,
                    abstract=clean_or_none(xml_text(paper.find("abstract"))),
                    track=track,
                    url=f"https://aclanthology.org/{anthology_id}/",
                    pdf_url=f"https://aclanthology.org/{anthology_id}.pdf",
                    doi=clean_or_none(paper.findtext("doi")),
                )
            )
    return records


def collect(years: list[int], fetcher: Fetcher, log=print) -> dict[int, tuple[list[dict], list[str]]]:
    results = {}
    for year in years:
        url = ANTHOLOGY_XML.format(year=year)
        xml = fetcher.fetch(url, f"acl/{year}.acl.xml", "xml")
        records = parse(xml, year)
        log(f"ACL {year}: {len(records)} papers")
        results[year] = (records, [url])
    return results
