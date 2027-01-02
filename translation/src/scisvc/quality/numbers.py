"""Check numerical values, magnitude, proportions and attachments in a translation."""

import re
from collections import Counter

from scisvc.errors import ServiceError
from scisvc.protection import localized_counts, separate_model_name
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.references import missing_callouts
from scisvc.text_normalization import normalize_rate_units
from scisvc.text_shape import (
    DOTTED_LEADERS_PATTERN,
    DOTTED_NAME,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    INTEGER_CALL,
    MARKER_PATTERN,
    METRIC_AT,
    NUMBER_PATTERN,
    NUMBERED_NAME,
    PRINTED_DIGITS,
    RICH_TAG_PATTERN,
    SPLIT_IDENTIFIER,
    TEMPLATE_FIELD_PATTERN,
    URL_PATTERN,
    numbered_names,
    spaced_digit_groups,
)

_MONTH_NUMBERS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def numeric_tokens(text: str) -> list[str]:
    """Numeric values in rich-tagged text, by rendered value."""
    visible = DOTTED_LEADERS_PATTERN.sub(" ", flatten_rich_text(text))
    return NUMBER_PATTERN.findall(localized_counts(normalize_rate_units(visible)))


# Match a complete integer, excluding the tail of a score, a model version
# or a grouped count. A sentence comma does not belong to its last number.
_COUNT = r"(?<![A-Za-z0-9_@./+-])(?<!\d,)\d+(?:,\d{3})*(?![\dA-Za-z_/%‰]|[.,]\d)"
# An attached enumeration can itself include numbers in identifiers. Keep
# its contents available to every other check and never cross a clause.
_ITEMS = r"(?:\([^()（）;；。!！?？\n]{1,192}\)|（[^()（）;；。!！?？\n]{1,192}）)"
_PART_WHOLE = re.compile(rf"({_COUNT})(?:\s*{_ITEMS})?\s+out of\s+(?:the\s+)?({_COUNT})")
_PHRASE = r"[^\d，。；：,;()（）\n]{0,8}"
_WHOLE_PART = re.compile(
    rf"({_COUNT})(?:{_PHRASE}{_ITEMS})?{_PHRASE}中的[^\d，。；：,;()（）\n]{{0,4}}({_COUNT})"
)


# A value and the attachment glued to it are one claim: "8k celebrity
# images" rendered with the k moved onto another number ("100 k 名人
# 图像上的准确率为 8") keeps every numeric token, so value fidelity
# passes while the quantities swap roles. The decidable attachments
# are magnitude and multiplier, each with the faithful Chinese shapes
# counted as the same class: k/K/thousand/千， M/million/百万，
# B/billion/十亿， trillion/万亿， and x/X/×/倍/fold. Chinese
# magnitudes with no English letter form （万/千万/亿） are their own
# classes, so "12.8 billion" rendered "12.8 亿" -- a tenfold
# error value fidelity cannot see -- is a binding mismatch, not a
# localization. Attachments Chinese routinely drops or reshapes
# (ordinal -th, a trailing +, units) are not judged: replaying the
# acceptance corpus, they cannot be decided without false alarms.
_MAGNITUDE_LETTERS = {"k": "kilo", "K": "kilo", "M": "mega", "B": "giga"}


_MAGNITUDE_WORDS = {
    "thousand": "kilo",
    "million": "mega",
    "billion": "giga",
    "trillion": "tera",
}


_HAN_MAGNITUDES = {
    "千": "kilo",
    "百万": "mega",
    "十亿": "giga",
    "万亿": "tera",
    "万": "10k",
    "千万": "10m",
    "亿": "100m",
}


_GLUED_MAGNITUDE = re.compile(r"([kKMB])(?![A-Za-z])")


_SPACED_MAGNITUDE = re.compile(r"\s([kKMB])(?![A-Za-z0-9=+\-*/^_])")


# A scale can form a compound adjective ("9-million-parameter").
# Extraction also glues nouns to it ("100 millioninstructional videos").
_MAGNITUDE_WORD = re.compile(r"\s*(?:[-‐‑]\s*)?(thousand|million|billion|trillion)", re.IGNORECASE)


# 千米/千克/千瓦 are units, not a magnitude on the value.
_HAN_MAGNITUDE = re.compile(r"\s*(万亿|十亿|百万|千万|千(?![米克瓦])|万|亿)")


# In evaluation protocols the modifier may precede the count
# ("stratified 5-fold") or follow it ("5-fold nested validation").
_CV_MODIFIER = r"(?:nested|stratified|repeated)"
_CV_PREFIX = re.compile(rf"\b{_CV_MODIFIER}\s+$", re.I)
_CV_SUFFIX = re.compile(
    rf"[-\s]+(?:{_CV_MODIFIER}\s+)*(?:(?:cross[-\s]?)?validat|CV\b|(?:\w+\s+)?splits?\b)",
    re.I,
)
_FOLD = re.compile(r"\s*[-‐‑]?\s*fold(s?)\b", re.I)
_HAN_FOLD = re.compile(r"\s*(?:个\s*)?折(?!扣)")
_MULTIPLIER = re.compile(
    r"(?:[xX](?![A-Za-z])|\s[xX](?![A-Za-z0-9=+\-*/^_])|\s*(?:[×✕]|\\times\b)|\s*倍)",
    re.IGNORECASE,
)


# A comparative bound can supply the scale without "by". A coefficient
# such as a decay factor carries no multiplicative comparison. The
# preposition between the factor and its value is optional in a bound.
FACTOR_OF = re.compile(
    r"\b(?:by|within|(?:more|less)\s+than|at\s+(?:most|least)|up\s+to)\s+"
    r"(?:a\s+)?factor\b(?:\s+of)?\s*[~≈]?\s*$",
    re.IGNORECASE,
)


_TIMES = re.compile(r"\s+times\b", re.IGNORECASE)


_FREQUENCY = re.compile(r"\s*次")


_NUMBER_TAIL = re.compile(
    rf"([。！？!?：:]|\.(?=\s))\s*+({NUMBER_PATTERN.pattern})\s*+(?:[万亿]\s*+)?[。.]?\s*+\Z"
)
_FOLLOWING_PROSE = re.compile(r"\s+(?:[万亿]\s+)?[A-Za-z][A-Za-z-]+\b")


def prose_counts(source: str, markers: dict[str, str]) -> dict[str, str]:
    """Bare integer slots modifying prose, in their original reading order."""
    return {
        marker[0]: value
        for marker in MARKER_PATTERN.finditer(source)
        if (value := markers.get(marker[0], "")).isdecimal()
        and not re.fullmatch(r"(?:19|20)\d\d", value)
        and _FOLLOWING_PROSE.match(source, marker.end())
    }


def missing_count(source: str, candidate: str, missing: dict[str, str]) -> bool:
    """Would inserting a bare integer require translating the noun phrase again?"""
    values = prose_counts(source, missing)
    if not values:
        return False
    spelled = set(NUMBER_PATTERN.findall(MARKER_PATTERN.sub(" ", candidate)))
    return any(value not in spelled for value in values.values())


def _detached_quantity(source: str, translated: str) -> bool:
    """A preserved number can be dumped after the last complete sentence.

    Require evidence that *every* instance modifies prose. The same value
    could otherwise be a separate answer, a footnote or a reference year.
    A colon can introduce a result unless it ends the source fragment.
    """
    tail = _NUMBER_TAIL.search(translated)
    if not tail or (tail[1] in ":：" and not source.rstrip().endswith((":", "："))):
        return False
    matches = [m for m in NUMBER_PATTERN.finditer(source) if m[0] == tail[2]]
    return bool(matches) and all(_FOLLOWING_PROSE.match(source, m.end()) for m in matches)


def _numeric_attachments(text: str) -> Counter:
    """(value, attachment class) for every number in normalized text."""
    bindings = []
    for match in NUMBER_PATTERN.finditer(text):
        value = match.group()
        if value.endswith(("%", "‰")):
            bindings.append((value, "percent"))
            continue
        rest = text[match.end() :]
        attachment = None
        letter = _GLUED_MAGNITUDE.match(rest) or _SPACED_MAGNITUDE.match(rest)
        if letter:
            attachment = _MAGNITUDE_LETTERS[letter.group(1)]
        if attachment is None:
            word = _MAGNITUDE_WORD.match(rest)
            if word:
                attachment = _MAGNITUDE_WORDS[word.group(1).casefold()]
        if attachment is None:
            han = _HAN_MAGNITUDE.match(rest)
            if han:
                attachment = _HAN_MAGNITUDES[han.group(1)]
        if attachment is None and _FREQUENCY.match(rest):
            attachment = "frequency"
        if attachment is None:
            if _HAN_FOLD.match(rest):
                attachment = "folds"
            elif fold := _FOLD.match(rest):
                partition = (
                    fold[1]
                    or _CV_PREFIX.search(text[: match.start()])
                    or _CV_SUFFIX.match(rest, fold.end())
                )
                attachment = "folds" if partition else "multiplier"
            elif _MULTIPLIER.match(rest) or FACTOR_OF.search(text[: match.start()]):
                attachment = "multiplier"
            elif _TIMES.match(rest):
                attachment = "times"
        bindings.append((value, attachment))
    return Counter(bindings)


def _validate_numeric_attachments(
    source_text: str, translated_text: str, excused_month_numbers: list[str]
) -> None:
    missing = _numeric_attachments(source_text)
    unexpected = _numeric_attachments(translated_text)
    # A month name localized as a number was already excused from
    # the value comparison; its bare binding is the same excuse.
    for number in excused_month_numbers:
        if unexpected[(number, None)]:
            unexpected[(number, None)] -= 1
    missing, unexpected = missing - unexpected, unexpected - missing
    # "100 times" is ambiguous between multiplier and frequency:
    # either faithful Chinese shape （倍 or 次） discharges it.
    for (value, attachment), count in list(missing.items()):
        if attachment != "times":
            continue
        for rendered in ("multiplier", "frequency"):
            discharged = min(count, unexpected[(value, rendered)])
            missing[(value, attachment)] -= discharged
            unexpected[(value, rendered)] -= discharged
            count -= discharged
    # 次 is also the measure word Chinese adds to a bare count
    # ("1,000 iterations" -> "1,000 次迭代"), so a rendered frequency
    # discharges a bare source value and never triggers alone.
    for (value, attachment), count in list(unexpected.items()):
        if attachment != "frequency":
            continue
        discharged = min(count, missing[(value, None)])
        unexpected[(value, attachment)] -= discharged
        missing[(value, None)] -= discharged
    missing = Counter({key: count for key, count in missing.items() if count > 0})
    unexpected = Counter(
        {key: count for key, count in unexpected.items() if count > 0 and key[1] != "frequency"}
    )
    if missing or unexpected:

        def describe(bindings: Counter) -> dict:
            return {
                f"{value}:{attachment or 'bare'}": count
                for (value, attachment), count in sorted(
                    bindings.items(), key=lambda item: (item[0][0], item[0][1] or "")
                )
            }

        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation moved a magnitude or multiplier attachment "
            "to a different numeric value.",
            422,
            details={
                "missing_numeric_attachments": describe(missing),
                "unexpected_numeric_attachments": describe(unexpected),
            },
        )


def _validate_part_whole_relations(source_text: str, translated_text: str) -> None:
    # "21 out of 27" and "27 个中的 21 个" express the same relation
    # in opposite orders. Judge only explicit pairings. A bare fraction
    # or an alternative phrasing cannot establish an inversion.
    pairs = Counter(_PART_WHOLE.findall(source_text))
    if not pairs:
        return
    claims = Counter(_WHOLE_PART.findall(translated_text))
    for (part, whole), count in pairs.items():
        # A matching mention cannot discharge two independent claims.
        if claims[part, whole] > pairs[whole, part] and claims[whole, part] < count:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The translation inverted a part-whole numeric relation.",
                422,
                details={"part": part, "whole": whole},
            )


_SMALL = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_CARDINALS = {word: i for i, word in enumerate(_SMALL)}
_CARDINALS.update({word: 10 * i for i, word in enumerate(_TENS, 2)})
_WRITTEN_COUNT = re.compile(
    rf"(?<![\w/-])(?:(?:{'|'.join(_TENS)})(?:[-\s](?:{'|'.join(_SMALL[1:10])}))?"
    rf"|{'|'.join(_SMALL)})(?=\s+(?!hundred\b|point\b|of\b)[a-z])",
    re.I,
)


def _written_counts(source: str, additional: Counter, localize: bool) -> str:
    """Account for digits used in place of English words, without changing the translation."""

    def project(match):
        value = str(sum(_CARDINALS[word] for word in match[0].lower().replace("-", " ").split()))
        expected = value
        if localize and (scale := _MAGNITUDE_WORD.match(source, match.end())):
            expected = localized_counts(value + scale[0]).split()[0]
        if additional[expected] > 0:
            additional[expected] -= 1
            return value
        return match[0]

    return _WRITTEN_COUNT.sub(project, source)


def _validate_preserved_numbers(source: str, translated: str) -> None:
    def fields(text):
        return Counter(TEMPLATE_FIELD_PATTERN.findall(RICH_TAG_PATTERN.sub("", text)))

    expected, actual = fields(source), fields(translated)
    if expected != actual:
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed a template field.",
            422,
            details={
                "missing_identifier_count": (expected - actual).total(),
                "unexpected_identifier_count": (actual - expected).total(),
            },
        )
    source_text = separate_model_name(DOTTED_LEADERS_PATTERN.sub(" ", flatten_rich_text(source)))
    # The same separation on both sides: a glued prose word the
    # translation kept ("to1", "L2-regularized") is residue for the
    # residual check to name, not a changed identifier here, and a
    # faithful rendering ("接近 1", "L2 正则化") must compare equal.
    translated_text = separate_model_name(
        DOTTED_LEADERS_PATTERN.sub(" ", flatten_rich_text(translated))
    )
    expected_metrics = Counter(METRIC_AT.findall(source_text))
    actual_metrics = Counter(METRIC_AT.findall(translated_text))
    if expected_metrics != actual_metrics:
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed an evaluation metric or cutoff.",
            422,
            details={
                "missing_identifier_count": (expected_metrics - actual_metrics).total(),
                "unexpected_identifier_count": (actual_metrics - expected_metrics).total(),
            },
        )
    source_text = normalize_rate_units(source_text)
    translated_text = normalize_rate_units(translated_text)
    # A footnote marker glued to the first word ("3Analogously") is
    # layout, not a value: exclude it from both sides symmetrically.
    # A glued quantity ("3tasks") stays a value that must be preserved.
    # A multiplier at line start ("4X efficiency gain") is a value,
    # not a footnote marker: the glued word must be a real word.
    leading_footnote = re.match(r"^(\s*)(\d{1,3})(?=[A-Z][a-z])", source_text)
    if leading_footnote and not IDENTIFIER_WITH_DIGIT_PATTERN.match(source_text.lstrip()):
        marker = leading_footnote.group(2)
        start, end = leading_footnote.span(2)
        source_text = source_text[:start] + source_text[end:]
        translated_marker = re.match(
            rf"^(\s*)({re.escape(marker)})(?=\s+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])",
            translated_text,
        )
        if translated_marker:
            start, end = translated_marker.span(2)
            translated_text = translated_text[:start] + translated_text[end:]

    for identifier in set(IDENTIFIER_WITH_DIGIT_PATTERN.findall(source_text)):
        digit_suffix = re.search(r"\d+$", identifier)
        if digit_suffix is None or digit_suffix.start() == 0:
            continue
        prefix = identifier[: digit_suffix.start()]
        suffix = identifier[digit_suffix.start() :]
        spaced_suffix = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(prefix)}\s+{re.escape(suffix)}"
            rf"(?![A-Za-z0-9_])"
        )
        # Only as many spaced renderings may be re-glued as the source
        # itself glues. A paragraph can carry both forms ("Kinetics
        # 700 ... Kinetics700"): the spaced occurrence is a value the
        # source counts, and re-gluing it too made even an identical
        # rendering report the value missing.
        glued_in_source = source_text.count(identifier)
        glued_in_translated = translated_text.count(identifier)
        reglue = glued_in_source - glued_in_translated
        if reglue > 0:
            translated_text = spaced_suffix.sub(identifier, translated_text, count=reglue)

    # The expected coefficient changes only for a Chinese 万 or 亿 count.
    # The numeric and magnitude checks below still require an exact match.
    localize = bool(re.search(r"\d\s*(?:万(?!亿)|亿)", translated_text))
    if localize:
        source_text = localized_counts(source_text)
    # Two correct digit strings can still become a false enumeration
    # when their printed comma is translated as a conjunction.
    groups = Counter(" ".join(m[0].split()) for m in spaced_digit_groups(source_text))
    if groups and groups - Counter(
        " ".join(s.split()) for s in PRINTED_DIGITS.findall(translated_text)
    ):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation separated or changed a printed digit group.",
            422,
        )
    source_numbers = Counter(NUMBER_PATTERN.findall(source_text))
    translated_numbers = Counter(NUMBER_PATTERN.findall(translated_text))
    # A digit already present in the source cannot also pay for a written count.
    if extra := translated_numbers - source_numbers:
        source_text = _written_counts(source_text, extra, localize)
        if localize:
            source_text = localized_counts(source_text)
        source_numbers = Counter(NUMBER_PATTERN.findall(source_text))
    # A month name localized as a number ("Dec 10th" -> "12月10日") is
    # faithful translation, not an invented value. Only the explicit
    # "<number>月" form is excused, and only beyond the source count.
    excused_month_numbers: list[str] = []
    for month, number in _MONTH_NUMBERS.items():
        if (
            re.search(rf"\b{month}\b", source_text, re.IGNORECASE)
            and translated_numbers[str(number)] > source_numbers[str(number)]
            and re.search(rf"(?<!\d){number}\s*月", translated_text)
        ):
            translated_numbers[str(number)] -= 1
            excused_month_numbers.append(str(number))
            if not translated_numbers[str(number)]:
                del translated_numbers[str(number)]
    if source_numbers != translated_numbers:
        error = ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a numeric value.",
            422,
        )
        error.details = {
            "missing_numeric_tokens": dict(sorted((source_numbers - translated_numbers).items())),
            "unexpected_numeric_tokens": dict(
                sorted((translated_numbers - source_numbers).items())
            ),
        }
        raise error

    # PDF line breaks split identifiers ("Kinet- ics700" in the source, faithfully
    # rendered "Kinet-ics700"), so hyphenation is typography, not
    # identity: join hyphen-space splits and compare hyphen-free.
    # The translated name can move away from the clause boundary. Count
    # a compact rendering once, even if it also looks like a function.
    typography = str.maketrans("（）", "()", " \t")
    numbered = {m[0].translate(typography) for m in numbered_names(source_text)}

    def identifiers(text: str) -> Counter:
        # Only reunite splits recognized by the same grammar as protection.
        # A formula slot between an identifier and a verb leaves a boundary.
        joined = SPLIT_IDENTIFIER.sub(lambda m: re.sub(r"-\s+", "", m[0]), text)
        result = Counter(
            identifier.replace("-", "")
            for identifier in IDENTIFIER_WITH_DIGIT_PATTERN.findall(joined)
        )
        result.update(DOTTED_NAME.findall(joined))
        if numbered:

            def attached(match):
                key = match[0].translate(typography)
                if key not in numbered:
                    return match[0]
                result[key] += 1
                return " "

            joined = NUMBERED_NAME.sub(attached, joined)
        # Counting arguments alone would accept swapped dimensions or
        # even two occurrences of the same group instead of two groups.
        result.update(INTEGER_CALL.findall(joined))
        return result

    source_identifiers = identifiers(source_text)
    translated_identifiers = identifiers(translated_text)
    if source_identifiers != translated_identifiers:
        error = ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a numbered scientific identifier.",
            422,
        )
        error.details = {
            "missing_identifiers": dict(
                sorted((source_identifiers - translated_identifiers).items())
            ),
            "unexpected_identifiers": dict(
                sorted((translated_identifiers - source_identifiers).items())
            ),
        }
        raise error
    if _detached_quantity(source_text, translated_text):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation detached a quantity from the prose it modifies.",
            422,
            details={"detached_quantity": True},
        )
    _validate_numeric_attachments(source_text, translated_text, excused_month_numbers)
    _validate_part_whole_relations(source_text, translated_text)
    if missing := missing_callouts(source_text, translated_text):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation lost a numbered table or figure reference.",
            422,
            details={"missing_reference_count": missing},
        )
    source_urls = Counter(URL_PATTERN.findall(source))
    translated_urls = Counter(URL_PATTERN.findall(translated))
    if source_urls != translated_urls:
        # Counts only: the URL itself is paper content and diagnostics
        # must stay locatable without carrying it.
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a URL or DOI.",
            422,
            details={
                "missing_url_count": sum((source_urls - translated_urls).values()),
                "unexpected_url_count": sum((translated_urls - source_urls).values()),
            },
        )
