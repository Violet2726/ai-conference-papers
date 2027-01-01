"""Attribution blocks must survive reflow beside logos and author icons."""

import pymupdf

from scisvc.translation.document import DocumentContext


def fixed(blocks):
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=700)
        for y, lines in blocks:
            page.insert_text((30, y), "\n".join(lines), fontsize=9)
        context = DocumentContext.read(doc)
        printed = page.get_text("blocks")
        indices = context.source.fixed_blocks.get(1, ())
        assert {printed[i][:5] for i in indices} == context.vocabulary.fixed_layout
        return {line for i in indices for line in printed[i][4].splitlines()}


def test_repeated_author_affiliation_pairs_can_span_and_share_printed_blocks():
    names = ["Ana Garcia", "University of Edinburgh", "Jean Morel", "School of Materials Science"]
    panel = [(38, ["Visual Reasoning"]), (65, names[:1]), (88, names[1:]), (151, ["Abstract"])]
    assert fixed(panel) == set(names)
    assert fixed(panel[:-1]) == set()
    assert fixed([*panel[:2], (88, [*names[1:], "We compare the results."]), panel[3]]) == set()
    assert fixed([panel[0], (65, names[:2]), panel[-1]]) == set()
    names += ["Alex Novak", "National Research Institute"]
    separate = [(60 + 20 * i, [line]) for i, line in enumerate(names)]
    assert fixed([panel[0], *separate, (195, ["Abstract"])]) == set(names)


def test_wrapped_institution_list_shares_the_verified_position_of_its_authors():
    names = "Liu Yu1, Dana Shaw2, and Boris Kovacic1,2"
    addresses = [
        "1 School of Economics in collaboration with the Institute for Policy",
        "and the Faculty of Commerce 2 University of Technology",
        "DOI: 10.0000/example",
    ]
    title = (38, ["Visual Reasoning"])
    summary = (157, ["Summary"])
    panel = [title, (65, [names]), (85, addresses), (137, ["Software"]), summary]
    assert fixed(panel) == {names, *addresses}
    assert fixed(panel[:-1]) == set()
    assert fixed([title, (65, [names.replace("2", "3")]), *panel[2:]]) == set()
    for text in (
        "University of Technology. The two sites share the same data.",
        "We compare these models using a random sample",
        "We use annotations from the local Research Institute",
    ):
        mixed = [addresses[0], "and the Faculty of Commerce 2 " + text, addresses[2]]
        assert fixed([*panel[:2], (85, mixed), summary]) == set()


def test_licensed_imprint_does_not_exempt_footnotes_or_body_text():
    notice = [
        "© 2026 Ana Garcia and Jean Morel",
        "Licensed under CC BY 4.0",
        "International Conference on Materials (2026).",
        "Editors: Ana Garcia and Jean Morel.",
    ]
    imprint = ["Proceedings in Materials Science", "Example University Press"]
    note = ["The last measurement was performed on a separate sample."]
    assert fixed([(570, note), (600, notice), (655, imprint)]) == set(notice + imprint)
    assert fixed([(600, notice), (655, note)]) == set(notice)
    assert fixed([(600, notice + note)]) == set()
    assert fixed([(110, notice), (165, imprint)]) == set()
    assert fixed([(600, ["The dataset is licensed under CC BY 4.0."]), (655, imprint)]) == set()
    assert fixed([(600, [notice[0], "The dataset is licensed under CC BY 4.0."])]) == set()
    assert fixed([(600, ["Copyright 2020 by the authors.", *note])]) == set()
    assert fixed([(600, [notice[0], notice[1] + ". " + note[0]])]) == set()
