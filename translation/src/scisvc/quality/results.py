"""Bind reported scores and metric names to their explicit evaluation settings."""

import re
from collections import Counter

from scisvc.quality.measurements import _FALL, _RISE, _UNITS
from scisvc.text_shape import (
    MARKER_PATTERN,
    METRIC_AT,
    PERCENT_PAIR,
    RICH_TAG_PATTERN,
    source_sentences,
)

# A reported quantity and its named context are different roles. Their
# *order* is language-dependent. Do not infer a swap from order or from
# proximity alone. Require a complete noun phrase on either side of the
# source preposition and an explicit locative and result in the target.
_AMOUNT = rf"(?:{PERCENT_PAIR.pattern}|[+−-]?\d+(?:\.\d+)?[%‰]?)"
# A digit terminating a setting or cutoff is not a preceding observation.
_START = r"(?<![\w@.,+−–—-])"
_NAME = r"[A-Z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*"
_ABBREVIATION = r"[a-z]?[A-Z][A-Z0-9]{1,14}(?:-[A-Z0-9]{1,8})*"
_METRIC = rf"(?:[A-Z][a-z]{{1,15}}[ -])?{_ABBREVIATION}"
_PAIR = re.compile(rf"({_METRIC})\s+(and|or|&)\s+({_METRIC})")
_NAMED_PAIR = re.compile(rf"(?<![\w./@-]){_PAIR.pattern}(?![\w/@-]|\.[a-zA-Z0-9])")
_MEASURE_HEAD = re.compile(r"\s+(?:scores?|metrics?|measures?)\b", re.I)
_MEASURE_CHANGE = re.compile(
    r"\b(?:points?|improvements?|gains?|increases?|decreases?|drops?|reductions?)\s+in\s+$",
    re.I,
)
COST_METRICS = {
    "latency": r"延迟|时延|延时",
    "perplexity": r"困惑度",
    "error rate": r"错误率|误差率|出错率|误码率",
    "failure rate": r"失败率|故障率",
}
# Only distinctive readings count as explicit evidence. In particular
# 精度 can mean either accuracy or precision in a translated report.
_MEASURES = COST_METRICS | {
    "accuracy": r"准确率|正确率|准确度",
    "precision": r"精确率|查准率",
    "recall": r"召回率|查全率",
    "throughput": r"吞吐量|吞吐率",
    "sensitivity": r"灵敏度|敏感度",
    "specificity": r"特异度|特异性",
}
_MEASURE = "|".join(_MEASURES)
_SETTING_MEASURE = re.compile(rf"\s+({_MEASURE})(?=\s*(?:$|[,.;:)]|and\b|or\b|but\b))")
_LOCATION = r"在\s*{}\s*(?:数据集|测试集|基准|场景)?[上中下]"
_BARE_RESULT = rf"\s*[，,]?\s*(?:{'|'.join(sorted(_RISE | _FALL))}|为|达到)了?\s*约?\s*"
_SCALE = rf"(?:{METRIC_AT.pattern}|{_PAIR.pattern}|{_METRIC}|{_MEASURE}|[a-zμ]{{1,10}})"
_SCORE = re.compile(rf"{_START}({_AMOUNT})\s+({_ABBREVIATION})(?![\w/@-])")
_PLACE = MARKER_PATTERN.pattern
_LABEL = r"[a-z]?[A-Z][A-Za-z0-9]*(?:[-@_.][A-Za-z0-9]+)*"
_PERCENTAGE = r"\d+(?:\.\d+)?%"
_ITEM = rf"(?:{_PLACE}|{_LABEL}|{_PERCENTAGE})"
_MEMBER = re.compile(_ITEM)
_SERIES = rf"{_ITEM}(?:,\s*{_ITEM}){{0,6}},?\s+and\s+{_ITEM}"
_PARALLEL = re.compile(
    rf"(?<![\w@.-])({_SERIES})\s+(?:by|on|for|in terms of)\s+({_SERIES}),?\s+respectively\b"
)
_LIST_JOIN = re.compile(r"\s*(?:和|与|及|以及|、|，|,)\s*")
_RESULT = re.compile(
    rf"{_START}(?P<value>{_AMOUNT}|{_PLACE})"
    rf"(?:\s+(?P<unit>{_SCALE}|{_PLACE}))?"
    rf"\s+(?:on|for|in|using)\s+(?P<name>{_NAME}|{_PLACE})(?![\w-])"
)
_PREVIOUS_AMOUNT = re.compile(rf"{_START}({_AMOUNT}|{_PLACE})\s*(?:,|,?\s+(?:and|or))\s*$")
_NEXT_SETTING = re.compile(rf"\s*(?:,|,?\s+(?:and|or))\s+({_NAME}|{_PLACE})(?![\w-])")
# A result may be a verbal predicate or the complement of a copula.
# Keep every coordination outside the two arguments. Never cross another
# slot, amount or clause boundary to find a plausible entity.
_OUTCOME = (
    r"(?:(?:达到|取得|获得|测得|录得|实现|得到)了?|"
    r"的?(?:分值|得分|结果|表现|性能|成绩)?(?:分别)?[为是])"
)


def measured_value(value: str) -> str:
    """A complete score can still represent a relative gain in its sentence."""
    return score[1] if (score := _SCORE.fullmatch(value)) else value


def named_metric(value: str) -> bool:
    return bool(METRIC_AT.fullmatch(value) or re.fullmatch(_METRIC, value))


def _reports(source: str, markers: dict[str, str]):
    for match in _RESULT.finditer(source):
        amount = markers.get(match["value"], match["value"])
        scale = markers.get(match["unit"], match["unit"]) or ""
        entity = markers.get(match["name"], match["name"])
        if not re.fullmatch(_NAME, entity) or not any(
            c.isupper() or c.isdigit() for c in entity[1:]
        ):
            continue
        if score := _SCORE.fullmatch(amount):
            if scale:
                continue
            amount = score[1]
        if not re.fullmatch(_AMOUNT, amount) or amount.lstrip("+−-").isdecimal():
            continue
        # The last item of a list can carry a shared unit. Matching it
        # to the first member of a second list reverses "respectively".
        previous = _PREVIOUS_AMOUNT.search(source, max(0, match.start() - 64), match.start())
        following = _NEXT_SETTING.match(source, match.end())
        if (previous and re.fullmatch(_AMOUNT, markers.get(previous[1], previous[1]))) or (
            following and re.fullmatch(_NAME, markers.get(following[1], following[1]))
        ):
            continue
        if scale and not (
            named_metric(scale)
            or scale.lower() in _UNITS
            or scale in _MEASURES
            or _PAIR.fullmatch(scale.replace(" 和 ", " and ").replace(" 或 ", " or "))
        ):
            continue
        yield match


def _named_measure(report):
    """A measurement can modify a value or follow the setting name."""
    if unit := report["unit"]:
        return unit if unit in _MEASURES else None
    if match := _SETTING_MEASURE.match(report.string, report.end()):
        return match[1]
    return None


def _joined_measures(pair: re.Match[str]) -> str:
    return pair[1] + (" 或 " if pair[2] == "or" else " 和 ") + pair[3]


def _measure_pairs(text: str):
    """Keep coordinate names together without claiming any value or setting for them."""
    if "respectively" in text.casefold() or not re.search(r"\s(?:and|or|&)\s", text):
        return
    for pair in _NAMED_PAIR.finditer(text):
        left, right = pair.span()
        lead = text[max(0, left - 64) : left]
        if re.search(rf"{_ABBREVIATION}\s*,\s*$", lead):
            continue
        change = _MEASURE_CHANGE.search(lead)
        if _MEASURE_HEAD.match(text, right):
            # Without a left boundary, the apparent first descriptor
            # might be a determiner ("The"). Only bind plain names.
            if change or all(re.fullmatch(_ABBREVIATION, pair[i]) for i in (1, 3)):
                yield pair
        elif change and re.match(
            r"\s*(?:$|[,.;:)]|(?:in|on|for|over|across|with|by)\b)", text[right : right + 32]
        ):
            yield pair


def score_bindings(text: str) -> dict[tuple[int, int], str]:
    """Group descriptors in the raw source before sequential marker IDs are allocated."""
    bound = {pair.span(): _joined_measures(pair) for pair in _measure_pairs(text)}
    known = {}
    for group in _parallel_results(text, {}):
        # Bind whole names before isolated acronym matches can split
        # a mixed-case model or dataset across several unrelated slots.
        for label, _ in group:
            bound[label.span()] = label[0]
    for match in _reports(text, {}):
        unit = match["unit"]
        if unit and (pair := _PAIR.fullmatch(unit)):
            # Two named metrics can share one change. Keep the change
            # separate so it can follow both names in Chinese.
            bound[match.span("unit")] = _joined_measures(pair)
        elif unit and re.fullmatch(_ABBREVIATION, unit):
            known.setdefault(unit, []).append(match.start())
    if known:
        # Within this sentence the same metric may also be reported
        # without repeating the setting. Never infer a missing unit.
        sentence = 0
        remaining = iter(re.finditer(r"(?<!\d)\.|\.(?!\d)|[!?;\n]", text))
        end = next(remaining, None)
        for score in _SCORE.finditer(text):
            while end and end.start() < score.start():
                sentence = end.end()
                end = next(remaining, None)
            stop = end.start() if end else len(text)
            if not score[1].lstrip("+−-").isdecimal() and any(
                sentence <= i < stop for i in known.get(score[2], ())
            ):
                bound[score.span()] = score[0]
    return bound


def result_roles(source: str, markers: dict[str, str]) -> dict[str, str]:
    """Return only closed role names for plain slots. No paper text becomes an instruction."""
    roles = {}
    scales = set()
    for match in _reports(source, markers):
        value, scale, place = match["value"], match["unit"], match["name"]
        if value not in markers or place not in markers:
            continue
        if scale and scale not in markers and scale not in _MEASURES:
            continue
        roles[place] = "Setting"
        if score := _SCORE.fullmatch(markers[value]):
            scales.add(score[2])
            roles[value] = "Score"
        else:
            roles[value] = "Value"
        if scale in markers:
            roles[scale] = "Measure"
    # score_bindings already established these complete values. The noun
    # after a conjunction can be another score, not another benchmark.
    # Keep its type without claiming it has a particular evaluation setting.
    if scales:
        for token, raw in markers.items():
            if (score := _SCORE.fullmatch(raw)) and score[2] in scales:
                roles.setdefault(token, "Score")
    return roles


def _parallel_results(source: str, markers: dict[str, str]):
    """Only align two adjacent lists of equal length explicitly tied by 'respectively'."""
    if "respectively" not in source:
        return
    for match in _PARALLEL.finditer(source):
        a, b = (list(_MEMBER.finditer(source, *match.span(i))) for i in (1, 2))
        if len(a) != len(b):
            continue
        first = a[0][0]
        names, values = (a, b) if re.fullmatch(_LABEL, markers.get(first, first)) else (b, a)
        raw = [markers.get(m[0], m[0]) for m in names + values]
        if len(set(raw)) != len(raw):
            continue
        if not all(
            re.fullmatch(_LABEL, name) and any(c.isupper() or c.isdigit() for c in name[1:])
            for name in raw[: len(names)]
        ):
            continue
        if all(re.fullmatch(_PERCENTAGE, v) for v in raw[len(names) :]):
            yield list(zip(names, values, strict=True))


def results_by_setting(source: str, markers: dict[str, str]) -> dict[str, str]:
    """Supply a compact binding table only when settings compete within the row."""
    references = {}
    for series in _parallel_results(source, markers):
        if all(k[0] in markers and v[0] in markers for k, v in series):
            references.update({k[0][2:-2]: v[0][2:-2] for k, v in series})
    for match in _reports(source, markers):
        fields = [match["value"]]
        if match["unit"] and match["unit"] not in _MEASURES:
            fields.append(match["unit"])
        setting = match["name"]
        if setting in markers and all(field in markers for field in fields):
            values = [field[2:-2] for field in fields]
            if metric := _named_measure(match):
                values.append(metric)
            references[setting[2:-2]] = " ".join(values)
    return references if len(references) > 1 else {}


def _whole(value: str):
    return re.compile(rf"(?<![A-Za-z0-9_@.-]){re.escape(value)}(?![A-Za-z0-9_@-])")


def _parallel_alignment(pairs: dict[str, str], target: str) -> bool | None:
    # A translator may reorder both lists together. Require one occurrence
    # per label and value and a visible alignment cue within the clause.
    positions = {}
    for term in (*pairs, *pairs.values()):
        hits = list(_whole(term).finditer(target))
        if len(hits) != 1:
            return None
        positions[term] = hits[0]
    ordered = []
    for series in (pairs, pairs.values()):
        items = sorted(series, key=lambda term: positions[term].start())
        for left, right in zip(items, items[1:], strict=False):
            gap = target[positions[left].end() : positions[right].start()]
            if not _LIST_JOIN.fullmatch(gap):
                return None
        ordered.append(items)
    first = min(m.start() for m in positions.values())
    last = max(m.end() for m in positions.values())
    clause = target[first:last]
    if re.search(r"[。；;!?！？\n]", clause):
        return None
    if not re.search(r"分别|依次", target[max(0, first - 6) : last]):
        return None
    return [pairs[name] for name in ordered[0]] == ordered[1]


def _coordinated_scores(source: str):
    if "respectively" not in source:
        return
    for sentence in source_sentences(RICH_TAG_PATTERN.sub("", source)):
        if "respectively" not in sentence:
            continue
        series: dict[str, list[str]] = {}
        for score in _SCORE.finditer(sentence):
            if score[2].lower() not in _UNITS:
                series.setdefault(score[2], []).append(score[1])
        repeated = [(unit, values) for unit, values in series.items() if len(set(values)) >= 2]
        if repeated:
            reports = list(_reports(sentence, {}))
            for unit, values in repeated:
                yield unit, values, reports


def unresolved_result_owners(source: str) -> bool:
    """A repeated metric can refer to methods, conditions or datasets.

    Without a separate named setting per score, even matching score order
    cannot verify those subjects. Ask the reader to compare the source.
    """
    for unit, values, reports in _coordinated_scores(source):
        named = [m for m in reports if m["unit"] == unit]
        if len({m["name"] for m in named}) != len(values) or Counter(
            m["value"] for m in named
        ) != Counter(values):
            return True
    return False


def _score_series(source: str, target: str):
    """Check the types of coordinated arguments when only one setting is given.

    Never invent a setting for the other scores. A locative list containing
    both the benchmark and one of its measured quantities is evidence of a
    role error. Reordered scores alone say nothing about reordered subjects.
    """
    if "在" not in target:
        return
    for unit, values, reports in _coordinated_scores(source):
        if len(reports) != 1 or reports[0]["unit"] != unit or len(set(values)) != len(values):
            continue
        name = reports[0]["name"]
        scores = [value + unit for value in values]
        ordered = _LIST_JOIN.pattern.join(map(re.escape, scores))
        setting = _whole(name)
        evidence = []
        for clause in re.split(r"[。；;!?！？\n]", target):
            if not setting.search(clause) or unit not in clause:
                continue
            compact = re.sub(r"\s+", "", clause)
            for group in re.finditer(r"在([^在上中]{1,128})[上中]", compact):
                items = _LIST_JOIN.split(group[1])
                outcome = re.match(_OUTCOME, compact[group.end() :])
                result = compact[group.end() + outcome.end() :] if outcome else ""
                # Check complete operands as well as a number split from
                # its unit across the predicate. A bare threshold, an input
                # size or a score used as a baseline is not proof of this.
                if set(scores).intersection(items) and (name in items or setting.match(result)):
                    evidence.append(False)
                if result and set(values).intersection(items):
                    if re.match(rf"{re.escape(unit)}(?![A-Za-z0-9_-])", result):
                        evidence.append(False)
                if (
                    items == [name]
                    and "分别" in compact
                    and re.search(rf"(?<![\d.+−-]){ordered}(?![a-zA-Z0-9_-])", compact)
                ):
                    evidence.append(True)
        yield all(evidence) if evidence else None


def result_alignment(source: str, target: str) -> bool | None:
    """Check both explicit pairings and individually stated settings."""
    if "在" not in target and "respectively" not in source:
        return None
    source = RICH_TAG_PATTERN.sub("", source)
    target = RICH_TAG_PATTERN.sub("", target)
    checks = [
        _parallel_alignment({k[0]: v[0] for k, v in group}, target)
        for group in _parallel_results(source, {})
    ]
    checks.extend(_score_series(source, target))
    # An explicit list can coexist with separate per-setting claims. A
    # match for the list cannot confirm an ambiguous rewrite of the rest.
    reports = list(_reports(source, {}))
    if len(reports) >= 2 and len({m["name"] for m in reports}) == len(reports):
        checks.append(_setting_alignment(source, target, reports))
    if False in checks:
        return False
    return True if checks and all(checks) else None


def _measure_alignment(report, reports, locations, target: str) -> bool | None:
    """A metric is part of the assignment even when every number survived."""
    measure = _named_measure(report)
    if not measure:
        return True
    if len(re.findall(rf"\b{measure}\b", report.string, re.I)) != 1:
        return None
    name = report["name"]
    witness = re.compile(_MEASURES[measure])
    owners = {key for key, clause in locations.items() if witness.search(clause)}
    # Physical units and a single abbreviation can denote the very same
    # quantity (ms and latency, PPL and perplexity). Neither distinguishes
    # two metrics. Require a competing explicit name or a coordinated pair.
    competing = {
        other["name"]
        for other in reports
        if other["name"] != name
        and (_named_measure(other) or _PAIR.fullmatch(other["unit"] or ""))
        and _whole(other["value"]).search(locations[other["name"]])
    }
    if owners & competing:
        return False
    # Never infer an omission from an unfamiliar synonym. The entire
    # predicate must reduce to a verb and a number, with no other subject.
    if (
        competing
        and not witness.search(target)
        and re.fullmatch(
            r"\s*[而但]?"
            + _LOCATION.format(re.escape(name))
            + _BARE_RESULT
            + re.escape(report["value"])
            + r"\s*",
            locations[name],
        )
    ):
        return False
    return True if owners == {name} and len(witness.findall(target)) == 1 else None


def _setting_alignment(source: str, target: str, reports: list[re.Match[str]]) -> bool | None:
    """Check explicit assignments without assuming that the two languages order results alike.

    One result per setting, one named setting per clause, unique literal
    evidence. Shared measures and collective predicates are not witnesses.
    """
    if "在" not in target:
        return None
    names = {m["name"] for m in reports}
    locations = {}
    # Keep an introductory locative ("在 … 上，") with its predicate.
    for clause in re.split(r"[。;；!?！？\n]|(?<![上中下])[，,](?!\d)", target):
        present = [name for name in names if _whole(name).search(clause)]
        if len(present) != 1:
            continue
        name = present[0]
        if re.search(_LOCATION.format(re.escape(name)), clause):
            if name in locations:
                return None
            locations[name] = clause
    if locations.keys() != names:
        return None

    terms = {}
    for report in reports:
        unit = report["unit"] or ""
        # The same measure at two cutoffs can have different owners.
        labels = (
            [unit]
            if METRIC_AT.fullmatch(unit)
            else re.findall(rf"(?<![a-zA-Z0-9]){_ABBREVIATION}\b", unit)
        )
        terms[report["name"]] = [report["value"], *labels]
    counts = Counter(term for values in terms.values() for term in values)
    measures = [_measure_alignment(r, reports, locations, target) for r in reports]
    if False in measures:
        return False
    confirmed = all(measures)
    for name, values in terms.items():
        for index, term in enumerate(values):
            if counts[term] > 1 and index:
                continue
            witness = _whole(term)
            if len(witness.findall(source)) != 1 or len(witness.findall(target)) != 1:
                confirmed = False
            elif not witness.search(locations[name]):
                if any(witness.search(clause) for clause in locations.values()):
                    return False
                confirmed = False
    return True if confirmed else None


def misplaced_results(source: str, target: str, markers: dict[str, str] | None = None):
    """Find a quantity occupying a context and its own context presented as the score."""
    if "在" not in target:
        return
    for report in _reports(source, markers or {}):
        if not re.match(r"\s*(?:[,.;:)]|$|and\b|or\b|but\b)", source[report.end() :]):
            continue
        number, unit, name = report["value"], report["unit"], report["name"]
        if markers is not None and any(v and v not in markers for v in (number, unit, name)):
            continue
        quantity = re.escape(number) + (r"\s*" + re.escape(unit) if unit else "")
        inverse = re.compile(
            rf"在\s*(?P<quantity>{quantity})\s*(?:上|中)\s*{_OUTCOME}\s*"
            rf"(?P<context>{re.escape(name)})(?![A-Za-z0-9_-])"
        )
        yield from inverse.finditer(target)
