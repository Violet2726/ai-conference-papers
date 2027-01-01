"""Evaluate visible translations against source geometry, identifiers and tracked units."""

from __future__ import annotations

import re
import time
from collections import Counter
from pathlib import Path

from scisvc.classification.figures import is_sentence_shaped_row
from scisvc.inspection.annotations import _has_retained_english_annotation
from scisvc.inspection.completeness import DocumentCoverage
from scisvc.inspection.english import _unchanged_english_run
from scisvc.inspection.fidelity import (
    identifier_fidelity_records,
    math_delimiter_pages,
    script_delimiters,
)
from scisvc.inspection.pages import OutputPages, SourcePages, invalid
from scisvc.inspection.tracking import inspect_translation_tracking
from scisvc.quality.report import alignment_record_needs_review


def _translation_coverage_status(
    parse_only: bool,
    possible_untranslated_pages: bool,
) -> str:
    # Content completeness only. Alignment-unverified is a checker limit,
    # reported separately in quality_review; it must not make a complete
    # translation read as partial coverage.
    if parse_only:
        return "not_run"
    return "partial" if possible_untranslated_pages else "passed"


def _kept_labels(source, number, output, dx, indices=None):
    """Match each fixed text block once at its original physical position."""
    matched = set()
    used = set()
    for i in source.fixed_blocks.get(number, ()) if indices is None else indices:
        text, x, y, r, b = source.geometry[number - 1][i]
        for j, (s, u, v, w, t) in enumerate(output):
            if (
                j not in used
                and s.strip() == text.strip()
                and max(abs(u + dx - x), abs(v - y), abs(w + dx - r), abs(t - b)) < 0.5
            ):
                used.add(j)
                matched.add(i)
                break
    return matched


def _verified_artwork(source, outputs, regions):
    """A small embedded panel can contain complete sentences.

    Require the original text and position for every text block in
    each requested rendering. A neighbouring caption or an unpaired
    example stays in the unchanged-prose check.
    """
    verified = set()
    for index, boxes in regions.items():
        if not 0 <= index < len(source.geometry):
            continue
        for left, top, right, bottom in boxes:
            cells = {
                i
                for i, (s, x, y, r, b) in enumerate(source.geometry[index])
                if s.strip() and left <= x and r <= right and top <= y and b <= bottom
            }
            if not cells:
                continue
            for kind, output in outputs.items():
                dx = -output.widths[index] / 2 if kind == "bilingual" else 0
                if _kept_labels(source, index + 1, output.geometry[index], dx, cells) != cells:
                    break
            else:
                verified.add(index + 1)
                for output in outputs.values():
                    output.retained_overlays.setdefault(index + 1, set()).update(cells)
    return verified


def _scan_alignment(
    source: SourcePages,
    outputs: dict[str, OutputPages],
    tracking_retained_texts: dict[int, list[tuple[str, ...]]],
    vocabulary=None,
    literals: dict[int, list[str]] | None = None,
    coverage: DocumentCoverage | None = None,
) -> tuple[list[int], list[dict], list[int]]:
    source_geometry_blocks_by_page = source.geometry
    if vocabulary:
        source_geometry_blocks_by_page = [
            [(vocabulary.restore_names(text), *rect) for text, *rect in blocks]
            for blocks in source.geometry
        ]
    reference_blocks_by_page = source.references
    final_text_blocks = {k: v.blocks for k, v in outputs.items()}
    final_geometry_blocks = {k: v.geometry for k, v in outputs.items()}
    bilingual_page_widths = outputs["bilingual"].widths if "bilingual" in outputs else []
    source_text_blocks_by_page = source.blocks
    untranslated_pages: set[int] = set()
    changed_listings: set[int] = set()
    alignment_unverified_records = []
    for kind, output_pages in final_text_blocks.items():
        for local_index, output_blocks in enumerate(output_pages):
            geometry_pages = final_geometry_blocks[kind]
            output_geometry_blocks = (
                geometry_pages[local_index] if geometry_pages else output_blocks
            )
            output_x_offset = (
                -bilingual_page_widths[local_index] / 2 if kind == "bilingual" else 0.0
            )
            alignment_status = {}
            retained = list(tracking_retained_texts.get(local_index + 1, ()))
            if listings := source.listings.get(local_index + 1):
                # The bilingual text is already restricted to the translated half.
                # A listing is accounted for only if its complete token sequence
                # survived, including duplicates. Never exempt neighbouring prose.
                content = " ".join(outputs[kind].texts[local_index].split())
                for lines in listings:
                    expected = " ".join(" ".join(lines).split())
                    if expected in content:
                        retained.extend((line,) for line in lines)
                        content = content.replace(expected, " ", 1)
                    else:
                        changed_listings.add(local_index + 1)

            number = local_index + 1
            # Inline specimens need their source style. Script names require
            # physical evidence of the same attachment in both documents.
            verbatim = Counter((literals or {}).get(number, ()))
            if names := source.script_names.get(number):
                matched = names & outputs[kind].script_names.get(number, Counter())
                verbatim.update(
                    {name: n for name, n in matched.items() if len(name) >= 3 and name.isalpha()}
                )
            retained_blocks = reference_blocks_by_page[local_index] | outputs[
                kind
            ].retained_overlays.get(number, set())
            if geometry_pages:
                retained_blocks |= _kept_labels(
                    source, number, geometry_pages[local_index], output_x_offset
                )
            unchanged_words, *_ = _unchanged_english_run(
                source_geometry_blocks_by_page[local_index],
                output_geometry_blocks,
                retained_texts=retained,
                verbatim=verbatim,
                reference_blocks=retained_blocks,
                output_x_offset=output_x_offset,
                alignment_status=alignment_status,
                translations=coverage.rows.get(number, ()) if coverage else (),
            )
            if alignment_status.get("alignment_unverified"):
                # Magnitude travels with the record so the review
                # contract can grade a heading fragment below a page
                # whose correspondence is broadly unproven. Counts and
                # character shares are structural evidence, independent
                # of the classification that routed translation; the
                # record still carries no paper text.
                def block_texts(blocks):
                    return [
                        block[0] if isinstance(block, tuple) else str(block) for block in blocks
                    ]

                source_texts = block_texts(source_geometry_blocks_by_page[local_index])
                output_texts = block_texts(output_geometry_blocks)
                source_indices = alignment_status.get("unverified_source_block_indices", [])
                output_indices = alignment_status.get("unverified_output_block_indices", [])

                def magnitude(texts, indices):
                    page_characters = sum(len(text.strip()) for text in texts)
                    unverified_characters = sum(
                        len(texts[index].strip()) for index in indices if index < len(texts)
                    )
                    share = unverified_characters / page_characters if page_characters else 0.0
                    return unverified_characters, page_characters, round(share, 4)

                source_chars, source_page_chars, source_share = magnitude(
                    source_texts, source_indices
                )
                output_chars, output_page_chars, output_share = magnitude(
                    output_texts, output_indices
                )
                record = {
                    "pdf_output": kind,
                    "output_page": local_index + 1,
                    "source_page": local_index + 1,
                    "geometry_anchor_count": alignment_status.get("geometry_anchor_count", 0),
                    "unverified_source_block_indices": source_indices,
                    "unverified_output_block_indices": output_indices,
                    "candidate_scan_truncated": alignment_status.get(
                        "candidate_scan_truncated", False
                    ),
                    "unverified_source_characters": source_chars,
                    "source_page_characters": source_page_chars,
                    "unverified_source_char_share": source_share,
                    "largest_unverified_source_block_words": max(
                        (
                            len(re.findall(r"[A-Za-z]+", source_texts[index]))
                            for index in source_indices
                            if index < len(source_texts)
                        ),
                        default=0,
                    ),
                    "unverified_output_characters": output_chars,
                    "output_page_characters": output_page_chars,
                    "unverified_output_char_share": output_share,
                }
                alignment_unverified_records.append(record)
            if unchanged_words:
                untranslated_pages.add(local_index + 1)

    for local_index, source_blocks in enumerate(source_text_blocks_by_page):
        if any(
            _has_retained_english_annotation(
                [
                    text
                    for i, text in enumerate(source_blocks)
                    if i not in output.retained_overlays.get(local_index + 1, ())
                ],
                output.blocks[local_index],
            )
            for output in outputs.values()
        ):
            untranslated_pages.add(local_index + 1)
    return sorted(untranslated_pages), alignment_unverified_records, sorted(changed_listings)


def evaluate_coverage(
    source: SourcePages,
    outputs: dict[str, OutputPages],
    translator,
    work_dir: Path,
    bibliography_initial_inside: bool,
    incomplete_link_pages: list[int],
    progress: dict,
) -> dict:
    parse_only = translator is None
    page_count = len(source.texts)
    flags = set()
    retained: dict[int, list[tuple[str, ...]]] = {}
    literals: dict[int, list[str]] = {}
    tracking: dict = {}
    residual = []
    alignments = []
    ids = []
    delimiters = []
    listings = []
    verified_artwork = set()
    if translator is not None:
        progress["stage"] = "tracking_inspection"
        started = time.perf_counter()
        final_text = {kind: pages.texts for kind, pages in outputs.items()}
        coverage = DocumentCoverage()
        adherence = translator.terminology.adherence(coverage.terminology_rows)
        tracking, tracking_flags, error = inspect_translation_tracking(
            work_dir,
            required=True,
            coverage=coverage,
            expected_pages=page_count,
            final_translation_pages=final_text,
            document_labels=translator.document_labels,
            keyword_rows=translator.keyword_rows,
            source_pages=source.texts,
            retained_texts=retained,
            literal_texts=literals,
            bibliography_initial_inside=bibliography_initial_inside,
            bibliography_provenance=translator.document_bibliography_rows,
            figure_provenance=translator.figure_rows,
            document_vocabulary=translator.document_vocabulary,
        )
        tracking["tracking_validation_seconds"] = round(time.perf_counter() - started, 3)
        tracking["glossary_adherence"] = adherence
        tracking["glossary_status"] = translator.terminology.status
        if error:
            raise invalid(error)
        flags.update(tracking_flags)
        if translator.figure_rows:
            verified_artwork = _verified_artwork(
                source, outputs, translator.figure_rows.fixed_artwork
            )
            for number, lines in translator.figure_rows.retained_lines_by_page().items():
                if 0 <= number < page_count:
                    retained.setdefault(number + 1, []).extend(
                        (line,) for line in lines if not is_sentence_shaped_row(line)
                    )
        progress["stage"] = "final_validation"
        visible, alignments, listings = _scan_alignment(
            source, outputs, retained, translator.document_vocabulary, literals, coverage
        )
        residual = sorted(set(visible).union(tracking["uncertain_pages"]))
        ids = identifier_fidelity_records(source.texts, final_text)
        delimiters = sorted(
            set(math_delimiter_pages(source.texts, final_text))
            | {
                number
                for number, names in source.script_names.items()
                if any(
                    script_delimiters(names, doc.script_names.get(number, Counter()))
                    for doc in outputs.values()
                )
            }
        )
    overlays = [
        i
        for i, blocks in source.overlays.items()
        if blocks
        and all(
            set(blocks) <= output.retained_overlays.get(i, set()) for output in outputs.values()
        )
    ]
    unsearchable = sorted({i for doc in outputs.values() for i in doc.unsearchable})
    collisions = sorted({i for doc in outputs.values() for i in doc.collisions})
    accents = sorted({i for doc in outputs.values() for i in doc.unverified_accents})
    missing_symbols = sorted({i for doc in outputs.values() for i in doc.missing_symbols})
    identifier_pages = set(tracking.get("identifier_fidelity_pages", ()))
    identifier_pages.update(row["output_page"] for row in ids)
    for present, flag in (
        (incomplete_link_pages, "pdf_links_not_fully_preserved"),
        (residual or tracking.get("unlocated_warning"), "possible_untranslated_pages"),
        (identifier_pages, "identifier_fidelity"),
        (
            any(alignment_record_needs_review(r) for r in alignments),
            "alignment_unverified",
        ),
        (unsearchable, "pdf_text_not_fully_searchable"),
        (collisions, "pdf_rule_collision"),
        (accents, "pdf_variable_accents"),
        (missing_symbols, "pdf_math_symbols"),
        (delimiters, "pdf_math_delimiters"),
        (listings, "pdf_listing_fidelity"),
    ):
        if present:
            flags.add(flag)
    dual = outputs.get("bilingual")
    return {
        **tracking,
        "source_text_characters": sum(map(len, source.texts)),
        "mono_text_characters": sum(map(len, outputs["monolingual"].texts))
        if "monolingual" in outputs
        else 0,
        "possible_untranslated_pages": residual,
        "identifier_fidelity_pages": sorted(identifier_pages),
        "final_pdf_alignment_unverified": alignments,
        "page_mapping": [{"output_page": i, "source_page": i} for i in range(1, page_count + 1)],
        "bilingual_original_region_token_coverage": dual.original_coverage if dual else [],
        "bilingual_page_width_ratio": dual.width_ratios if dual else [],
        "embedded_cjk_fonts": {k: d.embedded_fonts for k, d in outputs.items() if d.embedded_fonts},
        "searchable_text_pages": {k: d.searchable for k, d in outputs.items()},
        "pdf_unsearchable_pages": unsearchable,
        "pdf_rule_collision_pages": collisions,
        "pdf_variable_accent_pages": accents,
        "pdf_math_symbol_pages": missing_symbols,
        "pdf_math_delimiter_pages": delimiters,
        "pdf_listing_pages": listings,
        "pdf_template_pages": sorted(source.templates.difference(listings)) if translator else [],
        "pdf_figure_overlay_pages": sorted(set(overlays) | verified_artwork),
        "incomplete_link_pages": incomplete_link_pages,
        "quality_flags": sorted(flags),
        "output_pages": page_count,
        "translation_coverage_status": _translation_coverage_status(
            parse_only, bool(residual or tracking.get("unlocated_warning"))
        ),
    }
