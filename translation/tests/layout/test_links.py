import pymupdf

from scisvc.links import restore_source_links
from scisvc.preflight import _copy_selection_links


def test_pdf_link_restore_maps_duplicate_anchor_text_to_source_positions(tmp_path):
    source = pymupdf.open()
    source.new_page()
    source.new_page()
    first = source[0]
    first.insert_text((72, 72), "See paper and paper.")
    first.insert_text((72, 100), "Appendix A")
    first_paper, second_paper = first.search_for("paper")
    first.insert_link(
        {"kind": pymupdf.LINK_URI, "from": first_paper, "uri": "https://a.example/paper"}
    )
    first.insert_link(
        {"kind": pymupdf.LINK_URI, "from": second_paper, "uri": "https://b.example/paper"}
    )
    source[1].insert_text((72, 72), "Appendix A")
    appendix = first.search_for("Appendix A")[0]
    first.insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": appendix, "page": 1, "to": pymupdf.Point(72, 72)}
    )
    source_path = tmp_path / "source-links.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page()
    output.new_page()
    page = output[0]
    page.insert_text((72, 72), "See paper and paper.")
    page.insert_text((72, 100), "Appendix A")
    page.insert_text((72, 120), "查看论文并查看论文。")
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": page.search_for("paper")[0],
            "uri": "https://a.example/paper",
        }
    )
    output_path = tmp_path / "output-links.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"bilingual": output_path},
        first_source_page=0,
    )["bilingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert sorted(link["uri"] for link in links if link["kind"] == pymupdf.LINK_URI) == [
        "https://a.example/paper",
        "https://b.example/paper",
    ]
    # The output page is not a preserved-source bilingual geometry, so
    # the internal link is located by its anchor text like the URIs.
    internal = [link for link in links if link["kind"] == pymupdf.LINK_GOTO]
    assert len(internal) == 1
    assert internal[0]["page"] == 1
    assert metrics["restored_links"] == 2
    assert metrics["internal_links_restored"] == 1
    assert metrics["internal_links_not_restored"] == 0
    assert metrics["skipped_links"] == 0
    assert metrics["unmatched_links"] == 0


def test_bilingual_pdf_restores_page_mapped_internal_links(tmp_path):
    source = pymupdf.open()
    source.new_page(width=612, height=792)
    source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "Cover")
    source[1].insert_text((72, 72), "See Appendix A and [12]")
    source.new_page(width=612, height=792)
    source[2].insert_text((72, 72), "Appendix A")
    source[1].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[1].search_for("Appendix A")[0],
            "page": 2,
            "to": pymupdf.Point(72, 72),
        }
    )
    source[1].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[1].search_for("[12]")[0],
            "page": 2,
            "to": pymupdf.Point(72, 100),
        }
    )
    source_path = tmp_path / "internal-link-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page(width=1224, height=792)
    output.new_page(width=1224, height=792)
    first, second = output[0], output[1]
    first.insert_text((72, 72), "See Appendix A and [12]")
    first.insert_text((684, 72), "查看附录 A")
    second.insert_text((72, 72), "Appendix A")
    second.insert_text((684, 72), "附录 A")
    output_path = tmp_path / "internal-link-bilingual.pdf"
    output.save(output_path)
    output.close()
    monolingual = pymupdf.open()
    monolingual.new_page(width=612, height=792)
    monolingual.new_page(width=612, height=792)
    monolingual[0].insert_text((72, 72), "参见附录 A 与 [12]", fontname="china-s")
    monolingual[1].insert_text((72, 72), "附录 A", fontname="china-s")
    monolingual_path = tmp_path / "internal-link-monolingual.pdf"
    monolingual.save(monolingual_path)
    monolingual.close()

    metrics = restore_source_links(
        source_path,
        {"bilingual": output_path, "monolingual": monolingual_path},
        first_source_page=1,
    )
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    with pymupdf.open(monolingual_path) as translated:
        monolingual_links = translated[0].get_links()

    assert len(links) == 2
    assert all(link["kind"] == pymupdf.LINK_GOTO for link in links)
    assert {link["page"] for link in links} == {1}
    # Both the localized appendix label and the citation survive reflow.
    jumps = sorted(monolingual_links, key=lambda item: item["from"].x0)
    assert [(entry["kind"], entry["page"], tuple(entry["to"])) for entry in jumps] == [
        (pymupdf.LINK_GOTO, 1, (72, 72)),
        (pymupdf.LINK_GOTO, 1, (72, 100)),
    ]
    assert metrics["bilingual"]["internal_links_restored"] == 2
    assert metrics["bilingual"]["internal_links_not_restored"] == 0
    assert metrics["monolingual"]["internal_links_restored"] == 2
    assert metrics["monolingual"]["internal_links_not_restored"] == 0
    assert metrics["monolingual"]["skipped_links"] == 0
    assert metrics["monolingual"]["incomplete_pages"] == []
    assert metrics["bilingual"]["incomplete_pages"] == []


def test_monolingual_internal_links_match_fullwidth_anchors_one_to_one(tmp_path):
    # Translated text renders equation references with full-width
    # parentheses, and the same marker can point at different targets
    # from different positions; occurrences are pooled across
    # punctuation spellings and assigned one-to-one by position.
    source = pymupdf.open()
    for _ in range(3):
        source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "Eq. (5) and later Eq. (5) again")
    first, second = source[0].search_for("(5)")
    source[0].insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": first, "page": 1, "to": pymupdf.Point(72, 72)}
    )
    source[0].insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": second, "page": 2, "to": pymupdf.Point(72, 72)}
    )
    source_path = tmp_path / "fullwidth-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    for _ in range(3):
        output.new_page(width=612, height=792)
    output[0].insert_text((72, 72), "式（5）与后文式（5）", fontname="china-s")
    output_path = tmp_path / "fullwidth-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(source_path, {"monolingual": output_path}, first_source_page=0)[
        "monolingual"
    ]
    with pymupdf.open(output_path) as restored:
        links = sorted(restored[0].get_links(), key=lambda link: link["from"].x0)
    assert [link["page"] for link in links] == [1, 2]
    assert metrics["internal_links_restored"] == 2
    assert metrics["internal_links_not_restored"] == 0


def test_monolingual_weak_fragment_internal_link_is_not_pasted_across_the_page(tmp_path):
    # The source rect covers only the fragment "4)" of "(Section 4)".
    # The sole occurrence in the translation is the equation number
    # "(4)" in the far corner, a different referent; a weak fragment
    # is only trusted near its source position, so the link is
    # reported unrestored instead of pasted onto the equation.
    source = pymupdf.open()
    source.new_page(width=612, height=792)
    source.new_page(width=612, height=792)
    source[0].insert_text((72, 72), "See (Section 4) for details")
    source[0].insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": source[0].search_for("4)")[0],
            "page": 1,
            "to": pymupdf.Point(72, 72),
        }
    )
    source_path = tmp_path / "weak-fragment-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output.new_page(width=612, height=792)
    output.new_page(width=612, height=792)
    output[0].insert_text((500, 720), "(4)")
    output_path = tmp_path / "weak-fragment-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(source_path, {"monolingual": output_path}, first_source_page=0)[
        "monolingual"
    ]
    with pymupdf.open(output_path) as restored:
        assert not restored[0].get_links()
    assert metrics["internal_links_restored"] == 0
    assert metrics["internal_links_not_restored"] == 1


def test_source_toc_is_restored_page_mapped_only_when_output_has_none(tmp_path):
    source = pymupdf.open()
    for _ in range(4):
        source.new_page(width=612, height=792)
    source.set_toc(
        [
            [1, "1 Introduction", 1],
            [2, "1.1 Detail", 2],
            [1, "2 Method", 3],
            [1, "3 Results", 4],
        ]
    )
    source_path = tmp_path / "toc-source.pdf"
    source.save(source_path)
    source.close()

    # Selected pages 2-3 of the source: entries outside the selection
    # are dropped and the surviving sub-entry's level is clamped.
    monolingual = pymupdf.open()
    monolingual.new_page(width=612, height=792)
    monolingual.new_page(width=612, height=792)
    monolingual_path = tmp_path / "toc-monolingual.pdf"
    monolingual.save(monolingual_path)
    monolingual.close()

    bilingual = pymupdf.open()
    bilingual.new_page(width=1224, height=792)
    bilingual.new_page(width=1224, height=792)
    bilingual.set_toc([[1, "Existing outline", 1]])
    bilingual_path = tmp_path / "toc-bilingual.pdf"
    bilingual.save(bilingual_path)
    bilingual.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": monolingual_path, "bilingual": bilingual_path},
        first_source_page=1,
    )
    with pymupdf.open(monolingual_path) as restored:
        assert restored.get_toc() == [[1, "1.1 Detail", 1], [1, "2 Method", 2]]
    with pymupdf.open(bilingual_path) as restored:
        assert restored.get_toc() == [[1, "Existing outline", 1]]
    assert metrics["monolingual"]["toc_entries_restored"] == 2
    assert metrics["bilingual"]["toc_entries_restored"] == 0


def test_pdf_link_restore_does_not_spread_one_link_over_all_matching_text(tmp_path):
    source = pymupdf.open()
    source_page = source.new_page()
    source_page.insert_text((72, 72), "See paper and paper.")
    source_page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": source_page.search_for("paper")[0],
            "uri": "https://example.org/paper",
        }
    )
    source_path = tmp_path / "one-source-link.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output_page = output.new_page()
    output_page.insert_text((72, 72), "See paper and paper.")
    output_path = tmp_path / "two-visible-anchors.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": output_path},
        first_source_page=0,
    )["monolingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert [link["uri"] for link in links] == ["https://example.org/paper"]
    assert metrics["restored_links"] == 1
    assert metrics["unmatched_links"] == 0


def test_pdf_link_restore_anchor_ignores_text_outside_link_rect(tmp_path):
    # Real link rects can overlap the line above; the anchor text must
    # come from inside the rect only, or the search in the translated
    # PDF (where that neighbouring text differs) never matches.
    source = pymupdf.open()
    source_page = source.new_page()
    source_page.insert_text((72, 72), "Previous line words here")
    source_page.insert_text((72, 100), "See https://example.com/faq now")
    url_rect = source_page.search_for("https://example.com/faq")[0]
    tall_rect = pymupdf.Rect(url_rect.x0, url_rect.y0 - 15, url_rect.x1, url_rect.y1)
    source_page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": tall_rect, "uri": "https://example.com/faq"}
    )
    source_path = tmp_path / "tall-link-source.pdf"
    source.save(source_path)
    source.close()

    output = pymupdf.open()
    output_page = output.new_page()
    output_page.insert_text((72, 72), "完全不同的上一行文字")
    output_page.insert_text((72, 100), "见 https://example.com/faq 说明")
    output_path = tmp_path / "tall-link-output.pdf"
    output.save(output_path)
    output.close()

    metrics = restore_source_links(
        source_path,
        {"monolingual": output_path},
        first_source_page=0,
    )["monolingual"]
    with pymupdf.open(output_path) as restored:
        links = restored[0].get_links()
    assert [link["uri"] for link in links] == ["https://example.com/faq"]
    assert metrics["restored_links"] == 1
    assert metrics["unmatched_links"] == 0


def test_original_bilingual_image_link_keeps_its_clickable_region(tmp_path):
    source_path = tmp_path / "source.pdf"
    target_path = tmp_path / "combined.pdf"
    box = pymupdf.Rect(25, 30, 78, 64)
    url = "https://example.org/figure"
    with pymupdf.open() as source:
        page = source.new_page(width=400, height=600)
        page.draw_rect(box, color=(0.4, 0.4, 0.4), fill=(0.8, 0.8, 0.8))
        page.insert_link({"kind": pymupdf.LINK_URI, "from": box, "uri": url})
        source.save(source_path)
    with pymupdf.open() as target:
        page = target.new_page(width=800, height=600)
        page.draw_rect(box, color=(0.4, 0.4, 0.4), fill=(0.8, 0.8, 0.8))
        target.save(target_path)

    for _ in range(2):
        metrics = restore_source_links(source_path, {"bilingual": target_path}, first_source_page=0)
        assert metrics["bilingual"]["restored_links"] == 1
        with pymupdf.open(target_path) as result:
            links = result[0].get_links()
            assert len(links) == 1
            assert links[0]["uri"] == url
            assert links[0]["from"] == box


def test_bilingual_source_link_does_not_displace_an_existing_destination(tmp_path):
    paths = [tmp_path / "source.pdf", tmp_path / "bilingual.pdf"]
    box = pymupdf.Rect(25, 30, 78, 64)
    for i, path in enumerate(paths):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400 * (1 + i), height=600)
            page.insert_link(
                {"kind": pymupdf.LINK_URI, "from": box, "uri": f"https://example.org/{i}"}
            )
            doc.save(path)
    metrics = restore_source_links(paths[0], {"bilingual": paths[1]}, first_source_page=0)
    assert metrics["bilingual"]["conflicting_links"] == 1
    assert metrics["bilingual"]["skipped_links"] == 1
    with pymupdf.open(paths[1]) as doc:
        assert [item["uri"] for item in doc[0].get_links()] == ["https://example.org/1"]


def test_reflow_requires_complete_anchor_not_a_font_run_or_decimal(tmp_path):
    source, output = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((24, 72), "See Fig. 2.")
        page.insert_text((24, 130), "See [Ames 2022).")
        for label in ("2.", "2022)"):
            rect = page.search_for(label)[0]
            page.insert_link(
                {"kind": pymupdf.LINK_GOTO, "from": rect, "page": 0, "to": pymupdf.Point(24, 240)}
            )
        doc.save(source)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((24, 72), "R2.1, 2.0, and v2.1 show similar results.")
        page.insert_text((54, 130), ")", fontsize=11)
        page.insert_text((120, 130), "Ames 2022", color=(0, 0, 1), fontsize=11)
        right = 120 + pymupdf.get_text_length("Ames 2022", fontsize=11)
        page.insert_text((right, 130), ")", fontname="tiro", fontsize=10)
        doc.save(output)
    stats = restore_source_links(source, {"monolingual": output}, first_source_page=0)[
        "monolingual"
    ]
    assert stats["internal_links_not_restored"] == 1
    with pymupdf.open(output) as doc:
        page = doc[0]
        (ref,) = page.get_links()
        assert "2022" in page.get_text(clip=ref["from"]).strip()


def test_reordered_citation_years_follow_the_authors_on_both_sides(tmp_path):
    source = tmp_path / "years.pdf"
    with pymupdf.open() as doc:
        for _ in range(3):
            doc.new_page(width=360, height=450)
        page = doc[0]
        for line, name in enumerate(("Garcia", "Kumar")):
            page.insert_text((30, 70 + line * 40), f"{name} (2024)")
            page.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": line + 1,
                    "to": pymupdf.Point(30, 90),
                    "from": page.search_for("2024")[line],
                }
            )
        doc.save(source)
    for dual in (True, False):
        output = tmp_path / f"years-{dual}.pdf"
        with pymupdf.open() as doc:
            for _ in range(3):
                doc.new_page(width=720 if dual else 360, height=450)
            page = doc[0]
            for line, name in enumerate(("Kumar", "Garcia")):
                x = 390 if dual else 30
                page.insert_text((x, 70 + 40 * line), f"{name} (2024)")
            doc.save(output)
        kind = "bilingual" if dual else "monolingual"
        for _ in range(2):
            restore_source_links(source, {kind: output}, first_source_page=0)
        with pymupdf.open(output) as doc:
            links = [link for link in doc[0].get_links() if not dual or link["from"].x0 > 360]
            assert [link["page"] for link in sorted(links, key=lambda link: link["from"].y0)] == [
                2,
                1,
            ]


def test_figure_suffix_can_touch_a_label_but_never_a_decimal():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((25, 80), "Fig.3 and 2.3 and v3 plus Model-3")
        search = PageSearch(page, page.rect)
        assert len(search._matches(".3")) == 1
        assert len(search._matches("3")) == 1


def test_reflowed_citation_members_follow_the_complete_group(tmp_path):
    # One rectangle includes a comma, one list wraps. Both contain 12.
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page(width=380, height=360)
        page = doc[0]
        for y, text in ((60, "[9, 12, 39]"), (100, "[12, 21,"), (114, "82]")):
            page.insert_text((30, y), text)
        for label, index, target in [("12,", 0, 1), ("12", 1, 2), ("82", 0, 3)]:
            page.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": target,
                    "to": pymupdf.Point(30, 30),
                    "from": page.search_for(label)[index],
                }
            )
        doc.save(source)
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page(width=380, height=360)
        page = doc[0]
        page.insert_text((30, 60), "12,000    [12,21,82]")
        page.insert_text((30, 100), "[9,12,39]   82.5")
        doc.save(output)

    restore_source_links(source, {"monolingual": output}, first_source_page=0)
    with pymupdf.open(output) as doc:
        page = doc[0]
        links = page.get_links()
        assert len(links) == 3
        for target, label, index in [(1, "12", 2), (2, "12", 1), (3, "82", 0)]:
            anchor = page.search_for(label)[index]
            point = (anchor.top_left + anchor.bottom_right) / 2
            assert [link["page"] for link in links if point in link["from"]] == [target]


def test_citation_reflow_across_a_full_line_needs_the_same_bracket_group(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "translation.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        page = doc[0]
        page.insert_text((450, 90), "[15][31][27] [4,32]")
        for i, number in enumerate(("15", "31", "27", "32")):
            page.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": page.search_for(number)[0],
                    "page": 1,
                    "to": pymupdf.Point(25, 50 + i * 20),
                }
            )
        doc.save(source)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((35, 110), "[15][31][27] [32] 15.3")
        doc.new_page()
        doc.save(output)

    restore_source_links(source, {"monolingual": output}, first_source_page=0)
    with pymupdf.open(output) as doc:
        page = doc[0]
        links = page.get_links()
        assert len(links) == 3
        for i, number in enumerate(("15", "31", "27")):
            hit = page.search_for(number)[0]
            center = (hit.top_left + hit.bottom_right) / 2
            assert [link["to"].y for link in links if center in link["from"]] == [50 + 20 * i]


def test_restatement_heading_retains_the_kind_of_reference():
    from scisvc.translation.anchors import _referrer

    assert _referrer("3.7", "", " 定理的重述。") == _referrer("3.7", "Theorem ", ".")
    assert _referrer("3.7", "", "引理的证明") == "引理"
    assert _referrer("3.7", "", " 定理。") == ""
    assert _referrer("3.7", "由定理 ", " 引理的证明") == "定理"


def test_commas_in_measurements_and_different_groups_do_not_create_citation_links():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 88), "12,000   [4,12,18]    [5,112,8]    12.4")
        search = PageSearch(page, page.rect)
        assert not search._matches("12", group="[5,12,8]")


def test_internal_references_follow_localized_labels_not_captions_or_neighboring_numbers(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "translated.pdf"
    targets = {"Figure 1": "图1", "Table 1": "表1", "Theorem 3.2": "定理3.2", "Equation 5": "方程5"}
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        page = pdf[0]
        for i, label in enumerate(targets):
            page.insert_text((52, 100 + i * 35), "See " + label + ".")
            page.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": page.search_for(label)[0],
                    "page": 1,
                    "to": pymupdf.Point(25, 60 + i * 30),
                }
            )
        pdf.save(source)
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        page = pdf[0]
        for i, line in enumerate(
            [
                "图1：实验流程",
                "表11 的数值",
                "定理3.21 的证明",
                "见方程5.2",
                "与表1中的数值相比。",
                "如图1所示。",
                "根据方程5计算。",
                "见定理3.2。",
            ]
        ):
            page.insert_text((52, 100 + i * 20), line, fontname="china-s")
        pdf.save(output)
    counts = restore_source_links(source, {"monolingual": output}, first_source_page=0)[
        "monolingual"
    ]
    assert counts["incomplete_pages"] == []
    with pymupdf.open(output) as pdf:
        page = pdf[0]
        jumps = sorted(page.get_links(), key=lambda j: j["to"].y)
        assert len(jumps) == len(targets)
        for i, (link, expected) in enumerate(zip(jumps, targets.values(), strict=True)):
            assert link["page"] == 1 and tuple(link["to"]) == (25, 60 + i * 30)
            assert link["from"].y0 >= 160
            assert any(
                max(abs(x - y) for x, y in zip(rect, link["from"], strict=True)) < 0.01
                for rect in page.search_for(expected)
            )


def test_a_translated_caption_alone_never_acquires_an_internal_or_external_link():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((70, 70), "图1：结果", fontname="china-s")
        page.insert_text((70, 90), "见图2。", fontname="china-s")
        search = PageSearch(page, page.rect)
        for target, label in (
            ({"page": 0}, "Figure 1"),
            ({"uri": "https://example.org"}, "Figure 2"),
        ):
            assert not search.anchor(target, page.rect, label, set(), ("", "", "")).matches


def test_named_jumps_and_outline_follow_the_selected_destination_page(tmp_path):
    source = tmp_path / "source.pdf"
    bilingual = tmp_path / "dual.pdf"
    mono = tmp_path / "mono.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page(width=500, height=800)
        doc.new_page(width=400, height=600)
        page = doc[1]
        page.insert_text((40, 80), "See [15]")
        page.insert_link(
            {
                "kind": pymupdf.LINK_GOTO,
                "page": 2,
                "to": pymupdf.Point(40, 70),
                "from": page.search_for("[15]")[0],
            }
        )
        doc.set_toc([[1, "Proof", 3]])
        # PDF destinations measure y upward from the bottom of the target.
        doc.xref_set_key(
            doc.pdf_catalog(),
            "Names",
            f"<</Dests<</Names[(proof) [{doc.page_xref(2)} 0 R /XYZ 40 530 0]]>>>>",
        )
        for ref in (doc.reload_page(page).get_links()[0]["xref"], doc.get_outline_xrefs()[0]):
            doc.xref_set_key(ref, "A", "<</S/GoTo /D(proof)>>")
        doc.save(source)

    with pymupdf.open(source) as original, pymupdf.open() as preview:
        preview.insert_pdf(original, from_page=1, to_page=2, links=False)
        assert _copy_selection_links(original, preview, 1) == []
        jump = preview[0].get_links()[0]
        assert jump["page"] == 1 and tuple(jump["to"]) == (40, 70)

    for path, columns in ((mono, 1), (bilingual, 2)):
        with pymupdf.open() as doc:
            doc.new_page(width=columns * 500, height=800)
            doc.new_page(width=columns * 400, height=600)
            for i in range(columns):
                doc[0].insert_text((40 + i * 500, 80), "See [15]")
            if columns == 2:
                doc.set_toc([[1, "Proof", 2]])
            doc.save(path)
    restore_source_links(source, {"monolingual": mono, "bilingual": bilingual}, first_source_page=1)
    for path, expected in ((mono, [(40, 70)]), (bilingual, [(40, 70), (440, 70)])):
        with pymupdf.open(path) as doc:
            links = sorted(doc[0].get_links(), key=lambda link: link["from"].x0)
            assert [tuple(link["to"]) for link in links] == expected
            assert all(link["page"] == 1 for link in links)
            assert tuple(doc.get_toc(False)[0][3]["to"]) == (40, 70)


def test_links_on_bare_numbers_follow_their_nouns_across_reordering():
    from scisvc.translation.anchors import PageSearch, assign

    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        source, translated = doc[0], doc[1]
        for i, line in enumerate(
            [
                "See Section 3.",
                "From Theorem 3.",
                "Table 3 shows",
                "Lee et al. [2022]",
                "Chen et al. [2022]",
            ]
        ):
            source.insert_text((40, 50 + i * 24), line, color=(0, 0, 1))
        for i, line in enumerate(
            [
                "表3：结果",
                "定理3.2",
                "第3组",
                "参见定理3。",
                "见第3节。",
                "Chen 等人 [2022]",
                "Lee 等 [2022]",
            ]
        ):
            translated.insert_text((40, 450 + i * 24), line, fontname="china-s")
        a, b = PageSearch(source, source.rect), PageSearch(translated, translated.rect)
        boxes = source.search_for("3") + source.search_for("2022")
        entries = [b.anchor({"page": i}, r, *a.source_anchor(r)) for i, r in enumerate(boxes)]
        jumps = assign(entries, source.rect, translated.rect)
        assert set(jumps) == {0, 1, 3, 4}
        for i, expected in [(0, 4), (1, 3), (3, 6), (4, 5)]:
            rect = pymupdf.Rect(jumps[i][0])
            assert rect.y0 < 450 + expected * 24 < rect.y1


def test_footnote_attached_to_a_year_never_links_an_ordinary_number(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "translated.pdf"
    for path in (source, output):
        with pymupdf.open() as pdf:
            p = pdf.new_page()
            y = 90 if path == source else 620
            text = "Dataset2024"
            x = 40 + pymupdf.get_text_length(text, fontsize=12)
            p.insert_text((40, y), text, fontsize=12)
            p.insert_text((x, y - 5), "3", fontsize=9)
            if path == source:
                p.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "from": pymupdf.Rect(x, y - 13, x + 6, y),
                        "to": pymupdf.Point(40, 730),
                        "page": 0,
                    }
                )
            else:
                p.insert_text((40, 90), "See 3 and 13.")
            pdf.save(path)
    restore_source_links(source, {"monolingual": output}, first_source_page=0)
    with pymupdf.open(output) as doc:
        (link,) = doc[0].get_links()
        assert 600 < link["from"].y0 < link["from"].y1 < 620


def test_paired_names_keep_their_year_when_punctuation_and_connectors_change(tmp_path):
    src, dst = tmp_path / "source.pdf", tmp_path / "reading.pdf"
    with pymupdf.open() as paper, pymupdf.open() as edition:
        for _ in range(4):
            paper.new_page(width=320, height=300)
            edition.new_page(width=320, height=300)
        p = paper[0]
        for index, year in enumerate(["2022a", "2022b", "2024"]):
            p.insert_text((38, 45 + index * 60), f"(Rao and Chen, {year})")
            p.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": p.search_for("(Rao and Chen,")[index],
                    "page": index + 1,
                    "to": pymupdf.Point(30, 60),
                }
            )
        paper.save(src)
        p = edition[0]
        for y, line in [
            (42, "见 Rao 和 Chen, 2022b"),
            (84, "（Rao 与"),
            (99, "Chen，2022a）"),
            (144, "Rao 和 Chen, 2021"),
            (188, "Rao 和 Cheng, 2024"),
            (232, "Chen 和 Rao, 2024"),
        ]:
            p.insert_text((38, y), line, fontname="china-s")
        edition.save(dst)
    for _ in range(2):
        restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        p = doc[0]
        jumps = sorted(p.get_links(), key=lambda ref: ref["from"].y0)
        assert [(j["page"], "".join(p.get_text(clip=j["from"]).split())) for j in jumps] == [
            (2, "Rao和Chen"),
            (1, "Rao与"),
            (1, "Chen"),
        ]


def test_wrapped_author_links_follow_year_suffixes_after_reordering(tmp_path):
    src, dst = tmp_path / "original.pdf", tmp_path / "translated.pdf"
    with pymupdf.open() as paper, pymupdf.open() as translated:
        for _ in range(3):
            paper.new_page(width=320, height=250)
            translated.new_page(width=320, height=250)
        p = paper[0]
        for n, year in enumerate(["2025a", "2025b"]):
            p.insert_text((40, 52 + 60 * n), f"Rao et al., {year}")
            p.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": p.search_for("Rao et al.")[n],
                    "page": n + 1,
                    "to": pymupdf.Point(30, 60),
                }
            )
        paper.save(src)
        p = translated[0]
        p.insert_text((40, 52), "Rao et al., 2025b")
        p.insert_text((40, 112), "Earlier work (Rao et")
        p.insert_text((40, 126), "al., 2025a) concludes")
        translated.save(dst)
    for _ in range(2):
        restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        p = doc[0]
        jumps = sorted(p.get_links(), key=lambda ref: ref["from"].y0)
        assert [(j["page"], p.get_text(clip=j["from"]).strip()) for j in jumps] == [
            (2, "Rao et al."),
            (1, "Rao et"),
            (1, "al."),
        ]


def test_rejoined_author_uses_both_lines_only_for_a_shared_destination(tmp_path):
    src, dst = tmp_path / "src.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as a, pymupdf.open() as b:
        for doc in (a, b):
            for _ in range(3):
                doc.new_page(width=300, height=360)
        page = a[0]
        page.insert_text((32, 74), "Earlier research on this subject (Exam-")
        page.insert_text((32, 88), "pleAI, 2024) is relevant.")
        for text in ("Exam-", "pleAI", "2024"):
            page.insert_link(
                dict(
                    kind=pymupdf.LINK_GOTO,
                    page=2,
                    to=pymupdf.Point(12, 43),
                    **{"from": page.search_for(text)[0]},
                )
            )
        a.save(src)
        p = b[0]
        p.insert_text((30, 48), "ExampleAI, 2023")
        p.insert_text((30, 94), "ExampleAI, 2024")
        b.save(dst)
    restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        page = doc[0]
        links = page.get_links()
        assert len(links) == 2
        assert all(link["from"].y0 > 70 and link["page"] == 2 for link in links)
        assert sorted(page.get_textbox(link["from"]).strip() for link in links) == [
            "2024",
            "ExampleAI",
        ]


def test_a_wrapped_name_and_its_linked_year_are_one_target_after_reflow(tmp_path):
    source = tmp_path / "source.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        page = doc[0]
        page.insert_text((40, 70), "This was reported earlier (Meridian")
        page.insert_text((40, 84), "& Partners, 2019b) in the study.")
        for part in ("Meridian", "& Partners, 2019b"):
            page.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "from": page.search_for(part)[0],
                    "page": 1,
                    "to": pymupdf.Point(50, 420),
                }
            )
        doc.save(source)

    for complete in (True, False):
        output = tmp_path / f"edition-{complete}.pdf"
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page()
            page = doc[0]
            # Neither component may be assigned independently to a lookalike.
            page.insert_text((40, 70), "(Meridian & Partners, 2019a)")
            page.insert_text((40, 90), "(Other & Partners, 2019b)")
            if complete:
                page.insert_text((40, 160), "(Meridian & Partners, 2019b)")
            doc[1].insert_text((40, 70), "Meridian & Partners, 2019a")
            doc.save(output)
        report = restore_source_links(source, {"monolingual": output}, first_source_page=0)
        with pymupdf.open(output) as doc:
            page = doc[0]
            assert not doc[1].get_links()
            if complete:
                (link,) = page.get_links()
                assert link["page"] == 1 and link["to"] == pymupdf.Point(50, 420)
                assert page.get_textbox(link["from"]).strip() == "Meridian & Partners, 2019b"
                assert report["monolingual"]["incomplete_pages"] == []
            else:
                assert not page.get_links()
                assert report["monolingual"]["incomplete_pages"] == [1]


def test_line_wrap_is_not_inferred_across_columns_or_inside_a_name():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((40, 70), "See Kim et")
        p.insert_text((310, 84), "al., 2023")
        p.insert_text((40, 140), "See Ki")
        p.insert_text((40, 154), "m et al., 2023")
        assert not PageSearch(p, p.rect)._matches("Kim et al.")


def test_caption_text_needs_a_distinct_identifier_color_for_a_wrapped_callout():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        blue = (0, 0, 1)
        for y, label, color in [
            (78, "表9。实验", None),
            (119, "表9。结果", blue),
            (155, "表9.3。结果", None),
        ]:
            page.insert_text((55, y), label, fontname="china-s", fontsize=11, color=color)
        page.insert_text((55, 205), "表", fontname="china-s", fontsize=11)
        page.insert_text((66, 205), "9", fontname="china-s", fontsize=11, color=blue)
        page.insert_text((72.1, 205), "。正文继续", fontname="china-s", fontsize=11)
        search = PageSearch(page, page.rect)
        assert not search.anchor(
            {"page": 0}, page.rect, "9", set(), ("as in Table ", ".", "")
        ).matches
        hit = search.anchor({"page": 0}, page.rect, "9", {255}, ("as in Table ", ".", ""))
        assert len(hit.matches) == 1
        assert next(iter(hit.matches))[0][1] > 180


def test_annotation_ending_in_a_ligature_requires_an_overprinted_character():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 50), "Rafi", color=(0, 0, 1))
        ends = page.search_for("i")[0]
        page.insert_text((ends.x0, 50), ", 2021")
        page.insert_text((32, 90), "Rafi, 2021", color=(0, 0, 1))
        search = PageSearch(page, page.rect)
        for i, word in enumerate(page.search_for("Rafi")):
            word.x1 = ends.x0 + 0.4
            assert search.source_anchor(word)[0] == ("Rafi" if i == 0 else "Raf")


def test_localized_appendix_and_wrapped_authors_respect_their_years():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, line in enumerate(
            ["见附录 B 的说明", "关于 Green", "等人（2024）的实验", "Green 等人（2023）"]
        ):
            page.insert_text((42, 80 + i * 14), line, fontname="china-s")
        search = PageSearch(page, page.rect)
        assert search.anchor({"page": 3}, page.rect, "B", set(), ("Section ", " shows", "")).matches
        result = search.anchor(
            {"page": 1}, page.rect, "Green et al.", set(), ("for ", " (2024) about", "")
        ).matches
        assert len(result) == 1 and len(next(iter(result))) == 2
        assert not search.anchor(
            {"page": 1}, page.rect, "Green et al.", set(), ("in ", " (2022)", "")
        ).matches
        page.insert_text((42, 180), "参见附录 B 的例子", fontname="china-s")
        search = PageSearch(page, page.rect)
        assert not search.anchor(
            {"page": 3}, page.rect, "B", set(), ("Section ", " shows", "")
        ).matches


def test_only_exact_visible_https_authority_and_path_can_drop_the_scheme(tmp_path):
    src, dst = tmp_path / "s.pdf", tmp_path / "t.pdf"
    uri = "https://example.org/Repo/files"
    for f in [src, dst]:
        with pymupdf.open() as doc:
            page = doc.new_page()
            if f == src:
                page.insert_text((38, 75), uri[8:])
                page.insert_link(
                    {"kind": pymupdf.LINK_URI, "uri": uri, "from": page.search_for(uri[8:])[0]}
                )
            else:
                for i, txt in enumerate(
                    [
                        "example.org/repo/files",
                        "otherexample.org/Repo/files",
                        "example.org/Repo/files/extra",
                        "example.org/Repo/",
                        "files.",
                    ]
                ):
                    page.insert_text((38, 75 + 14 * i), txt)
            doc.save(f)
    restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        links = doc[0].get_links()
        assert len(links) == 2
        assert all(link["uri"] == uri and link["from"].y0 > 104 for link in links)


def test_raised_note_symbols_and_line_initial_anchors_follow_the_ink(tmp_path):
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    for path in (source, output):
        with pymupdf.open() as doc:
            page = doc.new_page()
            for i, label in enumerate(("*", "7")):
                y = 60 + i * 80
                end = page.insert_text((40, y), "Data", fontsize=12)
                assert end > 0
                x = 40 + pymupdf.get_text_length("Data", fontsize=12)
                if path == output and label == "7":
                    x = 40
                    y += 22
                    page.insert_text((x, y - 4), label, fontsize=8, color=(0, 0, 1))
                    page.insert_text((x + 6, y), "additional detail", fontsize=12)
                    page.insert_text((40, y + 28), "Ordinary 7.", fontsize=12)
                else:
                    page.insert_text((x, y - 4), label, fontsize=8, color=(0, 0, 1))
                if path == source:
                    page.insert_link(
                        dict(
                            kind=pymupdf.LINK_GOTO,
                            page=0,
                            to=pymupdf.Point(40, 630 + i * 25),
                            **{"from": pymupdf.Rect(x - 1, y - 14, x + 7, y)},
                        )
                    )
            doc.save(path)
    report = restore_source_links(source, {"monolingual": output}, first_source_page=0)[
        "monolingual"
    ]
    assert report["internal_links_restored"] == 2
    with pymupdf.open(output) as doc:
        assert len(doc[0].get_links()) == 2
        a, b = sorted(doc[0].get_links(), key=lambda link: link["from"].y0)
        assert a["from"].y1 < 60 and b["from"].y0 > 145 and b["from"].y1 < 162


def test_pinpoint_reference_maps_only_the_cited_work_and_not_its_section():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 64), "[21, §4.2] [21, §4.4] 4.2 [2]")
        page.insert_text((32, 88), "See [18,")
        page.insert_text((32, 101), "§2.1]")
        groups = PageSearch(page, page.rect).citations
        assert list(groups.values()) == ["[21,§4.2]", "[21,§4.4]", "[2]", "[18,§2.1]"]


def test_algorithm_line_range_requires_a_printed_locator_on_both_sides():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        source, translated = doc.new_page(), doc.new_page()
        source = doc[0]
        source.insert_text((30, 54), "See lines 15-18 of the procedure.")
        translated.insert_text((30, 570), "算法第 15-18 行", fontname="china-s")
        translated.insert_text((30, 54), "15-18 model-15 18.2")
        a, b = (PageSearch(p, p.rect) for p in (source, translated))
        for label in ("15", "18"):
            rect = source.search_for(label)[0]
            entry = b.anchor({"page": 1}, rect, *a.source_anchor(rect))
            assert not entry.weak and len(entry.matches) == 1
            assert next(iter(entry.matches))[0][1] > 500


def test_compound_names_and_section_headings_retain_anchor_identity():
    from scisvc.translation.anchors import _referrer

    assert _referrer("2023", "Author- Smith (", ")") == "Author-Smith"
    assert _referrer("2023", "Ro- berts (", ")") == "Roberts"
    assert _referrer("5", "见第 ", " NLP 节") == "节"
    assert not _referrer("5", "见第 ", " 行")


def test_wrapped_locator_and_elided_noun_identify_the_reference():
    from scisvc.translation.anchors import _referrer

    assert _referrer("D.2", "available in Ap- pendix ", ".") == "附录"
    assert _referrer("7", "see Figures 4, ", ")") == "图"
    assert _referrer("7", "measurements 4, ", ")") == ""


def test_author_anchor_can_cross_a_hanging_indent_but_not_a_column():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((80, 64), "Yu and", fontsize=10)
        page.insert_text((61, 80), "Cheng, 2024", fontsize=10)
        page.insert_text((315, 93), "Elsewhere", fontsize=10)
        find = PageSearch(page, page.rect)
        assert len(find._matches("Yu and Cheng")) == 1
        assert not find._matches("2024 Elsewhere")


def test_wrapped_coauthors_include_punctuation_but_still_require_the_year(tmp_path):
    src, dst = tmp_path / "src.pdf", tmp_path / "out.pdf"
    with pymupdf.open() as a, pymupdf.open() as b:
        for doc in (a, b):
            doc.new_page(width=310, height=360)
            doc.new_page(width=310, height=360)
        source = a[0]
        source.insert_text((30, 50), "Prior work on this task (Mey-")
        source.insert_text((30, 64), "er and Zhou, 2021; Roe, 2022)")
        for name in ("(Mey-", "er and Zhou,"):
            source.insert_link(
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": 1,
                    "to": pymupdf.Point(32, 116),
                    "from": source.search_for(name)[0],
                }
            )
        a.save(src)
        b[0].insert_text((30, 50), "(Meyer and Zhou, 2020)")
        b[0].insert_text((30, 92), "(Meyer and Zhou, 2021)")
        b.save(dst)
    report = restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    assert report["monolingual"]["incomplete_pages"] == []
    with pymupdf.open(dst) as doc:
        page = doc[0]
        (jump,) = page.get_links()
        assert jump["page"] == 1 and jump["from"].y0 > 70
        assert page.get_textbox(jump["from"]).strip() == "Meyer and Zhou"


def test_table_reference_can_use_a_long_noun_or_wrap_at_the_number():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((50, 80), "查阅表格", fontname="china-s")
        p.insert_text((50, 94), "4 的结果", fontname="china-s")
        p.insert_text((50, 148), "表格 4. 标题", fontname="china-s")
        search = PageSearch(p, p.rect)
        assigned = search.anchor({"page": 0}, p.rect, "Table 4", set(), ("Consult ", " above.", ""))
        assert len(assigned.matches) == 1
        assert len(next(iter(assigned.matches))) == 2


def test_a_repeated_coauthor_can_be_identified_when_only_the_year_wraps():
    from scisvc.translation.anchors import PageSearch, assign

    with pymupdf.open() as doc:
        page = doc.new_page()
        for y, s in [
            (62, "See (Brown & Jones,"),
            (76, "2024) for details."),
            (186, "See (Brown & Jones, 2024)."),
            (260, "(Brown & Jones, 2023)."),
            (286, "(Brown &"),
            (300, "Jones, 2026)."),
        ]:
            page.insert_text((45, y), s)
        search = PageSearch(page, page.rect)
        matches = [
            search.anchor({"page": 1}, rect, "Brown", set(), ("(", " & Jones, 2024)", ""))
            for rect in page.search_for("Brown")[:2]
        ]
        assert all(len(e.matches) == 2 for e in matches)
        wrapped = search.anchor(
            {"page": 1}, page.rect, "Brown", set(), ("(", " & Jones, 2026)", "")
        )
        assert len(wrapped.matches) == 1 and next(iter(wrapped.matches))[0][1] > 270
        assigned = assign(matches, page.rect, page.rect)
        assert len(assigned) == 2 and assigned[0][0][1] < 100 < assigned[1][0][1]


def test_standalone_accent_and_its_letter_can_rejoin_a_wrapped_author():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 75), "Earlier work (D´")
        page.insert_text((45, 88), "iaz et al., 2025).")
        search = PageSearch(page, page.rect)
        hit = search.anchor(
            {"page": 1}, page.rect, "D \u0301iaz et al.", set(), ("(", ", 2025)", "")
        )
        assert len(hit.matches) == 1 and len(next(iter(hit.matches))) == 2
        assert not search.anchor(
            {"page": 1}, page.rect, "D \u0301iaz et al.", set(), ("(", ", 2024)", "")
        ).matches


def test_a_wrapped_web_address_can_be_followed_by_chinese_after_its_matching_fence():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((30, 80), "见链接（", fontname="china-s")
        page.insert_text((76, 80), "https://example.org/data/")
        page.insert_text((30, 94), "run")
        page.insert_text((48, 94), "）中的实验。", fontname="china-s")
        search = PageSearch(page, page.rect)
        assert search.url_boxes("https://example.org/data/run")
        assert not search.url_boxes("https://example.org/data/ru")


def test_adjacent_years_share_only_their_own_authors_and_complete_year_sequence():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((30, 60), "(Lewis et al., 2021,2023)")
        page.insert_text((30, 120), "(Lee et al., 2021,2023)")
        page.insert_text((30, 150), "The result is 2021,2023.")
        search = PageSearch(page, page.rect)
        rect = page.search_for("2021")[0]
        label, _, ctx = search.source_anchor(rect)
        assert ctx[2]
        anchor = search.anchor({"page": 3}, rect, label, set(), ctx)
        assert len(anchor.matches) == 1
        assert next(iter(anchor.matches))[0][1] < 90


def test_changed_page_of_a_reference_needs_one_new_occurrence_at_the_seam(tmp_path):
    for label, number in (("Table", "7"), ("Rossi et al.,", "2024")):
        for case in ("moved", "duplicate", "already present", "middle", "different", "both edges"):
            src = tmp_path / "s.pdf"
            out = tmp_path / "t.pdf"
            with pymupdf.open() as s, pymupdf.open() as t:
                for _ in range(3):
                    s.new_page(width=350, height=450)
                    t.new_page(width=350, height=450)
                original = f"See {label} {number} for details."
                if case == "already present":
                    s[0].insert_text((40, 400), original)
                p = s[1]
                p.insert_text((40, 90), original)
                p.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "page": 2,
                        "to": pymupdf.Point(20, 42),
                        "from": p.search_for(number)[0],
                    }
                )
                target = t[0]
                target.insert_text(
                    (42, 215 if case == "middle" else 393),
                    f"Figure {number} is different." if case == "different" else original,
                )
                if case == "duplicate":
                    target.insert_text((42, 410), original)
                if case == "both edges":
                    t[2].insert_text((42, 46), original)
                s.save(src)
                t.save(out)
            report = restore_source_links(src, {"monolingual": out}, first_source_page=0)[
                "monolingual"
            ]
            with pymupdf.open(out) as t:
                if case == "moved":
                    [link] = t[0].get_links()
                    assert link["page"] == 2 and t[0].get_textbox(link["from"]).strip() == number
                    assert report["incomplete_pages"] == []
                else:
                    assert not any(p.get_links() for p in t)
                    assert report["incomplete_pages"] == [2]


def test_equation_callout_after_a_variable_is_distinct_from_the_equation_label(tmp_path):
    src, dst = tmp_path / "s.pdf", tmp_path / "t.pdf"
    with pymupdf.open() as a, pymupdf.open() as b:
        a.new_page(width=500, height=620)
        b.new_page(width=500, height=620)
        p = a[0]
        p.insert_text((343, 80), "input matrix X (8a)")
        p.insert_link(
            {
                "kind": pymupdf.LINK_GOTO,
                "page": 0,
                "to": pymupdf.Point(12, 20),
                "from": p.search_for("8a")[0],
            }
        )
        p = b[0]
        p.insert_text((410, 80), "(8a)")
        p.insert_text((50, 142), "Y (8a)")
        p.insert_text((50, 410), "X (8a)")
        a.save(src)
        b.save(dst)
    restore_source_links(src, {"monolingual": dst}, first_source_page=0)
    with pymupdf.open(dst) as doc:
        [link] = doc[0].get_links()
        assert link["from"].y0 > 365


def test_equivalent_anchors_leave_the_constrained_one_its_only_nearby_match():
    from scisvc.translation.anchors import Anchor, assign

    page = pymupdf.Rect(0, 0, 600, 800)
    nearby = ((360.0, 630.0, 368.0, 641.0),)
    far = ((560.0, 645.0, 568.0, 656.0),)
    anchors = [
        Anchor({"page": 1}, pymupdf.Rect(100, 638, 108, 649), {nearby, far}, True, 1),
        Anchor({"page": 1}, pymupdf.Rect(355, 648, 363, 659), {nearby, far}, True, 1),
    ]
    assert assign(anchors, page, page) == {0: nearby, 1: far}
    assert assign(anchors[:1], page, page) == {0: nearby}


def test_reordered_operand_requires_unique_same_ink_parentheses_in_one_clause():
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as source:
        blue = (0, 0, 1)
        original = source.new_page()
        original.insert_text((30, 60), "input matrix X (8c)", color=blue)
        rect = original.search_for("8c")[0]
        evidence = PageSearch(original, original.rect).source_anchor(rect)

        def locate(line, colored=True, second=False):
            with pymupdf.open() as t:
                page = t.new_page()
                page.insert_text((220, 24), "(8c)")

                def callout(y, label):
                    before, _, after = label.partition("8c")
                    u = 30 + pymupdf.get_text_length(before)
                    page.insert_text((30, y), before)
                    page.insert_text((u, y), "8c", color=blue if colored else (0, 0, 0))
                    if after:
                        page.insert_text((u + pymupdf.get_text_length("8c"), y), after)

                callout(65, line)
                if second:
                    callout(100, "Use Y to transform Z (8c)")
                return PageSearch(page, page.rect).anchor({"page": 0}, rect, *evidence)

        callout = "Use X to transform Z (8c)"
        a = locate(callout)
        assert a.weak and len(a.matches) == 1
        assert next(iter(a.matches))[0][1] > 46
        assert not locate(callout, False).matches
        assert not locate(callout, second=True).matches
        assert not locate("With X, apply Z (8c)").matches
        assert not locate("Use X to transform Z 8c").matches


def test_equation_list_and_standalone_callout_receive_distinct_links():
    from scisvc.translation.anchors import PageSearch, assign

    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        source, translated = doc[0], doc[1]
        for i, line in enumerate(["By Equation 5,", "Combine equations 4 and 5."]):
            source.insert_text((32, 90 + i * 62), line, color=(0, 0, 1))
        for i, line in enumerate(["参见表5。", "联合方程4 和 5。", "式5给出", "(5)"]):
            translated.insert_text((32, 90 + i * 62), line, color=(0, 0, 1), fontname="china-s")
        a, b = PageSearch(source, source.rect), PageSearch(translated, translated.rect)
        entries = [b.anchor({"page": 0}, r, *a.source_anchor(r)) for r in source.search_for("5")]
        jumps = assign(entries, source.rect, translated.rect)
        assert set(jumps) == {0, 1}
        assert sorted(round(pymupdf.Rect(t[0]).y1) for t in jumps.values()) == [
            round(r.y1) for r in translated.search_for("5")[1:3]
        ]


def test_series_handles_wrapped_numbers_but_never_changes_owner():
    from scisvc.translation.anchors import _referrer

    for prefix in (
        "Eqs. (1), (3) and (",
        "Equation 1 or ",
        "方程 1 与",
        "公式(1)、(3)和(",
        "式 1 或",
    ):
        assert _referrer("5", prefix, ")") == "方程"
    assert _referrer("B", "见附录 A 和 ", "") == "附录"
    assert _referrer("2", "Equations 3 and 4, Table ", ".") == "表"
    assert _referrer("3", "第 1 组和第 2 组在 ", " 个数据集上表现良好") == ""
    assert _referrer("5", "方程 3。后续有 ", " 个") == ""


def test_localized_coauthors_keep_the_detached_mark_and_year_across_different_wraps():
    from scisvc.links import _wrapped_author
    from scisvc.translation.anchors import PageSearch

    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        page = doc[0]
        page.insert_text((120, 60), "Earlier work (D´iaz and Me-")
        page.insert_text((120, 73), "yer, 2023)")
        target = {"page": 1, "to": pymupdf.Point(0, 0)}
        a = (page.search_for("(D´iaz and Me-")[0], target)
        b = (page.search_for("yer,")[0], target)
        out = doc[1]
        for y, accent, year in [(50, "´", 2022), (100, "", 2023), (150, "´", 2023)]:
            out.insert_text((100, y), "(D" + accent)
            out.insert_text((100, y + 13), "iaz")
            out.insert_text((115, y + 13), "和", fontname="china-s")
            out.insert_text((128, y + 13), f"Meyer, {year})")
        printed, search = PageSearch(page, page.rect), PageSearch(out, out.rect)
        answer = _wrapped_author(a, b, printed, search)
        assert answer is not None
        (boxes,) = answer.matches
        assert len(boxes) == 2 and boxes[0][1] > 120
        assert _wrapped_author(a, (b[0], {**target, "page": 0}), printed, search) is None


def test_clipped_internal_links_require_unchanged_print_inside_the_click_area(tmp_path):
    """A narrow publisher rectangle can miss the centres of both adjacent glyphs."""
    source = tmp_path / "original.pdf"
    outputs = {mode: tmp_path / f"{mode}.pdf" for mode in ("monolingual", "bilingual")}
    width = 282
    landing = pymupdf.Point(36, 196)
    areas = []
    for mode, path in {"source": source, **outputs}.items():
        spread = mode == "bilingual"
        with pymupdf.open() as doc:
            page = doc.new_page(width=width * (2 if spread else 1), height=218)
            for row in range(6):
                y = 28 + 29 * row
                original = mode == "source"
                if row != 5:
                    # In the translation, keep only row zero intact. Row one
                    # has new context, two moved, three changed ink. Four
                    # is an external label, not a visible address.
                    page.insert_text(
                        (35 + width * spread + (row == 2 and not original), y),
                        "Beta*" if row == 1 and not original else "Data*",
                        fontname="cour",
                        fontsize=12,
                        color=(0, 0, 0.25 if row == 3 and not original else 0.5),
                    )
                if not original:
                    continue
                x = 35 + 4 * 12 * 0.6
                box = pymupdf.Rect(x - 2, y - 10, x + 2, y + 2)
                areas.append(box)
                action = (
                    {"kind": pymupdf.LINK_URI, "uri": "https://example.org/paper"}
                    if row == 4
                    else {"kind": pymupdf.LINK_GOTO, "page": 0, "to": landing}
                )
                page.insert_link({**action, "from": box})
            doc.save(path)
    report = restore_source_links(source, outputs, first_source_page=0)
    for mode, file in outputs.items():
        with pymupdf.open(file) as pdf:
            dx = width if mode == "bilingual" else 0
            links = [link for link in pdf[0].get_links() if link["from"].x0 >= dx]
            (jump,) = links
            assert jump["page"] == 0
            assert abs(jump["to"] - landing - pymupdf.Point(dx, 0)) < 0.01
            assert abs(jump["from"] - areas[0] - (dx, 0, dx, 0)) < 0.01
    assert report["monolingual"]["internal_links_not_restored"] == 4
    assert report["monolingual"]["unmatched_links"] == 1


def test_internal_jump_comparison_survives_pdf_coordinate_round_trip():
    from scisvc.translation.anchors import same_link

    # Named destinations pass through a single-precision page transform.
    # A stored direct link can lie on the other side of a rounding boundary.
    stored = {"page": 2, "to": pymupdf.Point(62.5, 145.065)}
    transformed = pymupdf.Point(62.5, 145.065) * pymupdf.Matrix(1, 1)
    assert same_link(stored, {"page": 2, "to": transformed})
    assert not same_link(stored, {"page": 3, "to": transformed})
    assert not same_link(stored, {"page": 2, "to": pymupdf.Point(62.504, 145.065)})
