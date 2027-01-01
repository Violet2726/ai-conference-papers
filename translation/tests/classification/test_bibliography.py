from scisvc.classification.bibliography import (
    bibliography_line_regions,
    bibliography_prefix,
    bibliography_region,
)
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key


def test_bibliography_region_is_document_structure_not_row_shape():
    rows = [
        ("1 Introduction", "title"),
        ("We propose a method and evaluate it.", "plain text"),
        ("REFERENCES", "title"),
        ("Smith, J. A paper title. In Proceedings of ACL, 2020.", "plain text"),
        ("insic Dimensionality and Subspace Regularization", "plain text"),
        ("Figure 1: Overview of the method.", "figure_caption"),
        ("A Additional Experiments", "title"),
        ("We report further results here.", "plain text"),
        ("7 Bibliography", "plain text"),
        ("Doe, J. Another title. Journal of Examples, 2021.", "plain text"),
    ]
    assert bibliography_region(rows) == [
        False,
        False,
        False,
        True,
        True,
        False,
        False,
        False,
        False,
        True,
    ]
    # A selection starting inside the bibliography has no heading to
    # open a region; per-row evidence remains the only authority.
    assert bibliography_region(rows[3:5]) == [False, False]


def test_bibliography_region_closes_on_mislabelled_appendix_heading():
    # The layout engine does not always label an appendix heading
    # as a title. Closing only on title labels swallowed the
    # appendix into the region and the gate excused its
    # untranslated prose; heading shape closes it instead, while
    # author fragments and numbered entries never do.
    rows = [
        ("R EFERENCES", "plain text"),
        ("Smith, J. A paper title. In Proceedings of ACL, 2020.", "plain text"),
        ("J. Smith", "plain text"),
        ("1. Doe, J., et al. Another title. Journal of Examples, 2021.", "plain text"),
        ("A PPENDIX", "plain text"),
        ("We report further results here.", "plain text"),
        ("7 Bibliography", "plain text"),
        ("Roe, K. A third title. In Proceedings of EMNLP, 2022.", "plain text"),
        ("A.1. Datasets", "fallback_line"),
        ("The appendix prose continues.", "plain text"),
    ]
    assert bibliography_region(rows) == [
        False,
        True,
        True,
        True,
        False,
        False,
        False,
        True,
        False,
        False,
    ]
    # A selection starting inside the bibliography carries the
    # region state in; the same rows without it are body prose.
    fragment = [("insic Dimensionality and Subspace Regularization", "plain text")]
    assert bibliography_region(fragment, initial_inside=True) == [True]
    assert bibliography_region(fragment) == [False]


def test_selection_carries_only_leading_reference_lines():
    lines = [
        (1, "Attention Is All You Need", 17.0),
        (9, "We conclude the paper here.", 10.0),
        (9, "R EFERENCES", 12.0),
        (10, "Smith, J. A paper title. 2020.", 9.0),
        (10, "Limitations of the approach are discussed in the appendix.", 9.0),
        (12, "A PPENDIX", 12.0),
        (12, "We report further results.", 10.0),
    ]
    assert bibliography_prefix(lines, 9, 12) == 0
    assert bibliography_prefix(lines, 10, 12) == 2
    assert bibliography_prefix(lines, 12, 12) == 0
    # A selection may start on the very page where the appendix begins.
    mixed = lines[:5] + [(12, "R. Ng. An experiment. 2024.", 9.0)] + lines[5:]
    assert bibliography_prefix(mixed, 12, 12) == 1
    assert bibliography_prefix(mixed, 10, 12) == 3
    assert bibliography_prefix(mixed, 10, 11) == 2

    supplement = lines + [
        (14, "A.1 Additional Results", 12.0),
        (15, "REFERENCES", 12.0),
        (16, "Doe, J. Another paper title. 2021.", 9.0),
    ]
    assert bibliography_prefix(supplement, 16, 16) == 1
    assert bibliography_prefix(supplement, 13, 14) == 0
    assert bibliography_prefix(supplement, 10, 16) == 2
    assert bibliography_prefix(supplement, 15, 16) == 0
    # Numbered appendix headings after the bibliography close the
    # span too -- extraction may split the bare number onto its
    # own line ("7" / "COVE - FURTHER DETAILS", both at heading
    # size on a real EMNLP paper), and a combined row must close
    # the row region the same way. A numbered reference entry
    # must not.
    numbered = [
        (10, "REFERENCES", 12.0),
        (11, "7. Smith, J., Doe, A. A paper title. 2020", 12.0),
        (13, "7", 12.0),
        (13, "COVE - FURTHER DETAILS", 12.0),
        (13, "We report further results.", 10.0),
    ]
    assert bibliography_prefix(numbered, 11, 13) == 1
    rows = [
        ("REFERENCES", "title"),
        ("Smith, J. A paper title. 2020.", "plain text"),
        ("7 COVE - FURTHER DETAILS", "plain text"),
        ("We report further results.", "plain text"),
    ]
    assert bibliography_region(rows) == [False, True, False, False]
    # Heading-shaped lines below heading size never close the
    # line region: a reference-entry fragment opening with an
    # author initial ("P. Benchmarking deep reinforcement
    # learning...", entry size on a real paper) and an appendix
    # table value split from its cited-method cell ("37.52" /
    # "StyleGAN [28]") both closed it early, stripping later
    # reference lines of provenance. The real appendix heading
    # at heading size still closes it.
    guarded = [
        (9, "References", 12.0),
        (9, "P. Benchmarking deep reinforcement learning for", 9.9),
        (9, "continuous control. arXiv preprint, 2016.", 9.9),
        (13, "37.52", 10.0),
        (13, "StyleGAN [28]", 10.0),
        (13, "A", 12.0),
        (13, "Extended derivations", 12.0),
        (13, "We report further results.", 10.0),
    ]
    assert bibliography_line_regions(guarded) == [
        False,
        True,
        True,
        True,
        True,
        False,
        False,
        False,
    ]
    assert bibliography_prefix(guarded, 13, 13) == 2
    # A peer section heading at the References heading's own
    # size closes the region whatever its words: "Extra
    # information" opening a supplement before the lettered
    # appendix (same 12pt as References on a real NeurIPS
    # paper) matched no word-shape rule, so the supplement's
    # first paragraph stayed inside and provenance retained it
    # untranslated. Entry lines below heading size and a
    # numbered entry set large do not close it.
    peer = [
        (9, "References", 12.0),
        (9, "Smith, J. A paper title. 2020.", 9.9),
        (13, "Extra information", 12.0),
        (13, "FID scores are included in Table 3.", 10.0),
    ]
    assert bibliography_line_regions(peer) == [False, True, False, False]
    assert bibliography_prefix(peer, 13, 13) == 0


def test_body_type_resumes_before_the_first_appendix_heading():
    lines = [
        (1, "We conclude.", 10.0),
        (1, "References", 12.0),
        (1, "[1] R. Ng, J. Li. Multiple methods.", 9.0),
        (2, "[2] G. Stone. Further comparisons.", 9.0),
        (2, "Learning, 2025.", 9.0),
        (2, "Here we provide the complete", 10.0),
        (2, "evaluation protocol for both models.", 10.0),
        (2, "A. Evaluation", 12.0),
        (2, "Our experimental details follow.", 10.0),
    ]
    assert bibliography_prefix(lines, 2, 2) == 2
    same = [(p, s, max(10.0, h)) for p, s, h in lines]
    assert bibliography_prefix(same, 2, 2) == 4


def test_bibliography_provenance_proves_row_across_protected_spans():
    # Protection hides venue and year behind markers before
    # routing, so a merged reference row's key has gaps where
    # the region text has words and the whole-row span proof
    # never matches -- nearly every reference row of a
    # two-column CVPR paper reached the model and rendered
    # half-translated. A marker-free segment long enough to be
    # unique still proves the row; the same segment quoted in
    # the body vetoes it.
    region = "khexiangyuzhangsrenandjsundeepresiduallearningforimagerecognitionincvpr2016"
    row = (
        "K. He, Xiangyu Zhang, S. Ren, and J. Sun. Deep residual "
        "learning for image recognition. In[[V1]], "
        "[[V2]]."
    )
    provenance = BibliographyProvenance(frozenset(), region, ("body text",))
    assert provenance.proves_reference_row(row)
    quoting_body = BibliographyProvenance(
        frozenset(),
        region,
        ("quotedkhexiangyuzhangsrenandjsundeepresiduallearningforimagerecognitioninbody",),
    )
    assert not quoting_body.proves_reference_row(row)


def test_bibliography_provenance_proves_cross_page_merged_entries():
    # DDPM gen-0745: BabelDOC merged the last entry of page 9
    # with the first of page 10 into one cross_page row. The row
    # carries no page furniture, but the region text splices the
    # page number between the entries, so the joined key was no
    # contiguous span, both entries reached the model, and a
    # glued space inside an arXiv identifier failed the whole
    # paper. The seam proof covers the whole key in order,
    # skipping only the furniture.
    first = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya "
        "Sutskever. Generating long sequences with sparse "
        "transformers. arXiv preprint arXiv:1904.10509, 2019."
    )
    second = (
        "[8] Yuntian Deng, Anton Bakhtin, Myle Ott, Arthur "
        "Szlam, and Marc'Aurelio Ranzato. Residual energy-based "
        "models for text generation. arXiv preprint "
        "arXiv:2004.11714, 2020."
    )
    region = bibliography_row_key(first) + "9" + bibliography_row_key(second)
    provenance = BibliographyProvenance(frozenset(), region, ("bodytext",))
    assert provenance.proves_reference_row(first + " " + second)
    # A single entry split across the boundary, short tail on
    # the next page, proves the same way.
    split_region = (
        bibliography_row_key(
            "[28] Tero Karras, Samuli Laine, and Timo Aila. "
            "A style-based generator architecture for generative "
            "adversarial networks. In Proceedings of the IEEE "
            "Conference on Computer Vision and Pattern "
            "Recognition, pages"
        )
        + "10"
        + bibliography_row_key("4401-4410, 2019.")
    )
    split = BibliographyProvenance(frozenset(), split_region, ("bodytext",))
    assert split.proves_reference_row(
        "[28] Tero Karras, Samuli Laine, and Timo Aila. "
        "A style-based generator architecture for generative "
        "adversarial networks. In Proceedings of the IEEE "
        "Conference on Computer Vision and Pattern Recognition, "
        "pages 4401-4410, 2019."
    )
    # A running head spliced at the seam is furniture too.
    headed = BibliographyProvenance(
        frozenset(),
        bibliography_row_key(first)
        + bibliography_row_key("Denoising Diffusion Probabilistic Models 9")
        + bibliography_row_key(second),
        ("bodytext",),
    )
    assert headed.proves_reference_row(first + " " + second)


def test_bibliography_seam_proof_rejects_prose_and_partial_coverage():
    # The seam tolerance must not weaken the proof: full
    # coverage in order is still required, so body prose
    # impersonating a reference, an entry joined to prose, a
    # partial entry continued as prose, and two entries
    # stitched across a whole skipped entry all fail open to
    # translation. A body page quoting either half vetoes.
    first = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya "
        "Sutskever. Generating long sequences with sparse "
        "transformers. arXiv preprint arXiv:1904.10509, 2019."
    )
    second = (
        "[8] Yuntian Deng, Anton Bakhtin, Myle Ott, Arthur "
        "Szlam, and Marc'Aurelio Ranzato. Residual energy-based "
        "models for text generation. arXiv preprint "
        "arXiv:2004.11714, 2020."
    )
    third = (
        "[9] Laurent Dinh, David Krueger, and Yoshua Bengio. "
        "NICE: Non-linear independent components estimation. "
        "arXiv preprint arXiv:1410.8516, 2014."
    )
    prose = (
        "We show that the proposed method improves sample "
        "quality substantially over prior approaches on every "
        "benchmark considered in this study."
    )
    region = (
        bibliography_row_key(first)
        + "9"
        + bibliography_row_key(second)
        + bibliography_row_key(third)
    )
    provenance = BibliographyProvenance(frozenset(), region, ("bodytext",))
    assert not provenance.proves_reference_row(prose)
    assert not provenance.proves_reference_row(first + " " + prose)
    assert not provenance.proves_reference_row(first[:80] + " " + prose)
    assert not provenance.proves_reference_row(first + " " + third)
    # Marker-hidden spans do not rescue a prose continuation:
    # every long visible segment must prove.
    assert not provenance.proves_reference_row(first + " [[V1]] " + prose)
    quoting = BibliographyProvenance(frozenset(), region, (bibliography_row_key(first),))
    assert not quoting.proves_reference_row(first + " " + second)


def test_bibliography_body_proof_tolerates_page_seam():
    # Mirror image: a body paragraph merged across a page
    # boundary is a span of no single outside page; the seam
    # form over the joined pages still proves it body content
    # for batch voting.
    head = "The proposed estimator remains consistent under the"
    tail = "regularity conditions stated in the appendix proof."
    provenance = BibliographyProvenance(
        frozenset(),
        bibliography_row_key("[1] Smith, J. A paper title. 2020."),
        (
            bibliography_row_key(head) + "8",
            bibliography_row_key(tail),
        ),
    )
    assert provenance.proves_body_row(bibliography_row_key(head + " " + tail))
    assert not provenance.proves_body_row(
        bibliography_row_key("[1] Smith, J. A paper title. 2020.")
    )


def test_split_single_word_heading_requires_the_matching_subsection_before_releasing_prose():
    start = [(8, "References", 12), (8, "A. Author. Title. 2022.", 10)]
    appendix = [
        (10, "B", 12),
        (10, "DERIVATIONS", 12),
        (10, "B.1", 10),
        (10, "The main argument", 10),
    ]
    prose = [(11, "This argument establishes the claimed result.", 10)]
    assert bibliography_line_regions(start + appendix + prose) == [False, True] + [False] * 5
    assert bibliography_prefix(start + appendix + prose, 11, 11) == 0
    for number in ["3.2", "A.1", "B and C"]:
        lines = start + appendix[:2] + [(10, number, 10)] + prose
        assert bibliography_line_regions(lines)[-1]


def test_split_one_word_heading_with_return_to_body_type_ends_the_region():
    start = [(5, "References", 12), (6, "Taylor. Training attention. 2024.", 10)]
    section = [(6, "C", 12), (6, "Protocols", 12)]
    prose = [(6, "For each language we collect", 11), (6, "one hundred new documents.", 11)]
    lines = start + section + prose
    assert bibliography_line_regions(lines) == [False, True, False, False, False, False]
    assert bibliography_prefix(lines, 6, 6) == 1
    for ambiguous in [
        [(6, "C", 10), (6, "Jones", 10), *prose],
        [*section, (6, "Proceedings of the meeting on learning,", 10)],
        [*section, (6, "A. James and J. Smith. 2024.", 11)],
        [*section, (7, "A new volume of conference abstracts", 11)],
        [*section, (6, "B.2", 11)],
    ]:
        assert all(bibliography_line_regions(start + ambiguous)[1:])


def test_wrapped_venue_with_a_heading_word_does_not_release_following_references():
    from scisvc.classification.bibliography import bibliography_line_regions

    lines = [
        (6, "References", 12.0),
        (6, "Lee, A. Conference on Computing,", 10.0),
        (7, "Ethics, Policy and Society, 2024, Paris,", 10.0),
        (7, "France. Proceedings, pp. 52–64.", 10.0),
        (7, "Broader Impact, Governance, 2021, London", 10.0),
        (7, "Roe, J. Introduction to Graph Theory.", 10.0),
        (8, "Appendix: Evaluation on Census 2020", 10.0),
        (8, "We used additional held-out data.", 10.0),
    ]
    assert bibliography_line_regions(lines) == [False, True, True, True, True, True, False, False]
