"""Restore the source surface after engine placeholders and punctuation handling."""

import re
import unicodedata
from itertools import pairwise

from scisvc.classification.surface import (
    plain_text,
    rejoin_line_break_hyphens,
)
from scisvc.literals import literal_source_values
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, RICH_TAG_PATTERN
from scisvc.translation.markers import _drop_literal_marker_duplicates
from scisvc.translation.term_candidates import row_terms
from scisvc.vocabulary import REFERENCE_NAMES


def punctuation_text(text: str) -> str:
    """Match symbols across line breaks and hyphenation in the original PDF."""
    return re.sub(r"[\s\-‐‑]+", "", unicodedata.normalize("NFKC", text))


_AFTER_EXPRESSION = re.compile(
    rf"({ENGINE_PLACEHOLDER_PATTERN.pattern})((?:\s|{RICH_TAG_PATTERN.pattern})*)[,，。；：、]"
)


def close_caption_references(rows, outputs, contexts) -> None:
    """Keep a reference split between two printed lines contiguous.

    Both halves are owned by their original boxes. When Chinese moves a
    short phrase after the first half, place that phrase immediately after
    the closing half. Never move a marker, tag, number or other annotation.
    """
    for i, (a, b) in enumerate(pairwise(rows)):
        left, right = contexts[a["id"]], contexts[b["id"]]
        if left.label not in {"figure_caption", "table_caption"} or left.label != right.label:
            continue
        first = re.search(r"(\{v\d+\})\s*$", a["input"])
        last = ENGINE_PLACEHOLDER_PATTERN.match(b["input"])
        if not first or not last:
            continue
        opening = (left.formulas or {}).get(first[1], "").strip()
        closing = (right.formulas or {}).get(last[0], "").strip()
        if not re.search(r"\[(?:\d+,\s*)+$", opening) or not re.fullmatch(
            r"\d+(?:,\s*\d+)*\]", closing
        ):
            continue
        head, slot, words = outputs[i]["output"].rpartition(first[1])
        tail = outputs[i + 1]["output"]
        if (
            slot
            and re.fullmatch(r"\s*[\u3400-\u9fff]{1,16}\s*", words)
            and tail.startswith(last[0])
        ):
            outputs[i]["output"] = head + slot
            outputs[i + 1]["output"] = last[0] + words.lstrip() + tail[last.end() :]


def fold_style_echo(source: str, translated: str, glossary) -> str:
    """Remove only a repeated translation of the *same* isolated span."""
    if "</style>" not in translated:
        return translated
    # A punctuated abbreviation has no room for additional content
    # between the same two commas. Preserve ordinary repeated Han words.
    for run in re.finditer(
        r",\s*(<style id=['\"]\d+['\"]>)(?:[a-zA-Z]\.)+[a-zA-Z]</style>\.?,", source
    ):
        translated = re.sub(
            r"([，,])([\u3400-\u9fff]+)\s*(" + re.escape(run[1]) + r"\2\s*</style>)(?=[，,])",
            r"\1\3",
            translated,
            count=1,
        )
    if not source.startswith("<style"):
        return translated
    opening, _, body = source.partition(">")
    tag = opening + ">"
    prefix, _, rest = translated.partition(tag)
    rendered = rest.partition("</style>")[0].strip()
    if not re.fullmatch(r"[\u3400-\u9fff]{3,}", rendered) or not prefix.rstrip().endswith(rendered):
        return translated
    label = body.partition("</style>")[0].strip().casefold()
    # Require the actual phrase from the same row guidance. A shared
    # glossary entry elsewhere in the document is not sufficient evidence.
    for phrase, target in row_terms(label, glossary).items():
        if (
            target == rendered
            and label.removeprefix("the ") == phrase.casefold().removeprefix("the ")
            and source.casefold().count(phrase.casefold()) == 1
        ):
            return prefix.rstrip().removesuffix(rendered) + tag + rest
    return translated


def render_inline_values(source: str, translated: str, formulas: dict[str, str] | None) -> str:
    """The engine prints every glyph in a slot, including an absorbed comma.

    Apply the current row's readings after reuse. Identical prose in two
    rows may cite different references with different punctuation.
    """
    if not formulas:
        return translated

    # Undo synthetic word spacing only inside a literal substitution
    # field. The original spelling and the underscore's glyph reading
    # must both be present. Do not collapse spaces in ordinary formulas.
    if "_" in formulas.values() and "{" in source:

        def field(m):
            if any(formulas.get(k) != "_" for k in ENGINE_PLACEHOLDER_PATTERN.findall(m[0])):
                return m[0]
            joined = m[0].replace(" ", "")
            return joined if joined in source else m[0]

        translated = re.sub(
            rf"\{{[a-zA-Z]\w*(?: *{ENGINE_PLACEHOLDER_PATTERN.pattern} *\w+)+\}}", field, translated
        )

    # A detached accent may be emitted before the first prose word.
    # It is not a clause. Keep its slot for the geometry check, but do
    # not let an invented comma survive at the start of a sentence.
    if first := ENGINE_PLACEHOLDER_PATTERN.match(source):
        accent = formulas.get(first[0], "").strip()
        if (
            len(accent) == 1
            and unicodedata.category(accent) in {"Mn", "Lm", "Sk"}
            and source[first.end() :].lstrip()[:1].isalpha()
        ):
            translated = re.sub(rf"^{re.escape(first[0])}\s*[,，]\s*", first[0], translated)
    # A boxed acronym can be printed twice when the model spells out
    # its glyph hint next to the slot. Match complete uppercase labels
    # only, never a variable, operator or a literal also in the source.
    labels = {
        slot: value.strip()
        for slot, value in formulas.items()
        if slot in source and re.fullmatch("[A-Z]{3,}", value.strip())
    }
    if labels:
        translated = _drop_literal_marker_duplicates(translated, labels, source)

    # A marker-only correction can leave the original spelling of a
    # variable glued to its restored glyph. The source must not have
    # that standalone letter, and a product, word or spaced symbol is
    # not evidence of a duplicate.
    for slot, value in formulas.items():
        glyph = unicodedata.normalize("NFKC", value.strip())
        if (
            len(glyph) != 1
            or not glyph.isalpha()
            or slot + glyph not in translated
            or slot not in source
        ):
            continue
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(glyph)}(?![A-Za-z0-9_])", source):
            continue
        translated = re.sub(
            rf"{re.escape(slot)}{re.escape(glyph)}(?=[ ,.;:，。；：]|$)",
            slot,
            translated,
        )

    def render(match: re.Match) -> str:
        slot, layout = match.groups()
        if formulas.get(slot, "").rstrip().endswith((",", "，")):
            return slot + layout
        return match[0]

    return _AFTER_EXPRESSION.sub(render, translated)


def _restore_misdecoded_defined_as(source: str, translated: str, document_text: str) -> str:
    """Restore a defined-as symbol BabelDOC decoded as a comma.

    The MSAM glyph for "defined as" (U+225C) is not grouped into the
    neighbouring formula placeholders and its cmap decode in the
    engine is a comma, so "where gt ≜ ∇ft(θt)" reaches the model as
    "where {v6},{v7}({v8})" and renders "gt , ∇ft(θt)". The source
    document's own text layer carries the true glyph, so it is the
    evidence. The prose immediately before the placeholder pair and the
    first prose word after it must occur in the document with the
    symbol between them, and every such occurrence must agree. A
    genuine comma between placeholders ("for any {v11},{v12}, and")
    has no symbol in its document span and stays a comma.
    """
    if "≜" not in document_text or "{v" not in translated:
        return translated
    plain = RICH_TAG_PATTERN.sub("", source)
    document = document_text.replace(",", "")
    for pair in re.finditer(r"(\{v\d+\}),(\{v\d+\})", plain):
        before = re.split(r"\{v\d+\}", plain[: pair.start()])[-1]
        context_before = re.sub(r"[^A-Za-z0-9]", "", before)[-12:]
        after = re.sub(r"^(?:\{v\d+\}|[().,;:\s])+", "", plain[pair.end() :])
        word = re.match(r"[A-Za-z]+", after)
        if len(context_before) < 6 or not word or len(word.group()) < 3:
            continue
        spans = [
            match.group(1)
            for match in re.finditer(
                r"(?=" + re.escape(context_before) + r"(.{0,60}?)" + re.escape(word.group()) + r")",
                document,
            )
        ]
        if not spans or not all("≜" in span for span in spans):
            continue
        translated = re.sub(
            re.escape(pair.group(1)) + r"\s*[,，]\s*" + re.escape(pair.group(2)),
            pair.group(1) + " := " + pair.group(2),
            translated,
            count=1,
        )
    return translated


def _retained_source_text(text: str) -> str:
    """Source row retained by policy, returned byte-identical.

    BabelDOC keeps a paragraph's original glyph composition only
    when the returned text equals its input exactly. Any edit --
    even rejoining a line-break hyphen ("Intersec- tional" ->
    "Intersectional") -- forces the paragraph through reflow
    typesetting, whose Latin word spacing drops spaces in narrow
    justified columns: retained CLIP reference entries printed
    "andStar", "Conferenceon", "preprintarXiv", "MITpress" at a
    shrunken font size, while byte-identical entries kept the
    original spacing, hyphenation, and size. Rows retained by
    policy (bibliography, figure text, document labels, and
    classification-preserved reference/code/non-prose rows)
    therefore return the input untouched. Optional rows retained
    only on evidence (affiliation footnotes, contact and venue
    lines), whose paragraph may reflow alongside translated
    neighbours, keep the rejoined surface instead: an exact return
    there printed the extraction split "Promo- tion" mid-line.
    """
    return text


def _prose_punctuation(source: str, translated: str) -> str:
    """Resolve doubled stops and mixed pairs across layout tags in Chinese prose."""
    if "。" in translated and "。。" not in source and ".." not in source:
        translated = re.sub(rf"。((?:\s|{RICH_TAG_PATTERN.pattern})*)。", r"。\1", translated)
    if "。" in translated:
        # In a sequence of numbered labels a period is a separator,
        # not a sentence stop. Require the source sequence, preserving
        # isolated scores, decimals and ordinary sentence-final numbers.
        numbers = re.findall(
            r"(?:^|[.!?:]\s+)(\d{1,2})\.\s+(?=[A-Z][a-z])",
            RICH_TAG_PATTERN.sub("", source),
        )
        if len(numbers) >= 2 and all(int(b) == int(a) + 1 for a, b in pairwise(numbers)):
            label = re.compile(r"(?<![\w.])(\d{1,2})。(?=\s*[\u3400-\u9fffA-Za-z])")
            if label.findall(translated) == numbers:
                translated = label.sub(r"\1. ", translated)
        if re.match(r"^(?:Figure|Table)\s+\d+\.\s", RICH_TAG_PATTERN.sub("", source).strip()):
            translated = re.sub(
                rf"^((?:\s|{RICH_TAG_PATTERN.pattern})*[图表]\s*\d+)。",
                r"\1.",
                translated,
            )
    if "（" not in translated and "）" not in translated:
        return translated
    chars = list(translated)
    stack = []
    for i, char in enumerate(chars):
        if char in "(（":
            stack.append(i)
        elif char in ")）" and stack:
            start = stack.pop()
            if chars[start] + char not in ("（)", "(）"):
                continue
            # Mixed half/full-width punctuation in prose. Mathematical
            # ink and literals have their own spelling in the source.
            if translated[start : i + 1] not in source:
                chars[start], chars[i] = "（", "）"
    return "".join(chars)


_ECHOED_REFERENCE = re.compile(
    r"(?P<noun>[\u3400-\u9fff]{2,4})\s*(?=</style>\s*"
    r"(?P<opening><style id=['\"]\d+['\"]>)\s*(?P=noun)\s*"
    r"(?P<number>(?:[A-Z]|\d+)(?:\.\d+)*[a-z]?)\s*</style>)"
)


def _reference_echo(source: str, translated: str) -> str:
    """Keep a numbered link when its noun was also added just before it."""

    def resolve(match):
        tag, number = match["opening"], match["number"]
        # Style IDs can recur after joining physical paragraphs.
        if source.count(tag) != 1 or translated.count(tag) != 1:
            return match[0]
        left, _, right = source.partition(tag)
        original = re.match(r"\s*([A-Za-z]+)\.?\s*" + re.escape(number) + r"\s*</style>", right)
        if not original or match["noun"] not in REFERENCE_NAMES.get(original[1].lower(), ()):
            return match[0]
        if re.search(r"\b" + re.escape(original[1]) + r"\b", RICH_TAG_PATTERN.sub("", left), re.I):
            return match[0]
        return ""

    return _ECHOED_REFERENCE.sub(resolve, translated) if "</style>" in translated else translated


def _restore_source_surface(source: str, translated: str, document_text: str = "") -> str:
    """Restore source surface forms the model routinely mangles.

    Preserve styled references, a section heading's numbering punctuation
    ("1. Introduction" rendered "1。引言" or "1引言" keeps the source
    "1. " form), and separation inside a capitalized name the source
    writes as separate words ("Machine Learning" glued to
    "MachineLearning" in a venue footer). The original layout supplies
    the evidence for these corrections without another model request.
    """
    # An optional row the model echoes back (affiliation footnote)
    # still carries the extraction's line-break split; the finished
    # surface never should.
    translated = rejoin_line_break_hyphens(translated)
    translated = _reference_echo(source, translated)
    translated = _restore_misdecoded_defined_as(source, translated, document_text)
    # Extraction sometimes glues the citation itself ("Ziebartetal.,
    # 2008" in the source row, so the protected value the model
    # never sees is already damaged). "etal." is not a word; a
    # capitalized name fused to it before citation punctuation is
    # that damage, repaired with the same non-breaking separation
    # the typesetter needs. "Metal." cannot match: no lowercase
    # name stem precedes the fused "etal." there.
    translated = re.sub(
        r"(?<![A-Za-z])([A-Z][a-z]+)etal\.(?=[,;)])",
        lambda m: m.group(1) + chr(0xA0) + "et" + chr(0xA0) + "al.",
        translated,
    )
    plain = plain_text(source)
    heading = re.match(r"^(\d{1,2}(?:\.\d{1,2})*|[A-Z](?:\.\d{1,2})*)(\.?)(\s+)\S", plain)
    if heading and len(plain) <= 120 and ". " not in plain[heading.end() - 1 :]:
        token, dot = heading.group(1), heading.group(2)
        translated = re.sub(
            rf"^((?i:{RICH_TAG_PATTERN.pattern})*)" + re.escape(token) + r"[。．、.]?\s*",
            lambda m: m.group(1) + token + (". " if dot else " "),
            translated,
            count=1,
        )
    for first, second in re.findall(r"(?=([A-Z][a-z]+) ([A-Z][a-z]+))", plain):
        if first + second in plain:
            continue
        # Style runs may sit inside the glue ("Machine</style>
        # <style>Learning"); they are layout, kept in place. Repair
        # only actual damage: the pair glued in the translation, or
        # separated by a plain space sitting at a source layout
        # break, which BabelDOC typesetting strips so the finished
        # PDF prints "MachineLearning" even though the model
        # returned "Machine Learning" correctly. The separation is
        # then a non-breaking space before any tags. A plain space
        # the source also writes plainly is correct as it stands:
        # rewriting it would change retained rows (author lines
        # echoed unchanged) from the source text they must keep.
        break_in_source = re.search(
            re.escape(first)
            + rf"(?:(?:\s*(?i:{RICH_TAG_PATTERN.pattern}))+\s*|\s*\n\s*|\s{{2,}})"
            + re.escape(second),
            source,
        )

        def repair(
            match: re.Match[str],
            first: str = first,
            second: str = second,
            at_break: bool = bool(break_in_source),
        ) -> str:
            tags, space = match.group(1), match.group(2)
            if space and not at_break:
                return match.group(0)
            return first + chr(0xA0) + tags + second

        translated = re.sub(
            re.escape(first)
            + rf"((?:\s*(?i:{RICH_TAG_PATTERN.pattern}))*)(\s*)"
            + re.escape(second),
            repair,
            translated,
        )
    # A space inside a short style run is layout, not a glyph: the
    # source PDF positions "Mnih et al." without a space character,
    # so the run's composition has none and reflowed typesetting
    # prints "Mnihet al." / "Mnih etal." even though the restored
    # citation text is correct. A non-breaking space inside the run
    # is a real character the typesetter must place. Only short
    # runs (citations, names) and exact source literals are indivisible.
    # Long prose stays breakable and an echoed row remains unchanged.
    if plain_text(translated) != plain:
        translated = _prose_punctuation(source, translated)
        literals = set(literal_source_values(source)) if "<style" in translated else set()

        def keep_run_separation(match: re.Match[str]) -> str:
            opening, content, closing = match.groups()
            if content in literals:
                return opening + content.replace(" ", chr(0xA0)) + closing
            if len(content) > 40:
                return match.group(0)
            content = re.sub(r"(?<=[A-Za-z]) (?=[A-Za-z&])", chr(0xA0), content)
            content = re.sub(r"(?<=&) (?=[A-Za-z])", chr(0xA0), content)
            return opening + content + closing

        translated = re.sub(r"(<style[^>]*>)([^<]*)(</style>)", keep_run_separation, translated)
        # Han text typeset against a Latin word or number needs the
        # separation Chinese publishing convention gives it ("深度 RL
        # 方法", "Q 函数", "第 3 章"); the model glues roughly half of
        # these boundaries (146 in one 14-page paper) and the reader
        # sees the inconsistency on every page. Deterministic surface
        # repair, like the heading numbering above: only inside text,
        # never inside style tags, and never on an echoed row, which
        # keeps the source text exactly.
        han = "[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
        parts = re.split(r"(<style[^>]*>|</style>)", translated)
        for index, part in enumerate(parts):
            if part.startswith("<style") or part == "</style>":
                continue
            part = re.sub(f"(?<={han})(?=[A-Za-z0-9])", " ", part)
            part = re.sub(f"(?<=[A-Za-z0-9%])(?={han})", " ", part)
            parts[index] = part
        translated = "".join(parts)
    return translated
