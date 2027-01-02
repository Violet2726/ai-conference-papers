"""Conservative checks for units, values and the direction of explicit numeric ranges."""

import re
from collections import Counter
from decimal import Decimal
from itertools import pairwise

from scisvc.text_normalization import normalize_rate_units
from scisvc.text_shape import (
    ENGINE_PLACEHOLDER_PATTERN,
    MARKER_PATTERN,
    NUMBER_PATTERN,
    RICH_TAG_PATTERN,
)

NUMBER = r"([-+−]?\d+(?:\.\d+)?)(?!\d)"
# A denominator can be a word, not just the abbreviation of a unit.
# Do not capture a partial decimal, exponent or thousands-separated value.
_ENDPOINT = NUMBER + r"(?![.,]\d|[eE][+-]?\d)"
_RATE = r"(?:\s*/\s*[a-zA-Zμ\u3400-\u9fff]{1,16}?)?"
_INTERVAL_EN = re.compile(
    r"\bfrom\s+" + _ENDPOINT + r"\s*(?:%|[a-zμ]{1,8})?" + _RATE + r"\s+to\s+" + _ENDPOINT
)
_RISE = frozenset(("增", "升", "提高", "增加", "增长", "上升", "提升", "升高", "增大"))
_FALL = frozenset(("降", "减", "减少", "下降", "降低", "减小", "下跌"))
_INTERVAL_ZH = re.compile(
    r"(?:从|由)\s*"
    + _ENDPOINT
    + r"\s*(?:%|[a-zA-Zμ]{1,8}|毫秒|微秒|纳秒|秒|分钟|小时)?"
    + _RATE
    + r"\s*("
    + "|".join(sorted(_RISE | _FALL | {"调整", "变", "变更"}, key=len, reverse=True))
    + r")?(?:到|为|至)\s*"
    + _ENDPOINT
)

# Compare explicit units only. Equivalence after unit conversion requires
# domain knowledge, and a changed expression can be perfectly faithful.
_UNITS = {
    "s": "秒",
    "sec": "秒",
    "secs": "秒",
    "second": "秒",
    "seconds": "秒",
    "ms": "毫秒",
    "μs": "微秒",
    "ns": "纳秒",
    "min": "分钟",
    "mins": "分钟",
    "minute": "分钟",
    "minutes": "分钟",
    "h": "小时",
    "hr": "小时",
    "hrs": "小时",
    "hour": "小时",
    "hours": "小时",
    "kg": "千克",
    "g": "克",
    "mg": "毫克",
    "km": "千米",
    "m": "米",
    "cm": "厘米",
    "mm": "毫米",
    "kb": "千字节",
    "mb": "兆字节",
    "gb": "吉字节",
    "tb": "太字节",
    "hz": "赫兹",
    "khz": "千赫兹",
    "mhz": "兆赫兹",
    "ghz": "吉赫兹",
}
_MEASUREMENT = re.compile(
    r"(?<![a-z0-9_.])"
    + NUMBER
    + r"\s*("
    + "|".join(sorted([*_UNITS, *_UNITS.values()], key=len, reverse=True))
    + r")(?![a-z0-9])"
)


def _units(text: str) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for value, unit in _MEASUREMENT.findall(text.casefold()):
        result.setdefault(value, set()).add(_UNITS.get(unit, unit))
    return result


# Keep a timing and its method together even when Chinese puts the
# method first. Parse only explicit rates sharing the same construction.
_TIME_UNIT = r"hours?|hrs?|h|minutes?|mins?|seconds?|secs?|ms|μs|ns|s"
_AMOUNT = r"\d+(?:\.\d+)?"
_METHOD = r"[a-zA-Z][a-zA-Z0-9_-]{1,47}"
_DURATION = re.compile(
    rf"(?<![A-Za-z0-9.,])({MARKER_PATTERN.pattern}|{_AMOUNT})\s*"
    rf"({_TIME_UNIT}|{MARKER_PATTERN.pattern})\s*"
    r"(?:per\s+|/\s*)([a-zA-Z]{2,24})\s+(?:with|using|for|on)\s+"
    rf"({MARKER_PATTERN.pattern}|{_METHOD})(?![a-zA-Z0-9_-])"
)


def _rates(
    source: str, markers: dict[str, str] | None = None
) -> list[tuple[re.Match[str], str, str, str, str]]:
    """Resolve the evidence once. Keep the original spans for opaque prompt labels."""
    if "per" not in source and "/" not in source:
        return []
    spans = list(_DURATION.finditer(source))
    if len(spans) < 2:
        return []
    slots = markers or {}
    methods = set()
    rates = []
    for span in spans:
        amount, unit, basis, name = (slots.get(s, s) for s in span.groups())
        if (
            not re.fullmatch(_AMOUNT, amount)
            or not re.fullmatch(_TIME_UNIT, unit)
            or not re.fullmatch(_METHOD, name)
            or not any(c.isupper() for c in name)
            or name in methods
        ):
            return []
        methods.add(name)
        rates.append((span, amount, unit, basis, name))
    return rates


def timing_roles(source: str, markers: dict[str, str] | None = None) -> dict[str, str]:
    """Describe pairings using only the public text and opaque marker IDs."""
    roles = {}
    for span, *_ in _rates(source, markers):
        value, unit, basis, name = span.groups()
        roles[name.strip("[]")] = f"{value.strip('[]')} {unit.strip('[]')} per {basis}"
    return roles


_BASIS = {
    # A bare 每轮 also describes a run. It cannot disprove a different basis.
    "epoch": ("每个 epoch", r"(?:个\s*)?(?:训练轮次?|训练周期)"),
    "step": ("每步", r"(?:一)?步"),
    "iteration": ("每次迭代", r"(?:次|轮)?迭代"),
    "run": ("每次运行", r"(?:次|轮)运行"),
    "batch": ("每个批次", r"(?:个)?批次"),
    "sample": ("每个样本", r"(?:个)?样本"),
    "image": ("每张图像", r"(?:张|幅)?图像"),
}


def timing_phrases(source: str, markers: dict[str, str]) -> list[tuple[int, int, str, str]]:
    """Make each *complete* rate in a parallel list one indivisible noun.

    Work on already protected input. A number inside a range, quotation
    or formula cannot supply a rate. Never infer a shared unit, a
    multi-word subject or a denominator from context.
    """
    rates = _rates(source, markers)
    if not rates:
        return []
    phrases = []
    end = 0
    for span, value, unit, basis, name in rates:
        gap = source[end : span.start()]
        if not end:
            # A preceding quantity could share this unit, e.g. "2 to 3 seconds".
            lead = re.split(r"[.;:!?\n]", gap)[-1].strip()
            if MARKER_PATTERN.search(lead) or (lead and not lead[-1].isalpha()):
                return []
        elif not re.fullmatch(r"\s*(?:,|,?\s*(?:and|or|versus))\s*", gap):
            return []
        if not re.fullmatch(r"\[\[V[1-9]\d*\]\]", span[1]) or basis not in _BASIS:
            return []
        reading = f"{name}（{_BASIS[basis][0]} {value} {_UNITS[unit]}）"
        phrases.append((span.start(), span.end(), "Rate", reading))
        end = span.end()
    return phrases if re.match(r"\s*(?:[.;)](?=\s|$)|$)", source[end:]) else []


def timing_alignment(source: str, target: str) -> bool | None:
    """False for a provable reassignment. True only with a complete witness.

    Abstain on joint subjects, conversions and sentences which merely list
    names before a sequence of numbers. Textual order alone proves nothing.
    """
    rates = {
        name: (value, unit, basis)
        for _, value, unit, basis, name in _rates(RICH_TAG_PATTERN.sub("", source))
    }
    if not rates or any(name not in target for name in rates):
        return None
    target = RICH_TAG_PATTERN.sub("", target)
    reported = {(n, _UNITS[u]) for n, u, _ in rates.values()}
    if len(reported) != len(rates):
        return None
    verified = set()
    for name, (value, unit, basis) in rates.items():
        for label in re.finditer(
            rf"(?<![a-zA-Z0-9_-]){re.escape(name)}\s*[（(]\s*每|"
            rf"(?:使用|采用|对于|利用|在|用|^|(?<=[。；，,;]))\s*{re.escape(name)}"
            r"(?:\s*(?:时|下|而言|中))?\s*[，,：:]?\s*"
            # Accept a timing noun between a named subject and the rate,
            # without crossing another entity, comparison or predicate.
            r"(?:(?:其|平均)?(?:训练|运行|推理|处理|执行|计算|测试)?"
            r"(?:时间|耗时|用时|时长|延迟)(?:大约|约|平均)?(?:为|是)?\s*)?每",
            target,
        ):
            clause = re.split(
                r"[。；，,;!?！？）)\n]", target[label.end() : label.end() + 54], maxsplit=1
            )[0]
            if any(other in clause for other in rates):
                continue
            times = _MEASUREMENT.findall(clause.casefold())
            if len(times) != 1:
                continue
            actual, scale = times[0]
            measured = (actual, _UNITS.get(scale, scale))
            if measured not in reported:
                continue
            # Only explicit, unambiguous denominators can prove a swap.
            explicit = re.match(
                rf"\s*(?:个|次)?\s*({'|'.join(_BASIS)})(?![a-z])",
                clause,
                re.I,
            )
            denominator = (
                explicit[1].casefold()
                if explicit
                else next(
                    (
                        key
                        for key, (_, pattern) in _BASIS.items()
                        if re.match(rf"\s*(?:{pattern})(?!迭代|运行)", clause)
                    ),
                    None,
                )
            )
            if measured != (value, _UNITS[unit]) or (
                denominator and basis in _BASIS and denominator != basis
            ):
                return False
            if denominator == basis:
                verified.add(name)
    return True if len(verified) == len(rates) else None


_PARENTHESIS = re.compile(r"\(([^()\n;；。!?！？]+)\)")
_PERCENTAGE = re.compile(r"(?<![\d.])" + NUMBER + r"\s*%")


def _measurement_groups(text: str):
    """Yield a unique percentage and the measurements just before and inside its aside."""
    measurements = {
        match.end(): (match[1], _UNITS.get(match[2], match[2]))
        for match in _MEASUREMENT.finditer(text)
    }
    counts = Counter(measurements.values())
    shares = Counter(_PERCENTAGE.findall(text))
    for aside in _PARENTHESIS.finditer(text):
        rates = _PERCENTAGE.findall(aside[1])
        if len(rates) != 1 or shares[rates[0]] != 1:
            continue
        start = aside.start()
        while start and text[start - 1].isspace():
            start -= 1
        outside = measurements.get(start)
        inside = [
            measurements[m.end()] for m in _MEASUREMENT.finditer(text, aside.start(1), aside.end(1))
        ]
        if (outside and counts[outside] != 1) or any(counts[v] != 1 for v in inside):
            continue
        yield rates[0], outside, inside


def _crossed_measurements(source: str, target: str) -> bool:
    """A review cue only. Never guess a missing owner or edit a comparison."""
    if source.count("%") < 2 or source.count("(") < 2 or "(" not in target:
        return False
    pairs = {
        share: value for share, value, inside in _measurement_groups(source) if value and not inside
    }
    if len(pairs) < 2:
        return False
    owners = set(pairs.values())
    for share, outside, inside in _measurement_groups(target):
        # A direct swap, or a second measurement swallowed by the first
        # parenthesis. Moving both intact pairs or using lists is inconclusive.
        if share not in pairs or outside not in owners:
            continue
        if not inside and outside != pairs[share]:
            return True
        if outside == pairs[share] and len(inside) == 1 and inside[0] in owners:
            return True
    return False


def added_interval(source: str, target: str, readings: dict[str, str] | None = None) -> bool:
    """Two distinct readings sharing one unit may have become one range.

    Only compare adjacent, uniquely anchored values. This is a reason to
    inspect the source, never evidence of which entity owns either value.
    """
    if not re.search(r"[至到–—]", target):
        return False
    if readings is not None:
        # Only accept a complete row with an exact, unambiguous set of
        # glyphs. IDs restart on the next fragment. A formula boundary
        # can supply both word boundaries in the original typesetting.
        if any(
            set(ENGINE_PLACEHOLDER_PATTERN.findall(t)) != readings.keys() for t in (source, target)
        ):
            return False

        def reading(match: re.Match) -> str:
            value = readings[match[0]].strip()
            if NUMBER_PATTERN.fullmatch(value.lstrip("~∼≈").strip()):
                return f" {value} "
            return "□"

        source = ENGINE_PLACEHOLDER_PATTERN.sub(reading, source)
        target = ENGINE_PLACEHOLDER_PATTERN.sub(reading, target)
    source = normalize_rate_units(RICH_TAG_PATTERN.sub("", source).casefold())
    if "and" not in source:
        return False
    target = normalize_rate_units(RICH_TAG_PATTERN.sub("", target))
    original = list(NUMBER_PATTERN.finditer(source))
    translated = list(NUMBER_PATTERN.finditer(target))
    counts = Counter(m[0] for m in original)
    copies = Counter(m[0] for m in translated)
    intervals = {
        (a[0], b[0])
        for a, b in pairwise(translated)
        if re.fullmatch(r"\s*[至到–—]\s*[~∼≈]?\s*", target[a.end() : b.start()])
    }
    for a, b in pairwise(original):
        if (a[0], b[0]) not in intervals:
            continue
        if not all(counts[v] == copies[v] == 1 for v in (a[0], b[0])):
            continue
        if not re.fullmatch(r"\s+and\s+[~∼≈]?\s*", source[a.end() : b.start()]):
            continue
        if re.search(r"\bbetween\b", source[: a.start()].rsplit(".", 1)[-1]):
            continue
        if b[0].endswith(("%", "‰")) or _MEASUREMENT.match(source, b.start()):
            return True
    return False


def measurement_changed(source: str, target: str) -> bool:
    if not any(c.isdecimal() for c in source):
        return False
    if _crossed_measurements(source, target) or added_interval(source, target):
        return True
    source_units = _units(source)
    if source_units:
        target_units = _units(target)
        for value in source_units.keys() & target_units.keys():
            if source_units[value].isdisjoint(target_units[value]):
                return True
    intervals = set(_INTERVAL_EN.findall(source))
    if intervals:
        for start, verb, end in _INTERVAL_ZH.findall(target):
            if (start, end) not in intervals:
                if (end, start) in intervals:
                    return True
                continue
            if verb in _RISE or verb in _FALL:
                # A move from 2 seconds to 90 ms is a decrease. Never infer
                # direction across known unit changes or ambiguous readings.
                if len(source_units.get(start, set()) | source_units.get(end, set())) > 1:
                    continue
                first = Decimal(start.replace("−", "-"))
                last = Decimal(end.replace("−", "-"))
                if (first > last and verb in _RISE) or (first < last and verb in _FALL):
                    return True
    return False
