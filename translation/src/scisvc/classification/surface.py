"""Repair extraction seams, hyphenation and accidentally joined words using document evidence."""

import re
import unicodedata

from scisvc.classification.technical_terms import (
    attested_spacing,
    restore_spacing,
    word_offsets,
)
from scisvc.text_shape import (
    BRACKET_PIECES,
    ENGINE_PLACEHOLDER_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    LIST_GLYPHS,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    URL_PATTERN,
)

TITLE_LABELS = {"title"}


KEYWORD_LIST_LABEL = "keyword_list"


def _hyphen_attested(vocabulary, left: str, right: str) -> bool:
    """Whether a break hyphen is a compound's own, by document proof.

    The left side may itself be a hyphenated chain broken at its
    last hyphen ("state-of-the-art- based"): any suffix of the
    chain joined to the right word attesting intact ("art-based",
    "the-art-based", the full chain) proves this hyphen belongs to
    a compound rather than to the layout.
    """
    if vocabulary is None:
        return False
    parts = left.split("-")
    return any(
        vocabulary.attests_hyphenated("-".join(parts[index:]) + f"-{right}")
        for index in range(len(parts))
    )


_BREAK_LEFT = r"[^\W\d_][^\W_]*(?:-[^\W_]+)*"


def _break_hyphen(vocabulary, left: str, right: str) -> str:
    """Whether a layout break's hyphen belongs to the word: "-" or "".

    The one evidence rule for every break shape -- inside a row and
    at a slice seam alike. The document's own writing decides first:
    a compound attested hyphenated intact ("pre-training",
    "Fei-Fei", "ResNet-50") keeps its hyphen, and a word attested
    joined intact ("ConVIRT", hyphenated by the layout at its case
    boundary as "Con- VIRT") drops it. Unattested, only a plain
    word split into a lowercase fragment ("ev- idence",
    "Promo- tion") is a syllable split whose hyphen is layout;
    every other shape -- a capital or digit continuation
    ("HIDDEN- BENCH", "COVID- 19"), an identifier-shaped left side
    ("BERT- based"), a hyphenated chain broken at its last hyphen
    ("state-of-the-art- based") -- reads as a compound broken at
    its own hyphen, so the hyphen stays and only the break
    whitespace goes. Either way no break space survives.
    """
    if _hyphen_attested(vocabulary, left, right):
        return "-"
    if vocabulary is not None and vocabulary.attests_joined(left + right):
        return ""
    if (
        right[0].islower()
        and left.isalpha()
        and (left.islower() or (left.istitle() and len(left) > 1))
    ):
        return ""
    return "-"


def rejoin_line_break_hyphens(text: str, vocabulary=None) -> str:
    """Rejoin words split at line breaks by PDF extraction.

    "Promo- tion", "Salakhut- dinov", "Technical re- port": the
    hyphen-space is layout apparatus, and the lowercase fragment it
    leaves ("tion") otherwise reads as prose content -- on a real
    first page that single fragment disqualified a multi-affiliation
    footnote from retention and failed the whole task's coverage.
    The same break splits names and identifiers at their own
    boundaries ("Con- VIRT", "Fei- Fei", "ResNet- 50"); _break_hyphen
    decides each from the document's own writing, so no shape
    keeps the break space.

    The same rejoined form is what the model receives: asking the
    model to rejoin in the prompt still left a real "ev" fragment in
    a finished translation, so the split is undone deterministically
    before protection instead. Style tags may sit inside the break
    ("ev-</style> idence"); they are layout, preserved in place
    while the hyphen (when it is layout) and the break whitespace go.
    """

    # A URL slug is a literal identifier. A dictionary formed by
    # dehyphenating the document must never change the link target.
    if "://" in text or "doi:" in text.lower():
        text = URL_PATTERN.sub(lambda m: re.sub(r"(?<=-)\s+", "", m[0]), text)

    def rejoin(match: re.Match) -> str:
        left, first_tags, second_tags, right = match.groups()
        hyphen = _break_hyphen(vocabulary, left, right)
        return f"{left}{hyphen}{first_tags}{second_tags}{right}"

    return re.sub(
        rf"({_BREAK_LEFT})[-\u00ad]((?i:{RICH_TAG_PATTERN.pattern})*)\s+"
        rf"((?i:{RICH_TAG_PATTERN.pattern})*)([^\W_]+)",
        rejoin,
        text,
    )


_SEAM_LEFT = re.compile(rf"({_BREAK_LEFT})[-\u00ad]((?i:{RICH_TAG_PATTERN.pattern})*)$")


_SEAM_RIGHT = re.compile(rf"((?i:{RICH_TAG_PATTERN.pattern})*)([^\W_]+)")


def hyphenated_seam(first: str, second: str) -> tuple[re.Match[str], re.Match[str]] | None:
    """Recognize touching word fragments without looking through a formula or a list label."""
    if right := _SEAM_RIGHT.match(second):
        if left := _SEAM_LEFT.search(first):
            return left, right
    return None


_TAG_NAME = re.compile(r"<(/?)([A-Za-z][\w:-]*)\b[^>]*>")


def _seam_tags_fold(first_tags: str, second_tags: str) -> bool:
    """Whether seam tags are one style run closed and reopened.

    A slice ending "</style>" whose continuation opens "<style ...>"
    is the same run interrupted by the layout break, not two runs:
    folding the pair out of the joined word leaves the outer run
    continuous and balanced. Any other tag shape stays in place.
    """
    first = _TAG_NAME.findall(first_tags)
    second = _TAG_NAME.findall(second_tags)
    return (
        len(first) == 1
        and len(second) == 1
        and first[0][0] == "/"
        and second[0][0] == ""
        and first[0][1].casefold() == second[0][1].casefold()
    )


def join_continuation_slices(first: str, second: str, separator: str, vocabulary=None) -> str:
    """Join two layout slices of one paragraph at their seam.

    The seam is the same line break rejoin_line_break_hyphens undoes
    inside a row, one level up: a column or page break hyphenates a
    word across slices ("more of-" / "ten than not", "compro-" /
    "mises"), and joining the slices verbatim hands the model the
    layout hyphen inside the word -- with each slice's seam style
    tags markerised separately, the marker lands inside the word
    too ("super-<marker><marker>vision"). The slices therefore join
    as raw source first, the seam word is restored under the same
    evidence rule as a line break (_break_hyphen: the document's
    own hyphenated or joined writing decides, as CLIP attests
    "pre-training" and "ConVIRT"), a close-and-reopen style pair
    at the seam folds away, and only then is the joined paragraph
    protected once. Non-hyphen seams join with the caller's
    separator unchanged.
    """
    first = first.rstrip()
    second = second.lstrip()
    if separator or not (seam := hyphenated_seam(first, second)):
        return first + separator + second
    left, right = seam
    left_word, first_tags = left.groups()
    second_tags, right_word = right.groups()
    hyphen = _break_hyphen(vocabulary, left_word, right_word)
    tags = "" if _seam_tags_fold(first_tags, second_tags) else first_tags + second_tags
    return first[: left.start()] + left_word + hyphen + tags + right_word + second[right.end() :]


_GLUED_SUFFIXES = (
    "ingly",
    "ing",
    "ed",
    "es",
    "s",
    "er",
    "ers",
    "ly",
    "tion",
    "ness",
    "ment",
    "ity",
    "ies",
)


# Never repair word breaks inside addresses, markup or placeholders.
# A single "name:1" or "item.2" can be an identifier. A colon
# introducing consecutive sentence-sized items proves list structure.
_ATTACHED_ITEM = re.compile(r"(?<=[a-z]{3})([:.])(\d{1,3})\.(?=\s+[A-Z][a-z])")


_ROW_APPARATUS = re.compile(
    rf"{ENGINE_PLACEHOLDER_PATTERN.pattern}|{MARKER_PATTERN.pattern}|(?i:{URL_PATTERN.pattern})"
)
# Leave the second slot available as the first operand of the next pair.
_EXPRESSION_PAIR = re.compile(
    rf"({ENGINE_PLACEHOLDER_PATTERN.pattern}),(?=({ENGINE_PLACEHOLDER_PATTERN.pattern}))"
)
_LEFT_PROSE = re.compile(r"(?:\b[A-Za-z]{1,24} ){2,3}$")
_RIGHT_PROSE = re.compile(r"(?: [A-Za-z]{1,24}\b){2,3}")
_ANCHOR_WORD = re.compile(r"\b[A-Za-z]{2,}\b")


class DocumentVocabulary:
    """The source document's own words, as glue-repair evidence.

    BabelDOC's paragraph builder sometimes joins visual lines without
    the space between them, so a whole cluster reaches the model
    glued: "Inaddition tostudyingthe average performance ofzero-shot
    CLIP" (CLIP p9, every line join in the paragraph). The PDF text
    layer itself carries the spaces, so the document is the evidence
    for restoring them -- the same proof pattern as the
    placeholder-absorbed comma. A token is split only when it is not
    itself a document word (nor a regular inflection of one), exactly
    one segmentation into document words has its spaced phrase
    actually occurring in the document text, and every part is a
    document word. Anything unproven stays glued: a legitimate
    compound the document uses once ("inside", "readable") is a
    document word and kept, and one the document never uses has no
    spaced phrase to prove a split. Retained rows never pass through
    here, so their byte-identical return is untouched.

    The same lost word boundary glues prose onto engine
    placeholders ("tricks{v4}and", "{v1}We used values"): the
    placeholder hides a citation or formula that stood between
    words, so a letter directly against it is a dropped space,
    restored deterministically. Style tags are not spaced this
    way -- a tag boundary can sit inside a number ("2<style>.</
    style>0"), where the protection layer, not spacing, owns the
    repair.
    """

    def __init__(self, spaced_text: str = "", words: frozenset[str] = frozenset()):
        self._spaced_text = spaced_text
        # Match a complete printed block and its position in intermediate
        # parts, where link annotations and page numbers may have changed.
        self.fixed_layout: set[tuple[float, float, float, float, str]] = set()
        self.prefixes: set[tuple[str, str]] = set()
        self.parameters: dict[str, str] = {}
        # A tall matrix can separate the two prose halves of one printed
        # sentence. Record both neighbours without flattening any entry.
        self._matrix_edges = set()
        if "⎡" in spaced_text or "\uf8ee" in spaced_text:
            printed = spaced_text.translate(BRACKET_PIECES)
            for matrix in re.finditer(r"⎡[^⎡⎤]{1,320}⎣[^⎡⎤]{1,320}⎤[^⎡⎤]{0,40}⎦", printed):
                left = printed[max(0, matrix.start() - 80) : matrix.start()].rstrip()
                right = printed[matrix.end() : matrix.end() + 80].lstrip(" ⊤ᵀ")
                self._matrix_edges.add((left, right))
        self._words = words
        self._cache: dict[str, str] = {}
        self._column_breaks: dict[str, tuple[str, str, str]] = {}
        self._compact = spaced_text.replace(" ", "")
        self._offsets = word_offsets(spaced_text)
        self._names: set[str] = set()
        self._name_pattern: re.Pattern[str] | None = None

    @staticmethod
    def prefix_key(marker: str, prose: str) -> tuple[str, str] | None:
        prefix = "".join(unicodedata.normalize("NFKC", prose).split())[:12]
        minimum = 3 if marker in LIST_GLYPHS else 12
        return (marker, prefix) if len(prefix) >= minimum else None

    def layout_prefix(self, text: str, label: str, formulas: dict[str, str]) -> str:
        """Leave a proven margin label outside both translation and repair."""
        if not self.prefixes:
            return ""
        slot = ENGINE_PLACEHOLDER_PATTERN.match(text)
        if not slot or text.count(slot[0]) != 1 or slot[0] not in formulas:
            return ""
        marker = formulas[slot[0]].strip()
        labels = (
            {"plain text", "list_item"} if marker in LIST_GLYPHS else {"abandon", "table_footnote"}
        )
        if label not in labels:
            return ""
        body = RICH_TAG_PATTERN.sub("", text[slot.end() :])
        body = ENGINE_PLACEHOLDER_PATTERN.sub(lambda m: formulas.get(m[0], m[0]), body)
        key = self.prefix_key(marker, body)
        return slot[0] if key and key in self.prefixes else ""

    @classmethod
    def from_document_text(cls, raw_text: str) -> "DocumentVocabulary":
        # Line-break hyphenation is layout: rejoin before reading
        # words, or "percep- tion" hides "perception" from the
        # vocabulary and the intact word looks splittable.
        text = re.sub(r"([A-Za-z])-\s*\n\s*([a-z])", r"\1\2", raw_text)
        spaced = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).lower()
        spaced = re.sub(r"[\u2010\u2011]", "-", spaced)
        # Single letters the document writes as words ("a", "I")
        # are vocabulary too: a glued cluster containing one
        # ("Inallbutafewcases") could never segment while every
        # part had to be two letters, so it reached the model
        # whole. The spaced-phrase proof still guards the split.
        words = frozenset(re.findall(r"[a-z]{2,}|\b[a-z]\b", spaced))
        return cls(spaced, words)

    def matrix_between(self, first: str, second: str) -> bool:
        """Both prose edges must touch the same fenced expression in the PDF."""
        if not self._matrix_edges:
            return False
        left = re.search(r"\b(?:[a-zA-Z]+ ){1,3}[a-zA-Z]+$", MARKER_PATTERN.sub(" ", first).strip())
        right = re.match(r"[a-z]+(?: [a-z]+){1,3}", MARKER_PATTERN.sub(" ", second).strip())
        return bool(
            left
            and right
            and any(
                a.endswith(left[0].lower()) and b.startswith(right[0])
                for a, b in self._matrix_edges
            )
        )

    def matrix_lead(self, following: str) -> str | None:
        """Only an unambiguous, bounded list introduction can cross a batch."""
        edge = re.match(r"[a-z]+(?: [a-z]+){1,3}", following)
        if not edge:
            return None
        leads = {
            intro[1] if (intro := re.search(r"[•◦▪]\s+([a-z]+(?: [a-z]+){1,5})$", left)) else None
            for left, right in self._matrix_edges
            if right.startswith(edge[0])
        }
        return next(iter(leads)) if len(leads) == 1 else None

    def register_column_breaks(self, layouts) -> None:
        """A paragraph continuing from a previous page may also cross a column.

        The two edges can arrive in unrelated callbacks. Use unique line
        contexts, physical column order and a spelling independently attested
        in this document. A new sentence starts with the complete name in
        the next column. A word inside an open clause stays on the left.
        """
        for height, blocks in layouts:
            for x, y, r, b, body, *_ in blocks:
                if b < height * 0.65 or not body.rstrip().endswith("-"):
                    continue
                end = re.search(
                    r"\b[A-Za-z]+ [A-Za-z]+(?:[)]?[.!?])? ([A-Za-z]{3,})-$", body.rstrip()
                )
                if not end or self._spaced_text.count(end[0].lower()) != 1:
                    continue
                matches = []
                for u, v, w, _, other, *_ in blocks:
                    if not (
                        r <= u < r + (r - x) * 0.4 and v < y and 0.8 < (w - u) / (r - x) < 1.25
                    ):
                        continue
                    start = re.match(r"([A-Za-z]{2,}) [a-z]+ [a-z]+ [a-z]+\b", other)
                    if (
                        start
                        and self._spaced_text.count(start[0].lower()) == 1
                        and self.attests_joined(end[1] + start[1])
                        and not self.attests_hyphenated(end[1] + "-" + start[1])
                    ):
                        matches.append(start)
                if len(matches) == 1:
                    start = matches[0]
                    prefix, suffix = end[1], start[1]
                    begins = end[0][: -len(prefix) - 1].rstrip().endswith((".", "?", "!"))
                    self._column_breaks[end[0]] = (
                        start[0],
                        prefix if begins else "",
                        "" if begins else suffix,
                    )

    def bind_overprint(self, text: str, readings: dict[str, str]) -> str:
        """Recover a broken word when a detached accent lands inside it.

        The PDF's independent text order must show the entire joined
        phrase followed by that exact accent and operand, exactly once.
        """
        if not self._spaced_text or "-{" not in text:
            return text

        def bind(m):
            prefix, mark, phrase, base = m.groups()
            accent = readings.get(mark, "")
            value = readings.get(base, "")
            if (
                len(accent) != 1
                or unicodedata.category(accent) not in {"Lm", "Sk", "Mn"}
                or not value
            ):
                return m[0]
            proof = unicodedata.normalize("NFKC", prefix + phrase + " " + accent + value).lower()
            if self._spaced_text.count(" ".join(proof.split())) != 1:
                return m[0]
            return prefix + phrase + " " + mark + base

        slot = ENGINE_PLACEHOLDER_PATTERN.pattern
        return re.sub(rf"\b([a-zA-Z]+)-({slot})\s*([a-z]+(?: [a-z]+)*)\s*({slot})", bind, text)

    def separate_expressions(self, text: str, readings: dict[str, str]) -> str:
        """Expose a clause comma only when corroborated by the PDF text layer.

        A pair of indexed readings can supply its own context. Short variables
        need surrounding prose. Include a parenthetical in that proof verbatim,
        with all its glyphs, so a function call cannot silently disappear.
        """
        if "},{" not in text or not self._spaced_text:
            return text

        def expand(value: str) -> str:
            printed = ENGINE_PLACEHOLDER_PATTERN.sub(lambda m: readings.get(m[0], m[0]), value)
            return unicodedata.normalize("NFKC", printed).lower()

        def split(pair):
            separated = pair[0] + " "
            if readings:
                if not (readings.get(pair[1]) and readings.get(pair[2])):
                    return pair[0]
                if "," in readings[pair[1]] + readings[pair[2]]:
                    witness = expand(separated + pair[2])
                    if expand(pair[0] + pair[2]) not in self._spaced_text and re.search(
                        r"(?<!\w)" + re.escape(witness) + r"(?!\w)", self._spaced_text
                    ):
                        return separated
                    return pair[0]

                # Locate the whole printed neighbourhood, including other list
                # members, operators and parentheses. Ignore internal glyph
                # spacing for lookup only. Use the paper's own comma spacing.
                before = RICH_TAG_PATTERN.sub("", text[max(0, pair.start() - 128) : pair.start()])
                after = RICH_TAG_PATTERN.sub("", text[pair.end(2) : pair.end(2) + 128])
                left = list(_ANCHOR_WORD.finditer(before))
                right = list(_ANCHOR_WORD.finditer(after))
                if len(left) < 2 or len(right) < 2:
                    return pair[0]
                prefix = expand(before[left[-2].start() :] + pair[1])
                suffix = expand(pair[2] + after[: right[1].end()])
                key = "".join((prefix + "," + suffix).split())
                if ENGINE_PLACEHOLDER_PATTERN.search(key):
                    return pair[0]
                printed = attested_spacing(key, self._spaced_text, self._compact, self._offsets)
                gap = printed.split(",")[prefix.count(",") + 1]
                return separated if gap.startswith(" ") else pair[0]

            # Without readings only immediate prose on both sides can
            # establish a pair. All matching passages must agree.
            left = _LEFT_PROSE.search(text, max(0, pair.start() - 75), pair.start())
            right = _RIGHT_PROSE.match(text, pair.end(2))
            if not left or not right:
                return pair[0]
            spans = re.findall(
                re.escape(left[0].lower()) + r"(.{1,40}?)" + re.escape(right[0].lower()),
                self._spaced_text,
            )
            if spans and all(re.fullmatch(r"[^,\s]+, [^,\s]+", span) for span in spans):
                return separated
            return pair[0]

        return _EXPRESSION_PAIR.sub(split, text)

    def register_names(self, entries: list[dict[str, str]], prose: str) -> None:
        """Recognize retained names only in a spelling attested in this paper."""
        text = " ".join(prose.split())
        names = {
            entry["tgt"]
            for entry in entries
            if entry["src"].casefold() == entry["tgt"].casefold()
            and re.fullmatch(r"[A-Z][a-z]+(?: [A-Z][a-z]+)+", entry["tgt"])
            and re.search(rf"\b{re.escape(entry['tgt'])}\b", text)
        }
        if not names - self._names:
            return
        self._names.update(names)
        variants = "|".join(
            re.escape(name.lower()) for name in sorted(self._names, key=len, reverse=True)
        )
        self._name_pattern = re.compile(rf"(?<![\w/-])(?:{variants})(?![\w/-])")

    def restore_names(self, text: str) -> str:
        if self._name_pattern is None:
            return text
        return self._name_pattern.sub(lambda m: m[0].title(), text)

    def attests_hyphenated(self, compound: str) -> bool:
        """Whether the document writes this compound hyphenated intact.

        The proof a layout hyphen is the compound's own: the
        hyphenated form occurs as a whole word in the document
        text. A hyphenated line break cannot attest itself --
        from_document_text rejoins those before reading -- so only
        intact occurrences count.
        """
        if not self._spaced_text:
            return False
        return re.search(rf"\b{re.escape(compound.lower())}\b", self._spaced_text) is not None

    def attests_joined(self, word: str) -> bool:
        """Whether the document writes this word joined, no hyphen.

        The mirror proof: a name hyphenated by the layout at its
        case boundary ("Con- VIRT") is restored joined when the
        document writes "ConVIRT" intact elsewhere. Consulted only
        after attests_hyphenated fails, so a compound the document
        writes both ways keeps its hyphen; and a capital or digit
        continuation cannot attest itself, because from_document_text
        rejoins only lowercase breaks before reading.
        """
        if not self._spaced_text:
            return False
        return (
            self._is_document_word(word.lower())
            or " " in self._restore_token(word)
            or re.search(rf"\b{re.escape(word.lower())}\b", self._spaced_text) is not None
        )

    def restore_glued_spaces(self, text: str, readings: dict[str, str] | None = None) -> str:
        pieces: list[str] = []
        cursor = 0
        for apparatus in _ROW_APPARATUS.finditer(text):
            pieces.append(self._restore_segment(text[cursor : apparatus.start()]))
            pieces.append(apparatus.group(0))
            cursor = apparatus.end()
        pieces.append(self._restore_segment(text[cursor:]))
        restored = "".join(pieces)
        if self.parameters and "</style>" in restored:
            # Only a complete printed name occupying its own style run.
            restored = re.sub(
                r"(?<=>)(\s*)([a-zA-Z][a-zA-Z0-9]*(?: [a-zA-Z0-9]+)+)(\s*)(?=</style>)",
                lambda m: m[1] + self.parameters.get(m[2], m[2]) + m[3],
                restored,
            )
        # A letter welded to an engine placeholder is the same
        # dropped word boundary (see the class docstring); the
        # placeholder's value stood between words in the source.
        restored = re.sub(r"(?<=[A-Za-z])(\{[vf]\d+\})", r" \1", restored)
        restored = re.sub(r"(\{[vf]\d+\})(?=[A-Za-z])", r"\1 ", restored)
        if "},{" in restored:
            restored = self.separate_expressions(restored, readings or {})
        # A style run welded to a following capital is the same
        # boundary one layer down: the section number or footnote
        # marker's run ends where the next word begins
        # ("<style>3.1</style>Encoder:", "Vaswani<style>*</style>
        # Google"). A lowercase continuation can be a word split
        # by the style boundary itself ("super</style>vision")
        # and stays welded.
        for ending, (opening, prefix, tail) in self._column_breaks.items():
            # Inside a single callback the ordinary continuation join has
            # already consumed the hyphen. Touch only independent outer edges.
            if restored.rstrip().removesuffix("</style>").endswith(ending):
                removed = " " + prefix + "-" if prefix else "-"
                restored = re.sub(re.escape(removed) + r"(?=(?:</style>)?\s*$)", tail, restored)
            if re.match(r"^\s*(?:<style [^>]+>)?" + re.escape(opening) + r"\b", restored):
                restored = re.sub(
                    r"^(\s*(?:<style [^>]+>)?)" + (tail + " " if tail else ""),
                    r"\g<1>" + prefix,
                    restored,
                )
        return re.sub(
            r"(</(?:style|b|i|u|em|strong|span|a|sup|sub)\d*\s*>)(?=[A-Z])",
            r"\1 ",
            restored,
        )

    def _restore_segment(self, segment: str) -> str:
        if ":1." in segment:
            items = _ATTACHED_ITEM.findall(segment)
            if (
                len(items) >= 2
                and items[0] == (":", "1")
                and all(mark == "." and n == str(i) for i, (mark, n) in enumerate(items[1:], 2))
            ):
                segment = _ATTACHED_ITEM.sub(r"\1 \2.", segment)
        return self.restore_names(restore_spacing(segment, self._restore_token))

    def _is_document_word(self, lowered: str) -> bool:
        if lowered in self._words:
            return True
        for suffix in _GLUED_SUFFIXES:
            if lowered.endswith(suffix) and len(lowered) - len(suffix) >= 3:
                stem = lowered[: -len(suffix)]
                if (
                    stem in self._words
                    or stem + "e" in self._words
                    or (suffix == "ies" and stem + "y" in self._words)
                ):
                    return True
        return False

    def _restore_token(self, token: str) -> str:
        cached = self._cache.get(token)
        if cached is not None:
            return cached
        restored = token
        if (
            4 <= len(token) <= 64
            and any(c.isalpha() for c in token)
            and not self._is_document_word(token.lower())
        ):
            restored = attested_spacing(token, self._spaced_text, self._compact, self._offsets)
        self._cache[token] = restored
        return restored


def plain_text(text: str) -> str:
    """Row text with engine markup removed, whitespace collapsed.

    Style tags, formula placeholders, and protection markers are
    layout apparatus, not content; every classifier below reads the
    same plain form so a row cannot be a reference in one check and
    prose in another because the two stripped markup differently.
    """
    # A marker inside a word ("Schl[[V1]]uter", where the hidden
    # fragment is an accented letter) split one name into two
    # tokens; rejoin letter-flanked markers before stripping the
    # rest, which hide whole values and keep their word boundary.
    # Markers stack when style and formula placeholders coincide
    # ("D[[V1]][[V1]]epartement"), so a whole run rejoins.
    plain = re.sub(
        rf"(?<=[^\W\d_])(?:{MARKER_PATTERN.pattern})+(?=[a-zà-ÿ])",
        "",
        text,
    )
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = LAYOUT_TOKEN_PATTERN.sub(" ", plain)
    return rejoin_line_break_hyphens(re.sub(r"\s+", " ", plain).strip())
