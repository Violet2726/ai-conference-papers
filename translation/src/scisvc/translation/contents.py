"""Render dotted leaders, contents entries and fixed section labels."""

import re
import unicodedata
from itertools import groupby, pairwise
from statistics import median

from scisvc.classification.rows import (
    normalize_text,
)
from scisvc.classification.surface import (
    plain_text,
)
from scisvc.text_shape import DOTTED_LEADERS_PATTERN, LAYOUT_TOKEN_PATTERN, PAIRED_TAG_PATTERN

BINARY_VALUES = {"Yes": "是", "No": "否"}


def contents_rows(words):
    """Find a column of single-line entries anchored to printed page numbers.

    A section label and a separately set folio must share one baseline with
    the title. Require several aligned leaders before including nearby
    top-level entries without leaders. Neither a decimal table nor a
    mathematical ellipsis alone establishes a contents column.
    """
    if sum(w[4] == "." for w in words) < 9 or any(len(w) < 6 for w in words):
        return
    rows = []
    for _, group in groupby(words, key=lambda w: w[5]):
        row = list(group)
        if len(row) < 3 or not re.fullmatch(r"(?:[A-Z]|\d+)(?:\.\d+)*\.?", row[0][4]):
            continue
        label, *title, page = row
        if not re.fullmatch("[0-9]{1,4}", page[4]) or not any(c.isalpha() for c in title[0][4]):
            continue
        height = page[3] - page[1]
        if not height or any(abs(w[1] + w[3] - page[1] - page[3]) > height * 0.6 for w in row):
            continue
        end = len(title)
        while end and title[end - 1][4] == ".":
            end -= 1
        if (
            title[0][0] - label[2] < 2
            or page[0] - title[end - 1][2] < height
            or len(title) != end
            and title[end][0] - title[end - 1][2] < 2
        ):
            continue
        rows.append((label, title[:end], page, len(title) - end >= 3))
    if sum(dotted for *_, dotted in rows) < 3:
        return
    right = median(page[2] for _, _, page, dotted in rows if dotted)
    column = sorted((r for r in rows if abs(r[2][2] - right) < 1), key=lambda r: r[2][1])
    if sum(dotted for *_, dotted in column) < 3 or any(
        int(a[4]) > int(b[4]) or not 0 < b[1] - a[3] < 2.5 * (a[3] - a[1])
        for (_, _, a, _), (_, _, b, _) in pairwise(column)
    ):
        return
    for label, title, page, _ in column:
        yield label, title, page


def _em_width(text: str) -> float:
    """Rough rendered width in em, for layout fill estimation only."""
    visible = LAYOUT_TOKEN_PATTERN.sub("", text)
    width = 0.0
    for char in visible:
        if char.isspace():
            width += 0.28
        elif unicodedata.east_asian_width(char) in {"W", "F"}:
            width += 1.0
        elif char in ".,:;!?'’":
            width += 0.35
        else:
            width += 0.5
    return width


def _render_dotted_leaders(source: str, translated: str) -> str:
    """Render contents leaders as fill that keeps one entry per line.

    BabelDOC groups a whole contents block into one paragraph and
    reflows it as prose: it ignores explicit line breaks and
    collapses spaced dot leaders (". . . .") to a single dot, so
    every entry runs together on one or two lines. Fullwidth-dot
    fill ("．．．．") survives its typesetting at near-full width
    (measured ~0.82em per dot against ~0.7em source leader
    spacing). The source leader length encodes the line width, so
    the fill count is the source count adjusted for how much the
    translated entry title shrank or grew; each entry then fills
    its line and the next entry wraps to a new line, as in the
    source layout. The width model is approximate, so alignment
    is near the source layout rather than exact.
    """
    source_leaders = list(DOTTED_LEADERS_PATTERN.finditer(source))
    dotted_entries = _contents_entries(source, minimum_entries=2, maximum_title_em=None)
    if source_leaders and not (
        len(dotted_entries) >= 2
        and all(DOTTED_LEADERS_PATTERN.search(title) for _index, title, _page in dotted_entries)
    ):
        # Mathematical ellipses use the same spaced-dot spelling, but
        # lack the alternating styled title/page-number structure of
        # a contents row. Preserve them exactly instead of stretching
        # them into line fill.
        return _fill_contents_entries(source, translated)
    translated_leaders = list(DOTTED_LEADERS_PATTERN.finditer(translated))
    if not translated_leaders:
        return _fill_contents_entries(source, translated)
    rebuilt: list[str] = []
    cursor = 0
    source_cursor = 0
    for index, match in enumerate(translated_leaders):
        dots = match.group().count(".")
        if index < len(source_leaders):
            source_match = source_leaders[index]
            source_segment = source[source_cursor : source_match.start()]
            source_cursor = source_match.end()
            translated_segment = translated[cursor : match.start()]
            shrink_em = _em_width(source_segment) - _em_width(translated_segment)
            dots += max(-dots + 3, min(30, round(shrink_em * 0.7 / 0.82)))
        rebuilt.append(translated[cursor : match.start()])
        rebuilt.append("．" * max(3, dots))
        cursor = match.end()
    rebuilt.append(translated[cursor:])
    return _fill_contents_entries(source, "".join(rebuilt))


_STYLE_RUN = re.compile(r"(<style[^>]*>)(.*?)(</style>)", re.S)


def _contents_entries(
    text: str, *, minimum_entries: int = 3, maximum_title_em: float | None = 32.0
) -> list[tuple[int, str, str]]:
    """Alternating title / page-number style runs of a contents block.

    BabelDOC groups a contents block into one paragraph whose style
    runs alternate entry title, page number, entry title, page
    number. Entries are only recognised when at least three such
    pairs appear with nondecreasing page numbers and short titles,
    which ordinary prose with styled numbers does not produce.
    """
    runs = list(_STYLE_RUN.finditer(text))
    entries: list[tuple[int, str, str]] = []
    index = 0
    while index + 1 < len(runs):
        title = runs[index].group(2)
        page = runs[index + 1].group(2).strip()
        if (
            page.isdecimal()
            and re.search(r"[A-Za-z\u3400-\u9fff]", title)
            and (maximum_title_em is None or _em_width(title) <= maximum_title_em)
            and "。" not in title
        ):
            entries.append((index, title, page))
            index += 2
        else:
            index += 1
    if len(entries) < minimum_entries:
        return []
    pages = [int(page) for _index, _title, page in entries]
    return entries if pages == sorted(pages) else []


def _fill_contents_entries(source: str, translated: str) -> str:
    """Fill contents entries that carry no dotted leaders.

    Top-level and appendix entries often have no leaders in the
    source: the gap to the right-aligned page number is whitespace
    the paragraph text does not encode, so the reflowed translation
    runs every entry together ("8 结论 40 A … 43 B …"). The same
    fullwidth-dot fill used for leader entries, sized to a typical
    single-column contents line, restores one entry per line. The
    source must show the same entry structure, so a translation
    cannot invent a contents block the paper does not have.
    """
    source_entries = _contents_entries(source)
    # Styled cross-references in prose can also have increasing numbers.
    # Only infer missing leaders from a sequence of section-labelled entries.
    if not source_entries or not all(
        re.match(r"^\s*(?:[A-Z]|[0-9]+)(?:\.\d+)*\.?\s+\S", title) for _, title, _ in source_entries
    ):
        return translated
    entries = _contents_entries(translated)
    if [(i, page) for i, _, page in entries] != [(i, page) for i, _, page in source_entries]:
        return translated
    runs = list(_STYLE_RUN.finditer(translated))
    fill_at = {index: page for index, _title, page in entries}
    rebuilt: list[str] = []
    cursor = 0
    for index, match in enumerate(runs):
        rebuilt.append(translated[cursor : match.start()])
        title = match.group(2)
        if index in fill_at and "．．．" not in title and not DOTTED_LEADERS_PATTERN.search(title):
            width = _em_width(title) + _em_width(fill_at[index])
            dots = max(3, min(48, round((40.0 - width) / 0.82)))
            title = title.rstrip() + " " + "．" * dots + " "
        rebuilt.append(match.group(1) + title + match.group(3))
        cursor = match.end()
    rebuilt.append(translated[cursor:])
    return "".join(rebuilt)


_STRUCTURAL_LABELS = {
    "theorem": "定理",
    "lemma": "引理",
    "proposition": "命题",
    "corollary": "推论",
    "definition": "定义",
    "proof": "证明",
    "remark": "注记",
    "example": "例",
    "exercise": "习题",
    "appendix": "附录",
    "algorithm": "算法",
    "figure": "图",
    "table": "表",
}


_STRUCTURAL_HEADING = re.compile(
    r"^(?:(?P<prefix>[A-Z](?:\.\d+)*|\d+(?:\.\d+)*)\.?\s+)?"
    r"(?P<label>" + "|".join(_STRUCTURAL_LABELS) + r")"
    r"(?:\s+(?P<number>[A-Z]|\d+(?:\.\d+)*[a-z]?))?\.?$",
    re.IGNORECASE,
)


_PROOF_HEADING = re.compile(
    r"^(?:(?P<prefix>[A-Z](?:\.\d+)*|\d+(?:\.\d+)*)\.?\s+)?"
    r"proof\s+of\s+(?P<label>theorem|lemma|proposition|corollary)"
    r"\s+(?P<number>\d+(?:\.\d+)*[a-z]?)\.?$",
    re.IGNORECASE,
)


def _translated_fixed_label(text: str, label: str = "") -> str | None:
    """Use stable, short labels for document structure without rewriting prose."""
    plain = plain_text(text)
    translations = {
        "abstract": "摘要",
        "keywords": "关键词",
        "references": "参考文献",
        "bibliography": "参考文献",
        "contents": "目录",
        "where": "其中",
        "acknowledgements": "致谢",
        "acknowledgments": "致谢",
    }
    if label == "list_item" and not LAYOUT_TOKEN_PATTERN.search(text):
        # Standalone flow-control labels occupy a single line of pseudocode.
        # Code outside a typeset instruction row keeps its original syntax.
        translations.update(
            {
                "end while": "结束循环",
                "end for": "结束循环",
                "end if": "结束分支",
                "else": "否则",
                "end": "结束",
            }
        )
    fixed = translations.get(normalize_text(plain))
    if fixed is None:
        proof = _PROOF_HEADING.match(plain)
        heading = _STRUCTURAL_HEADING.match(plain)
        if proof:
            prefix = f"{proof.group('prefix')}. " if proof.group("prefix") else ""
            label = _STRUCTURAL_LABELS[proof.group("label").casefold()]
            fixed = f"{prefix}{label} {proof.group('number')} 的证明"
        elif heading:
            prefix = f"{heading.group('prefix')}. " if heading.group("prefix") else ""
            label = _STRUCTURAL_LABELS[heading.group("label").casefold()]
            number = f" {heading.group('number')}" if heading.group("number") else ""
            fixed = f"{prefix}{label}{number}"
        else:
            return None
    if not PAIRED_TAG_PATTERN.search(text):
        return fixed
    # The row's paired rich-text tags are layout apparatus the
    # coverage gate requires back verbatim: returning the bare
    # translation for "<style>B.1. Lemma 1</style>" failed SAC at
    # Save PDF with PROTECTED_CONTENT_MISMATCH. Keep the tag
    # skeleton and engine placeholders, place the translation at
    # the first text segment, drop the remaining source text.
    pieces: list[str] = []
    placed = False
    cursor = 0
    apparatus = re.compile(PAIRED_TAG_PATTERN.pattern + r"|\{[vf]\d+\}", re.IGNORECASE)
    for match in apparatus.finditer(text):
        segment = text[cursor : match.start()]
        if segment.strip() and not placed:
            pieces.append(fixed)
            placed = True
        pieces.append(match.group(0))
        cursor = match.end()
    if not placed:
        pieces.append(fixed)
    return "".join(pieces)
