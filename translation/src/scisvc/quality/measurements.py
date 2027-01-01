"""Conservative checks for units, values and the direction of explicit numeric ranges."""

import re
from decimal import Decimal

from scisvc.text_shape import MARKER_PATTERN, RICH_TAG_PATTERN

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


# A reported quantity and its named context are different roles. Their
# *order* is language-dependent. Do not infer a swap from order or from
# proximity alone. Require a complete noun phrase on either side of the
# source preposition and an explicit locative and result in the target.
_SCALAR = r"[+−-]?\d+(?:\.\d+)?[%‰]?"
_NAME = r"[A-Z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*"
_LABEL = r"[A-Za-z][A-Za-z0-9]{0,15}"
_RESULT = re.compile(
    rf"(?<![\w.,+−-])(?P<value>{_SCALAR}|{MARKER_PATTERN.pattern})"
    rf"(?:\s+(?P<unit>{_LABEL}|{MARKER_PATTERN.pattern}))?"
    rf"\s+(?:on|for|in|using)\s+(?P<name>{_NAME}|{MARKER_PATTERN.pattern})"
    r"(?=\s*(?:[,.;:)]|$|and\b|or\b|but\b))"
)
# A result may be a verbal predicate or the complement of a copula.
# Keep every coordination outside the two arguments. Never cross another
# slot, amount or clause boundary to find a plausible entity.
_OUTCOME = (
    r"(?:(?:达到|取得|获得|测得|录得|实现|得到)了?|"
    r"的?(?:分值|得分|结果|表现|性能|成绩)?(?:分别)?[为是])"
)


def result_pairs(source: str, markers: dict[str, str]):
    """Yield explicit (value, optional measure, context) triples in their original form."""
    for match in _RESULT.finditer(source):
        number, unit, name = match.groups(default="")
        amount = markers.get(number, number)
        scale = markers.get(unit, unit)
        entity = markers.get(name, name)
        if not re.fullmatch(_SCALAR, amount) or not re.fullmatch(_NAME, entity):
            continue
        if len(entity) < 2 or not any(c.isupper() or c.isdigit() for c in entity[1:]):
            continue
        if scale and not (
            re.fullmatch(_LABEL, scale) and (scale.isupper() or scale.lower() in _UNITS)
        ):
            continue
        # Years, counts, ranks and reference numbers are ambiguous.
        if amount.lstrip("+−-").isdecimal():
            continue
        yield number, unit, name


def misplaced_results(source: str, target: str, markers: dict[str, str] | None = None):
    """Find a quantity occupying a context and its own context presented as the score."""
    if "在" not in target:
        return
    for number, unit, name in result_pairs(source, markers or {}):
        if markers is not None and any(v and v not in markers for v in (number, unit, name)):
            continue
        quantity = re.escape(number) + (r"\s*" + re.escape(unit) if unit else "")
        inverse = re.compile(
            rf"在\s*(?P<quantity>{quantity})\s*(?:上|中)\s*{_OUTCOME}\s*"
            rf"(?P<context>{re.escape(name)})(?![A-Za-z0-9_-])"
        )
        yield from inverse.finditer(target)


# Keep a timing and its method together even when Chinese puts the
# method first. Parse only explicit rates sharing the same construction.
_TIME_UNIT = r"hours?|hrs?|h|minutes?|mins?|seconds?|secs?|ms|μs|ns|s"
_DURATION = re.compile(
    rf"(?<![A-Za-z0-9.,])({MARKER_PATTERN.pattern}|\d+(?:\.\d+)?)\s*"
    rf"({_TIME_UNIT}|{MARKER_PATTERN.pattern})\s*"
    r"(?:per\s+|/\s*)([a-zA-Z]{2,24})\s+(?:with|using|for|on)\s*"
    rf"({MARKER_PATTERN.pattern}|[a-zA-Z][a-zA-Z0-9_-]{{1,47}})(?![a-zA-Z0-9_-])"
)


def _rates(source: str, markers: dict[str, str] | None = None) -> dict[str, tuple[str, str, str]]:
    rates = {}
    for value, unit, basis, name in _DURATION.findall(source):
        if MARKER_PATTERN.fullmatch(unit) and not re.fullmatch(
            _TIME_UNIT, (markers or {}).get(unit, "")
        ):
            continue
        if not any(c.isupper() for c in name):
            continue
        if name in rates:
            return {}
        rates[name] = (value, unit, basis)
    return rates if len(rates) > 1 else {}


def timing_roles(source: str, markers: dict[str, str] | None = None) -> dict[str, str]:
    """Describe pairings using only the public text and opaque marker IDs."""
    return {
        name.strip("[]"): f"{value.strip('[]')} {unit.strip('[]')} per {basis}"
        for name, (value, unit, basis) in _rates(source, markers).items()
    }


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


def bind_timings(source: str, markers: dict[str, str]) -> tuple[str, dict[str, str]] | None:
    """Make each *complete* rate in a parallel list one indivisible noun.

    Only used for retranslation after a witnessed swap. Never infer a
    shared unit, a multi-word subject or a denominator from context.
    """
    spans = list(_DURATION.finditer(source))
    if len(spans) < 2 or not re.match(r"\s*(?:[.;)]|$)", source[spans[-1].end() :]):
        return None
    changed = dict(markers)
    methods = set()
    parts = []
    end = 0
    for span in spans:
        gap = source[end : span.start()]
        if end and not re.fullmatch(r"\s*(?:,|,?\s*(?:and|or|versus))\s*", gap):
            return None
        number, scale, basis, subject = span.groups()
        value = markers.get(number, "")
        unit = markers.get(scale, scale)
        name = markers.get(subject, subject)
        if (
            not re.fullmatch(r"\[\[V[1-9]\d*\]\]", number)
            or not re.fullmatch(r"\d+(?:\.\d+)?", value)
            or not re.fullmatch(_TIME_UNIT, unit)
            or basis not in _BASIS
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,47}", name)
            or not any(c.isupper() for c in name)
            or name in methods
        ):
            return None
        methods.add(name)
        key = number.replace("[[", "[[Rate_")
        if key in markers:
            return None
        for token in MARKER_PATTERN.findall(span[0]):
            if changed.pop(token, None) is None:
                return None
        changed[key] = f"{name}（{_BASIS[basis][0]} {value} {_UNITS[unit]}）"
        parts.extend((gap, key))
        end = span.end()
    parts.append(source[end:])
    reduced = "".join(parts)
    order = MARKER_PATTERN.findall(reduced)
    if len(order) != len(changed) or set(order) != changed.keys():
        return None
    return reduced, {m: changed[m] for m in order}


def timing_alignment(source: str, target: str) -> bool | None:
    """False for a provable reassignment. True only with a complete witness.

    Abstain on joint subjects, conversions and sentences which merely list
    names before a sequence of numbers. Textual order alone proves nothing.
    """
    rates = _rates(RICH_TAG_PATTERN.sub("", source))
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


def measurement_changed(source: str, target: str) -> bool:
    if not any(c.isdecimal() for c in source):
        return False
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
