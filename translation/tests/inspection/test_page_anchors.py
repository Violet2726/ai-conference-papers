from scisvc.inspection.alignment import _dp_align_interval
from scisvc.inspection.completeness import tracked_spans
from scisvc.inspection.english import _unchanged_english_run

_ALIGNMENT_PROSE = (
    "The model learns useful representations from labeled examples and improves "
    "performance across diverse benchmark datasets by selecting an optimization "
    "strategy that generalizes reliably to unseen examples."
)


_ALIGNMENT_PROSE_ZH = "该模型从有标签的样本中学习有用的表示，并通过选择优化策略提升性能。"


def test_equal_alignment_scores_follow_reading_order_and_keep_missing_evidence():
    def align(n, m, box):
        return _dp_align_interval(
            list(range(n)),
            list(range(m)),
            ["renamed"] * n,
            ["改名后的指标"] * m,
            [box] * n,
            [box] * m,
        )

    # Without geometry every equally plausible assignment remains
    # unverified. Split the last repeated label before the first.
    assert align(2, 5, None) == ({0: [0], 1: [1, 2, 3, 4]}, {0, 1}, set(range(5)))
    assert align(5, 2, None) == ({0: [0], 1: [0], 2: [1], 3: [1], 4: [1]}, set(range(5)), {0, 1})
    assert align(0, 2, None) == ({}, set(), {0, 1})
    assert align(2, 0, None) == ({}, {0, 1}, set())
    assert align(1, 26, (10, 10, 110, 20)) == ({0: list(range(2, 26))}, set(), {0, 1})


def test_alignment_keeps_the_interval_budget_on_both_axes():
    blocks = ["Method names"] * 346
    keys = list(range(len(blocks)))
    assert _dp_align_interval(keys, keys, blocks, blocks, [None] * 346, [None] * 346) is None


def test_alignment_verifies_fragmented_paragraph_by_geometry():
    # Extraction splits the translated paragraph into per-line blocks
    # inside the source box; counts differ from the source, which the
    # old interval logic abandoned as unverified.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [(_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 180.0)],
        [
            ("该模型从有标签的样本中", 50.0, 100.0, 300.0, 118.0),
            ("学习有用的表示，并通过", 50.0, 120.0, 300.0, 138.0),
            ("选择优化策略提升性能，", 50.0, 140.0, 300.0, 158.0),
            ("并可靠地泛化到未见样本。", 50.0, 160.0, 280.0, 178.0),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_fragment_anchors_do_not_veto_page_alignment():
    # Formula glyph fragments extract in arbitrary order: the tall
    # radical glyph and the neighbouring formula row swap extraction
    # positions between source and output, so their unique-geometry
    # anchors cross. Fragment anchors carry no reading-order identity
    # and must not abandon the whole page's alignment, which would
    # report every unanchored prose paragraph as unverified.
    middle = (
        "We evaluate the proposed method on regularized logistic regression "
        "using the standard benchmark dataset and compare against strong "
        "baselines under identical training conditions."
    )
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 160.0),
            ("p", 300.0, 180.0, 310.0, 220.0),
            (middle, 100.0, 230.0, 500.0, 290.0),
            ("θt −α · gt/", 100.0, 180.0, 200.0, 195.0),
            (
                "We optimize the network using stochastic gradient descent and "
                "report stable results across every training configuration.",
                100.0,
                310.0,
                500.0,
                370.0,
            ),
        ],
        [
            (_ALIGNMENT_PROSE_ZH, 100.0, 100.0, 500.0, 160.0),
            ("θt −α · t−1/2 · bmt/", 100.0, 175.0, 210.0, 200.0),
            ("我们在正则化逻辑回归上评估所提出的方法，", 100.0, 230.0, 500.0, 248.0),
            ("使用标准基准数据集，并在相同的训练条件下", 100.0, 250.0, 500.0, 268.0),
            ("与强基线进行比较。", 100.0, 270.0, 300.0, 288.0),
            ("lim bvt = θt −α · gt/", 290.0, 170.0, 420.0, 230.0),
            (
                "我们使用随机梯度下降优化网络，并报告每个训练配置下的稳定结果。",
                100.0,
                310.0,
                500.0,
                370.0,
            ),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_overlap_total_capped_at_block_area():
    # Neighbouring output boxes overlap the prose box and each other,
    # so pairwise intersections sum beyond the prose box's area. The
    # boundary penalty compared captured overlap against that
    # inflated total, fired for the correct group, and the DP skipped
    # translated blocks instead of grouping them.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            ("θt = θt−1 −α · gt", 100.0, 80.0, 500.0, 120.0),
            ("βt−1", 100.0, 60.0, 200.0, 75.0),
            ("βt−2", 210.0, 60.0, 310.0, 75.0),
            ("βt−3", 320.0, 60.0, 420.0, 75.0),
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 200.0),
        ],
        [
            ("θt = θt−1 −α · gt", 100.0, 90.0, 500.0, 140.0),
            ("βt−1", 100.0, 60.0, 200.0, 75.0),
            ("βt−2", 210.0, 60.0, 310.0, 75.0),
            ("βt−3", 320.0, 60.0, 420.0, 75.0),
            (
                "该模型从有标签的样本中学习有用的表示，并通过选择优化策略",
                100.0,
                100.0,
                500.0,
                170.0,
            ),
            ("提升性能，并可靠地泛化到未见样本。", 100.0, 130.0, 500.0, 200.0),
        ],
        alignment_status=status,
    )

    assert (count, excerpt, block_index) == (0, "", -1)
    assert not status["alignment_unverified"]


def test_alignment_crossing_prose_anchors_stay_unverified():
    # Retained prose paragraphs whose exact-identity anchors cross
    # mean extraction order is not reading order; the page stays
    # unverified instead of trusting a monotonic partition.
    other = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    middle = (
        "We evaluate the proposed method on regularized logistic regression "
        "using the standard benchmark dataset and compare against strong "
        "baselines under identical training conditions."
    )
    status = {}
    _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 100.0, 100.0, 500.0, 160.0),
            (middle, 100.0, 180.0, 500.0, 240.0),
            (other, 100.0, 260.0, 500.0, 320.0),
        ],
        [
            (other, 100.0, 100.0, 500.0, 160.0),
            ("我们在正则化逻辑回归上评估所提出的方法，", 100.0, 180.0, 500.0, 198.0),
            ("使用标准基准数据集，并在相同的训练条件下", 100.0, 200.0, 500.0, 218.0),
            ("与强基线进行比较。", 100.0, 220.0, 300.0, 238.0),
            (_ALIGNMENT_PROSE, 100.0, 260.0, 500.0, 320.0),
        ],
        alignment_status=status,
    )

    assert status["alignment_unverified"]
    assert status["unverified_source_block_indices"] == [1]


def test_alignment_verifies_merged_output_block_by_geometry():
    second = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            (second, 50.0, 155.0, 300.0, 205.0),
        ],
        [(_ALIGNMENT_PROSE_ZH + "我们使用随机梯度下降优化网络。", 50.0, 100.0, 300.0, 205.0)],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_merges_caption_whose_translation_flows_into_body_block():
    # A caption merged into one semantic paragraph translates as a
    # continuous flow: its first output block also carries the start
    # of the following paragraph, so no partition boundary between
    # caption and body is identifiable from geometry. The DP must
    # choose the merged group the geometry can prove instead of the
    # split at the extraction boundary, whose per-group evidence
    # bonuses multiply but which can never verify (CLIP p.3: the
    # 58-character caption line stayed unverified on every run).
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (
                "Figure 2. CLIP is much more efficient at zero-shot transfer",
                54.9,
                233.2,
                289.6,
                242.2,
            ),
            (
                "than our image caption baseline. Although highly expressive, "
                "we found that transformer-based models generalize reliably "
                "to unseen datasets and improve performance across diverse "
                "benchmarks by selecting an optimization strategy that "
                "learns useful representations from labeled examples.",
                55.1,
                244.1,
                290.6,
                318.9,
            ),
        ],
        [
            (
                "图 2. CLIP 在零样本迁移上效率高得多，优于我们的图像描述基线。",
                55.0,
                230.0,
                288.6,
                251.9,
            ),
            (
                "尽管表达能力很强，我们发现基于变换器的模型能可靠地泛化到未见数据集，",
                55.3,
                252.3,
                287.7,
                274.7,
            ),
            (
                "并通过选择优化策略，从有标签样本中学习有用表示，提升性能。",
                55.3,
                275.2,
                289.2,
                309.0,
            ),
        ],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_verifies_fragmented_retained_block_by_exact_words():
    status = {}
    count, _excerpt, _block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            ("Proceedings of the National Academy of Sciences", 50.0, 160.0, 300.0, 180.0),
        ],
        [
            (_ALIGNMENT_PROSE_ZH, 50.0, 100.0, 300.0, 150.0),
            ("Proceedings of the National", 50.0, 160.0, 300.0, 170.0),
            ("Academy of Sciences", 50.0, 170.0, 220.0, 180.0),
        ],
        alignment_status=status,
    )

    assert count == 0
    assert not status["alignment_unverified"]


def test_alignment_reports_missing_source_and_extra_output():
    missing_status = {}
    _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            ("Abstract", 50.0, 160.0, 110.0, 176.0),
        ],
        [("摘要", 50.0, 160.0, 90.0, 176.0)],
        alignment_status=missing_status,
    )
    assert missing_status["alignment_unverified"]
    assert missing_status["unverified_source_block_indices"] == [0]

    extra_status = {}
    _unchanged_english_run(
        [(_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0)],
        [
            (_ALIGNMENT_PROSE_ZH, 50.0, 100.0, 300.0, 150.0),
            ("这是额外出现的版面文字。", 50.0, 400.0, 300.0, 430.0),
        ],
        alignment_status=extra_status,
    )
    assert extra_status["alignment_unverified"]
    assert extra_status["unverified_output_block_indices"] == [1]


def test_alignment_swapped_output_order_verifies_as_group_and_finds_residue():
    # Output blocks swapped against extraction order still form one
    # geometry-proven group, and source-backed residue in the
    # swapped block is reported through the group mapping.
    second = (
        "We optimize the network using stochastic gradient descent and report "
        "stable results across every training configuration we evaluated."
    )
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [
            (_ALIGNMENT_PROSE, 50.0, 100.0, 300.0, 150.0),
            (second, 50.0, 200.0, 300.0, 250.0),
        ],
        [
            ("我们使用随机梯度下降优化网络并报告稳定结果。", 50.0, 200.0, 300.0, 250.0),
            ("该模型学习表示。 generalizes reliably", 50.0, 100.0, 300.0, 150.0),
        ],
        alignment_status=status,
    )

    assert count > 0
    assert "generalizes" in excerpt
    assert block_index == 0
    assert not status["alignment_unverified"]


def test_alignment_string_only_split_maps_but_stays_unverified():
    # Without geometry, order alone is not identity: the split still
    # maps for residue checks, but the page stays unverified.
    status = {}
    count, excerpt, block_index, _offset = _unchanged_english_run(
        [_ALIGNMENT_PROSE],
        ["该模型从有标签的样本中学习表示。", "generalizes reliably"],
        alignment_status=status,
    )

    assert count == 2
    assert excerpt == "generalizes reliably"
    assert block_index == 0
    assert status["alignment_unverified"]


def test_whole_paragraphs_require_unique_complete_visible_runs():
    source = ["◇ Compared with a different baseline", "the improvement is 5.1%."]
    target = ["◇ 与另一种基线相比，", "表现提升了", "5.1%。"]
    pair = (
        "(cid:8) Compared with a different baseline the improvement is 5.1%.",
        "(cid:8) 与另一种基线相比，<style id='5'>表现提升了</style>5.1%。",
    )
    assert list(tracked_spans([pair], source, target)) == [(range(2), range(3))]
    for visible in (
        target + target,
        target[:-1],
        target[:-1] + ["51%。"],
        target[:-1] + ["5.1%。原文另有一段。"],
        ["★ 与另一种基线相比，", *target[1:]],
    ):
        assert not list(tracked_spans([pair], source, visible))
    assert not list(tracked_spans([pair, pair], source, target))
    assert not list(tracked_spans([pair], [*source, *source], target))


def test_translated_line_wrapping_needs_both_text_and_colocated_paper_evidence():
    source = [
        ("The paper analyses several time-dependent phenomena in a large cohort.", 0, 0, 320, 14),
        ("Observed changes occurred after the final trial.", 0, 14, 260, 30),
    ]
    target = [
        ("本文分析大型队列中随时间而变化的现象。观察到的变化发生在", 0, 0, 310, 15),
        ("末次试验后。", 0, 16, 34, 28),
    ]
    row = (" ".join(item[0] for item in source), "".join(item[0] for item in target))

    def unresolved(shift, rows, dx=0):
        status = {}
        score, *_ = _unchanged_english_run(
            source,
            [(text, x + shift, y, r + shift, b) for text, x, y, r, b in target],
            alignment_status=status,
            output_x_offset=dx,
            translations=rows,
        )
        assert not score
        return status["alignment_unverified"]

    assert unresolved(0, [])
    assert not unresolved(0, [row])
    assert not unresolved(580, [row], -580)
    assert unresolved(580, [row])
    assert unresolved(0, [(row[0], row[1][:-1])])
