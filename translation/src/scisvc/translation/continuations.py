"""Rejoin and redistribute title and continuation translations across layout fragments."""

import re
import unicodedata
from collections import Counter
from itertools import accumulate
from math import ceil

from scisvc.classification.decision import classify_row
from scisvc.classification.rows import layout_label
from scisvc.classification.surface import (
    hyphenated_seam,
    join_continuation_slices,
    plain_text,
)
from scisvc.errors import ServiceError
from scisvc.literals import _visible_stream, literal_source_values
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.text_shape import (
    AUTHOR_YEAR_CITATION,
    CITATION_YEAR,
    ENGINE_PLACEHOLDER_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    abbreviation_end,
)
from scisvc.vocabulary import FUNCTION_WORDS, REFERENCE_NAMES


def _split_title_translation(
    translated: str,
    ids: list[int],
    source_rows_by_id: dict[int, dict],
    marker_maps: dict[int, dict[str, str]],
    term_interiors: frozenset[int],
) -> list[str]:
    if len(ids) == 1:
        return [translated]
    weights = [
        max(1, len(MARKER_PATTERN.sub("", source_rows_by_id[row_id]["input"]))) for row_id in ids
    ]
    total_weight = sum(weights)
    spans = {match.group(): match.span() for match in MARKER_PATTERN.finditer(translated)}
    cuts: list[int] = []
    previous = 0
    cumulative_weight = 0
    for index, weight in enumerate(weights[:-1]):
        cumulative_weight += weight
        left_markers = [marker for row_id in ids[: index + 1] for marker in marker_maps[row_id]]
        right_markers = [marker for row_id in ids[index + 1 :] for marker in marker_maps[row_id]]
        if any(marker not in spans for marker in left_markers + right_markers):
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH", "The title translator lost a protected marker.", 422
            )
        lower = max([previous + 1] + [spans[marker][1] for marker in left_markers])
        upper = min(
            [len(translated) - (len(ids) - index - 1)]
            + [spans[marker][0] for marker in right_markers]
        )
        if lower > upper:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The title translator moved a protected marker between visual fragments.",
                422,
            )
        target = ceil(len(translated) * cumulative_weight / total_weight)
        cut = _weighted_cut(
            translated, target, lower, upper, list(spans.values()), term_interiors=term_interiors
        )
        if cut is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", "The translated title cannot be split across its layout."
            )
        cuts.append(cut)
        previous = cut
    return [
        translated[start:end]
        for start, end in zip([0, *cuts], [*cuts, len(translated)], strict=True)
    ]


def _visible_widths(text: str) -> list[float]:
    """Approximate line use in ems; a Latin citation takes less space than Chinese prose."""
    advances = [1.0 if unicodedata.east_asian_width(c) in {"W", "F"} else 0.5 for c in text]
    for tag in RICH_TAG_PATTERN.finditer(text):
        advances[tag.start() : tag.end()] = [0.0] * len(tag[0])
    return list(accumulate(advances, initial=0.0))


def _weighted_cut(
    translated: str,
    target: int,
    lower: int,
    upper: int,
    atomic_spans: list[tuple[int, int]],
    widths: list[float] | None = None,
    term_interiors: frozenset[int] = frozenset(),
    *,
    prefer_clause: bool = False,
) -> int | None:
    """Choose a cut near the rendered target outside words, values and paired tags."""
    spans = iter(sorted(atomic_spans))
    start, stop = next(spans, (len(translated), 0))
    blocked_until = 0
    best = None
    best_distance = float("inf")
    for boundary in range(max(lower, 1), min(upper, len(translated) - 1) + 1):
        while start < boundary:
            blocked_until = max(blocked_until, stop)
            start, stop = next(spans, (len(translated), 0))
        if boundary < blocked_until:
            continue
        left, right = translated[boundary - 1], translated[boundary]
        if left.isascii() and right.isascii() and not left.isspace() and not right.isspace():
            if left.isalnum() and right.isalnum() or left.isdigit() or right.isdigit():
                continue
        offset = widths[boundary] if widths else boundary
        # At a closing style boundary the adjacent space only separates runs.
        # Moving the cut past the first Han glyph would split the following word.
        space = left.isspace() or right.isspace()
        penalty = 4 if space and left != ">" and right != "<" else 0
        # Moving a few glyphs is preferable to breaking a term across
        # rows. A mandatory formula boundary still takes precedence.
        # Prefer a nearby clause boundary. Binding a closing mark to its
        # content is more important than keeping the exact page proportion.
        if left in "（【《「『“‘([" or right in "，。！？：；、）】》」』”’.,:;!?)]":
            penalty += 6
        elif left in "，。！？：；、":
            # A short lead-in after a full stop belongs with its clause.
            if left != "，" or not re.search(
                r"[。！？][\u3400-\u9fff]{1,4}，$", translated[max(0, boundary - 6) : boundary]
            ):
                penalty -= 8 if prefer_clause else 3
        distance = abs(offset - target) + penalty + (4 if boundary in term_interiors else 0)
        if distance < best_distance:
            best, best_distance = boundary, distance
    return best


def _prose_end(text: str) -> str:
    # Variables and subscript labels may be formula placeholders in the
    # batch, and visible as separate capitals in the PDF text layer.
    words = re.findall(r"[a-zA-Z]{2,}", plain_text(text))
    return "".join(word for word in words if not word.isupper()).casefold()[-24:]


def display_boundaries(result, words) -> set[str]:
    """A display separates its preceding paragraph from the explanation below.

    A fraction can split a single printed line across several extraction
    blocks. Follow the adjacent layout regions in the same column and read
    all the words in the preceding region, independent of block boundaries.
    """
    regions = [
        (result.names[int(b.cls)], b.xyxy)
        for b in result.boxes
        if result.names[int(b.cls)] not in {"formula", "number", "formula_caption"}
    ]
    endings = set()
    for kind, (x, y, right, _) in regions:
        if kind != "isolate_formula":
            continue
        above = max(
            (r for r in regions if r[1][0] < right and r[1][2] > x and r[1][3] <= y + 1),
            key=lambda r: r[1][3],
            default=None,
        )
        if not above or above[0] not in {"plain text", "abandon", "list_item"}:
            continue
        a, b, c, d = above[1]
        # The extractor prints the letters of a base and its script
        # together, while the translation row contains one opaque slot.
        # Match the prose on either side of that *same* physical box.
        inline = [
            box.xyxy
            for box in result.boxes
            if result.names[int(box.cls)] == "formula" and box.xyxy[1] < d and b < box.xyxy[3]
        ]
        visible, prose = [], []
        for u, v, r, t, word, *_ in words:
            mid, baseline = (u + r) / 2, (v + t) / 2
            if a <= mid <= c and b <= baseline <= d:
                visible.append(word)
                if not any(x0 <= mid <= x1 and y0 <= baseline <= y1 for x0, y0, x1, y1 in inline):
                    prose.append(word)
        for body in (visible, prose) if prose != visible else (visible,):
            end = _prose_end(" ".join(body))
            if len(end) >= 10:
                endings.add(end)
    return endings


def reference_display(text: str, displays: set[str]) -> str:
    """Give a dangling condition its object only when the next block supplies it.

    The formula stays in its original box. A reference lets Chinese put
    the condition before its conclusion without moving any scientific value.
    A trailing inline slot already supplies the object, so retain slots here.
    """
    if (
        displays
        and re.search(
            r"\b(?:if|when|whenever|unless|provided that|as long as|such that)\s*$",
            RICH_TAG_PATTERN.sub("", text),
            re.IGNORECASE,
        )
        and _prose_end(text) in displays
    ):
        return text.rstrip() + " the expression below holds."
    return text


def _continuation_shape(
    previous_source: str, source: str, displays: set[str] | None = None
) -> bool:
    """Use the first prose word after layout marks, quantities or a bound identifier."""
    if displays and _prose_end(previous_source) in displays:
        return False
    previous_text = plain_text(previous_source)
    source_text = plain_text(source)
    if not previous_text or not source_text:
        return False
    # Numbered instructions own their line. Reflow into an adjacent instruction
    # can move an index, formula or control keyword away from its operation.
    if re.match(r"^\d+\s*[:：](?:\s|$)", source_text):
        return False
    # Inside a printed compound, an uppercase letter can start the next
    # word. Use the same seam as reassembly, before hiding layout tokens.
    if previous_text.endswith(("-", "\u00ad")) and source_text[0].isupper():
        if seam := hyphenated_seam(previous_source.rstrip(), source.lstrip()):
            left, right = seam
            return len(left[1]) > 1 and right[2][0].isupper()
    # An open grammatical dependency can cross a column before a
    # dataset or model name. It must still lead into lowercase prose.
    if previous_text.split()[-1].casefold() in FUNCTION_WORDS:
        first, _, rest = source_text.partition(" ")
        if re.fullmatch(r"[A-Z][A-Za-z0-9_-]*[A-Z0-9][A-Za-z0-9_-]*", first) and rest[:1].islower():
            source_text = rest
    first_letter = next(
        (index for index, character in enumerate(source_text) if character.isalpha()), None
    )
    if first_letter is None or not source_text[first_letter].islower():
        return False
    # Sentence punctuation before the first letter means a new
    # sentence already started inside this slice; a decimal point
    # between digits ("7, 6.0 and 9.5 TFLOPS for ...") is not one.
    opening = re.sub(r"(?<=\d)\.(?=\d)", "", source_text[:first_letter])
    if any(character in ".!?。！？" for character in opening):
        return False
    ending = previous_text.rstrip("\"'”’)]）】》")
    if ending.endswith(("...", "…")):
        pass  # An ellipsis trails off; the sentence is still open.
    elif ending and ending[-1] in ".!?。！？":
        # A leading number often labels the next table row or instruction.
        # It can finish a decimal only immediately after a digit and a period.
        if source_text[0] in ",;:，。；：" or (
            source_text[0].isdigit() and re.search(r"\d\.$", ending)
        ):
            return True
        # An abbreviation or initial ("et al.", "Fig.", "J.") ends a
        # word, not the sentence the next slice continues.
        words = re.findall(r"[A-Za-z]+(?:\.[A-Za-z]+)?", ending)
        last_word = words[-1].casefold() if words else ""
        if (
            not abbreviation_end(ending)
            and len(last_word) != 1
            and not re.search(r"(?:[A-Z]\.)+$", ending)
        ):
            return False
    return True


def _is_continuation_slice(
    previous_source: str, previous_label: str, source: str, displays: set[str] | None = None
) -> bool:
    """Whether ``source`` continues the sentence ``previous_source`` left open.

    The one shape standard for a layout-sliced paragraph: the
    preceding slice is translatable prose that does not end a
    sentence, and this slice opens mid-sentence. Both consumers
    share it: the batch router merges a qualifying adjacent group
    into one semantic paragraph unit, and the single-row fallback
    recovers the preceding slice as context when merging was not
    possible.
    """
    return (
        _continuation_shape(previous_source, source, displays)
        and classify_row(previous_source, previous_label).should_translate
    )


def _continuation_separator(
    first_source: str, second_source: str, first_label: str, second_label: str
) -> str:
    """The word boundary layout removed between two paragraph slices.

    Typeset slices break at word boundaries, so the join restores a
    space; closing punctuation, an opening bracket or hyphen, and a
    single-letter fallback fragment (a word clipped mid-letter by a
    column edge) join without one.
    """
    first_text = plain_text(first_source)
    second_text = plain_text(second_source)
    if not first_text or not second_text:
        return ""
    if second_text[0] in ",.;:!?%)]}，。；：！？、":
        return ""
    if first_text[-1] in "([{“‘/-\u00ad":
        return ""
    # A decimal cut in two rejoins without a space, or protection
    # sees "3. 7" as two values instead of the one number 3.7.
    if re.search(r"\d\.$", first_text) and second_text[0].isdigit():
        return ""
    first_word = re.match(r"[A-Za-z]+", second_text)
    if (
        first_word
        and len(first_word.group()) == 1
        and first_text[-1].isalpha()
        and "fallback_line" in {first_label, second_label}
    ):
        return ""
    return " "


def joined_source(rows: list[dict], vocabulary) -> str:
    """Routing and translation must see the same words at each layout seam."""
    source = rows[0]["input"]
    for previous, row in zip(rows, rows[1:], strict=False):
        separator = _continuation_separator(
            previous["input"], row["input"], layout_label(previous), layout_label(row)
        )
        source = join_continuation_slices(source, row["input"], separator, vocabulary)
    return source


def _literal_seams(source: str, rows: list[dict], formulas: dict[str, str]) -> dict[str, str]:
    """Prove a physical break between a complete delimiter and its next field.

    A quoted input example can span two regions. Its full string is one
    protected value, but the delimiter glyphs belong to the original rows.
    Only restore a seam already present in that same literal. Slots have
    globally unique names here, before paragraph-local names are restored.
    """
    if not formulas:
        return {}
    seams = {}
    for left, right in zip(rows, rows[1:], strict=False):
        before, after = left["input"].rstrip(), right["input"].lstrip()
        slots = ENGINE_PLACEHOLDER_PATTERN.findall(before)
        first = ENGINE_PLACEHOLDER_PATTERN.search(after)
        if not first or not slots or not before.endswith(slots[-1]):
            continue
        last = slots[-1]
        if formulas.get(last, "").strip() not in {">", "]", "}"} or formulas.get(
            first[0], ""
        ).strip() not in {"<", "[", "{"}:
            continue
        field = after[: first.start()].strip()
        if not field or RICH_TAG_PATTERN.search(field):
            continue
        suffix = f" {field} {first[0]}".replace("\xa0", " ")
        if any(
            last + suffix in value.replace("\xa0", " ") for value in literal_source_values(source)
        ):
            seams[last] = suffix
    return seams


def _atomic_value_spans(
    translated: str, markers: dict[str, str], *, literal_seams: dict[str, str] | None = None
) -> list[tuple[int, int]]:
    """Keep styled runs balanced and match protected values in visible text.

    A value can cross several styles and contain a trailing opening tag
    for the *next* sentence. Map only its visible characters back to the
    layout so spacing between tags cannot split it or bind that sentence.
    """
    # The renderer binds the words of a citation with non-breaking spaces.
    # Match by glyph position without changing the typeset text.
    visible, offsets, _ = _visible_stream(translated.replace("\xa0", " "))
    spans = []
    opened = []
    for tag in RICH_TAG_PATTERN.finditer(translated):
        if tag[0].startswith("</") and opened:
            spans.append((opened.pop(), tag.end()))
        else:
            opened.append(tag.start())
            spans.append(tag.span())
    for original in set(markers.values()):
        original = original.replace("\xa0", " ")
        for form in {flatten_rich_text(original), RICH_TAG_PATTERN.sub("", original)}:
            if not form:
                continue
            pos = visible.find(form)
            while pos >= 0:
                # A single protected run may contain several complete
                # citations. A page may break between works, never inside one.
                first = pos
                if ";" in form and len(re.findall(rf"\({CITATION_YEAR}\)", form)) > 1:
                    for m in re.finditer(rf"\({CITATION_YEAR}\);(?=\s*[A-Z])", form):
                        spans.append((offsets[first], offsets[pos + m.end() - 1] + 1))
                        first = pos + m.end()
                        while visible[first].isspace():
                            first += 1
                if literal_seams:
                    # Both the marker and the visible output contain the
                    # exact slot pair and intervening field. Style spans
                    # and the per-row placeholder inventory still apply.
                    for slot, suffix in literal_seams.items():
                        at = form.find(slot + suffix)
                        if at >= 0 and pos + at >= first:
                            edge = pos + at + len(slot)
                            spans.append((offsets[first], offsets[edge - 1] + 1))
                            first = edge
                spans.append((offsets[first], offsets[pos + len(form) - 1] + 1))
                pos = visible.find(form, pos + 1)
    return spans


_TRAILING_STOP = re.compile(r"[。！？.!?][”’」』】）)]*\s*$")


def _body_before_plain_tail(a: str, b: str) -> re.Match[str] | None:
    if RICH_TAG_PATTERN.search(b) or not re.match(r"[a-zA-Z]", b):
        return None
    return re.search(r"(<style id=['\"]?\d+['\"]?>)[^<>]*[a-zA-Z]-?(</style>)$", a)


def close_layout_seam(rows: list[dict], draft: str, markers: dict[str, str]) -> str:
    """Recover a dropped font boundary between a body run and its plain continuation.

    It has no semantic position in Chinese. Close the run on the joined
    paragraph and let the normal layout cut return it to its owning row.
    Never supply a missing reading, a style switch or a second row's tags.
    """
    if len(rows) != 2:
        return draft
    a, b = (row["input"].strip() for row in rows)
    if not _body_before_plain_tail(a, b) or ENGINE_PLACEHOLDER_PATTERN.search(b):
        return draft
    styles = [key for key, value in markers.items() if RICH_TAG_PATTERN.search(value)]
    if not styles or markers[styles[-1]] != "</style>" or RICH_TAG_PATTERN.search(draft):
        return draft
    present = [key for key in MARKER_PATTERN.findall(draft) if key in styles]
    if present and present == styles[:-1]:
        return draft.rstrip() + styles[-1]
    return draft


def _folded_run(translated: str, rows: list[dict], target: int, widths: list[float]):
    """Find a body run which absorbed text across the physical boundary.

    A hyphen can join two styled runs. A final style on the first row can
    also wrap the whole translation, including the plain continuation.
    Keep the closing and opening tags on the rows that own them.
    """
    if len(rows) != 2:
        return None
    a, b = (row["input"].strip() for row in rows)
    left = re.search(r"(<style id=['\"]?\d+['\"]?>)[^<>]*[a-zA-Z][-\u00ad](</style>)$", a)
    right = re.match(r"(<style id=['\"]?\d+['\"]?>)[^\W_]", b)
    if not right:
        # A long terminal run sent to a short, unstyled row can trigger
        # independent retranslation of just that row, losing its prefix.
        if trailing := _body_before_plain_tail(a, b):
            # The model can put the last full stop outside the body style.
            # A stop alone would trigger a second independent translation
            # of the following row and duplicate the end of the sentence.
            stop = _TRAILING_STOP.search(translated)
            body = translated[: stop.start()].rstrip() if stop else translated
            run = re.search(re.escape(trailing[1]) + r"([^<>]+)</style>$", body)
            if run and widths[run.start(1)] < target < widths[run.end(1)]:
                return run, trailing[2], ""
        return None
    # A plain-to-styled word has only a right tag. In that case the
    # caller also requires the chosen cut to coincide with that tag.
    if not left and not re.search(r"[a-zA-Z][-\u00ad]$", a):
        return None
    style = left[1] if left else right[1]
    for run in re.finditer(re.escape(style) + r"([^<>]+)</style>", translated):
        if widths[run.start(1)] < target < widths[run.end(1)]:
            return run, left[2] if left else "", right[1]
    return None


def _close_run(text, run, closing, opening, cut):
    # Without a second font, move the closing tag instead of duplicating it.
    tail = text[cut:]
    if not opening:
        moved, suffix = text[cut : run.end(1)], text[run.end() :]
        if _TRAILING_STOP.fullmatch(suffix.lstrip()):
            # The former style boundary no longer separates two runs.
            moved, suffix = moved.rstrip(), suffix.lstrip()
        tail = moved + suffix
    return [text[:cut] + closing, opening + tail]


def _locator_break(previous, source, translated, target, widths):
    """Prefer the original side of a seam for a nearby, unambiguous locator."""
    plain = RICH_TAG_PATTERN.sub("", source).strip()
    if plain[:1].islower() and (
        head := re.search(r"([A-Za-z]+)[-\u00ad]$", RICH_TAG_PATTERN.sub("", previous).rstrip())
    ):
        plain = head[1] + plain
    label = re.match(r"(?:[a-z]+ +)?([A-Z][a-z]+)\.? *(\d+(?:\.\d+)*)\b", plain)
    names = REFERENCE_NAMES.get(label[1].casefold()) if label else None
    if names:
        noun = "|".join(names)
        number = re.escape(label[2])
        pattern = (
            rf"[（(]?第\s*{number}\s*节"
            if "节" in names
            else rf"(?:如|参?见)?(?:{noun})\s*{number}(?![\d.])"
        )
    elif match := re.match(rf"et al\.?\s*\(({CITATION_YEAR})\)", plain):
        pattern = rf"(?<!\w)[A-Z][^\W\d_]*(?:-[^\W\d_]+)*\s+et\s+al\.\s*\({match[1]}\)"
    else:
        return
    visible, offsets, _ = _visible_stream(translated)
    matches = [
        offsets[m.start()]
        for m in re.finditer(pattern, visible)
        if abs(widths[offsets[m.start()]] - target) <= 24
    ]
    if len(matches) != 1:
        return None
    edge = matches[0]
    if tag := re.search(r"<style [^<>]+>$", translated[:edge]):
        return tag.start()
    return edge


def _citation_cut(rows, i, text, cut, widths):
    """Prefer the printed page of a nearby, uniquely retained author citation."""
    left, right = (plain_text(row["input"]) for row in rows[i : i + 2])
    if "(" not in left + right:
        return cut
    normalized = text.replace("\xa0", " ")
    for source, other, before in ((right, left, True), (left, right, False)):
        for m in AUTHOR_YEAR_CITATION.finditer(source):
            label = m[0]
            if label in other or normalized.count(label) != 1:
                continue
            at = normalized.index(label)
            edge = at if before else at + len(label)
            if (edge < cut if before else edge > cut) and abs(widths[edge] - widths[cut]) <= 24:
                return edge
    return cut


def _split_continuation_translation(
    translated: str,
    weights: list[int],
    atomic_spans: list[tuple[int, int]],
    placeholder_counts: list[Counter] | None = None,
    term_interiors: frozenset[int] = frozenset(),
    rows: list[dict] | None = None,
) -> list[str]:
    """Distribute a merged paragraph translation back over its slices.

    Unlike the title split, a protected value may land in any
    slice -- constituents reorder across the layout boundary, which
    is the point of merging. An engine placeholder may not: {vN}
    names a glyph cluster owned by one paragraph, and every slice
    numbers theirs from {v1}, so a placeholder handed to the wrong
    slice resolves against that paragraph's clusters -- the bound
    it stood for duplicates in one slice and vanishes from the
    other (Adam Theorem 4.1, gen-0100). Each cut must therefore
    leave the parts before it holding exactly the placeholders of
    the slices before it; when no cut can (protection welded two
    slices' placeholders into one marker value across the seam,
    as in the theorem pair), the group fails, leaving BabelDOC's
    per-row fallback to translate each slice alone.
    Concatenation preserves all visible content. A previously folded
    style seam may recover its original closing and opening tags.
    """
    occurrences = [
        (match.start(), match.end(), match.group())
        for match in ENGINE_PLACEHOLDER_PATTERN.finditer(translated)
    ]
    cuts: list[int] = []
    total_weight = sum(weights)
    widths = _visible_widths(translated)
    cumulative = 0
    taken = 0
    if placeholder_counts is not None and (
        len(placeholder_counts) != len(weights)
        or sum(placeholder_counts, Counter()) != Counter(name for _, _, name in occurrences)
    ):
        raise ServiceError("MODEL_OUTPUT_INVALID", "The layout placeholder inventory changed.", 422)
    for index, weight in enumerate(weights[:-1]):
        cumulative += weight
        target = ceil(widths[-1] * cumulative / total_weight)
        lower = (cuts[-1] + 1) if cuts else 1
        upper = len(translated) - (len(weights) - index - 1)
        if placeholder_counts is not None:
            # The owning slice fixes how many glyph clusters precede the cut.
            # Compare that contiguous range once, not at every character.
            expected = placeholder_counts[index]
            end = taken + expected.total()
            if Counter(name for _, _, name in occurrences[taken:end]) != expected:
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID", "Formula ownership changed across layout slices.", 422
                )
            if end:
                lower = max(lower, occurrences[end - 1][1])
            if end < len(occurrences):
                upper = min(upper, occurrences[end][0])
            taken = end
        cut = _weighted_cut(translated, target, lower, upper, atomic_spans, widths, term_interiors)
        if rows and cut:
            edge = _locator_break(
                rows[index]["input"], rows[index + 1]["input"], translated, target, widths
            )
            if edge is None:
                edge = _citation_cut(rows, index, translated, cut, widths)
            if edge is not None and lower <= edge <= upper:
                crossing = [(a, b) for a, b in atomic_spans if a < edge < b]
                if not crossing:
                    cut = edge
                elif folded := _folded_run(translated, rows, widths[edge], widths):
                    # A hyphenated reference noun can straddle the page.
                    # Restore its original style boundary only when the
                    # number and every protected value remain intact.
                    run, closing, opening = folded
                    if closing and crossing == [run.span()] and run.start(1) < edge < run.end(1):
                        return _close_run(translated, run, closing, opening, edge)
        # The collapsed run can otherwise push a full paragraph into the
        # second column. Keep every other atomic value and formula constraint.
        # A reference noun and its styled identifier must stay together.
        split_ref = bool(
            cut
            and re.search(
                r"(?:图|表|式|定理|引理|算法)\s*$", RICH_TAG_PATTERN.sub("", translated[:cut])
            )
            and re.match(r"\s*[（(]?[A-Z0-9]", RICH_TAG_PATTERN.sub("", translated[cut:]))
        )
        stranded_stop = cut is not None and _TRAILING_STOP.fullmatch(translated[cut:].lstrip())
        if rows and (cut is None or abs(widths[cut] - target) > 8 or split_ref or stranded_stop):
            folded = _folded_run(translated, rows, target, widths)
            if folded:
                run, closing, opening = folded
                spans = list(atomic_spans)
                if run.span() in spans and (closing or cut == run.start()):
                    spans.remove(run.span())
                    end = run.end(1) - 1
                    if stranded_stop and not opening:
                        # Keep the final word together when the second row
                        # would otherwise hold one ideograph and punctuation.
                        if word := re.search(r"[\u3400-\u9fff]{2}\s*$", run[1]):
                            end = run.start(1) + word.start()
                    split = _weighted_cut(
                        translated,
                        target,
                        max(lower, run.start(1) + 1),
                        min(upper, end),
                        spans,
                        widths,
                        term_interiors,
                        prefer_clause=bool(stranded_stop),
                    )
                    if split and (
                        cut is None
                        or stranded_stop
                        or abs(widths[split] - target) < abs(widths[cut] - target)
                    ):
                        if closing:
                            return _close_run(translated, run, closing, opening, split)
                        before = translated[: run.start()]
                        moved = translated[run.start(1) : split]
                        # Spaces inserted around the style tag would
                        # otherwise split a Chinese word inside the line.
                        if re.search(r"[\u3400-\u9fff]\s*$", before) and re.match(
                            r"\s*[\u3400-\u9fff]", moved
                        ):
                            before, moved = before.rstrip(), moved.lstrip()
                        return [before + moved, opening + translated[split:]]
        if cut is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "The translated paragraph cannot be split across its layout slices.",
                422,
            )
        cuts.append(cut)
    bounds = [0, *cuts, len(translated)]
    parts = [translated[bounds[i] : bounds[i + 1]] for i in range(len(weights))]
    if any(not part.strip() for part in parts):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The merged paragraph translation left a layout slice empty.",
            422,
        )
    return parts


_STYLE_TAG = re.compile(r"<style\s+id=['\"]?(\d+)['\"]?[^>]*>|</style\s*>", re.IGNORECASE)


_STYLE_ID = re.compile(r"<style\s+id=['\"]?(\d+)['\"]?", re.IGNORECASE)


def layout_slices(parts: list[str], rows: list[dict]) -> list[str]:
    """Apply run ownership before judging the visible beginning of each slice."""
    output = []
    for row, part in zip(rows, parts, strict=True):
        visible = _strip_foreign_style_tags(part, set(_STYLE_ID.findall(row["input"])))
        # A foreign style may have kept the full stop and the opening of
        # the next sentence atomic. Move only exposed closing punctuation,
        # never a style, formula, numeric marker or the new sentence itself.
        if output and (end := re.match(r"[。！？；，、][”’」』】）]*(?=[\u3400-\u9fff])", visible)):
            output[-1] += end[0]
            visible = visible[end.end() :]
        elif (
            output
            and output[-1].rstrip().endswith("</style>")
            and (
                opening := re.match(
                    r"(\s*<style\s+id=['\"]?\d+['\"]?>\s*)([。！？；，、][”’」』】）]*)(?=[\u3400-\u9fff])",
                    visible,
                )
            )
        ):
            # A sentence can end across two *owned* font runs. Move
            # only closing punctuation, keeping both original run IDs.
            before = output[-1].rstrip().removesuffix("</style>").rstrip()
            output[-1] = before + opening[2] + "</style>"
            visible = opening[1] + visible[opening.end() :]
        output.append(visible)
    return output


def _strip_foreign_style_tags(part: str, own_ids: set[str]) -> str:
    """Drop style pairs the receiving slice does not own, keep the text.

    A style id names a font run of one paragraph; both slices
    number theirs independently, so a pair the proportional cut
    hands to the sibling slice references a run that paragraph
    does not have. Unlike an engine placeholder -- a glyph
    cluster whose misplacement duplicates or loses content -- a
    style pair is only a font run: in the wrong paragraph it
    carries no valid styling, and when that paragraph has no
    placeholders of its own BabelDOC typesets the tag literally
    (CLIP gen-0423 printed "<style id='7'>2011</style>" on four
    pages). Constraining the cut to keep every pair with its
    owner would force the boundary to the text end exactly in
    that case and abandon the merge, so the pair is stripped
    after the cut instead; its inner text is validated
    translation content and stays. A pair whose id the slice
    also owns is indistinguishable from its own run and stays:
    the id is defined there, so it cannot leak.
    """
    pieces: list[str] = []
    open_own: list[bool] = []
    cursor = 0
    for match in _STYLE_TAG.finditer(part):
        pieces.append(part[cursor : match.start()])
        cursor = match.end()
        if match.group(1) is not None:
            keep = match.group(1) in own_ids
            open_own.append(keep)
        else:
            # A closing tag with no opening in this part is the
            # remnant of a pair the cut divided; it names no run
            # here either, so it goes with the foreign pairs.
            keep = open_own.pop() if open_own else False
        if keep:
            pieces.append(match.group(0))
    pieces.append(part[cursor:])
    return "".join(pieces)
