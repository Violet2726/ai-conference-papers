"""Paired, authored mutations. This is rule coverage, not an independent semantic review."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass

from scisvc.errors import ServiceError
from scisvc.quality.claims import needs_claim_review
from scisvc.quality.numbers import _validate_preserved_numbers

# Distinct numbers and settings exercise token boundaries and nearby context.
CONTEXTS = (
    ("When evaluating the baseline", "评估基线时", 5, 24),
    ("For small queries", "针对短查询", 9, 21),
    ("For high-resolution inputs", "对高分辨率输入", 10, 32),
    ("On the held-out set", "在留出集上", 12, 120),
    ("With limited memory", "在内存受限时", 20, 44),
    ("In a secondary analysis", "在二次分析中", 23, 47),
    ("On rare terms", "对于低频词", 33, 65),
    ("After deduplication", "去重后", 40, 80),
    ("For the new sample", "对于新样本", 57, 91),
    ("Under continuous load", "持续负载下", 63, 95),
)


@dataclass(frozen=True, slots=True)
class Trial:
    category: str
    expected: str
    source: str
    reference: str
    altered: str


def cases():
    for prefix, zh, x, y in CONTEXTS:

        def pair(name, kind, source, correct, wrong, pre=prefix, trans=zh):
            return Trial(
                name,
                kind,
                pre + ", " + source + ".",
                trans + "，" + correct + "。",
                trans + "，" + wrong + "。",
            )

        yield pair(
            "percentage", "reject", f"the precision was {x}%", f"精确率为 {x}%", f"精确率为 {y}%"
        )
        yield pair(
            "exchanged_metrics",
            "review",
            f"we report {x}% precision on LAB-A and {y}% recall on LAB-B",
            f"在 LAB-B 上查全率为 {y}%，在 LAB-A 上查准率为 {x}%",
            f"在 LAB-B 上查准率为 {y}%，在 LAB-A 上查全率为 {x}%",
        )
        yield pair(
            "duplicated_metric",
            "review",
            f"we measured {x}% sensitivity on SET-X and {y}% specificity on SET-Y",
            f"在 SET-X 上灵敏度为 {x}%，在 SET-Y 上特异度为 {y}%",
            f"在 SET-X 上灵敏度为 {x}%，在 SET-Y 上灵敏度为 {y}%",
        )
        yield pair(
            "omitted_metric",
            "review",
            f"we saw a drop of {x}% in TEST-A error rate and {y}% in TEST-B latency",
            f"在 TEST-A 中错误率下降 {x}%，在 TEST-B 中延迟下降 {y}%",
            f"在 TEST-A 中错误率下降 {x}%，在 TEST-B 中下降 {y}%",
        )
        yield pair(
            "decimal", "reject", f"the margin was {x}.25", f"差值为 {x}.25", f"差值为 {x}.52"
        )
        yield pair(
            "omission",
            "reject",
            f"we repeated the comparison {y} times",
            f"我们重复比较了 {y} 次",
            "我们重复了比较",
        )
        yield pair(
            "extra_count",
            "reject",
            f"we used {y} distinct samples",
            f"我们使用了 {y} 个不同的样本",
            f"我们使用了 {y} 个不同的样本和 {x} 个测试集",
        )
        yield pair(
            "citation",
            "reject",
            f"we used the published design [{x}]",
            f"我们沿用了已发表的设计 [{x}]",
            f"我们沿用了已发表的设计 [{y}]",
        )
        yield pair(
            "identifier",
            "reject",
            f"we compare Model{x} to the reference",
            f"我们将 Model{x} 与参照结果进行比较",
            f"我们将 System{x} 与参照结果进行比较",
        )
        yield pair(
            "magnitude",
            "reject",
            f"we index {x} million tokens",
            f"我们为 {x} 百万个词元建立索引",
            f"我们为 {x} 亿个词元建立索引",
        )
        yield pair(
            "part_whole",
            "reject",
            f"we select {x} out of {y} examples",
            f"我们选择 {y} 个样本中的 {x} 个",
            f"我们选择 {x} 个样本中的 {y} 个",
        )
        yield pair(
            "url",
            "reject",
            f"we used https://example.org/source/{x} for testing",
            f"我们使用 https://example.org/source/{x} 进行测试",
            f"我们使用 https://example.org/other/{x} 进行测试",
        )
        yield pair(
            "attachment",
            "reject",
            f"we used {x}k terms and {y} files",
            f"我们使用 {x} 千个词项和 {y} 个文件",
            f"我们使用 {x} 个词项和 {y} 千个文件",
        )
        yield pair(
            "negation",
            "review",
            "the difference does not imply causality",
            "这一差异并不意味着因果关系",
            "这一差异意味着因果关系",
        )
        yield pair(
            "uncertainty", "review", "accuracy may improve", "准确率可能提高", "准确率必然提高"
        )
        yield pair(
            "lower_bound",
            "review",
            f"we require at least {x} observations",
            f"我们至少需要 {x} 项观测",
            f"我们至多需要 {x} 项观测",
        )
        yield pair(
            "upper_bound",
            "review",
            f"we use at most {y} rounds",
            f"我们使用不超过 {y} 轮",
            f"我们使用至少 {y} 轮",
        )
        yield pair(
            "lost_ceiling",
            "review",
            f"latency decreased by up to {x}%",
            f"延迟最多降低了 {x}%",
            f"延迟降低了 {x}%",
        )
        yield pair(
            "exchanged_limits",
            "review",
            f"recall increased by over {x}% and error decreased by about {y}%",
            f"误差降低了约 {y}%，召回率提高了超过 {x}%",
            f"误差降低了超过 {y}%，召回率提高了约 {x}%",
        )
        yield pair(
            "direction_up",
            "review",
            f"the rate increased by {x}%",
            f"比率提高了 {x}%",
            f"比率降低了 {x}%",
        )
        yield pair(
            "direction_down",
            "review",
            f"the time decreased by {x} ms",
            f"用时减少了 {x} 毫秒",
            f"用时增加了 {x} 毫秒",
        )
        yield pair(
            "reversed_values",
            "review",
            f"the rate changed from {x}% to {y}%",
            f"比率从 {x}% 变为 {y}%",
            f"比率从 {y}% 变为 {x}%",
        )
        yield pair(
            "unit_swap",
            "review",
            f"the system used {x} ms and {y} MB",
            f"系统耗时 {x} 毫秒，使用 {y} 兆字节",
            f"系统耗时 {y} 毫秒，使用 {x} 兆字节",
        )
        yield pair(
            "unit_scale", "review", f"the delay was {y} ms", f"延迟为 {y} 毫秒", f"延迟为 {y} 秒"
        )
        yield pair(
            "significance",
            "review",
            "the difference was not statistically significant",
            "该差异不具有统计显著性",
            "该差异具有统计显著性",
        )


def disposition(source, target):
    try:
        _validate_preserved_numbers(source, target)
    except ServiceError as exc:
        if exc.code != "PROTECTED_CONTENT_MISMATCH":
            raise
        return "reject"
    return "review" if needs_claim_review(source, target) else "no_cue"


def evaluate():
    controls = Counter()
    faults = Counter()
    misses = []
    for index, c in enumerate(cases(), 1):
        original = disposition(c.source, c.reference)
        modified = disposition(c.source, c.altered)
        controls[original] += 1
        faults[f"{c.expected}->{modified}"] += 1
        if original != "no_cue" or modified != c.expected:
            misses.append(
                dict(index=index, category=c.category, reference=original, actual=modified)
            )
    return dict(
        kind="authored paired rule checks",
        contexts=len(CONTEXTS),
        independent_semantic_review=False,
        controls=controls,
        mutations=faults,
        misses=misses,
    )


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    raise SystemExit(int(bool(report["misses"])))
