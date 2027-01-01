"""Identify literal source material from typography, delimiters and parallel text."""

import re
from collections.abc import Sequence

from scisvc.text_shape import RICH_TAG_PATTERN

# A quoted literal string -- a prompt template, an example input, a
# command -- is a value the paper *uses*, not prose it *says*:
# translating it rewrites the artifact under discussion (CLIP's
# "A photo of a {label}, a type of pet." came back as Chinese with
# the slot itself translated). Two document-structure signals mark
# the literal reading, and either one protects the whole quoted span
# as one value:
#
# * Template morphology: the quoted text carries a substitution slot,
#   written with real braces in plain text ("{label}") or with the
#   engine placeholders that hide the brace glyphs in rich text
#   ("{v21}label{v24}"). The same placeholder sandwich outside quotes
#   is ordinarily formula-adjacent prose ("{v16}and{v17}"), so the
#   slot only counts inside quotes.
# * Typeset distinction: every character of the quoted content sits
#   in style runs other than the run carrying the opening quote.
#   Authors set literal strings in a distinct face (monospace for
#   prompts and code, italic for mentioned fragments) while scare
#   quotes and ordinary quotations stay in the prose face, so a run
#   boundary exactly at the quote is the typeset mention mark. The
#   style ids name runs, not fonts, and no font metadata reaches
#   this layer; the boundary itself is the available signal.
#
# Ordinary quoted prose therefore stays translatable: same-face
# content shares the opening quote's run, and a quotation containing
# a citation or number still has prose-face characters. A quoted
# passage spanning several sentences is prose even in a distinct
# face, so the typeset signal alone never protects one; a template
# slot is literal at any sentence count. Nested quotes are judged
# innermost-first by refusing content that itself contains a quote.
# Spacing restoration welds a space onto both sides of an engine
# placeholder ("{v1} label {v2}"), and flattening rich text inserts
# spaces at run boundaries; the slot morphology must survive both, or
# the same template is a protected value in one surface form and
# translatable prose in another.
_TEMPLATE_SLOT = re.compile(
    r"\{[vf]\d+\}\s*[A-Za-z][A-Za-z0-9_-]{1,40}\s*\{[vf]\d+\}"
    r"|\{(?![vf]\d+\})[A-Za-z_][\w ]{0,40}\}",
    re.IGNORECASE,
)


_RICH_TAG_PARTS = re.compile(r"<(/?)([a-z]+)\d*(?:\s+id\s*=\s*['\"](\d+)['\"])?\s*>", re.IGNORECASE)


_QUOTE_OPENERS = frozenset('“‘"')


_QUOTE_CLOSERS = frozenset('”’"')


_MAX_LITERAL_CHARS = 480


_MAX_TYPESET_LITERAL_CHARS = 200


# An inline specimen can be set off typographically rather than in
# quotes. Require the author to supply a quoted gloss in the same clause.
_GLOSS = re.compile(r'[,;:]([ \t][^,;:.?!“"\n]*+)[“"][^”"\n]+[”"]')
# "The word <italics>…</italics>" names the observed spelling.
# Do not infer a specimen from emphasis alone or freeze the rest of a run.
_KINDS = r"(?:word|token|lemma|lexeme|noun|verb)"
_SPELLING = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
_LEXEME = re.compile(
    rf"\b(?:the|of|for|given|target|source|example)\s+(?P<kind>{_KINDS})\s+",
    re.IGNORECASE,
)
_GLOSS_RELATION = re.compile(
    r"\b(?:translation|translated|gloss|means|reference of|rendered)\b", re.IGNORECASE
)


def specimen(label: str, value: str) -> str:
    """Read the exact spelling of a named, typeset lexical specimen."""
    if not re.fullmatch(_KINDS, label, re.IGNORECASE) or "<style " not in value:
        return ""
    plain = RICH_TAG_PATTERN.sub("", value).strip()
    return plain if _SPELLING.fullmatch(plain) else ""


def _literal_spans(
    visible_text: str,
    visible_offsets: Sequence[int],
    run_keys: list[tuple[tuple[str, str], ...]],
) -> list[tuple[int, int]]:
    def opener_at(index: int) -> bool:
        char = visible_text[index]
        if char not in _QUOTE_OPENERS:
            return False
        if index + 1 >= len(visible_text) or visible_text[index + 1].isspace():
            return False
        if char == "“":
            return True
        before = visible_text[index - 1] if index else " "
        return not (before.isalnum() or before in "_'’")

    def closer_at(index: int) -> bool:
        char = visible_text[index]
        if char not in _QUOTE_CLOSERS or visible_text[index - 1].isspace():
            return False
        if char == "’":
            after = visible_text[index + 1] if index + 1 < len(visible_text) else " "
            # An apostrophe inside a word ("don’t") never closes.
            return not (visible_text[index - 1].isalpha() and after.isalpha())
        return True

    spans: list[tuple[int, int]] = []
    for mention in _LEXEME.finditer(visible_text):
        start = mention.end()
        if start == len(visible_text):
            continue
        run = run_keys[start]
        # The *spelling*, not the article or the whole noun phrase, must
        # be set off from the naming word. Ignore which run owns the space.
        if not run or run in (run_keys[mention.start()], run_keys[mention.end("kind") - 1]):
            continue
        end = start + 1
        while end < len(run_keys) and run_keys[end] == run and end - start <= 64:
            end += 1
        if end - start > 64 or not _SPELLING.fullmatch(visible_text[start:end]):
            continue
        spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))
    for gloss in _GLOSS.finditer(visible_text):
        end = gloss.start()
        if (
            not end
            or not run_keys[end - 1]
            or run_keys[end - 1] == run_keys[end]
            or not _GLOSS_RELATION.search(gloss[1])
        ):
            continue
        start = end - 1
        while start and run_keys[start - 1] == run_keys[end - 1]:
            start -= 1
        before = start
        while before and visible_text[before - 1].isspace():
            before -= 1
        # Emphasis inside the surrounding prose is still translatable.
        if (
            end - start <= _MAX_TYPESET_LITERAL_CHARS
            and before
            and visible_text[before - 1] in ",:;"
            and not re.search(r'[.!?“”"]', visible_text[start:end])
        ):
            spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))

    index = 0
    while index < len(visible_text):
        if not opener_at(index):
            index += 1
            continue
        limit = min(len(visible_text), index + 2 + _MAX_LITERAL_CHARS)
        closing = next(
            (candidate for candidate in range(index + 2, limit) if closer_at(candidate)),
            None,
        )
        if closing is None:
            index += 1
            continue
        content = visible_text[index + 1 : closing]
        if not _is_literal_quote(content, run_keys[index], run_keys[index + 1 : closing]):
            index += 1
            continue
        first = index + 1 + (len(content) - len(content.lstrip()))
        last = closing - (len(content) - len(content.rstrip()))
        start = visible_offsets[first]
        end = visible_offsets[last - 1] + 1
        spans.append((start, end))
        index = closing + 1
    return sorted(spans)


_SEQUENCE_TOKEN = re.compile(r"\[\s*([A-Z][A-Z0-9_-]{1,31})\s*\]|<\s*([A-Z][A-Z0-9_-]{1,31})\s*>")


def serialized_input(content: str) -> bool:
    """Recognize a quoted sequence after the PDF engine restores slot glyphs."""
    tokens = [m.groups() for m in _SEQUENCE_TOKEN.finditer(content)]
    if len(tokens) < 3 or len(set(tokens)) < 2 or not _SEQUENCE_TOKEN.match(content.lstrip()):
        return False
    # A run of capitalized citations in quoted prose is insufficient.
    # Require a recurring field separator or a series of angle-tagged values.
    return content.count("|") >= 2 or sum(angle is not None for _, angle in tokens) >= 3


def sequence_tokens(text: str) -> tuple[str, ...]:
    """Preserve word boundaries, case, delimiters and every punctuation mark."""
    return tuple(re.findall(r"\w+|[^\w\s]", text))


def _is_literal_quote(
    content: str,
    opener_run: tuple[tuple[str, str], ...],
    content_runs: list[tuple[tuple[str, str], ...]],
) -> bool:
    stripped = content.strip()
    if not stripped or "\n" in content or not any(char.isalpha() for char in stripped):
        return False
    # A quote inside the content means this pair is the outer of a
    # nested pair (or a mismatched extraction); the inner pair is
    # judged on its own when the scan reaches it. An apostrophe
    # between letters is content, not a quote.
    for position, char in enumerate(content):
        if char in '“‘"”':
            return False
        if char == "’" and not (
            0 < position < len(content) - 1
            and content[position - 1].isalpha()
            and content[position + 1].isalpha()
        ):
            return False
    if _TEMPLATE_SLOT.search(content) or serialized_input(content):
        return True
    if len(stripped) > _MAX_TYPESET_LITERAL_CHARS:
        return False
    if re.search(r"[.!?]\s+[A-Z]", stripped):
        return False
    distinct_runs = {
        run for char, run in zip(content, content_runs, strict=True) if not char.isspace()
    }
    # The opening quote must itself sit in a prose run: an unstyled
    # quote glyph before styled content is as likely a font-fallback
    # extraction artifact around ordinary prose as a mention mark.
    return (
        bool(opener_run)
        and len(distinct_runs) <= 6
        and opener_run not in distinct_runs
        and any(distinct_runs)
    )


def _visible_stream(
    text: str,
) -> tuple[str, Sequence[int], list[tuple[tuple[str, str], ...]]]:
    if not RICH_TAG_PATTERN.search(text):
        return text, range(len(text)), [()] * len(text)
    visible_chars = []
    visible_offsets = []
    # The rich-tag stack around each visible character names the
    # typeset run it sits in; quoted-literal detection reads run
    # boundaries at quote marks from it. Slices can start mid-run,
    # so a closing tag with no matching opener is ignored rather
    # than treated as structure.
    visible_runs: list[tuple[tuple[str, str], ...]] = []
    tag_stack: list[tuple[str, str]] = []

    def append_visible(start: int, end: int) -> None:
        run = tuple(tag_stack)
        for offset in range(start, end):
            visible_chars.append(text[offset])
            visible_offsets.append(offset)
            visible_runs.append(run)

    cursor = 0
    for tag in RICH_TAG_PATTERN.finditer(text):
        append_visible(cursor, tag.start())
        parts = _RICH_TAG_PARTS.fullmatch(tag.group())
        if parts:
            closing = parts.group(1)
            name = parts.group(2).casefold()
            tag_id = parts.group(3) or ""
            if closing:
                for position in range(len(tag_stack) - 1, -1, -1):
                    if tag_stack[position][0] == name:
                        del tag_stack[position:]
                        break
            else:
                tag_stack.append((name, tag_id))
        cursor = tag.end()
    append_visible(cursor, len(text))
    return "".join(visible_chars), visible_offsets, visible_runs


def literal_source_values(text: str) -> list[str]:
    """The literal strings protect() would hide in ``text``.

    Validation exempts exactly these values, in the form restoration
    returns them, instead of re-deriving literal-ness from the
    translated surface -- where the quote marks are the model's, the
    style runs around them are gone, and flattening has inserted
    spaces at every run boundary. The judgement stays here, with the
    mechanism that hid the value from the model.
    """
    return [text[start:end] for start, end in literal_source_spans(text)]


def literal_source_spans(text: str) -> list[tuple[int, int]]:
    return _literal_spans(*_visible_stream(text))
