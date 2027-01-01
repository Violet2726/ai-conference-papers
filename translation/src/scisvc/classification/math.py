"""Identify mathematical operators, signed quantities and formula-only fragments."""

import re

from scisvc.classification.people import _PROSE_MARKERS
from scisvc.text_shape import (
    LAYOUT_TOKEN_PATTERN,
    OPTIMIZER_PATTERN,
    UNMAPPED_CID_PATTERN,
    formula_calls,
)

_MATH_PROSE_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "because",
        "be",
        "by",
        "compute",
        "each",
        "all",
        "every",
        "for",
        "from",
        "given",
        "if",
        "in",
        "is",
        "it",
        "let",
        "not",
        "of",
        "on",
        "or",
        "since",
        "such",
        "that",
        "the",
        "then",
        "these",
        "this",
        "those",
        "therefore",
        "to",
        "thus",
        "hence",
        "truncation",
        "normalization",
        "when",
        "where",
        "which",
        "while",
        "use",
        "uses",
        "with",
    }
)


_FORMULA_PROSE_CONNECTORS = re.compile(
    r"\b(?:if|for|where|when|while|given|suppose|assume|let|every|each|any|all|compute|use|uses)\b",
    re.IGNORECASE,
)


def _has_math_prose_word(text: str) -> bool:
    for match in re.finditer(r"[A-Za-z]{2,}", text):
        word = match.group()
        if word.casefold() not in _MATH_PROSE_WORDS:
            continue
        if word.islower():
            return True
        before = text[match.start() - 1] if match.start() else " "
        after = text[match.end() :]
        prose_boundary = (
            not after
            or after[0].isspace()
            or (after[0] in ",.:;" and len(after) > 1 and after[1].isspace())
        )
        if before.isspace() and prose_boundary:
            return True
    return False


def _quoted_span_containing(text: str, start: int, end: int) -> tuple[int, int] | None:
    for quote in ("'", '"', "`"):
        positions = [match.start() for match in re.finditer(rf"(?<!\\){re.escape(quote)}", text)]
        if span := next(
            (
                (opening, closing)
                for opening, closing in zip(positions[::2], positions[1::2], strict=False)
                if opening < start < end < closing
            ),
            None,
        ):
            return span
    return None


def _quoted_negative_code_assignment(text: str) -> bool:
    negative = re.search(r"[-−]\s*\d+(?:\.\d+)?", text)
    if not negative:
        return False
    quoted = _quoted_span_containing(text, negative.start(), negative.end())
    if not quoted:
        return False
    opening, closing = quoted
    if not re.fullmatch(r"\s*[-−]\s*\d+(?:\.\d+)?\s*°\s*[CF]\s*", text[opening + 1 : closing]):
        return False
    return bool(
        re.fullmatch(
            r"\s*(?:(?:const|let|var)\s+)?[A-Za-z_$][\w$]*\s*(?:=|:=|<-)\s*",
            text[:opening],
        )
        and re.fullmatch(r"\s*;?\s*", text[closing + 1 :])
    )


def _has_prose_context_around_negative_value(text: str) -> bool:
    negative = re.search(r"[-−]\s*\d+(?:\.\d+)?", text)
    if not negative:
        return False
    if negative.start() and (
        text[negative.start() - 1].isalnum() or text[negative.start() - 1] in "_-"
    ):
        # A hyphen inside identifiers such as CIFAR-100 is not a signed
        # numeric value, nor is x-3 an English prose quantity.
        return False
    quoted = _quoted_span_containing(text, negative.start(), negative.end())
    if quoted and _quoted_negative_code_assignment(text):
        return False
    if quoted:
        opening, closing = quoted
        prose_text = text[:opening] + " " + text[closing + 1 :]
        context = prose_text
    else:
        prose_text = text
        context = text[: negative.start()] + " " + text[negative.end() :]
    words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", context)
    prose_words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", prose_text)
    code_declaration = bool(re.match(r"\s*(?:const|let|var)\s+", text, re.IGNORECASE))
    auxiliary_markers = {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
    }
    has_prose_marker = (
        any(
            word.casefold() in _PROSE_MARKERS and word.casefold() not in auxiliary_markers
            for word in prose_words
        )
        and not code_declaration
    )
    has_article_before_value = bool(
        re.search(r"\b(?:a|an|the)\s*$", text[: negative.start()], re.IGNORECASE)
    )
    named_assignment = bool(re.search(r"\b[A-Za-z][A-Za-z-]{3,}\s*=\s*$", text[: negative.start()]))
    code_terminator = bool(re.search(r";\s*$", text))
    unit = re.search(r"°\s*[CF]\b", text)
    has_prose_after_unit = bool(unit and re.search(r"[A-Za-zΑ-ωϐ-ϖ]{2,}", text[unit.end() :]))
    has_unit_context = bool(unit) and (
        has_prose_marker
        or has_article_before_value
        and has_prose_after_unit
        or named_assignment
        and not code_declaration
        and not code_terminator
    )
    if re.search(r"[←=<>≤≥∈∑∏∫±×÷/^_ˆ]", text):
        return has_unit_context
    return (
        has_prose_marker or len([word for word in words if len(word) > 1]) > 1 or has_unit_context
    )


def _matching_parenthesis(text: str, index: int, direction: int) -> int | None:
    opening, closing = (")", "(") if direction < 0 else ("(", ")")
    depth = 0
    for position in range(index, -1, -1) if direction < 0 else range(index, len(text)):
        char = text[position]
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return position
    return None


def _read_math_atom_left(text: str, end: int) -> tuple[int, int] | None:
    while end > 0 and text[end - 1].isspace():
        end -= 1
    if not end:
        return None
    if text[end - 1] == ")":
        opening = _matching_parenthesis(text, end - 1, -1)
        if opening is None:
            return None
        start = opening
        identifier_end = opening
        while identifier_end > 0 and text[identifier_end - 1].isspace():
            identifier_end -= 1
        identifier_start = identifier_end
        while identifier_start > 0 and (
            text[identifier_start - 1].isalnum() or text[identifier_start - 1] == "_"
        ):
            identifier_start -= 1
        # Only an identifier immediately adjacent to "(" belongs to the
        # function atom; a separated label like "Difference (x+y)" remains
        # prose context outside the equation.
        if identifier_start < identifier_end and identifier_end == opening:
            start = identifier_start
        return start, end
    if not (text[end - 1].isalnum() or text[end - 1] == "_"):
        return None
    start = end
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        start -= 1
    sign = start - 1
    while sign >= 0 and text[sign].isspace():
        sign -= 1
    if (
        sign >= 0
        and text[sign] in "−-"
        and (sign == 0 or not (text[sign - 1].isalnum() or text[sign - 1] == "_"))
    ):
        start = sign
    return start, end


def _read_math_atom_right(text: str, start: int) -> tuple[int, int] | None:
    while start < len(text) and text[start].isspace():
        start += 1
    if start == len(text):
        return None
    operand_start = start
    atom_start = start
    if text[atom_start] in "−-":
        atom_start += 1
        while atom_start < len(text) and text[atom_start].isspace():
            atom_start += 1
        if atom_start == len(text):
            return None
    if text[atom_start] == "(":
        closing = _matching_parenthesis(text, atom_start, 1)
        if closing is None:
            return None
        end = closing + 1
    else:
        if not (text[atom_start].isalnum() or text[atom_start] == "_"):
            return None
        end = atom_start
        while end < len(text) and (text[end].isalnum() or text[end] == "_"):
            end += 1
        call_opening = end
        while call_opening < len(text) and text[call_opening].isspace():
            call_opening += 1
        if call_opening < len(text) and text[call_opening] == "(":
            closing = _matching_parenthesis(text, call_opening, 1)
            if closing is None:
                return None
            end = closing + 1
    # Comma-separated indices are one operand: max_{j,k} v_{ijk}.
    while True:
        comma = end
        while comma < len(text) and text[comma].isspace():
            comma += 1
        if comma == len(text) or text[comma] != ",":
            break
        next_start = comma + 1
        while next_start < len(text) and text[next_start].isspace():
            next_start += 1
        next_atom = _read_math_atom_right(text, next_start)
        if next_atom is None or len(text[next_atom[0] : next_atom[1]]) != 1:
            break
        end = next_atom[1]
    return operand_start, end


def _unicode_minus_operands(text: str) -> tuple[tuple[int, int], int, tuple[int, int]] | None:
    for minus in (index for index, char in enumerate(text) if char == "−"):
        left = _read_math_atom_left(text, minus)
        right = _read_math_atom_right(text, minus + 1)
        if left and right:
            return left, minus, right
    return None


def _binary_math_context(text: str) -> str:
    spans = []
    for match in re.finditer(r"[+−]", text):
        if match.group() == "−" and re.match(
            r"\s*\d+(?:\.\d+)?\s*°\s*[CF]\b",
            text[match.end() :],
            re.IGNORECASE,
        ):
            continue
        left = _read_math_atom_left(text, match.start())
        right = _read_math_atom_right(text, match.end())
        if left and right:
            spans.append((left[0], right[1]))
    if not spans:
        return text
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    masked = list(text)
    for start, end in merged:
        masked[start:end] = " " * (end - start)
    return "".join(masked)


def _preceding_identifier(text: str, position: int) -> tuple[str, int] | None:
    while position > 0 and text[position - 1].isspace():
        position -= 1
    end = position
    while position > 0 and (text[position - 1].isalnum() or text[position - 1] == "_"):
        position -= 1
    if position == end:
        return None
    return text[position:end], position


def _repeated_function_difference(
    text: str,
    left: tuple[int, int],
    minus: int,
    right: tuple[int, int],
) -> tuple[int, int] | None:
    left_text = text[left[0] : left[1]].strip()
    right_text = text[right[0] : right[1]].strip()
    call_name = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*\(")
    left_call = call_name.match(left_text)
    right_call = call_name.match(right_text)
    if left_call and right_call and left_call.group(1).casefold() == right_call.group(1).casefold():
        return left[0], right[1]

    function = _preceding_identifier(text, left[0])
    if not function or right_text.casefold() != function[0].casefold():
        return None
    right_argument = _read_math_atom_right(text, right[1])
    if not right_argument:
        return None
    return function[1], right_argument[1]


def _contains_prose_marker(text: str) -> bool:
    for match in re.finditer(r"[A-Za-zΑ-ωϐ-ϖ]+", text):
        word = match.group().casefold()
        if word not in _PROSE_MARKERS:
            continue
        if (
            word == "is"
            and match.end() + 1 < len(text)
            and text[match.end()] in ",;"
            and not text[match.end() + 1].isspace()
        ):
            # Corrupt math extraction can expose an identifier as `Is,ag`;
            # a copula is followed by a separate word, not an identifier suffix.
            continue
        return True
    return False


def _has_prose_context_around_unicode_minus(text: str) -> bool:
    expression = _unicode_minus_operands(text)
    if not expression:
        return False
    left, minus, right = expression
    context = _binary_math_context(text)
    has_prose_marker = _contains_prose_marker(context)
    if has_prose_marker:
        return True
    context_words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]{2,}", context)
    if len(context_words) == 1 and context_words[0].istitle():
        return True
    prefix = text[: left[0]]
    if re.search(r"[A-Za-zΑ-ωϐ-ϖ]{2,}[A-Za-zΑ-ωϐ-ϖ'-]*:\s*\(*\s*$", prefix):
        return True
    if re.match(r"\s*[A-Za-zΑ-ωϐ-ϖ]\s*:", prefix):
        return False
    if _FORMULA_PROSE_CONNECTORS.search(text) or _has_math_prose_word(text):
        return True
    if re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_ˆ]", text):
        return False
    if len(re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", context)) <= 1:
        return False

    # A repeated function application is a single formula, not surrounding
    # prose: e.g. log p(f(x)) − log q(f(x)). The balanced-atom reader keeps
    # nested arguments intact instead of inferring prose from inner operands.
    function_difference = _repeated_function_difference(text, left, minus, right)
    if function_difference:
        surrounding = text[: function_difference[0]] + " " + text[function_difference[1] :]
        return bool(re.search(r"[A-Za-zΑ-ωϐ-ϖ]", surrounding))
    return True


def _is_math_only_fragment(text: str) -> bool:
    plain = UNMAPPED_CID_PATTERN.sub(" ", text)
    plain = LAYOUT_TOKEN_PATTERN.sub(" ", plain).strip()
    if plain.endswith("."):
        plain = plain[:-1].rstrip()
    if any(start == 0 and end == len(plain) for start, end in formula_calls(plain)):
        return True
    if OPTIMIZER_PATTERN.fullmatch(re.sub(r"^\d+\s*:\s*", "", plain)):
        return True
    binary_unicode_minus = _unicode_minus_operands(plain)
    # A slash joining English words is a unit or label phrase
    # ("bits/dim", "nats/token", "encoder/decoder"), not division
    # between variables: table headers extracted as fallback lines
    # were preserved whole and never reached the model on that
    # evidence alone. Only math syntax beyond such a slash can make
    # the row math-only; "x/y" and "p(x)/q(x)" keep theirs.
    syntax_text = re.sub(r"(?<=[A-Za-z]{2})\s*/\s*(?=[A-Za-z]{2})", " ", plain)
    other_math_syntax = re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_ˆ]", syntax_text)
    if binary_unicode_minus and _has_prose_context_around_unicode_minus(plain):
        return False
    has_math_syntax = other_math_syntax or binary_unicode_minus
    expression_context = _binary_math_context(plain)
    if (
        not has_math_syntax
        or re.search(r"[!?;]|(?<!\d)\.(?!\d)", plain)
        or _contains_prose_marker(expression_context)
    ):
        return False
    words = re.findall(r"[A-Za-z]{2,}", plain)
    return (
        len(words) <= 8
        and not _FORMULA_PROSE_CONNECTORS.search(plain)
        and not _has_math_prose_word(plain)
    )
