from scisvc.inspection.fidelity import identifier_fidelity_records


def test_identifier_fidelity_flags_deformed_arxiv_and_doi():
    # Adam gen-1925: retained reference entries reached the final
    # PDF with the dot dropped from arXiv:1207.0580 and turned into
    # a space in arXiv:1206.1106; no check compared identifiers
    # against the source page.
    source = [
        "Hinton et al. arXiv preprint arXiv:1207.0580, 2012. "
        "Schaul et al. arXiv preprint arXiv:1206.1106, 2012. "
        "Graves arXiv:1308.0850. doi:10.1000/xyz123 and "
        "https://example.org/paper/42"
    ]
    damaged = [
        "Hinton et al. arXiv preprintarXiv:12070580, 2012. "
        "Schaul et al. arXiv preprint arXiv:1206 1106, 2012. "
        "Graves arXiv:1308\n.0850。 doi:10.1000/xyz123 与 "
        "https://example.org/paper/42"
    ]
    records = identifier_fidelity_records(source, {"monolingual": damaged})
    assert records == [
        {
            "pdf_output": "monolingual",
            "output_page": 1,
            "source_identifier_count": 5,
            "missing_identifier_count": 2,
        }
    ]

    # Intact identifiers, including one wrapped across lines, and
    # the bilingual translation region judged on its own, stay quiet.
    intact = [
        "Hinton 等 arXiv:1207.0580，Schaul 等 arXiv:1206.1106，"
        "Graves arXiv:1308.0850。doi:10.1000/xyz123 与 "
        "https://example.org/paper/42"
    ]
    assert identifier_fidelity_records(source, {"monolingual": intact}) == []
    assert (
        identifier_fidelity_records(source, {"bilingual": damaged})[0]["pdf_output"] == "bilingual"
    )

    # A diacritic inside an identifier extracts detached on either
    # surface ("xyzä123" -> "xyz¨ a123"); that is the same identifier,
    # while its outright absence still flags.
    accented = ["doi:10.1000/xyzä123"]
    assert identifier_fidelity_records(accented, {"monolingual": ["doi:10.1000/xyz¨ a123"]}) == []
    assert (
        identifier_fidelity_records(accented, {"monolingual": ["参考文献"]})[0][
            "missing_identifier_count"
        ]
        == 1
    )


def test_identifier_fidelity_ignores_ordinary_numbers_and_counts_repeats():
    # Years, decimals, percents, section numbers and digit-bearing
    # names are not high-confidence identifiers: their absence from
    # the output text layer is weak evidence and must not flag.
    source = ["In 2013 accuracy rose 0.5 points to 95% (Section 3.2, BERT-2019)."]
    assert identifier_fidelity_records(source, {"monolingual": ["2013 年准确率上升。"]}) == []

    # The same identifier twice on the source page and once in the
    # output is one missing occurrence, not a pass.
    repeated = ["arXiv:1207.0580 and again arXiv:1207.0580"]
    records = identifier_fidelity_records(repeated, {"monolingual": ["arXiv:1207.0580 仅一次"]})
    assert records[0]["source_identifier_count"] == 2
    assert records[0]["missing_identifier_count"] == 1
