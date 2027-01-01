"""Conservative bilingual cues for manual review. No inference of semantic equivalence."""

import re
import unicodedata
from collections import Counter

from scisvc.quality.measurements import (
    NUMBER,
    measurement_changed,
    timing_alignment,
)
from scisvc.quality.numbers import FACTOR_OF
from scisvc.quality.results import measured_value, misplaced_results, result_alignment
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN, RICH_TAG_PATTERN

_SENTENCE = re.compile(r"[。!?！？]+|(?<!\d)\.|\.(?!\d)|[\n\r]{2,}")
_NEGATED_CAUSALITY = re.compile(
    r"\b(?:(?:does|do|did|can|could|would|is|are|has|have)\s+not|cannot|"
    r"(?:does|do|did|ca|could|is|are|has|have)n['’]t|fails?\s+to|insufficient\s+to)\s+"
    r"(?:(?:alone|by\s+itself|necessarily|directly|conclusively)\s+){0,2}"
    r"(?:prove|establish|show|imply|demonstrate|confirm|support|provide\s+evidence\s+of)"
    r"\b[^.!?]{0,90}\bcausal(?:ly|ity)?\b|\bno\s+(?:evidence\s+of\s+)?(?:a\s+)?causal(?:ity)?\b"
)
_CAUSAL_ASSERTION = re.compile(
    r"(?:证明|证实|确立|建立|确认|表明|说明|支持|意味着|显示|体现|揭示|存在|具有|有|是)"
    r"[^，。！？；]{0,22}因果"
)
_NEGATIVE_ZH = re.compile(r"不|未|无|难以|没有|缺乏|并非|无法|不足|否认|排除|避免")
# A hyphenated attribute names a property. It cannot establish the
# direction of a separate outcome in the same sentence.
_UP = re.compile(
    r"\b(?:increas(?:e|es|ed|ing)|ris(?:e|es|ing)|rose|higher|grew|growth)\b(?![-‐‑][a-z])"
)
_DOWN = re.compile(
    r"\b(?:decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|"
    r"fell|fall(?:s|ing)?|reduc(?:e|es|ed|ing|tion)|drop(?:s|ped|ping)?|lower)\b(?![-‐‑][a-z])"
)
_UP_ZH = re.compile(r"递增|增大|增加|增长|上升|升高|提升|提高|高于|升至|涨至")
_DOWN_ZH = re.compile(r"递减|减少|降低|下降|下跌|降至|跌至|缩减|减小|低于")
_UNCERTAIN = re.compile(r"\b(?:may|might|possibly|uncertain|potentially|inconclusive)\b")
_CERTAIN_ZH = re.compile(r"必然|一定会|确凿|肯定会|必定")
_QUALIFIED = re.compile(r"\b(?:never|not|no|neither|without|cannot|fail(?:s|ed)? to)\b|n['’]t\b")
_UPPER = re.compile(r"\b(?:at most|no more than|at or below|up to(?=\s+\d))\b")
_LOWER = re.compile(r"\b(?:at least|no less than|at or above)\b")
_UPPER_ZH = re.compile(r"最多|至多|不超过|不大于|上限为|小于等于")
_LOWER_ZH = re.compile(r"最少|至少|不少于|不低于|下限为|大于等于")

_LEAD = re.compile(r"\b(?:outperform(?:s|ed|ing)?|surpass(?:es|ed|ing)?|beat(?:s|ing)?)\b", re.I)
_BOUNDS = {
    "more than": {"超过"},
    "over": {"超过"},
    "at least": {"至少"},
    "up to": {"多达", "最多", "至多"},
    "about": {"约", "大约"},
    "around": {"约", "大约"},
    "approximately": {"约", "大约"},
    "": {""},
}
_BY = re.compile(
    rf"\bby\s+(?:(?P<bound>{'|'.join(filter(None, _BOUNDS))})\s+)?(?P<approx>[~≈∼]?)\s*",
    re.I,
)
_DECIMAL = r"\d{1,6}(?:\.\d{1,6})?"
_PERCENT = re.compile(
    rf"(?:{_DECIMAL}(?:(?:\s*[%％])?\s*[-–−]\s*{_DECIMAL})?|"
    rf"{ENGINE_PLACEHOLDER_PATTERN.pattern})\s*[%％]"
)
_AMOUNT = rf"(?:\s*(?:约|近|大约|超过|至少|多达))?(?:\s*[~≈∼])?\s*({_PERCENT.pattern})"
_AS_BASELINE = re.compile(rf"(?:优于|胜过|击败|战胜){_AMOUNT}")
_GAIN = r"(?:高出|领先|提高|提升|增加|增长|超出)了?"
_AS_GAIN = re.compile(rf"{_GAIN}{_AMOUNT}")


def _margins(text: str, value: re.Pattern):
    """Consider only an explicit comparison within the same short sentence."""
    for by in _BY.finditer(text):
        amount = value.match(text, by.end())
        if not amount:
            continue
        lead = _SENTENCE.split(text[max(0, by.start() - 175) : by.start()])[-1]
        if _LEAD.search(lead) and ";" not in lead and not _QUALIFIED.search(lead.casefold()):
            yield amount


def margin_roles(source: str, markers: dict[str, str]) -> list[str]:
    """Name the margin slots without exposing their values as copyable prose."""
    roles = []
    for slot in _margins(source, MARKER_PATTERN):
        value = RICH_TAG_PATTERN.sub("", markers.get(slot[0], "")).strip()
        if source[slot.end() : slot.end() + 12].lstrip().startswith(("%", "％")):
            value += "%"
        if _PERCENT.fullmatch(measured_value(value.lstrip("~≈∼"))):
            roles.append(slot[0][2:-2])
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
    gains = set(margin_roles(source, markers))
    clauses = list(_MARGIN_CLAUSE.finditer(source))
    comparisons = list(_GAIN_CLAUSE.finditer(target))
    if not (len(clauses) == len(comparisons) == len(gains) == present[token]):
        return []
    # A local "by" can also refer to some other action in the sentence.
    # Require a direct object, or a final coordinated object of the lead verb.
    lead = _SENTENCE.split(source[: clauses[0].start()])[-1]
    verb = _LEAD.search(lead)
    if not verb or not re.fullmatch(
        rf"(?:\s+{_GAIN_SLOT}(?:\s+[a-zA-Z-]+){{0,5}},?\s+and)?\s+{re.escape(token)}\s*",
        lead[verb.end() :],
    ):
        return []
    if _NEGATIVE_ZH.search(_SENTENCE.split(target[: comparisons[0].start()])[-1]):
        return []
    contexts = set()
    for i, (en, zh) in enumerate(zip(clauses, comparisons, strict=True)):
        context = markers.get(en["scope"], "")
        if (
            en["value"][2:-2] not in gains
            or zh["baseline"] != token
            or en["approx"]
            or (zh["bound"] or "") not in _BOUNDS[(en["bound"] or "").casefold()]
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


def misplaced_margin(source: str, translated: str) -> bool:
    """'A beats B by X%' does not mean 'A beats X%'."""
    plain = RICH_TAG_PATTERN.sub("", translated)
    mistaken = {_margin_key(v) for v in _AS_BASELINE.findall(plain)}
    return bool(mistaken) and any(
        _margin_key(m[0]) in mistaken for m in _margins(RICH_TAG_PATTERN.sub("", source), _PERCENT)
    )


def margins_confirmed(source: str, revision: str) -> bool:
    """Accept a speculative edit only with explicit relative gains for every margin."""
    source = RICH_TAG_PATTERN.sub("", source)
    wanted = Counter(_margin_key(m[0]) for m in _margins(source, _PERCENT))
    revised = RICH_TAG_PATTERN.sub("", revision)
    found = Counter(_margin_key(v) for v in _AS_GAIN.findall(revised))
    return bool(wanted) and wanted <= found


_INSIGNIFICANT = re.compile(
    r"\b(?:not|no|(?:is|are|was|were)n['’]t)\s+statistically\s+significant\b|"
    r"\b(?:did\s+not|didn['’]t|failed\s+to)\s+reach\s+statistical\s+significance\b|"
    r"\bno\s+statistical\s+significance\b"
)
_SIGNIFICANT = re.compile(
    r"\b(?:is|are|was|were|remains?|remained|became)\s+statistically\s+significant\b|"
    r"\b(?:reached|attained|achieved)\s+statistical\s+significance\b"
)
_SIGNIFICANT_ZH = re.compile(
    r"(?:具有|达到|达到了|显示出|呈现|存在|有)统计(?:学)?(?:显著性|意义)|统计(?:学)?上显著"
)
_INSIGNIFICANT_ZH = re.compile(
    r"(?:无|未|不|没有|缺乏)(?:具备|具有|存在|达到|呈现|显示出|有|达)?统计(?:学)?(?:意义|显著性)|"
    r"统计(?:学)?上(?:并)?(?:不|未达|没有达到)显著"
)


def _reversed_significance(source: str, target: str) -> bool:
    """Compare explicit statistical claims, independent of adverb choice in prose."""
    negative = bool(_INSIGNIFICANT.search(source))
    positive = bool(_SIGNIFICANT.search(source))
    if negative == positive or re.search(r"\b(?:if|whether|unless|assuming)\b", source):
        return False
    if positive and _QUALIFIED.search(source):
        return False
    opposed = bool(_INSIGNIFICANT_ZH.search(target))
    confirmed = any(
        _SIGNIFICANT_ZH.search(clause) and not _NEGATIVE_ZH.search(clause)
        for clause in re.split(r"[。！？；，,;]", target)
    )
    return opposed != confirmed and positive == opposed


def _opposed(source, target, up, down, up_zh, down_zh) -> bool:
    signs = bool(up.search(source)), bool(down.search(source))
    rendered = bool(up_zh.search(target)), bool(down_zh.search(target))
    return signs[0] != signs[1] and rendered == signs[::-1]


def _slope(source: str, target: str) -> bool | None:
    """Compare the dependency, not the sign of its independent variable.

    In 'Y decreases with X' either variable may fall in the Chinese
    rendering. Require one English trend and an explicit pair of
    linked Chinese movements. Leave unrelated comparisons alone.
    """
    if "随" not in target:
        return None
    trends = [(m, sign) for p, sign in ((_UP, 1), (_DOWN, -1)) for m in p.finditer(source)]
    if len(trends) != 1:
        return None
    verb, sign = trends[0]
    if not re.match(r"\s+with\b", source[verb.end() :]) or source[: verb.start()].endswith("non-"):
        return None
    changes = sorted(
        (m.start(), m.end(), s)
        for p, s in ((_UP_ZH, 1), (_DOWN_ZH, -1))
        for m in p.finditer(target)
    )
    if len(changes) != 2:
        return None
    (start, end, driver), (next_start, _, response) = changes
    if re.search(r"随[^，,；;。]{0,32}$", target[:start]) and re.fullmatch(
        r"\s*(?:而|时|[,，])[^，,；;。]{0,16}", target[end:next_start]
    ):
        return sign != driver * response
    return None


def _suspicious(source: str, target: str) -> bool:
    if measurement_changed(source, target):
        return True
    if _reversed_significance(source, target):
        return True
    if _NEGATED_CAUSALITY.search(source):
        for clause in re.split(r"[。！？；，,;]", target):
            if _CAUSAL_ASSERTION.search(clause) and not _NEGATIVE_ZH.search(clause):
                return True
    if _opposed(source, target, _LOWER, _UPPER, _LOWER_ZH, _UPPER_ZH):
        return True
    if _QUALIFIED.search(source) or _NEGATIVE_ZH.search(target):
        return False
    if _UNCERTAIN.search(source) and _CERTAIN_ZH.search(target):
        return True
    if (reversed_trend := _slope(source, target)) is not None:
        return reversed_trend
    return _opposed(source, target, _UP, _DOWN, _UP_ZH, _DOWN_ZH)


_EVENT_YEAR = re.compile(
    r"\b[A-Z]{2,}(?:[\s-]+[A-Z]{2,})*\s+((?:19|20)\d{2})\s+"
    r"(?:assessors?|participants?|runs?|reviewers?|systems?|evaluators?)\b"
)
_TRAIN_FRACTION = re.compile(r"\b(\d{1,3}/\d{1,3})\s+(?:random\s+)?train(?:ing)?[- /]test\s+split")
_BASE_SHARE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?\s*%)\s+(?:of\s+(?:(?:the|its|their)\s+)?)?"
    r"(?:(?:training|original|baseline|total|compute)\s+){0,2}(?:budget|time|cost|memory)\b"
)


def growth_factor(prefix: str) -> bool:
    """A scalar after a growth verb can describe the new level rather than a gain."""
    if not (factor := FACTOR_OF.search(prefix)):
        return False
    clause = re.split(r"[.;:,!?]", prefix[: factor.start()].casefold())[-1]
    # A negated derivative describes a constraint, not the direction
    # of the subsequent multiplicative change (e.g. non-decreasing).
    clause = re.sub(r"\bnon[-‐‑]", "non", clause)
    return bool(_UP.search(clause) and not _DOWN.search(clause))


def _quantity_role_changed(source: str, target: str) -> bool:
    """Flag a change in what a preserved value measures, even across sentence breaks."""
    if not any(c.isdecimal() for c in source):
        return False
    if any(re.search(rf"(?<!\d){y}\s*(?:名|位|次)", target) for y in _EVENT_YEAR.findall(source)):
        return True
    if any(re.search(rf"(?<!\d){r}\s*次", target) for r in _TRAIN_FRACTION.findall(source.lower())):
        return True
    if "倍" in target and "factor" in source.casefold():
        for amount in re.finditer(NUMBER, source):
            if growth_factor(source[: amount.start()]) and re.search(
                r"增(?:幅|加|长)(?:的幅度)?\s*(?:不超过|最多|至少|超过|低于|了|约)?\s*"
                + re.escape(amount[0])
                + r"\s*倍",
                target,
            ):
                return True
    for value in _BASE_SHARE.findall(source.lower()):
        amount = re.escape(value.rstrip("%").rstrip())
        if re.search(rf"(?:减少|降低|节省|少|低)(?:了|约|大约)?\s*{amount}\s*%", target):
            return True
    return False


def reversed_predicate(source: str, target: str):
    """Find one opposed movement, with aligned sentences and a unique target span.

    Comparatives can switch subjects. Coupled trends, negation, uncertainty
    and ambiguous alignment need context beyond a single verb.
    """
    if not (_UP_ZH.search(target) or _DOWN_ZH.search(target)):
        return None
    en = [s.strip() for s in _SENTENCE.split(source) if s.strip()]
    zh = [s.strip() for s in _SENTENCE.split(target) if s.strip()]
    if len(en) != len(zh):
        return None
    found = None
    for original, translated in zip(en, zh, strict=True):
        lower = original.casefold()
        if not _opposed(lower, translated, _UP, _DOWN, _UP_ZH, _DOWN_ZH):
            continue
        verbs = [m for pattern in (_UP, _DOWN) for m in pattern.finditer(lower)]
        edits = _UP_ZH.findall(translated) + _DOWN_ZH.findall(translated)
        if (
            found
            or len(verbs) != 1
            or len(edits) != 1
            or target.count(translated) != 1
            or verbs[0][0] in {"higher", "lower", "growth", "reduction"}
            or lower[: verbs[0].start()].endswith(("-", "‐", "‑"))
            or _QUALIFIED.search(lower)
            or _NEGATIVE_ZH.search(translated)
            or _UNCERTAIN.search(lower)
            or "随" in translated
            or edits[0].endswith(("于", "至"))
        ):
            return None
        found = original, translated, edits[0], _UP_ZH if _UP.fullmatch(verbs[0][0]) else _DOWN_ZH
    return found


# Only compare explicit replacements with two preserved, distinct names.
# The arguments of "replace X with Y" and "用 Y 替换 X" occur in opposite order.
_NAME = r"[a-zA-Z][a-zA-Z0-9_+-]{1,47}(?:\.\d[a-zA-Z0-9_+-]{0,47})?"
_END = r"(?![a-zA-Z0-9_+-]|\.\d)"
_WORD = r"(?!(?:for|in|using|with|by|and|or|on|via|from|to)\b)[a-z0-9-]{1,48}"
_RELATION = re.compile(r"\breplac(?:e[sd]?|ing)\b", re.ASCII | re.I)
_OPERAND = (
    rf"(?:(?:an?|the|our)\s+)?(?:(?:{_WORD}\s+){{1,6}}\(({_NAME})\)|"
    rf"({_NAME}){_END}(?!\s+(?-i:[A-Z])))"
)
_COMPONENT = r"(?:\s+(?:models?|layers?|modules?|networks?|encoders?|decoders?|optimizers?))?"
_REPLACE_WITH = re.compile(
    rf"\breplac(?:e[sd]?|ing)\s+{_OPERAND}{_COMPONENT}\s+(?:with|by)\s+{_OPERAND}",
    re.ASCII | re.I,
)
_REPLACED_BY = re.compile(
    rf"(?<![a-z0-9_+-]){_OPERAND}{_COMPONENT}\s+(?:is|are|was|were)\s+replaced\s+(?:with|by)\s+{_OPERAND}",
    re.ASCII | re.I,
)
_CHANGE = r"(?:替换|替代|取代|代替)"
_NOUN = r"(?:\s*(?:模型|模块|网络|编码器|解码器|层|优化器))?\s*"
_USE = re.compile(rf"(?:用|以)\s*({_NAME}){_NOUN}(?:来)?{_CHANGE}(?:了|掉)?\s*({_NAME}){_END}")
_SWITCH = re.compile(rf"(?<![a-zA-Z0-9_+-])({_NAME}){_NOUN}替换(?:成|为)\s*({_NAME}){_END}")


def _reversed_replacement(source: str, target: str) -> bool:
    if not _RELATION.search(source) or not re.search(_CHANGE, target):
        return False
    # The engine may split a sentence at a citation. Require a single
    # predicate in each block, rather than pairing unrelated statements.
    if len(_RELATION.findall(source)) != 1 or len(re.findall(_CHANGE, target)) != 1:
        return False
    en = next(part for part in _SENTENCE.split(source) if _RELATION.search(part))
    zh = next(part for part in _SENTENCE.split(target) if re.search(_CHANGE, part))
    if _QUALIFIED.search(en.casefold()) or _NEGATIVE_ZH.search(zh):
        return False
    claim = _REPLACE_WITH.search(en) or _REPLACED_BY.search(en)
    if not claim:
        return False
    old, new = (name for name in claim.groups() if name)
    if old.casefold() == new.casefold() or not all(re.search("[A-Z0-9]", s) for s in (old, new)):
        return False
    if use := _USE.search(zh):
        return use.groups() == (old, new)
    if switch := _SWITCH.search(zh):
        return switch.groups() == (new, old)
    return False


_SLOT = rf"({ENGINE_PLACEHOLDER_PATTERN.pattern}|{MARKER_PATTERN.pattern})"
_CONDITIONAL = re.compile(
    _SLOT + r"\s*(?:(?:appears?|occurs?|observed)\s+)?"
    r"(?:in (?:the )?context of|(?:is )?conditioned (?:on|upon)|given)(?![a-z])\s*"
    r"(?:(?:the )?[a-z-]+ (?:in|of|from)\s*)?" + _SLOT,
    re.IGNORECASE,
)
_COMPARISON = re.compile(
    r"\s*than\s+(?:in (?:the )?context of|(?:when )?(?:conditioned (?:on|upon)|given))\s*"
    r"(?:(?:the )?[a-z-]+ (?:in|of|from)\s*)?" + _SLOT,
    re.IGNORECASE,
)


def conditional_roles(source: str) -> dict[str, str]:
    """Describe explicit roles from a single unambiguous condition, without guessing values."""
    matches = list(_CONDITIONAL.finditer(source))
    if len(matches) != 1:
        return {}
    match = matches[0]
    roles = {"observed": match[1], "context": match[2]}
    if comparison := _COMPARISON.match(source, match.end()):
        roles["comparison_context"] = comparison[1]
    slots = list(roles.values())
    if len(set(slots)) != len(slots) or any(source.count(token) != 1 for token in slots):
        return {}
    return roles


_INVERSE = re.compile(
    r"(给定|以|在)\s*(?:变量|数据|单词|词|事件|样本)?\s*"
    + _SLOT
    + r"\s*(的?上下文(?:环境)?[中下内]|为条件[时下]?|的条件下|[时，])，?"
    r"[^。，；！？.!?;\[\]{}]{0,18}" + _SLOT
)


_CONTEXT = re.compile(
    r"(?:给定|在)\s*"
    + _SLOT
    + r"\s*(?:中(?:的|出现的?)?(?:单词|词汇|词|样本|事件))?的?上下文(?:环境)?[中里下内]"
)
_OBSERVATION = re.compile(
    r"(?:找到|检出|观察到|观测到|发现|采样到|遇到)\s*(?:属于|来自|单词|词|样本|事件)?\s*" + _SLOT
)


def reversed_condition(source: str, target: str) -> tuple[str, str] | None:
    """Only diagnose explicit, unique event/context roles, never marker order alone."""
    source = RICH_TAG_PATTERN.sub("", source)
    target = RICH_TAG_PATTERN.sub("", target)
    pairs = set(_CONDITIONAL.findall(source)) & {
        (a, b)
        for start, a, suffix, b in _INVERSE.findall(target)
        if start == "给定" or suffix not in {"时", "，"}
    }
    # A second context can intervene between the reversed condition
    # and the event. Require both explicit contexts and an independent
    # observation verb in the same sentence before inferring a swap.
    if not pairs and (roles := conditional_roles(source)).get("comparison_context"):
        event, given, other = roles["observed"], roles["context"], roles["comparison_context"]
        for sentence in _SENTENCE.split(target):
            if set(_CONTEXT.findall(sentence)) == {event, other} and _OBSERVATION.findall(
                sentence
            ) == [given]:
                pairs.add((event, given))
    if len(pairs) == 1:
        pair = pairs.pop()
        if pair[0] != pair[1] and all(source.count(x) == target.count(x) == 1 for x in pair):
            return pair
    return None


def needs_claim_review(source: str, translated: str) -> bool:
    """Flag clear reversals for inspection and abstain on ambiguous sentence alignment."""
    if not source or not translated:
        return False
    # Style IDs are not numbers from the experiment. A word or its
    # preposition may change font without changing the relationship.
    source = unicodedata.normalize("NFKC", RICH_TAG_PATTERN.sub("", source))
    target = unicodedata.normalize("NFKC", RICH_TAG_PATTERN.sub("", translated))
    if (
        timing_alignment(source, target) is False
        or result_alignment(source, target) is False
        or any(misplaced_results(source, target))
        or misplaced_margin(source, target)
        or _quantity_role_changed(source, target)
        or _reversed_replacement(source, target)
    ):
        return True
    source = source.casefold()
    en = [s for s in _SENTENCE.split(source) if s.strip()]
    zh = [s for s in _SENTENCE.split(target) if s.strip()]
    if len(en) == len(zh):
        return any(_suspicious(s, t) for s, t in zip(en, zh, strict=True))
    if len(en) == 1 or len(zh) == 1:
        return _suspicious(source, target)
    # Explicit values sometimes remain alignable even after sentence splits.
    return measurement_changed(source, target)
