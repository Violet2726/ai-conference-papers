from scisvc.translation.source import (
    _document_punctuation_text,
    _drop_absorbed_placeholder_punctuation,
)


class _FakePage:
    def __init__(self, text):
        self._text = text

    def get_text(self):
        return self._text


def _punctuation_evidence(text):
    return _document_punctuation_text([_FakePage(text)])


def test_absorbed_citation_comma_drops_stacked_chinese_comma():
    # BabelDOC absorbs the comma after [1, 9] into {v3}; the model
    # writes its own ， and typesetting would stack "[1, 9], ，".
    source = "the notorious problem of vanishing gradients {v3}which hamper convergence"
    evidence = _punctuation_evidence(
        "the notorious problem of vanishing gradients [1, 9], which hamper convergence"
    )
    translated = "臭名昭著的梯度消失问题 {v3}，它们会阻碍收敛"
    assert (
        _drop_absorbed_placeholder_punctuation(source, translated, evidence)
        == "臭名昭著的梯度消失问题 {v3}它们会阻碍收敛"
    )


def test_absorbed_citation_comma_drops_stacked_sentence_period():
    # Reordered to sentence end, the model writes 。 after a
    # placeholder that already carries the source comma: "[14], 。".
    source = "We do not use dropout {v11}following the practice in the paper"
    evidence = _punctuation_evidence(
        "We do not use dropout [14], following the practice in the paper"
    )
    translated = "遵循文中的做法，我们不使用 dropout {v11}。"
    assert (
        _drop_absorbed_placeholder_punctuation(source, translated, evidence)
        == "遵循文中的做法，我们不使用 dropout {v11}"
    )


def test_absorbed_footnote_and_formula_commas_drop_stacked_punctuation():
    footnote_source = "the foundation of our submissions {v1}where we also won prizes"
    footnote_evidence = _punctuation_evidence(
        "the foundation of our submissions 1, where we also won prizes"
    )
    assert (
        _drop_absorbed_placeholder_punctuation(
            footnote_source, "是我们提交方案的基础 {v1}，我们还赢得了奖项", footnote_evidence
        )
        == "是我们提交方案的基础 {v1}我们还赢得了奖项"
    )
    formula_source = "the shorter side is sampled in {v2}for scale augmentation purposes"
    formula_evidence = _punctuation_evidence(
        "the shorter side is sampled in [256, 480], for scale augmentation purposes"
    )
    assert (
        _drop_absorbed_placeholder_punctuation(
            formula_source, "较短边采样为 {v2}，以进行尺度增强", formula_evidence
        )
        == "较短边采样为 {v2}以进行尺度增强"
    )


def test_legitimate_placeholder_punctuation_is_kept():
    # Visible source period converted by the model.
    source = "shortcut connections with gating functions {v1}. These gates are data dependent"
    evidence = _punctuation_evidence(
        "shortcut connections with gating functions [15]. These gates are data dependent"
    )
    translated = "带门控函数的捷径连接 {v1}。这些门是数据依赖的"
    assert _drop_absorbed_placeholder_punctuation(source, translated, evidence) == translated
    # Chinese comma the source never had, after a citation with no
    # absorbed comma: the document proves there is nothing to stack on.
    source = "It has been shown {v1}that these solvers converge much faster"
    evidence = _punctuation_evidence("It has been shown [3, 45, 46] that these solvers converge")
    translated = "已有研究表明 {v1}，这些求解器收敛得更快"
    assert _drop_absorbed_placeholder_punctuation(source, translated, evidence) == translated
    # Visible source comma after a value (enumeration) is the model's
    # to convert; decimals and abbreviations carry no placeholder and
    # are never touched.
    source = "the channels are {v1}, 64 and 128 respectively in each stage"
    evidence = _punctuation_evidence("the channels are 32, 64 and 128 respectively, e.g. 0.5")
    translated = "各阶段通道数分别为 {v1}，64 和 128，例如 0.5"
    assert _drop_absorbed_placeholder_punctuation(source, translated, evidence) == translated


def test_unproven_or_ambiguous_absorption_keeps_punctuation():
    source = "the notorious problem of vanishing gradients {v3}which hamper convergence"
    translated = "臭名昭著的梯度消失问题 {v3}，它们会阻碍收敛"
    # No document evidence at all.
    assert _drop_absorbed_placeholder_punctuation(source, translated, "") == translated
    # The same context occurs both with and without an absorbed comma.
    evidence = _punctuation_evidence(
        "vanishing gradients [1, 9], which hamper convergence; "
        "vanishing gradients [2] which hamper convergence"
    )
    assert _drop_absorbed_placeholder_punctuation(source, translated, evidence) == translated


def test_absorbed_comma_proof_survives_repeated_context_word():
    # The context word repeats earlier in the same sentence, so a
    # non-overlapping evidence scan consumed the true occurrence
    # inside the earlier false one and the period in that span vetoed
    # the proof: "[71], ，" reached the reader (DDPM).
    source = (
        "See Fig. 1 for CIFAR10 samples, Fig. 3 and Fig. 4 for LSUN "
        "{v2}samples {v3}and Appendix D for more"
    )
    evidence = _punctuation_evidence(
        "See Fig. 1 for CIFAR10 samples, Fig. 3 and Fig. 4 for LSUN "
        "256 x 256 samples [71], and Appendix D for more"
    )
    translated = "图 3 和图 4 展示 LSUN {v2}样本 {v3}，更多内容见附录 D"
    assert (
        _drop_absorbed_placeholder_punctuation(source, translated, evidence)
        == "图 3 和图 4 展示 LSUN {v2}样本 {v3}更多内容见附录 D"
    )
    # A genuinely ambiguous repetition -- the same contexts once with
    # and once without an absorbed comma -- still keeps the mark.
    ambiguous = _punctuation_evidence(
        "LSUN samples [71], and Appendix D for more; LSUN samples [72] and Appendix D for more"
    )
    assert _drop_absorbed_placeholder_punctuation(source, translated, ambiguous) == translated
