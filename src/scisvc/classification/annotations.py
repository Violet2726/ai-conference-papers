"""Distinguish executable fragments and inline code annotations from prose."""

import re

from scisvc.classification.surface import _ENGINE_PLACEHOLDER, plain_text
from scisvc.text_shape import CODE_PATTERN, MARKER_PATTERN, strip_urls
from scisvc.vocabulary import FUNCTION_WORDS, RESIDUAL_ENGLISH_WORDS

_PROCEEDINGS_MASTHEAD = re.compile(
    r"^Proceedings of the\s*(?:\d{1,3}(?:st|nd|rd|th)?\s+)?"
    r"(?:[\w&'’.-]+\s+){0,10}(?:Annual\s+Meeting|Conference|Workshop|Symposium)\b"
    r"(?=.*\bvolume\s+\d+\b)"
    r"(?=.*\bpages?\s+\d+\s*[–-]\s*\d+\b)"
    r"(?=.*\b(?:19|20)\d{2}\b)"
    r".*$",
    re.IGNORECASE | re.DOTALL,
)


def keyword_row_key(text: str) -> str:
    return re.sub(r"\W+", "", plain_text(text).casefold())


def _is_split_residual_fragment(text: str) -> bool:
    words = re.findall(r"[A-Za-z]+", plain_text(text))
    return len(words) == 2 and "".join(words).casefold() in RESIDUAL_ENGLISH_WORDS


def _has_residual_word_joined_to_identifier(text: str) -> bool:
    plain = strip_urls(CODE_PATTERN.sub(" ", plain_text(text)))
    return any(
        re.search(
            rf"(?<![A-Za-z]){re.escape(word)}\s*\d+[A-Za-z]?(?![A-Za-z])",
            plain,
            re.IGNORECASE,
        )
        for word in RESIDUAL_ENGLISH_WORDS
    )


_PSEUDOCODE_INSTRUCTION = re.compile(
    r"^\s*(?:\d{1,2}\s*[:.)]\s*)?"
    r"(?:(?:require|input|output|ensure)\s*:"
    r"|(?:while|for)\b[^.!?]{0,80}\bdo\s*$"
    r"|(?:else\s+)?if\b[^.!?]{0,80}\bthen\s*$"
    r"|end\s+(?:while|for|if)\s*$"
    r"|repeat\s*$"
    r"|until\b[^.!?]{0,80}$)",
    re.IGNORECASE,
)


def _is_pseudocode_instruction_line(text: str) -> bool:
    """One natural-language pseudocode instruction, extracted alone.

    "Require: α: Stepsize", "while θt not converged do", "end while"
    are prose instructions, not code: the algorithm box is split
    into line bands before translation, and each instruction line
    translates like the caption does. Actual code keeps its own
    shapes (``while (x) {``, ``while x:``) and stays code.
    """
    return bool(_PSEUDOCODE_INSTRUCTION.match(plain_text(text)))


def inline_annotation_parts(text: str) -> tuple[str, str, str, str] | None:
    """Split a math/code line from its natural-language annotation.

    Returns ``(prefix, opening, annotation, closing)`` reassembling
    to the source, or ``None``. Two annotation shapes share one
    ownership rule -- the expression is notation and stays verbatim,
    the annotation is prose and translates: a ``//`` comment after
    code, and a trailing parenthetical after an assignment or
    formula ("m0 ← 0 (Initialize 1st moment vector)"). Sending the
    whole line lets the model rewrite the expression; retaining the
    whole line leaves the annotation in English. Instruction lines
    ("return θt (Resulting parameters)") are prose throughout and
    translate whole instead, as do citations in parentheses.
    """
    plain = CODE_PATTERN.sub(" ", plain_text(text))
    comments = re.findall(r"(?m)(?:^|\s)//\s*([^\n/]+)", plain)
    if any(
        word.casefold() in RESIDUAL_ENGLISH_WORDS
        for comment in comments
        for word in re.findall(r"[A-Za-z]+", comment)
    ):
        code, delimiter, suffix = text.rpartition("//")
        if delimiter and suffix.strip():
            leading = suffix[: len(suffix) - len(suffix.lstrip())]
            trailing = suffix[len(suffix.rstrip()) :]
            return code + delimiter, leading, suffix.strip(), trailing
        return None
    match = re.search(r"\(([^()]*)\)((?:\s|</?[a-z]+[^>]*>)*)$", text)
    if not match:
        return None
    prefix, annotation, closing = text[: match.start()], match.group(1), match.group(2)
    if _is_pseudocode_instruction_line(text) or re.match(
        r"\s*(?:\d{1,2}\s*[:.)]\s*)?return\b", plain_text(text), re.IGNORECASE
    ):
        return None
    prefix_plain = plain_text(prefix)
    # Each evidence reads the surface that carries it. Operators are
    # content, so they are judged on the plain surface: scanning the
    # raw prefix let the ``id=`` of a style tag pose as an assignment
    # and misclassify any styled prose row ending in a parenthetical
    # (a table caption) as formula plus annotation, demanding the
    # translation keep the English prefix byte-identical. Formula
    # placeholders are apparatus plain_text erases, so they are judged
    # on the tag-stripped surface, where no tag attribute can pose as
    # one either.
    if not (
        re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_]", prefix_plain)
        or _ENGINE_PLACEHOLDER.search(re.sub(r"<[^>]*>", " ", prefix))
    ):
        return None
    annotation_plain = plain_text(annotation)
    if re.search(r"\b(?:19|20)\d{2}\b|et al", annotation_plain):
        return None
    words = re.findall(r"[A-Za-z]{2,}", annotation_plain)
    ordinary = [word for word in words if not word.isupper()]
    if len(ordinary) < 2 or not prefix_plain.strip():
        return None
    return prefix, "(", annotation, ")" + closing


def _has_inline_annotation(text: str) -> bool:
    return inline_annotation_parts(text) is not None


def _is_legal_notice(text: str) -> bool:
    plain = plain_text(text)
    if re.search(r"\bCopyright\b.{0,32}\bby\b|\bAll rights reserved\b", plain, re.I):
        return True
    return bool(
        re.search(r"\bCC\s*[- ]?\s*BY(?:\s*[- ]?\s*\d(?:\.\d)?)?\b", plain, re.I)
        and re.search(r"\b(?:license|licensed|licensor|permission|rights)\b", plain, re.I)
    )


def _is_venue_line(text: str) -> bool:
    """Publication venue footer, e.g. a conference name with year and city.

    These rows are bibliographic metadata like author and affiliation
    rows; models routinely return them empty or unchanged, which must
    not fail coverage for the whole document.
    """
    plain = plain_text(text)
    if len(plain) > 160 or re.search(r"[.!?;:]", plain.rstrip(".")):
        return False
    return bool(
        re.search(
            r"\b(?:conference|proceedings|workshop|symposium|journal)\b",
            plain,
            re.IGNORECASE,
        )
        and re.search(r"\b(?:19|20)\d{2}\b", plain)
    )


def _is_proceedings_masthead(text: str) -> bool:
    """A long formal proceedings header, not body prose to translate."""
    return bool(_PROCEEDINGS_MASTHEAD.fullmatch(plain_text(text)))


def _is_figure_annotation(text: str) -> bool:
    """LaTeXit figure-annotation metadata extracted as a text row.

    Figures typeset with LaTeXit embed their equation source as an
    annotation payload, ``<latexit sha1_base64="<hash>"><base64>
    </latexit>``; PDF text extraction surfaces it as a fallback row,
    with or without the angle brackets depending on the surface
    (engine input, protected input, finished-PDF extraction). It is
    annotation metadata, not readable prose: there is nothing to
    translate, a model can only echo the payload, and demanding Han
    characters fails coverage for the whole document. The match is
    anchored to the whole row and the payload must be spaceless
    base64, so a paragraph that merely discusses LaTeXit still
    translates. All surfaces are normalized to one form first:
    stripping tags wholesale ate the ``<latexit ...>`` opener and
    left bare base64, while the bracketless ``sha1_base64=`` form
    matched no branch at all, so the row reached the model and
    burned a batch plus per-row fallback on an echo (DDPM fig. 2).
    """
    plain = text.replace("</latexit>", "/latexit").replace("<latexit", "latexit")
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", "", plain)
    plain = MARKER_PATTERN.sub("", plain).strip()
    if re.fullmatch(
        r'latexit\s+sha1_base(?:64)?\s*=?\s*"[^"\s]+">?.*/latexit',
        plain,
        flags=re.DOTALL,
    ):
        return " " not in plain.split('"', 2)[-1]
    # The same row after protected values were replaced by markers (or
    # extracted back from a finished PDF) keeps only glyph fragments
    # between the delimiters.
    if plain.startswith("latexit") and plain.endswith("/latexit"):
        remainder = plain[len("latexit") : -len("/latexit")]
        lowercase = [word for word in re.findall(r"[A-Za-z]+", remainder) if word.islower()]
        return all(len(word) <= 3 for word in lowercase)
    return False


_CODE_SHAPE = re.compile(
    r"^\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?|"
    r"from\s+[\w.]+\s+import\s+[\w.*]+(?:\s+as\s+\w+)?|"
    r"def\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*:.*|"
    r"class\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*[:{].*|"
    r"function\s+[A-Za-z_$][\w$]*\s*\([^)]*\)\s*\{?.*|"
    r"(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=\s*.*|"
    r"(?:if|for|while)\s*\([^)]*\)\s*\{?.*|"
    r"(?:for\s+\w+\s+in\s+[^:]+|(?:if|elif|while)\s+[^:]+)\s*:|"
    r"[A-Za-z_$][\w.$]*\([^()\n]*\)\s*;?|"
    r"[A-Za-z_$][\w$]*\s*(?:=|:=|<-)\s*.+)$"
)


def is_code_fragment(text: str) -> bool:
    source = MARKER_PATTERN.sub(" ", text).strip()
    has_inline_code = bool(CODE_PATTERN.search(source))
    plain = CODE_PATTERN.sub(" ", source).strip()
    if has_inline_code and not plain:
        return True
    if not plain:
        return False
    if re.fullmatch(r"(?:else|break|continue)", plain, re.IGNORECASE):
        return True
    # Natural-language pseudocode control lines ("for each iteration
    # do", "end while") are instruction prose, classified by
    # _is_pseudocode_instruction_line and translated; only code
    # shapes (parenthesized or colon-terminated control) are code.
    if re.search(r"[!?。！？](?:\s|$)|\.(?:\s|$)", plain):
        return False
    if _CODE_SHAPE.match(plain):
        return True
    # A bare return of an identifier list is the closing line of a
    # listing, extracted as its own row ("return losses, rewards",
    # DPO appendix): sent as prose it came back translated, breaking
    # the listing the surrounding rows were preserved for. A prose
    # fragment opening with "return" carries a sentence terminator
    # (rejected above) or function words among the returned names.
    returned = re.fullmatch(
        r"return\s+([A-Za-z_$][\w$.]*(?:\([^)]*\))?"
        r"(?:\s*,\s*[A-Za-z_$][\w$.]*(?:\([^)]*\))?)+)\s*;?",
        plain,
    )
    if returned and not any(
        word.casefold() in FUNCTION_WORDS for word in re.findall(r"[A-Za-z]+", returned.group(1))
    ):
        return True
    # BabelDOC hides styled runs behind {vN} placeholders, and in a
    # code listing those runs are exactly the identifier glue and
    # operators the shape above reads: "def dpo{v1}loss(pi{v2}logps,
    # ...)" and "pi{v1}logratios {v2}pi{v3}yw{v4}logps - ..." match
    # no code shape as written, so the rows were sent as required
    # prose, the model correctly echoed the code, and validation
    # rejected the echo through the whole repair chain (DPO
    # appendix listing). Read the placeholders in the two roles
    # they play in code -- identifier glue between word characters,
    # an operator elsewhere -- and match the same shape. The
    # operator reading is only trusted for placeholder-dense rows
    # with no lowercase function words: a formula-dense prose
    # sentence ("Each pair of (yw{v1}idxs...) represents the")
    # carries the sentence apparatus code never has.
    if len(re.findall(r"\{[vf]\d+\}", plain)) < 3:
        return False
    glued = re.sub(r"(?<=\w)\{[vf]\d+\}(?=\w)", "_", plain)
    if _CODE_SHAPE.match(glued):
        return True
    # The parameter docstring inside a listing ("pi{v1}logps: policy
    # logprobs, shape (B,) ref{v2}logps: ... yw{v3}idxs: ...") is
    # prose-shaped, so it was translated -- and the model rendered
    # the glued identifiers themselves (pi_yw_对数概率), corrupting
    # the listing it documents. Several placeholder-glued identifier
    # entries in one row are a parameter list, not prose: prose does
    # not accumulate styled-run-glued names each followed by a colon.
    # The docstring is retained with the listing it belongs to, the
    # same policy as pseudocode and the code rows around it.
    if len(re.findall(r"[A-Za-z]\w*(?:\{[vf]\d+\}\w+)+\s*:", plain)) >= 3:
        return True
    words = re.findall(r"[A-Za-z]+", glued)
    if any(word.islower() and word.casefold() in FUNCTION_WORDS for word in words):
        return False
    return bool(_CODE_SHAPE.match(re.sub(r"\{[vf]\d+\}", " = ", glued)))


_PSEUDOCODE_LABEL = re.compile(r"(?<![A-Za-z])(?:Require|Input|Output|Ensure|Return):")


_PSEUDOCODE_CONTROL = (
    re.compile(r"\bwhile\b[^.]{0,60}\bdo\b"),
    re.compile(r"\bfor\b[^.]{0,60}\bdo\b"),
    re.compile(r"\bend (?:while|for|if)\b"),
    re.compile(r"\breturn\b"),
)


def _is_pseudocode_block(text: str) -> bool:
    """A whole algorithm body extracted as one glued paragraph row.

    The layout model splits an algorithm box into per-line bands so
    each instruction and annotation translates in place; this glued
    form is what remains when that split could not run, and sending
    it to the model would reflow every line together ("Require: …
    Require: … while … do … end while" becomes one run-on block,
    Adam real111). It is retained and reported through
    possible_untranslated review -- the same verdict the final-PDF
    check derives -- rather than silently passed. Recognition needs
    several independent anchors -- block labels (Require:/Input:/Output:)
    and control lines (while/for … do, end while/for/if) -- which
    prose discussing an algorithm does not accumulate: across 3,572
    captured real rows only the three true algorithm bodies matched.
    """
    plain = re.sub(r"<[^>]*>", " ", MARKER_PATTERN.sub(" ", text))
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    numbered_lines = sum(bool(re.match(r"\d{1,2}\s*:", line)) for line in lines)
    repeated_terminators = sum(
        len(re.findall(r"\bend\s+(?:while|for|if)\b", line, re.IGNORECASE)) for line in lines
    )
    if numbered_lines >= 3 and repeated_terminators >= 2:
        # PDF extraction can split one algorithm across adjacent blocks
        # at equations. A numbered continuation with repeated control
        # terminators is still pseudocode without its opening labels.
        return True
    labels = len(_PSEUDOCODE_LABEL.findall(plain))
    controls = [len(pattern.findall(plain)) for pattern in _PSEUDOCODE_CONTROL]
    anchors = labels + sum(controls)
    return anchors >= 3 and (labels > 0 or controls[2] > 0)
