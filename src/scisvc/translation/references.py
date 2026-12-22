"""Attribute retained reference text using both document and batch evidence."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scisvc.classification.bibliography import bibliography_region
from scisvc.classification.decision import classify_row
from scisvc.classification.provenance import bibliography_row_key
from scisvc.classification.rows import layout_label
from scisvc.classification.surface import KEYWORD_LIST_LABEL, TITLE_LABELS, plain_text

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator


def retained_by_selection(session: BoundedOpenAITranslator, label: str) -> bool:
    # Headings and captions are prose wherever they sit; every
    # other row of a bibliography-only selection is a reference
    # row. Mirrors bibliography_region membership.
    return (
        session.bibliography_only_selection
        and label not in TITLE_LABELS
        and not label.endswith("_caption")
    )


def is_reference_row(session: BoundedOpenAITranslator, source: str, label: str) -> bool:
    if (source, label) in getattr(session, "_retained_reference_fragments", ()):
        # The registry is context-free: a slice retained inside a
        # proven reference batch must not retain the same text
        # elsewhere when classification requires it translated.
        # A reference line's "Model" slice registered this way
        # retained the body table header "Model" (same label),
        # which echoed untranslated and failed coverage on a
        # real paper. Mid-word slices classify as not requiring
        # translation and keep their retry protection.
        return not classify_row(source, label).should_translate
    if (
        not session.document_bibliography_rows
        or label == KEYWORD_LIST_LABEL
        or label in TITLE_LABELS
        or label.endswith("_caption")
    ):
        return False
    key = bibliography_row_key(source)
    if session.document_bibliography_rows.proves_reference_row(source):
        return True
    # Mid-word slices of a reference line arrive as
    # fallback_line rows too short for the span proof; the
    # fragment proof (in the region, nowhere outside it) is
    # scoped to that label so ordinary short body rows keep
    # failing open to translation. A row classification
    # requires translated is retained on this direct proof
    # only when its shape is a slice of a larger line -- it
    # starts lowercase mid-sentence ("lossy compression
    # rates of", "aron van", "flow-based") or carries the
    # internal punctuation of a cut author list ("Ke, Sur").
    # Those slices reached the model and rendered
    # half-translated inside retained entries on a real
    # paper. A standalone residual word ("Model") has
    # neither shape: occurring only inside references in the
    # extracted text, it can still be a body table header
    # the extraction missed, and retaining it failed
    # coverage. Neighbour proofs (registry, batch voting)
    # keep the stricter guard; this is direct evidence about
    # the row itsession. The exact-line and span proofs above
    # are whole-line evidence and keep retaining reference
    # prose. A long fragment needs no slice shape: at 16+
    # alphanumeric characters occurring only inside the
    # region ("Going deeper with convolu", cut mid-word at
    # a column edge on a real CVPR paper) it cannot be a
    # generic body label extraction missed, and sending it
    # rendered a half-translated title inside the entry.
    if label != "fallback_line" or not (
        session.document_bibliography_rows.proves_reference_fragment(key)
    ):
        return False
    if not classify_row(source, label).should_translate:
        return True
    if len(key) >= 16:
        return True
    plain = plain_text(source)
    first_letter = next((character for character in plain if character.isalpha()), "")
    return len(key) >= 5 and (first_letter.islower() or "," in plain or ";" in plain)


def reference_ids(session: BoundedOpenAITranslator, source_rows: list[dict]) -> set[int]:
    # Bibliography membership is document structure, and a
    # batch's rows arrive in reading order (the title
    # fragment logic above relies on the same adjacency):
    # rows after a References heading inside this batch are
    # reference rows and are retained, not sent to the
    # model as required prose. Cross-batch region state is
    # deliberately not kept -- batches run concurrently and
    # out of order, so a remembered flag would preserve
    # appendix rows by race; the coverage gate derives the
    # full region from the ordered tracking record, and a
    # selection lying entirely inside the bibliography
    # carries initial_inside from the worker instead.
    batch_region = bibliography_region(
        [(row["input"], layout_label(row)) for row in source_rows],
        initial_inside=session.bibliography_only_selection,
    )
    region_row_ids = {
        row["id"] for row, member in zip(source_rows, batch_region, strict=True) if member
    }
    # Fallback fragments of one reference line arrive as a
    # small batch of adjacent mid-word slices. Some slices
    # ("rev", "rea") also occur in the body, so the
    # fragment proof vetoes them one by one, yet their
    # neighbours in the same batch prove the batch is a
    # reference line: batches are reading-order slices of
    # one paragraph, so one proven reference row retains
    # the batch's fallback fragments unless a row proves
    # the batch is body content instead. Translating the
    # unproven slices alone is what interleaved Chinese
    # characters inside retained English entries.
    batch_proves_reference = bool(region_row_ids) or any(
        is_reference_row(session, row["input"], layout_label(row)) for row in source_rows
    )
    batch_proves_body = any(
        session.document_bibliography_rows.proves_body_row(bibliography_row_key(row["input"]))
        for row in source_rows
    )
    if not batch_proves_reference and not batch_proves_body:
        # A batch of nothing but short slices, none
        # requiring translation and every slice occurring in
        # the bibliography region, is a reference line even
        # when each slice also occurs inside body words
        # ("vances"/"eura"/"ormat" out of a venue name, each
        # vetoed alone and no neighbour long enough to prove
        # the batch). Translating those slices interleaved
        # Han fragments inside the retained English entry.
        # Some slices of the same line carry a plain label
        # (". I", "l I" between the fallback slices), so the
        # label does not decide; the slice shape does --
        # lowercase or punctuation first, or too short to
        # be a word. A body table batch carries its caption
        # or a row requiring translation, and its headers
        # are standalone Titlecase words, so it never reads
        # this way.
        fragment_keys = [bibliography_row_key(row["input"]) for row in source_rows]

        def _is_line_slice(row, key) -> bool:
            label = layout_label(row)
            if (
                label in TITLE_LABELS
                or label.endswith("_caption")
                or label == KEYWORD_LIST_LABEL
                or len(key) >= 12
                or classify_row(row["input"], label).should_translate
                or not (len(key) < 3 or session.document_bibliography_rows.occurs_in_region(key))
            ):
                return False
            plain = plain_text(row["input"])
            first_letter = next((c for c in plain if c.isalpha()), "")
            return (
                len(key) < 3 or first_letter.islower() or (bool(plain) and not plain[0].isalnum())
            )

        batch_proves_reference = (
            bool(source_rows)
            and all(
                _is_line_slice(row, key)
                for row, key in zip(source_rows, fragment_keys, strict=True)
            )
            and any(len(key) >= 3 for key in fragment_keys)
        )
    reference_fragment_ids: set[int] = set()
    if batch_proves_reference and not batch_proves_body:
        for row in source_rows:
            label = layout_label(row)
            # Some slices of the same line carry a plain
            # label instead ("Ni L", "Eli"); a short row in
            # a proven reference batch is a slice of that
            # line, while headings and captions are prose
            # wherever they sit. A row classification
            # requires translated is never retained on a
            # neighbour's proof alone: one proven neighbour
            # in a body table batch retained its "Model"
            # header and failed coverage, and the neighbour
            # proof cannot tell that batch from a reference
            # line.
            if not classify_row(row["input"], label).should_translate and (
                label == "fallback_line"
                or (
                    label not in TITLE_LABELS
                    and not label.endswith("_caption")
                    and label != KEYWORD_LIST_LABEL
                    and len(bibliography_row_key(row["input"])) < 12
                )
            ):
                reference_fragment_ids.add(row["id"])
                if len(session._retained_reference_fragments) < 20000:
                    session._retained_reference_fragments.add((row["input"], label))

    return region_row_ids | reference_fragment_ids
