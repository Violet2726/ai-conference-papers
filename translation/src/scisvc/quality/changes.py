"""Bind percentage changes and final values to their explicit predicates."""

import re
from collections import Counter

from scisvc.quality.results import measured_value
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN, RICH_TAG_PATTERN
from scisvc.vocabulary import FUNCTION_WORDS

SENTENCE = re.compile(r"[。!?！？]+|(?<!\d)\.|\.(?!\d)|[\n\r]{2,}")
NEGATIVE_ZH = re.compile(r"不|未|无|难以|没有|缺乏|并非|无法|不足|否认|排除|避免")
# A hyphenated attribute names a property. It cannot establish the
# direction of a separate outcome in the same sentence.
INCREASE = re.compile(
    r"\b(?:increas(?:e|es|ed|ing)|ris(?:e|es|ing)|rose|higher|grew|growth)\b(?![-‐‑][a-z])"
)
DECREASE = re.compile(
    r"\b(?:decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|"
    r"fell|fall(?:s|ing)?|reduc(?:e|es|ed|ing|tion)|drop(?:s|ped|ping)?|lower)\b(?![-‐‑][a-z])"
)
QUALIFIED = re.compile(r"\b(?:never|not|no|neither|without|cannot|fail(?:s|ed)? to)\b|n['’]t\b")
_LEAD = re.compile(r"\b(?:outperform(?:s|ed|ing)?|surpass(?:es|ed|ing)?|beat(?:s|ing)?)\b", re.I)
_LIMITS = (
    (("more than", "over"), ("超过", "逾", "大于", ">")),
    (("at least",), ("至少", "不低于", "不少于", "≥")),
    (("up to", "at most"), ("最多", "多达", "至多", "高达", "最高", "最大", "不超过", "≤")),
    (("less than", "under"), ("不到", "不足", "小于", "<")),
    (("about", "around", "approximately"), ("约", "大约", "近", "大致", "大概")),
)
_BOUND_EN = {word: en[0] for en, _ in _LIMITS for word in en}
_BOUND_ZH = {word: en[0] for en, zh in _LIMITS for word in zh}
_ZH_LIMIT = "|".join(sorted(_BOUND_ZH, key=len, reverse=True))
_BY = re.compile(
    rf"\bby\s+(?:(?P<bound>{'|'.join(_BOUND_EN)})\s+)?(?P<approx>[~≈∼]?)\s*",
    re.I,
)
_DECIMAL = r"\d{1,6}(?:\.\d{1,6})?"
_PERCENT = re.compile(
    rf"(?:{_DECIMAL}(?:(?:\s*[%％])?\s*[-–−]\s*{_DECIMAL})?|"
    rf"{ENGINE_PLACEHOLDER_PATTERN.pattern})\s*[%％]"
)
_GAIN = r"(?:高出|领先|提高|提升|增加|增长|超出)了?"
_IMPROVE = re.compile(r"\b(?:improv(?:e[ds]?|ing)|boost(?:s|ed|ing)?)\b")
_RELATION = re.compile(rf"{_BY.pattern}|\bto\s+(?:(?P<near>about|approximately|around)\s+)?", re.I)
_CONJUNCTION = re.compile(r"\s*(?:,?\s*(and|or)\s+|,\s*)", re.I)
_SUFFIX = re.compile(r"\s*[%％]")
# Use the same relation on the marker stream and on the restored text.
# A percentage can be the change, the new level or the comparator itself.
_GAIN_BY = "improvement_over_baseline"
_RISE_BY = "increase_by"
_FALL_BY = "decrease_by"
_LEVEL = "value_after_change"

# These costs have an established smaller-is-better reading. "Improve"
# alone never establishes a numerical sign. Require the metric itself as
# the object in both languages, not a predictor, bound or trade-off.
_COSTS = {
    "latency": r"延迟|时延|延时",
    "perplexity": r"困惑度",
    "error rate": r"错误率|误差率|出错率|误码率",
    "failure rate": r"失败率|故障率",
}
_COST = re.compile(rf"\b(?:{'|'.join(_COSTS)})\b")
_COST_BREAKS = FUNCTION_WORDS | {"while", "but", "whereas", "despite"}
_OBJECT = re.compile(
    r"\b(?:improv(?:e[ds]?|ing)|improvements? in) +(?:(?:the|our|its|their|an?) +)?"
    r"((?:[a-z-]+ +){0,3}?)(" + _COST.pattern + r")"
    r"(?=$|[.,:;!?(\[]| +(?:by|from|to|over|compared|for|of|on|in|when|with|at|up|without)\b)"
)
_COST_RISE = re.compile(
    r"(提高|提升|增加|增大)了?([\u3400-\u9fff]{0,10}?)("
    + "|".join(_COSTS.values())
    + r")(?=$|[，。！？；,.!?;（(])"
)


def improved_cost(text: str) -> str | None:
    """Return the unique metric whose quality, not magnitude, improved."""
    if "improv" not in (text := text.casefold()):
        return None
    match = _OBJECT.search(text)
    if not match or len(_COST.findall(text)) != 1 or QUALIFIED.search(text):
        return None
    if _COST_BREAKS.intersection(match[1].split()):
        return None
    return match[2]


def raised_cost(source: str, target: str) -> str | None:
    """A possible reversal for review, never authority to flip the sign."""
    source = source.casefold()
    if not (cost := improved_cost(source)):
        return None
    if INCREASE.search(source) or DECREASE.search(source) or NEGATIVE_ZH.search(target):
        return None
    matches = _COST_RISE.findall(target)
    if len(matches) != 1:
        return None
    verb, modifier, metric = matches[0]
    if re.search(r"[对在和与但或使将]", modifier) or not re.fullmatch(_COSTS[cost], metric):
        return None
    return verb


def _role(lead: str, to: bool, markers: dict[str, str] | None = None) -> str | None:
    clause = SENTENCE.split(lead)[-1]
    lead = clause.lower()
    if ";" in lead or QUALIFIED.search(lead):
        return None
    # Within a sentence a rise and a fall can qualify different amounts.
    # Never reuse a comparator when a more local predicate supersedes it.
    cues = ((_LEAD, _GAIN_BY), (_IMPROVE, _GAIN_BY), (INCREASE, _RISE_BY), (DECREASE, _FALL_BY))
    last = max(
        ((m.start(), m.end(), kind) for regex, kind in cues for m in regex.finditer(lead)),
        default=None,
    )
    if not last:
        return None
    start, end, kind = last
    tail = lead[end:].strip()
    if re.match(r"bounds?\b", tail) or re.search(r"\b(?:while|whereas|although|but)\b", tail):
        return None
    if to:
        # If the subject is a gain, its new level is itself a change.
        if _LEAD.fullmatch(lead[start:end]) or re.search(
            r"\b(?:gains?|improvements?|reductions?)\s+(?:\w+ly\s+|further\s+)?$", lead[:start]
        ):
            return None
        if tail:
            span = clause[end:].strip()
            if not (origin := re.match(r"from\s+", span, re.I)):
                return None
            amount = _amount(span, origin.end(), markers)
            if not amount or amount[1] != len(span):
                return None
        return _LEVEL
    if kind != _GAIN_BY and re.search(r"[,:%]|\b(?:from|to|by)\b", tail):
        return None
    return kind


def _amount(text: str, pos: int, markers: dict[str, str] | None):
    if markers is None:
        m = _PERCENT.match(text, pos)
        return (_margin_key(m[0]), m.end()) if m else None
    if not (slot := MARKER_PATTERN.match(text, pos)):
        return None
    value = RICH_TAG_PATTERN.sub("", markers.get(slot[0], "")).strip()
    end = slot.end()
    if suffix := _SUFFIX.match(text, end):
        value += "%"
        end = suffix.end()
    if _PERCENT.fullmatch(measured_value(value.lstrip("~≈∼"))):
        return slot[0][2:-2], end
    return None


def _changes(text: str, markers: dict[str, str] | None = None):
    for link in _RELATION.finditer(text):
        first = _amount(text, link.end(), markers)
        if not first:
            continue
        lead = text[max(0, link.start() - 175) : link.start()]
        if not (kind := _role(lead, link[0][:2].lower() == "to", markers)):
            continue
        key, end = first
        limits = set()
        if word := link["bound"] or link["near"]:
            limits.add(_BOUND_EN[word.casefold()])
        if link["approx"]:
            limits.add("about")
        yield key, kind, frozenset(limits)
        # Share a predicate only across an explicit percentage list.
        # A comma alone may introduce an unrelated clause.
        more = []
        while join := _CONJUNCTION.match(text, end):
            if not (following := _amount(text, join.end(), markers)):
                break
            key, end = following
            more.append(key)
            if join[1]:
                if not re.match(r"\s+of\b", text[end : end + 12], re.I):
                    for value in more:
                        # The predicate is shared. A qualifier next to the
                        # first value need not apply to every other value.
                        yield value, kind, frozenset()
                break


def change_roles(source: str, markers: dict[str, str]) -> dict[str, list[str]]:
    roles = {}
    for slot, kind, _ in _changes(source, markers):
        roles.setdefault(kind, []).append(slot)
    return roles


_GAIN_SLOT = MARKER_PATTERN.pattern
_MARGIN_CLAUSE = re.compile(
    rf"{_BY.pattern}(?P<value>{_GAIN_SLOT})\s*(?P<suffix>[%％]?)"
    rf"(?:\s+(?P<metric>{_GAIN_SLOT}))?\s+(?:on|in|for)\s+(?P<scope>{_GAIN_SLOT})"
    r"(?=\s*(?:[,.;:]|and\b|$))",
    re.I,
)
_GAIN_CLAUSE = re.compile(
    rf"在\s*(?P<scope>{_GAIN_SLOT})\s*(?:上|中)\s*比\s*(?P<baseline>{_GAIN_SLOT})\s*"
    rf"(?P<gain>{_GAIN}\s*(?P<bound>约|大约|超过|至少|多达|最多|至多)?\s*"
    rf"(?P<value>{_GAIN_SLOT})\s*(?P<suffix>[%％]?))"
    rf"(?:\s*的?\s*(?P<metric>{_GAIN_SLOT}))?(?=\s*[,，。；;.]|\s*$)"
)


def shared_gain_clauses(source: str, target: str, markers: dict[str, str]) -> list[re.Match[str]]:
    """Prove one common comparator and all other arguments of parallel gains."""
    present = Counter(MARKER_PATTERN.findall(target))
    expected = Counter(markers.keys())
    extra = present - expected
    if len(extra) != 1 or expected - present or Counter(MARKER_PATTERN.findall(source)) != expected:
        return []
    token = next(iter(extra))
    if not re.fullmatch(r"[A-Z][A-Z0-9_-]{1,39}", markers.get(token, "")):
        return []
    gains = set(change_roles(source, markers).get(_GAIN_BY, []))
    clauses = list(_MARGIN_CLAUSE.finditer(source))
    comparisons = list(_GAIN_CLAUSE.finditer(target))
    if not (len(clauses) == len(comparisons) == len(gains) == present[token]):
        return []
    # A local "by" can also refer to some other action in the sentence.
    # Require a direct object, or a final coordinated object of the lead verb.
    lead = SENTENCE.split(source[: clauses[0].start()])[-1]
    verb = _LEAD.search(lead)
    if not verb or not re.fullmatch(
        rf"(?:\s+{_GAIN_SLOT}(?:\s+[a-zA-Z-]+){{0,5}},?\s+and)?\s+{re.escape(token)}\s*",
        lead[verb.end() :],
    ):
        return []
    if NEGATIVE_ZH.search(SENTENCE.split(target[: comparisons[0].start()])[-1]):
        return []
    contexts = set()
    for i, (en, zh) in enumerate(zip(clauses, comparisons, strict=True)):
        context = markers.get(en["scope"], "")
        if (
            en["value"][2:-2] not in gains
            or zh["baseline"] != token
            or en["approx"]
            or _BOUND_ZH.get(zh["bound"]) != _BOUND_EN.get((en["bound"] or "").casefold())
            or any(en[key] != zh[key] for key in ("scope", "value", "suffix", "metric"))
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]+", context)
            or context in contexts
            or (
                en["metric"]
                and not re.fullmatch(r"[A-Za-z][A-Za-z0-9@._/-]+", markers.get(en["metric"], ""))
            )
        ):
            return []
        contexts.add(context)
        if i:
            join = source[clauses[i - 1].end() : en.start()]
            gap = target[comparisons[i - 1].end() : zh.start()]
            if not re.fullmatch(r"\s*,?\s*and\s+", join) or not re.fullmatch(r"\s*[,，]\s*", gap):
                return []
    return comparisons


def _margin_key(value: str) -> str:
    return re.sub(r"\s", "", value).replace("–", "-").replace("−", "-").replace("％", "%")


_RISE_NOUN = r"增幅|涨幅|优势|(?:提升|提高|改善|增长|上升)的?(?:幅度|量)"
_FALL_NOUN = r"降幅|跌幅|(?:下降|降低|减少|下跌)的?(?:幅度|量)"
_CHANGE_NOUN = re.compile(rf"(?:{_RISE_NOUN}|{_FALL_NOUN})\s*$")
_LIMIT_BEFORE = re.compile(
    rf"({_ZH_LIMIT})\s*(?:可(?:以)?|能够?|将|分别)?\s*"
    r"(?:(?:将|让|使)\s*[\w@/-]{1,16}\s*)?$"
)
_LIMIT_AFTER = re.compile(rf"(?:({_ZH_LIMIT})(?:为|达)?\s*)?([~≈∼]?)\s*$")
_SUFFIX_LIMIT = {"以上": "at least", "以下": "up to", "左右": "about", "之多": "up to"}
_ZH_ROLE = re.compile(
    r"(?:(?P<comparison>优于|胜过|击败|战胜)|"
    rf"(?P<rise>{_RISE_NOUN})(?:分别)?(?:达到|达|为|是)?了?|"
    rf"(?P<fall>{_FALL_NOUN})(?:分别)?(?:达到|达|为|是)?了?|"
    r"(?P<level>达到|达到了|(?:提升|提高|上升|增加|增长|降低|下降|减少|降|升|增|减)(?:至|到)了?)|"
    rf"(?P<gain>{_GAIN}|上升了?)|(?P<loss>(?:降低|下降|减少|下跌)了?))"
    rf"(?:分别)?\s*(?:(?:{_ZH_LIMIT})(?:为|达)?)?\s*[~≈∼]?\s*$"
)
_ZH_JOIN = re.compile(rf"\s*(?:和|与|及|以及|、|或)\s*(?:{_ZH_LIMIT})?\s*[~≈∼]?\s*")
_ZH_ROLES = {
    "comparison": "baseline",
    "rise": _RISE_BY,
    "gain": _RISE_BY,
    "fall": _FALL_BY,
    "loss": _FALL_BY,
    "level": _LEVEL,
}


def _readings(text: str):
    previous, kind = 0, None
    for amount in _PERCENT.finditer(text):
        lead = text[max(previous, amount.start() - 36) : amount.start()]
        limits = set()
        if cue := _ZH_ROLE.search(lead):
            kind = _ZH_ROLES[cue.lastgroup]
            if before := _LIMIT_BEFORE.search(lead[: cue.start()]):
                limits.add(_BOUND_ZH[before[1]])
            # A comparison of changes can itself have a percentage as
            # its object. It does not identify the reference model.
            if kind == "baseline" and _CHANGE_NOUN.search(lead[: cue.start()]):
                kind = None
        elif not _ZH_JOIN.fullmatch(lead):
            kind = None
        if kind:
            # Both 最多提高 and 提高了最多 express a ceiling. Keep the
            # qualifier with the measurement even if clauses change order.
            after = _LIMIT_AFTER.search(lead)
            if after[1]:
                limits.add(_BOUND_ZH[after[1]])
            if after[2]:
                limits.add("about")
            if suffix := _SUFFIX_LIMIT.get(text[amount.end() : amount.end() + 8].lstrip()[:2]):
                limits.add(suffix)
            yield _margin_key(amount[0]), kind, frozenset(limits)
        previous = amount.end()


def _unmatched(source: str, translated: str):
    """Pair signed observations before considering direction-neutral improvements."""
    expected = Counter(_changes(RICH_TAG_PATTERN.sub("", source)))
    if not expected:
        return None
    # Only use a boundary when the source supplies one explicitly. A
    # marker can itself carry an approximation sign hidden by PDF layout.
    bounded = {key for key, _, limit in expected if limit}
    observed = Counter(
        (key, kind, limit if key in bounded else frozenset())
        for key, kind, limit in _readings(RICH_TAG_PATTERN.sub("", translated))
    )
    missing = expected - observed
    extra = observed - expected
    # An improvement in an error rate may be a *decrease*. With no
    # explicit source direction, require a delta but do not invent a sign.
    for (value, kind, limit), count in list(missing.items()):
        if kind == _GAIN_BY:
            for direction in (_RISE_BY, _FALL_BY):
                matches = min(count, extra[value, direction, limit])
                count -= matches
                extra[value, direction, limit] -= matches
            missing[value, kind, limit] = count
    return +missing, +extra


def misplaced_margin(source: str, translated: str) -> bool:
    """Require explicit conflicting roles for the same percentage."""
    if "%" not in source and "％" not in source:
        return False
    if not (unmatched := _unmatched(source, translated)):
        return False
    # The same value may occur in unrelated statements. Only compare
    # unmatched occurrences after pairing all confirmed readings.
    missing, extra = unmatched
    values = {k for k, _, _ in missing}
    return any(k in values for k, _, _ in extra)


def margins_confirmed(source: str, revision: str) -> bool:
    """Only accept an edit with positive evidence for each occurrence."""
    unmatched = _unmatched(source, revision)
    return unmatched is not None and not unmatched[0]
