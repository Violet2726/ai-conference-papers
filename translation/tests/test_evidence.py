import re

import pytest

from scisvc.errors import ServiceError
from scisvc.inspection import english, words
from scisvc.inspection.english import _unchanged_english_run
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality import phrases, residual
from scisvc.quality.fields import _validate_translation_field
from scisvc.quality.numbers import _validate_preserved_numbers
from scisvc.quality.residual import _untranslated_english_fragments


def test_integrity_only_validation_rejects_deleted_balanced_rich_tags():
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "Proceedings of the <style>conference</style> in 2025.",
            "Proceedings of the conference in 2025.",
            layout_label="venue",
            required=False,
            integrity_only=True,
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_numbered_identifier_check_reports_the_changed_identifier():
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            "Use ResNet20 for this benchmark.", "使用 ResNet21 进行此基准测试。"
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_identifiers": {"ResNet20": 1},
        "unexpected_identifiers": {"ResNet21": 1},
    }


def test_month_name_localized_as_number_is_not_an_invented_value():
    _validate_preserved_numbers(
        "Top Leaderboard Systems (Dec 10th, 2018)",
        "排行榜领先系统（2018年12月10日）",
    )
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "Top Leaderboard Systems (Dec 10th, 2018)",
            "排行榜领先系统（2018年12月12日）",
        )


def test_numbered_identifier_check_ignores_style_split_before_suffix_digit():
    source = "The β-ELBO3 objective uses a reduced regularizer."
    translated = "β-ELBO<style id='3'>3</style>目标采用了较弱的正则项。"
    _validate_preserved_numbers(source, translated)

    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(source, "β-ELBO<style id='3'>4</style>目标采用了较弱的正则项。")
    assert error.value.details["missing_identifiers"] == {"ELBO3": 1}
    assert error.value.details["unexpected_identifiers"] == {"ELBO4": 1}


def test_style_split_decimal_point_counts_as_the_whole_value():
    # Real ViT abstract: the decimal point is its own style run, and
    # tracking validation compares tag-free source text with tagged
    # output; both sides must count 88.55%, not 88 and 55%.
    source = "The best model reaches the accuracy of 88.55% on ImageNet."
    translated = "最佳模型在 ImageNet 上的准确率达到 88<style id='1'>.</style>55%。"
    _validate_preserved_numbers(source, translated)
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source, "最佳模型在 ImageNet 上的准确率达到 88<style id='1'>.</style>56%。"
        )
    assert error.value.details["missing_numeric_tokens"] == {"88.55%": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"88.56%": 1}


def test_leading_footnote_number_can_separate_from_source_word():
    source = "3Analogously to the β-VAE (Higgins et al., 2016)."
    translated = (
        "3<style id='2'>类似于</style>β<style id='5'>-VAE (</style>"
        "<style id='7'>Higgins et al.</style><style id='9'>, </style>"
        "<style id='11'>2016</style><style id='13'>).</style>"
    )
    _validate_preserved_numbers(source, translated)

    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            "3Analogously to β-VAE.", "4<style id='2'>类似于</style>β-VAE。"
        )
    assert error.value.details["unexpected_numeric_tokens"] == {"4": 1}


def test_final_pdf_check_caches_windows_for_one_output_block_mapped_to_many_sources(monkeypatch):
    source_blocks = [
        "The model predicts graph labels accurately across every benchmark dataset.",
        "The method improves retrieval quality across each difficult evaluation dataset.",
    ]
    merged_output = "这段文字准确描述了第一个模型的预测结果。该方法也提升了检索质量。"
    original_english_words = words._english_words
    output_scans = []

    def count_output_scans(block, *, retained=False):
        if block == merged_output and not retained:
            output_scans.append(block)
        return original_english_words(block, retained=retained)

    monkeypatch.setattr(english, "_english_words", count_output_scans)

    assert _unchanged_english_run(source_blocks, [merged_output]) == (0, "", -1, -1)
    assert output_scans == [merged_output]


def test_final_pdf_check_detects_an_unanchored_short_residue_in_either_order():
    long_source = (
        "We optimize the model parameters using stochastic gradient descent across "
        "diverse training datasets."
    )
    short_source = "The result is good."
    short_residue = "\u7ed3\u679c is good\u3002"
    translated_long_source = (
        "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af"
        "\u5ea6\u4e0b\u964d\u4f18\u5316\u6a21\u578b\u53c2\u6570\u3002"
    )

    assert words._english_words(short_source, retained=True) != (
        words._english_words(short_residue, retained=True)
    )
    assert not any(
        re.match(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+", block)
        for block in (long_source, short_source, short_residue, translated_long_source)
    )
    assert not any(
        words._english_words(source, retained=True) == words._english_words(output, retained=True)
        for source in (long_source, short_source)
        for output in (short_residue, translated_long_source)
    )

    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [long_source, short_source],
        [translated_long_source, short_residue],
    )
    assert (count, excerpt, source_index) == (2, "is good", 1)
    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [long_source, short_source],
        [short_residue, translated_long_source],
    )
    assert (count, excerpt, source_index) == (2, "is good", 1)


def test_final_pdf_check_indexes_many_retained_titles_once_for_a_merged_block(monkeypatch):
    body = "The new model is effective."
    title = "The New York Times"
    source_blocks = [body, *([title] * 24)]
    merged_output = "该模型有效。" + " ".join([title] * 24)
    original_title_matches = words._retained_title_matches
    match_scans = []

    def count_title_match_scans(text, title_patterns):
        match_scans.append(text)
        return original_title_matches(text, title_patterns)

    monkeypatch.setattr(english, "_retained_title_matches", count_title_match_scans)

    assert _unchanged_english_run(source_blocks, [merged_output]) == (0, "", -1, -1)
    assert match_scans == [merged_output]


def test_hyphen_split_identifier_matches_faithful_rendering():
    # PDF line breaks split identifiers in the source ("Kinet- ics700");
    # the faithful "Kinet-ics700" is the same identifier, not an invention.
    _validate_preserved_numbers(
        "On Kinet- ics700, CLIP wins by 14.5%.",
        "在 Kinet-ics700 上，CLIP 以 14.5% 胜出。",
    )
    # Same split before a digit: "baseline ResNet- 50 model".
    _validate_preserved_numbers(
        "manual tuning on the baseline ResNet- 50 model for 1 epoch.",
        "在基准 ResNet-50 模型上训练 1 个 epoch 时手动调优。",
    )
    # A line-start multiplier is a value, not a footnote marker.
    _validate_preserved_numbers("4X efficiency gain", "4X 效率增益")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("On Kinetics700.", "在 Kinetics701 上。")


def test_title_abstract_validation_allows_source_acronyms_and_method_names():
    _validate_translation_field(
        "SERAL improves PVR and uses the Actor-Critic method.",
        "SERAL 可提升 PVR，并采用 Actor-Critic 方法。",
        "abstract",
    )
    # Number is not identity: writing the singular of a source plural
    # retained the term (a real abstract's "大语言模型（LLM）" against a
    # source spelling only "LLMs" cost a repair round, and the repair
    # could fail the field), while a genuinely invented word is
    # still rejected.
    _validate_translation_field(
        "Multi-agent LLMs outperform single models across categories.",
        "多智能体大语言模型（LLM）在各 category 上优于单个 model。",
        "abstract",
    )
    # A retained benchmark name inside Chinese prose is the same word
    # as in the source, however identifier masking would treat the
    # two contexts.
    _validate_translation_field(
        "We introduce HIDDENBENCH, a 65-task benchmark for collective reasoning.",
        "我们提出 HIDDENBENCH，这是一个用于集体推理的 65 任务基准。",
        "abstract",
    )
    with pytest.raises(ServiceError) as error:
        _validate_translation_field(
            "The formulation of gravitational laws shaped later thought.",
            "引力定律的 formulization 影响了后续思想。",
            "abstract",
        )
    assert error.value.details["unexpected_english_tokens"] == ["formulization"]


def test_long_titlecase_run_generates_only_bounded_source_phrases(monkeypatch):
    original = residual._bounded_titlecase_phrases
    inspected_runs = []

    def record_bounded_work(run, *, maximum_words=12):
        phrases = original(run, maximum_words=maximum_words)
        inspected_runs.append((len(run), len(phrases)))
        return phrases

    monkeypatch.setattr(
        residual,
        "_bounded_titlecase_phrases",
        record_bounded_work,
    )

    def title_word(index):
        suffix = ""
        while True:
            suffix = chr(ord("a") + index % 26) + suffix
            index //= 26
            if index == 0:
                return f"Term{suffix}"

    title_run = " ".join(title_word(index) for index in range(1000))
    source = f"We evaluate The {title_run} Corpus carefully."

    assert _untranslated_english_fragments(source, "我们评估了相关语料库。") == []
    assert not inspected_runs
    assert _untranslated_english_fragments(source, "我们评估了 Terma Termb 语料库。") == []
    assert inspected_runs
    assert all(phrase_count <= run_length * 11 for run_length, phrase_count in inspected_runs)


def test_runon_phrase_lookup_has_a_fixed_token_length_work_bound():
    class CountingPhraseIndex(dict):
        lookups = 0

        def get(self, key, default=None):
            self.lookups += 1
            return super().get(key, default)

    source_phrases = CountingPhraseIndex(
        {f"{index:05d}" + "b" * 8: "a source phrase" for index in range(5000)}
    )
    expected = "the model predicts graph labels accurately"
    source_phrases["a" * 120] = expected

    assert phrases._best_joined_source_phrase("a" * 128, source_phrases) == expected
    assert source_phrases.lookups <= 128 * 129 // 2


def test_source_phrase_containment_uses_bounded_ngrams_not_pairwise_scans():
    independent = {f"term{index} noun{index} method{index} result{index}" for index in range(1000)}
    candidates = independent | {
        "the model predicts graph",
        "the model predicts graph labels accurately",
    }

    leaves = phrases._maximal_source_phrase_leaves(candidates)

    assert independent <= leaves
    assert "the model predicts graph labels accurately" in leaves
    assert "the model predicts graph" not in leaves
