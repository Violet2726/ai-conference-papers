"""Restore the source surface after engine placeholders and punctuation handling."""

import re
import unicodedata

from scisvc.classification.surface import (
    DocumentVocabulary,
    plain_text,
    rejoin_line_break_hyphens,
)


def _document_punctuation_text(document) -> str:
    """Normalized source text used as punctuation-ownership evidence.

    Whitespace and hyphens are extraction layout, not content, so both
    are removed; commas and brackets stay, because they are exactly
    what the evidence must prove.
    """
    text = " ".join(page.get_text() for page in document)
    return re.sub(r"[\s\-‐‑]+", "", unicodedata.normalize("NFKC", text))


def _document_vocabulary(document) -> DocumentVocabulary:
    """Document words as evidence for restoring line-join spaces.

    The text layer carries the spaces BabelDOC's paragraph builder
    sometimes drops between visual lines; see DocumentVocabulary.
    """
    return DocumentVocabulary.from_document_text("\n".join(page.get_text() for page in document))


def _placeholder_absorbed_comma(source: str, placeholder: str, document_text: str) -> bool:
    """Prove from the source PDF that a placeholder hides a trailing comma.

    BabelDOC treats a comma as a formula-middle character, so the
    comma after a citation, footnote marker, or formula is absorbed
    into the {vN} placeholder ("dropout [14], following" reaches the
    model as "dropout {v11}following") and restored verbatim at
    typesetting. The model, seeing no punctuation, writes its own
    Chinese punctuation after the placeholder, and the reader gets
    both: "[14], 。". The callback cannot see inside the placeholder,
    so the source document is the evidence: the alphanumeric context
    either side of the placeholder must occur in the document with a
    short formula-like span ending in a comma between the contexts,
    and every such occurrence must agree. Anything unproven -- no
    match, ambiguous matches, visible source punctuation the model
    legitimately converted -- leaves the translation untouched, so a
    legitimate Chinese comma after a placeholder is never removed on
    a guess. On the ResNet and DDPM full-paper runs this decided
    15 of 18 stacked cases and 50 of 50 legitimate ones correctly.
    """
    if not document_text:
        return False
    plain = re.sub(r"<[^>]*>", "", source)
    match = re.search(re.escape(placeholder), plain)
    if not match:
        return False
    before = re.split(r"\{v\d+\}", plain[: match.start()])[-1]
    after = re.split(r"\{v\d+\}", plain[match.end() :])[0]
    if after[:1] in ".,;:!?":
        return False
    context_before = re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize("NFKC", before))[-6:]
    context_after = re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize("NFKC", after))[:6]
    if len(context_before) < 6 or len(context_after) < 6:
        return False
    # Overlapping starts: the context word can repeat inside the same
    # sentence ("... {v2}samples {v3}and Appendix ...", with an earlier
    # "samples, Fig. 3 ..." before it), and a non-overlapping scan
    # consumes the true occurrence inside the earlier false one, so
    # the only span seen carries a sentence period and vetoes the
    # proof -- "[71], ，" survived exactly that way. A span carrying a
    # period cannot be placeholder content, so it is not a competing
    # occurrence; every period-free span must still agree on the
    # absorbed comma.
    spans = [
        match.group(1)
        for match in re.finditer(
            r"(?=" + re.escape(context_before) + r"(.{0,40}?)" + re.escape(context_after) + r")",
            document_text,
        )
    ]
    plausible = [span for span in spans if "." not in span]
    if not plausible:
        return False
    return all(re.search(r"[\]\)}\d],$", span) for span in plausible)


def _drop_absorbed_placeholder_punctuation(source: str, translated: str, document_text: str) -> str:
    """Remove Chinese punctuation stacked on a placeholder's hidden comma.

    Only the fullwidth mark the model added is removed; the source
    comma inside the placeholder is restored by the engine and stays,
    so the sentence keeps exactly one punctuation mark at that point.
    """
    if not document_text or "{v" not in translated:
        return translated

    def drop(match: re.Match[str]) -> str:
        placeholder, punctuation = match.group(1), match.group(2)
        if _placeholder_absorbed_comma(source, placeholder, document_text):
            return placeholder
        return placeholder + punctuation

    return re.sub(r"(\{v\d+\})\s*([，。；：、])", drop, translated)


def _restore_misdecoded_defined_as(source: str, translated: str, document_text: str) -> str:
    """Restore a defined-as symbol BabelDOC decoded as a comma.

    The MSAM glyph for "defined as" (U+225C) is not grouped into the
    neighbouring formula placeholders and its cmap decode in the
    engine is a comma, so "where gt ≜ ∇ft(θt)" reaches the model as
    "where {v6},{v7}({v8})" and renders "gt , ∇ft(θt)". The source
    document's own text layer carries the true glyph, so it is the
    evidence, with the same fail-closed shape as the absorbed-comma
    proof: the prose immediately before the placeholder pair and the
    first prose word after it must occur in the document with the
    symbol between them, and every such occurrence must agree. A
    genuine comma between placeholders ("for any {v11},{v12}, and")
    has no symbol in its document span and stays a comma.
    """
    if "≜" not in document_text or "{v" not in translated:
        return translated
    plain = re.sub(r"<[^>]*>", "", source)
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


def _restore_source_surface(source: str, translated: str, document_text: str = "") -> str:
    """Restore source surface forms the model routinely mangles.

    Two deterministic repairs, both keyed to the source layout rather
    than to any paper: a section heading's numbering punctuation
    ("1. Introduction" rendered "1。引言" or "1引言" keeps the source
    "1. " form), and separation inside a capitalized name the source
    writes as separate words ("Machine Learning" glued to
    "MachineLearning" in a half-translated venue footer). Neither is
    content the model may reinterpret, so neither should cost a
    repair request or reach the reader mangled.
    """
    # An optional row the model echoes back (affiliation footnote)
    # still carries the extraction's line-break split; the finished
    # surface never should.
    translated = rejoin_line_break_hyphens(translated)
    translated = _drop_absorbed_placeholder_punctuation(source, translated, document_text)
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
            r"^((?:<[^>]*>)*)" + re.escape(token) + r"[。．、.]?\s*",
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
            re.escape(first) + r"(?:(?:\s*<[^>]*>)+\s*|\s*\n\s*|\s{2,})" + re.escape(second),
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
            re.escape(first) + r"((?:\s*<[^>]*>)*)(\s*)" + re.escape(second),
            repair,
            translated,
        )
    # A space inside a short style run is layout, not a glyph: the
    # source PDF positions "Mnih et al." without a space character,
    # so the run's composition has none and reflowed typesetting
    # prints "Mnihet al." / "Mnih etal." even though the restored
    # citation text is correct. A non-breaking space inside the run
    # is a real character the typesetter must place. Only short
    # runs (citation authors, names) qualify -- a long retained
    # phrase must stay breakable -- and an echoed row keeps the
    # source text exactly, as above.
    if plain_text(translated) != plain:

        def keep_run_separation(match: re.Match[str]) -> str:
            opening, content, closing = match.groups()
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
