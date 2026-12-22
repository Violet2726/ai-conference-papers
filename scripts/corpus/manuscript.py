"""Generate a two-page academic example for manual model and PDF layout evaluation."""

from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

WIDTH, HEIGHT = A4
LEFT, RIGHT = 66, WIDTH - 66
INK = "#18212D"
TEAL = "#146658"
GRAY = "#526374"
RULE = "#B5CDC7"


class Paper:
    def __init__(self):
        self.buffer = BytesIO()
        self.pdf = Canvas(self.buffer, pagesize=A4, invariant=1, pageCompression=1)
        self.pdf.setTitle("Search latency in a shared local index")
        self.pdf.setAuthor("Synthetic evaluation material")
        self.y = 0

    def label(self, x, y, text, face="Helvetica", size=10, color=INK, *, right=False):
        self.pdf.setFillColor(HexColor(color))
        self.pdf.setFont(face, size)
        draw = self.pdf.drawRightString if right else self.pdf.drawString
        draw(x, y, text)

    def rule(self, y, color=RULE, weight=0.65):
        self.pdf.setStrokeColor(HexColor(color))
        self.pdf.setLineWidth(weight)
        self.pdf.line(LEFT, y, RIGHT, y)

    def start(self, number, title):
        marker = f"page{number}"
        self.pdf.bookmarkPage(marker)
        self.pdf.addOutlineEntry(title, marker)
        self.label(LEFT, HEIGHT - 46, "RESEARCH NOTE", "Helvetica-Bold", 9, TEAL)
        self.label(RIGHT, HEIGHT - 46, "SYNTHETIC DATA", "Helvetica", 9, GRAY, right=True)
        self.rule(HEIGHT - 58)
        self.label(LEFT, HEIGHT - 104, title, "Times-Bold", 25)
        self.y = HEIGHT - 140
        self.rule(57)
        self.label(LEFT, 38, "Illustrative study", "Helvetica", 9, GRAY)
        self.label(RIGHT, 38, str(number), "Helvetica-Bold", 10, TEAL, right=True)

    def heading(self, text):
        self.y -= 9
        self.label(LEFT, self.y, text, "Helvetica-Bold", 13, TEAL)
        self.y -= 24

    def paragraph(self, text):
        face = "Times-Roman"
        size = 12.8
        for line in simpleSplit(text, face, size, RIGHT - LEFT):
            self.label(LEFT, self.y, line, face, size)
            self.y -= 18.6
        self.y -= 12
        if self.y < 58:
            raise ValueError("Page overflow")

    def table(self):
        self.y -= 8
        self.label(
            LEFT, self.y, "Table 1. Time to the first results page", "Helvetica-Bold", 11, INK
        )
        self.pdf.bookmarkHorizontalAbsolute("table", self.y + 12)
        self.y -= 13
        self.rule(self.y, TEAL, 1)
        for i, row in enumerate(
            [
                ("Condition", "Median (ms)", "P95 (ms)", "Queries"),
                ("Fresh process", "84", "191", "240"),
                ("Open session", "37", "104", "240"),
            ]
        ):
            for j, (value, x) in enumerate(
                zip(row, (LEFT + 4, LEFT + 237, LEFT + 350, RIGHT - 4), strict=True)
            ):
                self.label(
                    x,
                    self.y - 19,
                    value,
                    "Helvetica-Bold" if i == 0 else "Helvetica",
                    10.5,
                    GRAY if i == 0 else INK,
                    right=j != 0,
                )
            self.y -= 29
            self.rule(self.y)
        self.y -= 25

    def end(self):
        self.pdf.showPage()


def manuscript() -> bytes:
    paper = Paper()
    paper.start(1, "Search latency in a shared local index")
    paper.heading("Abstract")
    paper.paragraph(
        "A reader often revises a search several times before opening a paper. "
        "We ask how much of the delay between revisions comes from opening the index again. "
        "All observations in this note are synthetic. They illustrate a comparison and do not "
        "describe the performance of a deployed system."
    )
    paper.heading("Study design")
    paper.paragraph(
        "We prepared 240 queries in 12 groups. Each group contained a short search, a quoted "
        "phrase and several revisions with author or year filters. Both conditions used the "
        "same frozen catalog, the same ranking function and a page size of 20 records."
    )
    paper.paragraph(
        "In the first condition a new process opened the index for every request. In the second "
        "condition one session served the entire sequence. The clock stopped when the first "
        "results page was ready. It did not include the time a reader spent choosing an article."
    )
    paper.table()
    paper.paragraph(
        "The median delay fell from 84 ms to 37 ms. At the upper end of the distribution, "
        "the 95th percentile fell from 191 ms to 104 ms. The two summaries answer different "
        "questions. A lower median alone would tell us little about unusually slow queries."
    )
    paper.paragraph(
        "Pairing observations matters. Subtracting the two medians gives a difference of 47 ms, "
        "but that quantity need not equal the median time saved on individual searches. "
        "Estimating the latter requires the original pairs."
    )
    paper.end()
    paper.start(2, "What the comparison can tell us")
    paper.heading("Check the result before the clock")
    paper.paragraph(
        "A faster response is useful only if it is the right response. We compared the ordered "
        "identifiers and the total number of matches for each pair of queries. We then checked "
        "that a phrase occurred in a single field and that a name belonged to a single author."
    )
    paper.paragraph(
        "Consider a record with one query word in the title and another in the abstract. A search "
        "for both words can return that record. A search for the quoted phrase must exclude it "
        "unless the words also appear together in the requested order."
    )
    paper.heading("Alternative explanations")
    paper.paragraph(
        "The difference in the table does not establish causality. Reusing a session can avoid "
        "repeated work, but a later request may also benefit from files that the operating system "
        "has already read. A busy machine can move the measured delay in either direction."
    )
    paper.paragraph(
        "A follow-up study could alternate the two conditions on the same device and report "
        "startup time separately. The order of the queries should also change between runs. "
        "Otherwise, one condition might consistently receive the easiest requests first."
    )
    paper.heading("Limits of the study")
    paper.paragraph(
        "The example says nothing about how people judge relevance. A reader can find the right "
        "title quickly and still need several minutes to verify a claim. To study that task, "
        "we would ask readers to locate the source passage and explain which part supports "
        "their conclusion."
    )
    paper.paragraph(
        "A useful report would retain the exact search terms and the version of the collection. "
        "It would also distinguish a record with no accessible abstract from a record whose "
        "abstract was searched and contained no matching phrase."
    )
    paper.end()
    paper.pdf.save()
    return paper.buffer.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    path = parser.parse_args().output
    with path.open("xb") as file:
        file.write(manuscript())
