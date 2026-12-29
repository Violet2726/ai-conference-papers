import pytest

from scisvc.errors import ServiceError
from scisvc.protection import protect, restore
from scisvc.quality.numbers import _validate_preserved_numbers


def test_touching_protected_spans_merge_into_one_marker():
    # BERT's GLUE paragraph carried 26 markers -- style tags directly
    # against URLs, acronyms and years -- and repair repeatedly
    # dropped or glued them. Touching spans are one layout unit and
    # merge; visible text between spans is never hidden.
    source = (
        "<style id='1'>Our GLUE results are obtained from </style>"
        "<style id='7'>https://gluebenchmark.com/ leaderboard</style>"
        "<style id='9'>and </style>"
        "<style id='11'>https://blog.example.com/paper</style>"
        "<style id='13'>.</style>"
    )
    protected, markers = protect(source)
    assert protected == "[[V1]]Our [[V2]] results are obtained from [[V3]]and [[V4]].[[V5]]"
    assert "leaderboard" not in protected
    assert restore(protected, markers) == source


def test_space_split_urls_are_protected_whole():
    # PDF extraction splits URLs with a space; protecting only the
    # first fragment left the rest visible and the model rewrote the
    # URL, dropping the marker (BERT appendix GLUE paragraph).
    source = (
        "obtained from https://gluebenchmark.com/ leaderboard</style> and "
        "https://blog. openai.com/language-unsupervised</style>. "
        "Data at http://image-net.org/challenges/LSVRC/2015/ and the rest."
    )
    protected, markers = protect(source)
    assert "leaderboard" not in protected
    assert "openai.com" not in protected
    assert "and the rest" in protected
    assert restore(protected, markers) == source
    # A footnote URL whose slug breaks at hyphens twice: the visible
    # slug words made the row impossible (echo fails the language
    # gate, translating them breaks the identifier gate) and failed
    # a full-paper run at the coverage gate.
    footnote = (
        "{v1}https://cloudplatform.googleblog.com/2018/06/Cloud- "
        "TPU-now-offers-preemptible-pricing-and-global- availability.html"
    )
    protected, markers = protect(footnote)
    assert "availability" not in protected
    assert "preemptible" not in protected
    assert restore(protected, markers) == footnote
    # A hyphen break before ordinary prose does not swallow the prose.
    prose = "see https://example.com/paper- and the following discussion."
    protected, markers = protect(prose)
    assert "and the following discussion" in protected
    assert restore(protected, markers) == prose


def test_url_protection_and_validation_leave_chinese_sentence_punctuation_outside():
    source = "Our code is at https://bitbucket.org/jkdeng/2sudf/."
    translated = "代码见 https://bitbucket.org/jkdeng/2sudf/.。"
    _validate_preserved_numbers(source, translated)

    cjk_source = "代码地址：https://bitbucket.org/jkdeng/2sudf/。"
    protected, markers = protect(cjk_source)
    assert "。" in protected
    assert "https://bitbucket.org/jkdeng/2sudf/" in markers.values()
    assert restore(protected, markers) == cjk_source

    # Chinese brackets around a link are typesetting, not URL content:
    # extraction used to read ".../datasets）提供" as the URL, so the
    # faithful translation failed as a changed URL on every attempt --
    # batch, whole-paragraph repair and sentence pieces alike, since
    # the protected marker itself restored correctly (DDPM appendix).
    source = (
        "CIFAR10 and CelebA-HQ were loaded as provided by TensorFlow "
        "Datasets (https://www.tensorflow.org/datasets), and LSUN was "
        "prepared using code from StyleGAN."
    )
    translated = (
        "CIFAR10 和 CelebA-HQ 均按 TensorFlow Datasets"
        "（https://www.tensorflow.org/datasets）提供的数据加载，"
        "LSUN 则使用 StyleGAN 的代码准备。"
    )
    _validate_preserved_numbers(source, translated)
    # The same boundary in protection: the bracket stays visible prose
    # and only the URL itself is hidden behind the marker.
    protected, markers = protect(translated)
    assert "https://www.tensorflow.org/datasets" in markers.values()
    assert "（" in protected and "）提供" in protected
    assert restore(protected, markers) == translated
    # Other CJK brackets/quotes and prose glued straight onto the
    # restored value terminate the URL the same way, for DOIs too.
    _validate_preserved_numbers(
        "See https://example.com/paper and doi: 10.1000/xyz123 for details.",
        "见【https://example.com/paper】与（doi: 10.1000/xyz123）了解详情。",
    )
    # A genuinely changed URL inside Chinese brackets still fails.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            translated.replace("/datasets", "/dataset"),
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_url_count": 1,
        "unexpected_url_count": 1,
    }


def test_wrapped_url_before_a_closing_style_tag_keeps_the_last_path_component():
    source = "<style id='9'>https://example.org/Group/ NCO</style>"
    padded = source.replace("NCO", "NCO ")
    _validate_preserved_numbers(source, padded)
    with pytest.raises(ServiceError) as changed:
        _validate_preserved_numbers(source, padded.replace("NCO", "NOT"))
    assert changed.value.details == {"missing_url_count": 1, "unexpected_url_count": 1}


def test_email_addresses_are_protected_markers():
    source = "Contact llion@google.com or aidan@cs.toronto.edu for details."
    protected, markers = protect(source)
    assert "llion@google.com" not in protected
    assert "aidan@cs.toronto.edu" not in protected
    assert restore(protected, markers) == source


def test_sentence_delimiters_can_move_without_changing_protected_names_or_urls():
    source = "Compare GPT-4.1: runs on Test2-v3. See https://example.org/a.v2/run.html."
    protected, tokens = protect(source)
    assert list(tokens.values()) == ["GPT-4.1", "Test2-v3", "https://example.org/a.v2/run.html"]
    assert restore(protected, tokens) == source
    text = "在 Test2-v3 上比较 GPT-4.1，详见 https://example.org/a.v2/run.html。"
    _validate_preserved_numbers(source, text)
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, text.replace("run.html", "runhtml"))
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, text.replace("GPT-4.1", "GPT-41"))

    source = "Compare doi:10.1093/abc.2025.1. See https://archive.org/paper. Next."
    protected, tokens = protect(source)
    assert list(tokens.values()) == ["doi:10.1093/abc.2025.1", "https://archive.org/paper"]
    assert protected.endswith(". Next.")
    assert restore(protected, tokens) == source
