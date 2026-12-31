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


# Keep a timing and its method together even when Chinese puts the
# method first. Parse only explicit rates sharing the same construction.
_DURATION = re.compile(
    rf"(?<![A-Za-z0-9.,])({MARKER_PATTERN.pattern}|\d+(?:\.\d+)?)\s*"
    r"(hours?|hrs?|h|minutes?|mins?|seconds?|secs?|ms|μs|ns|s)\s*"
    r"(?:per\s+|/\s*)([a-zA-Z]{2,24})\s+(?:with|using|for|on)\s*"
    rf"({MARKER_PATTERN.pattern}|[a-zA-Z][a-zA-Z0-9_-]{{1,47}})(?![a-zA-Z0-9_-])"
)


def _rates(source: str) -> dict[str, tuple[str, str, str]]:
    rates = {}
    for value, unit, basis, name in _DURATION.findall(source):
        if not any(c.isupper() for c in name):
            continue
        if name in rates:
            return {}
        rates[name] = (value, unit, basis)
    return rates if len(rates) > 1 else {}


def timing_roles(source: str) -> dict[str, str]:
    """Describe pairings using only the public text and opaque marker IDs."""
    return {
        name.strip("[]"): f"{value.strip('[]')} {unit} per {basis}"
        for name, (value, unit, basis) in _rates(source).items()
    }


_BASIS = {
    "epoch": r"(?:个\s*)?(?:训练)?轮(?:次)?|个\s*训练周期",
    "step": r"(?:一)?步",
    "iteration": r"(?:次|轮)?迭代",
    "run": r"(?:次|轮)运行",
    "batch": r"(?:个)?批次",
    "sample": r"(?:个)?样本",
    "image": r"(?:张|幅)?图像",
}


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
            rf"(?:使用|采用|对于|利用|在|用|^|(?<=[。；]))\s*{re.escape(name)}"
            r"(?:\s*(?:时|下|而言|中))?\s*[，,：:]?\s*每",
            target,
        ):
            clause = re.split(
                r"[。；，,;!?！？\n]", target[label.end() : label.end() + 54], maxsplit=1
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
                r"\s*(?:个|次)?\s*(epoch|iteration|step|run|batch|sample|image)(?![a-z])",
                clause,
                re.I,
            )
            if measured != (value, _UNITS[unit]) or (
                explicit and basis in _BASIS and explicit[1].casefold() != basis
            ):
                return False
            zh = _BASIS.get(basis)
            if (explicit and explicit[1].casefold() == basis) or (
                zh and re.match(rf"\s*(?:{zh})(?!迭代|运行)", clause)
            ):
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
