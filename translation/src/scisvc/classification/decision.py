"""Decide once whether a row needs translation, may be retained or must be preserved."""

import re
from dataclasses import dataclass

from scisvc.classification.annotations import (
    _has_inline_annotation,
    _has_residual_word_joined_to_identifier,
    _is_figure_annotation,
    _is_legal_notice,
    _is_proceedings_masthead,
    _is_pseudocode_block,
    _is_pseudocode_instruction_line,
    _is_split_residual_fragment,
    _is_venue_line,
    is_code_fragment,
)
from scisvc.classification.byline import byline_evidence
from scisvc.classification.citations import _is_bibliographic_reference
from scisvc.classification.math import (
    _FORMULA_PROSE_CONNECTORS,
    _has_prose_context_around_negative_value,
    _has_prose_context_around_unicode_minus,
    _is_math_only_fragment,
    _quoted_negative_code_assignment,
)
from scisvc.classification.people import (
    _PROSE_MARKERS,
    _is_author_name_fragment,
    _is_parenthetical_unit_label,
    has_readable_prose,
)
from scisvc.classification.signatures import (
    _is_author_list_fragment,
    _is_capitalized_phrase_list,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    plain_text,
)
from scisvc.json_input import strict_json
from scisvc.text_shape import (
    CAPTION_PREFIX,
    ENGINE_PLACEHOLDER_PATTERN,
    RICH_TAG_PATTERN,
    is_uppercase_heading,
)
from scisvc.vocabulary import (
    ABSTRACT_HEADINGS,
    COMMON_HEADINGS,
    HEADING_WORDS,
    RESIDUAL_ENGLISH_WORDS,
)

_CITED_METHOD_TABLE_LABEL = re.compile(
    r"\+\s*(?:"
    r"[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*|[-+][A-Za-z0-9]+)+"
    r"|[A-Z]{2,}[A-Za-z0-9]*(?:[-+][A-Za-z0-9]+)*"
    r"|[A-Z][A-Z0-9]{1,}"
    r")\s*\(\s*[A-Z][A-Za-z'’.-]*"
    r"(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'’.-]*))?"
    r",\s*(?:19|20)\d{2}[a-z]?\s*\)\s*"
)


# An isolated label may be an acronym or a namespace-qualified artifact name.
_IDENTIFIER_LABEL = re.compile(
    r"[A-Z][A-Z0-9]*(?:-[A-Z][A-Z0-9]*){1,3}"
    r"|[A-Za-z0-9_.-]+/[A-Za-z0-9*]+[._-][A-Za-z0-9_.+*-]+"
    # Mixed-case method symbols and compact axes / parameter lists.
    # A descriptive name, spaced list or prose with a verb is not a symbol.
    r"|[A-Z][a-z]+[A-Z]{2,}[0-9]*"
    r"|(?:[A-Z],){2,}[A-Z](?:,[A-Z][A-Za-z0-9_]*)*"
)


def _is_prompt_schema_example(text: str) -> bool:
    """Retain an object of placeholders only. A filled example can contain translatable prose."""
    if not text.startswith("{"):
        return False
    try:
        value = strict_json(text)
    except ValueError:
        return False
    if not isinstance(value, dict) or not value:
        return False
    for item in value.values():
        fields = item if isinstance(item, list) else [item]
        if not fields or not all(isinstance(v, str) and re.fullmatch("x{3,}", v) for v in fields):
            return False
    return True


_PRESERVE_EVIDENCE = frozenset(
    {
        "reference",
        "code",
        "no_prose",
        "annotation",
        "proceedings_masthead",
        "author_fragment",
    }
)


_HEADING_CONNECTORS = frozenset({"and", "of", "the", "for", "in", "on", "with", "via", "to"})


def _is_section_heading(plain: str) -> bool:
    """Recognize numbered or vocabulary-based section headings.

    Title-case headings such as "3 Model Architecture" contain no lowercase
    prose word, so a prose-only rule classified them as untranslatable and
    accepted the model echoing them unchanged.
    """
    text = re.sub(r"\s+", " ", plain).strip()
    numbered = re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+(.+)$", text)
    candidate = numbered.group(1) if numbered else text
    words = re.findall(r"[A-Za-z][A-Za-z-]*", candidate)
    if not 1 <= len(words) <= 8 or len(candidate) > 80:
        return False
    if re.search(r"[.!?;:]", candidate):
        return False
    content_words = [word for word in words if word.casefold() not in _HEADING_CONNECTORS]
    if not content_words:
        return False
    if numbered:
        return all(
            word.istitle() or word.isupper() or word.casefold() in _HEADING_CONNECTORS
            for word in words
        )
    return all(word.casefold() in HEADING_WORDS for word in content_words)


@dataclass(frozen=True, slots=True)
class RowClassification:
    evidence: str | None
    should_translate: bool = False

    @property
    def preserve(self) -> bool:
        """Only unambiguous non-prose bypasses translation."""
        return self.evidence in _PRESERVE_EVIDENCE

    @property
    def allows_unchanged(self) -> bool:
        """A weak name or fragment shape cannot excuse a heading or sentence."""
        return self.evidence is not None and not self.should_translate


def classify_row(text: str, layout_label: str = "") -> RowClassification:
    """Decide preservation, required translation and acceptable echoes together."""
    if layout_label == KEYWORD_LIST_LABEL:
        return RowClassification(None, True)
    if _is_bibliographic_reference(text, layout_label):
        return RowClassification("reference")
    plain = plain_text(text)
    if _quoted_negative_code_assignment(plain):
        return RowClassification("code")
    if _has_prose_context_around_negative_value(plain):
        return RowClassification(None, True)
    if is_code_fragment(text) or _is_pseudocode_block(text):
        return RowClassification("code")
    if (
        layout_label not in TITLE_LABELS
        and not layout_label.endswith("_caption")
        and _is_author_name_fragment(plain)
    ):
        return RowClassification("author_fragment")
    if _is_figure_annotation(text):
        return RowClassification("annotation")
    if layout_label in {"fallback_line", "table_cell"}:
        label = ENGINE_PLACEHOLDER_PATTERN.sub("_", RICH_TAG_PATTERN.sub("", text)).strip()
        # Short language codes, units and method IDs cannot safely be
        # expanded in isolation. Verified cell values route before this.
        if re.fullmatch(r"[A-Za-z]{2}", label) or _IDENTIFIER_LABEL.fullmatch(label):
            return RowClassification("no_prose")
    if _is_prompt_schema_example(plain):
        return RowClassification("no_prose")
    # Naked words need document evidence from the chart or table.
    # Tuples and identifier pairs have an explicit delimiter in the row.
    if layout_label == "fallback_line" and (
        re.fullmatch(
            r"\[[A-Z][A-Z0-9]+(?:,\s*[A-Z][A-Z0-9]+)+\]"
            r"|(?:\([a-z]\)\s*)?[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+\s*&(?:\s*[A-Z][A-Z0-9]*)?",
            plain,
        )
        or _CITED_METHOD_TABLE_LABEL.fullmatch(plain)
    ):
        return RowClassification("no_prose")
    if _has_inline_annotation(text) or _is_pseudocode_instruction_line(text):
        return RowClassification("short_fragment", True)
    if layout_label not in {"abandon", "author", "authors"} and _is_parenthetical_unit_label(text):
        return RowClassification(None, True)
    # A leading note sign is not an infix multiplication operator.
    # Keep name, institution and literal checks on the complete row.
    marked = layout_label in {"abandon", "table_footnote"} and re.match(
        r"^(?:[*∗†‡]|[0-9]{1,3})\s+([A-Za-z][a-z]+(?:\s+[a-z]{2,})+)[.]?$", plain
    )
    if _is_math_only_fragment(marked[1] if marked else text):
        return RowClassification("no_prose")
    if _has_residual_word_joined_to_identifier(text):
        return RowClassification("short_fragment", True)
    upper = is_uppercase_heading(text)
    split = _is_split_residual_fragment(text)
    if not (upper or split or has_readable_prose(text)):
        return RowClassification("no_prose")
    if _is_venue_line(text):
        return RowClassification("venue")
    if _is_proceedings_masthead(text):
        return RowClassification("proceedings_masthead")
    if _is_legal_notice(text):
        return RowClassification("legal")

    evidence = byline_evidence(text, layout_label)
    if marked and evidence in {None, "layout_abandon", "short_fragment"}:
        return RowClassification("short_fragment", True)
    if evidence not in {None, "short_fragment", "name_sequence"}:
        return RowClassification(evidence)
    if (
        evidence == "name_sequence"
        or CAPTION_PREFIX.match(plain)
        or layout_label in TITLE_LABELS
        or layout_label in ABSTRACT_HEADINGS
        or upper
        or _is_section_heading(plain)
        or re.sub(r"^[\s\d.()]+|[\s\d.()]+$", "", plain).casefold() in COMMON_HEADINGS
        or _is_author_list_fragment(plain)
        or _is_capitalized_phrase_list(plain)
        or any(word.casefold() in _PROSE_MARKERS for word in re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", plain))
    ):
        return RowClassification(evidence, True)

    words = re.findall(r"[A-Za-z]{2,}", plain)
    if evidence == "short_fragment":
        required = split or (len(words) == 1 and words[0].casefold() in RESIDUAL_ENGLISH_WORDS)
        return RowClassification(evidence, required)
    # Formula-only rows were handled above. A connector can be all that
    # remains visible between two inline expressions.
    required = (
        bool(ENGINE_PLACEHOLDER_PATTERN.search(text) and _FORMULA_PROSE_CONNECTORS.search(plain))
        or _has_prose_context_around_unicode_minus(plain)
        or (
            len(words) >= 2
            and (any(word.islower() for word in words) or bool(re.search(r"[.!?;:]", plain)))
        )
    )
    return RowClassification(None, required)
