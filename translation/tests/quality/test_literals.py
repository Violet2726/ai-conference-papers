import re

import pytest
from scripts.test_support import LocalOpenAIModel, reference_papers

from scisvc.classification.decision import classify_row
from scisvc.classification.people import is_author_line
from scisvc.errors import ServiceError
from scisvc.literals import literal_source_values
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect, restore
from scisvc.quality.language import required_han_count, source_was_echoed
from scisvc.quality.residual import (
    _untranslated_english_fragments,
)


def test_formula_number_identifier_and_citation_markers_restore_exactly():
    source = "GPT-4 improves $x_1$ by 95% at 1e-5 and 3 ms, 1.25 J [12, 14]."
    protected, markers = protect(source)
    assert markers
    assert "$x_1$" not in protected
    assert "95%" not in protected
    assert "[12, 14]" not in protected
    assert "3 ms" not in protected
    assert "1.25 J" not in protected
    assert restore(protected, markers) == source


def test_fractional_guarantees_and_their_acronyms_share_one_marker():
    source = "The 1/3-MMS guarantee extends to 1/2-APS."
    protected, markers = protect(source)

    assert list(markers.values()) == ["1/3-MMS", "1/2-APS"]
    assert restore(protected, markers) == source


def test_local_reference_model_preserves_publication_and_license_footers():
    papers = reference_papers()
    model = LocalOpenAIModel(reference_papers=papers)
    try:
        for paper in papers:
            footer = f"{paper['publication_line']} Source: {paper['source_url']}"
            protected, _markers = protect(footer)
            assert model._reference_translation(protected) == protected
        assert model.unmatched_sources == []
    finally:
        model.close()


def test_single_character_units_are_protected_only_after_a_measurement():
    source = "For example, e.g. BNNs outperform the baseline; the batch weighs 5 g."
    protected, markers = protect(source)

    assert "e.g." in protected
    assert list(markers.values()).count("g") == 1
    assert restore(protected, markers) == source


def test_single_character_variables_stay_protected_inside_formula_with_engine_markers():
    source = "$L{v0}_{total}=0.05$"
    protected, markers = protect(source)
    assert "L" not in protected
    assert "{v0}" not in protected
    assert any("L{v0}" in value for value in markers.values())
    assert restore(protected, markers) == source


def test_acronyms_and_split_hyphenated_acronyms_are_preserved():
    source = "IMDB uses BNN and CIFAR-10 results with SGLD."
    protected, markers = protect(source)
    assert "IMDB" not in protected
    assert "BNN" not in protected
    assert "CIFAR-" not in protected
    assert "10" not in protected
    assert "SGLD" not in protected
    assert restore(protected, markers) == source


def test_cited_compounds_keep_the_distinguishing_suffix_and_separate_link():
    first = "QA-Direct"
    second = "QA-<style id='3'>Indirect</style>"
    link = "<style id='4'>(Wu et al., 2024)</style>"
    source = f"We evaluate {first} [7] and {second} {link} on QA-based tasks."
    text, markers = protect(source)
    assert list(markers.values())[:4] == [first, "[7]", second, link]
    assert "-based tasks." in text
    assert restore(text, markers) == source


@pytest.mark.parametrize(
    "phrase",
    ["AI-Powered tools [8]", "QA-based [2]", "QA-Direct (ours)", "End-to-End [4]"],
)
def test_compound_requires_both_identifier_shape_and_adjacent_citation(phrase):
    text, _ = protect(f"We study {phrase} in detail.")
    assert phrase.split()[0].split("-")[-1] in text


def test_capital_typeset_prose_is_not_hidden_as_acronyms():
    # A title set in capitals is prose, not a row of acronyms: hiding
    # every word behind markers left the model nothing to translate
    # and let the unchanged title pass completeness checks.
    title = "AN IMAGE IS WORTH 16X16 WORDS: TRANSFORMERS FOR IMAGE RECOGNITION AT SCALE"
    protected, markers = protect(title)
    assert "IMAGE" in protected and "TRANSFORMERS" in protected
    assert list(markers.values()) == ["16X16"]
    assert required_han_count(title, layout_label="title") >= 5
    assert not is_author_line(title)
    assert not classify_row(title, "title").preserve
    assert classify_row(title, "title").should_translate
    assert source_was_echoed(title, title + " 词")
    with pytest.raises(ServiceError):
        validate_paragraph(title, title, layout_label="title", required=True)
    validate_paragraph(
        title,
        "一张图像胜过 16X16 个词：用于大规模图像识别的 Transformer",
        layout_label="title",
        required=True,
    )
    for heading in ("ABSTRACT", "1 INTRODUCTION", "2 RELATED WORK", "EVALUATION", "SETUP"):
        protected, markers = protect(heading)
        assert not any(value.isalpha() for value in markers.values()), heading
        assert required_han_count(heading) >= 1, heading
    # Bare acronym lists and acronyms inside mixed prose stay protected.
    protected, markers = protect("CNN RNN LSTM GRU")
    assert list(markers.values()) == ["CNN", "RNN", "LSTM", "GRU"]
    protected, markers = protect("We evaluate BERT on GLUE benchmarks.")
    assert list(markers.values()) == ["BERT", "GLUE"]


def test_protect_does_not_nest_existing_service_markers():
    existing = "[[V1]]"
    protected, markers = protect(f"{existing} and IMDB")
    assert protected.startswith(existing)
    assert "[[V2]]" in protected
    assert list(markers.values()) == [existing, "IMDB"]
    assert restore(protected, markers) == f"{existing} and IMDB"


def test_an_unclosed_marker_in_the_paper_is_a_literal_and_never_a_second_replacement():
    raw = "In this prompt [[V5] and [[V1]] are literal strings."
    text, markers = protect(raw)
    assert list(markers.values()) == ["[[V5]", "[[V1]]"]
    assert restore(text, markers) == raw
    for invalid in (text + " [[V3]", text.replace("[[V1]]", "[[V1]")):
        with pytest.raises(ServiceError, match="incomplete protected-content marker"):
            restore(invalid, markers)


def test_quoted_prompt_template_is_one_protected_literal():
    # The literal string a paper feeds its model is a value, not
    # prose: the whole quoted span, slot included, hides behind one
    # marker so neither the wording nor the slot can be translated.
    source = (
        "<style id='17'>using “</style><style id='19'>A photo of a </style>"
        "{v21}<style id='22'>label</style>{v24}"
        "<style id='25'>, a type of pet.</style><style id='27'>” to help</style>"
    )
    protected, markers = protect(source)
    assert "photo" not in protected
    assert "label" not in protected
    assert "pet" not in protected
    assert restore(protected, markers) == source
    # The same template without style runs, and with real braces in
    # plain text, is literal by its slot morphology alone.
    for plain in (
        "such as ‘A photo of a big {v1}label{v2}” works well",
        'the prompt "a photo of a {label}." is used for every class',
    ):
        protected, markers = protect(plain)
        assert "photo" not in protected
        assert restore(protected, markers) == plain


def test_typeset_quoted_literal_without_slot_is_protected():
    # A quoted string set in a distinct face from the prose carrying
    # the quote mark is a mentioned literal even without a slot.
    source = (
        "<style id='5'>we prepend the prompt “</style>"
        "<style id='7'>a photo of</style>"
        "<style id='9'>” to the description</style>"
    )
    protected, markers = protect(source)
    assert "photo" not in protected
    assert restore(protected, markers) == source
    # A faithful translation keeping the literal verbatim validates:
    # protected content is not untranslated prose.
    validate_paragraph(
        "<style id='5'>We prepend the prompt “</style><style id='7'>a photo of</style>"
        "<style id='9'>” to each description to boost zero-shot accuracy substantially.</style>",
        "<style id='5'>我们在每条描述前添加提示词“</style><style id='7'>a photo of</style>"
        "<style id='9'>”，以大幅提升零样本准确率。</style>",
        required=True,
    )


def test_ordinary_quoted_prose_stays_translatable():
    # Scare quotes and quotations in the prose face, a quotation
    # containing a citation, an unquoted italic fragment, a
    # formula-adjacent word sandwich, and a multi-sentence quotation
    # in a distinct face are all prose the model must translate;
    # protecting any of them would manufacture untranslated text.
    for source, visible in (
        ("<style id='1'>the “prompt engineering” discussion</style>", "prompt engineering"),
        ("the “robustness gap” widens under shift", "robustness gap"),
        (
            "<style id='1'>they call it “zero-shot transfer (</style>"
            "<style id='3'>Brown et al.</style><style id='5'>, 2020)” here</style>",
            "zero-shot transfer",
        ),
        (
            "<style id='31'>specifying </style><style id='33'>a type of food </style>"
            "<style id='35'>helped</style>",
            "a type of food",
        ),
        ("for any distributions {v16}and{v17}, only {v18}is available", "and"),
        (
            "<style id='1'>as noted, “</style>"
            "<style id='3'>We show that the method works. It also scales well.</style>"
            "<style id='5'>”</style>",
            "We show that the method works",
        ),
        ("the “don’t know” response was common", "don’t know"),
    ):
        protected, _markers = protect(source)
        assert visible in protected, source


def test_nested_quote_protects_only_the_inner_literal():
    source = "they write “the prompt ‘a photo of {label}’ works” in the paper"
    protected, markers = protect(source)
    assert "the prompt" in protected
    assert "photo" not in protected
    assert restore(protected, markers) == source


def test_literal_template_survives_spacing_restoration_and_validation():
    # Spacing restoration welds spaces onto engine placeholders
    # ("{v1} label {v2}") before protection reads the row; the slot
    # morphology must survive that surface or the template reaches
    # the model as prose and comes back translated, slot included.
    spaced = "using the prompt template “A photo of a {v1} label {v2}.” to be a default"
    protected, markers = protect(spaced)
    assert "photo" not in protected
    assert restore(protected, markers) == spaced

    # A faithful translation of a rich paragraph whose literal
    # template was restored inside the model's own quotes validates:
    # flattening the restored text inserts spaces at every style-run
    # boundary ("“ a satellite photo of a {v39} label {v42}. ”"), and
    # validation must not re-derive literal-ness from that surface
    # and count the protected value as untranslated English.
    source = (
        "<style id='35'>Finally, we found that on satellite image classification "
        "datasets it helped to specify the form and we use variants of “</style>"
        "<style id='37'>a satellite photo of a </style>{v39}"
        "<style id='40'>label</style>{v42}<style id='43'>.</style>"
        "<style id='45'>”.</style>"
    )
    translated = (
        "<style id='35'>最后，我们发现在卫星图像分类数据集上，说明图像属于这种"
        "形式有所帮助，我们使用</style>“"
        "<style id='37'>a satellite photo of a </style>{v39}"
        "<style id='40'>label</style>{v42}<style id='43'>.</style>"
        "”<style id='45'>的变体。</style>"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    # The exemption is the source-side judgement, one occurrence per
    # literal value: ordinary prose left in English beside the same
    # template is still rejected.
    leaked = translated.replace(
        "说明图像属于这种形式有所帮助",
        "it helped to specify that the images were of this form",
    )
    assert _untranslated_english_fragments(source, leaked)
    with pytest.raises(ServiceError):
        validate_paragraph(source, leaked, required=True)


def test_typeset_literal_restored_in_model_quotes_validates():
    # A typeset-distinct literal without a slot is restored inside
    # the model's unstyled quotes; the typeset signal that protected
    # it in the source no longer exists on the translated surface,
    # but the retained wording is still the protected value.
    source = (
        "<style id='5'>We prepend the prompt “</style>"
        "<style id='7'>the quick brown fox</style>"
        "<style id='9'>” to each description to boost accuracy substantially.</style>"
    )
    translated = (
        "<style id='5'>我们在每条描述前添加提示词</style>“"
        "<style id='7'>the quick brown fox</style>”"
        "<style id='9'>，以大幅提升准确率。</style>"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)


def test_plain_literal_template_survives_coverage_gate_serialization():
    # CLIP p7 plain row (gen-1135): the template's only literal
    # evidence is its slot morphology, "{v1}label{v2}", in an
    # unstyled row. Batch validation reads that serialization and
    # passes; the coverage gate strips engine placeholders from both
    # sides before validating, deleting the slot, so the judgement
    # must be carried from the unstripped source and the mask must
    # tolerate the absent apparatus. The styled cross-page row
    # survived the gate on its typeset signal; this row has none.
    source = (
        "Another issue we encountered is that it is relatively rare in our "
        "pre-training dataset for the text paired with the image to be just "
        "a single word. Usually the text is a full sentence describing the "
        "image in some way. To help bridge this distribution gap, we found "
        "that using the prompt template “A photo of a {v1}label{v2}.” to be "
        "a good default that"
    )
    translated = (
        "我们遇到的另一个问题是，在我们的预训练数据集中，与图像配对的文本"
        "仅为一个词的情况相对少见。通常，文本是以某种方式描述图像的完整"
        "句子。为了弥合这种分布差异，我们发现，使用提示模板"
        "“A photo of a {v1} label {v2}.”是一个不错的默认选择，它"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    def stripped(text):
        return re.sub(r"\{[vf]\d+\}", " ", text)

    literal_values = literal_source_values(source)
    assert literal_values == ["A photo of a {v1}label{v2}."]
    assert (
        _untranslated_english_fragments(stripped(source), stripped(translated), literal_values)
        == []
    )
    validate_paragraph(
        stripped(source),
        stripped(translated),
        required=True,
        literal_values=literal_values,
    )
    # The flattened serialization spells the slot with real braces,
    # spaced by restoration; the same judgement masks it too.
    flattened = translated.replace("{v1} label {v2}", "{ label }")
    assert _untranslated_english_fragments(stripped(source), flattened, literal_values) == []

    # One occurrence per literal value, in gate serialization too:
    # ordinary prose left in English beside the template, and a
    # second copy of the template wording, are still rejected.
    leaked = stripped(translated).replace(
        "通常，文本是以某种方式描述图像的完整句子。",
        "Usually the text is a full sentence describing the image.",
    )
    assert _untranslated_english_fragments(stripped(source), leaked, literal_values)
    with pytest.raises(ServiceError):
        validate_paragraph(stripped(source), leaked, required=True, literal_values=literal_values)
    doubled = stripped(translated) + " A photo of a label."
    assert _untranslated_english_fragments(stripped(source), doubled, literal_values)


def test_a_typeset_specimen_with_a_parallel_gloss_remains_source_data():
    specimen = "uma tarde na cidade, entre duas estações"
    source = (
        f'An example, <style id="4">{specimen}</style>, which means '
        "“an afternoon in town, between two stations”, is ambiguous."
    )
    assert literal_source_values(source) == [specimen]
    masked, markers = protect(source)
    assert specimen not in masked and "an afternoon in town" in masked
    assert restore(masked, markers) == source
    assert not _untranslated_english_fragments(
        source, f"例句 {specimen} 意为“城里两站之间的一个下午”，存在歧义。"
    )
    # Contrasting a method with a named baseline is not a gloss.
    assert (
        literal_source_values(
            'We compare two methods, <style id="2">the larger and more accurate one</style>, '
            "against the reference “baseline”."
        )
        == []
    )
    assert (
        literal_source_values(
            'The <style id="2">result</style>, which means “more accurate”, was significant.'
        )
        == []
    )


def test_typeset_source_spacing_is_preserved_when_a_long_specimen_wraps():
    from scisvc.translation.source import _restore_source_surface

    specimen = "quando era criança, o futuro parecia distante"
    run = f'<style id="3">{specimen}</style>'
    source = f"An example, {run}, translated as “when I was a child, the future seemed far away”."
    target = f"原句 {run} 的意思是“我小时候觉得未来很遥远”。"
    assert specimen.replace(" ", "\xa0") in _restore_source_surface(source, target)
    assert _restore_source_surface(source, source) == source


def test_styled_word_under_study_is_a_single_source_specimen():
    text = (
        "<style id='22'>The probability of the word </style><style id='24'>"
        "bank</style><style id='26'>is context dependent.</style>"
    )
    masked, markers = protect(text)
    assert literal_source_values(text) == ["bank"]
    assert "bank" not in masked and "context dependent" in masked
    assert restore(masked, markers) == text
    assert not literal_source_values("A word embedding is a continuous representation.")
    assert not literal_source_values("<style id='2'>The word group appears here.</style>")
    assert not literal_source_values("We study the word <style id='4'>embedding layer</style>.")
    assert not literal_source_values("We use a <style id='4'>special</style> feature.")


@pytest.mark.parametrize("phrase", ["token level", "word alignment", "verb agreement"])
def test_emphasized_phrase_is_not_a_word_specimen(phrase):
    for gap in ("", " "):
        source = f"We inspect the{gap}<style id='7'>{phrase}</style>."
        assert not literal_source_values(source)
        view, markers = protect(source)
        assert phrase in view
        assert restore(view, markers) == source
    # An actual individual specimen may include its preceding space.
    word, spelling = phrase.split()
    example = f"We inspect the {word}<style id='7'> {spelling}</style>."
    assert literal_source_values(example) == [spelling]


@pytest.mark.parametrize(
    "example",
    [
        "[FIELD] city | seats [ITEM] 1 : blue ridge village | 2,491 [ITEM] 2 ...",
        "<BEGIN> town <NEXT> blue ridge village <END>",
    ],
)
def test_quoted_serialized_inputs_remain_verbatim_after_placeholder_restoration(example):
    source = f"The input is serialized as “{example}”."
    assert literal_source_values(source) == [example]
    protected, markers = protect(source)
    assert "blue ridge village" not in protected
    assert restore(protected, markers) == source
    output = (
        "将输入序列化为‘"
        + example.replace("blue ridge village", "<style id='4'>blue\xa0ridge village</style>")
        + "’。"
    )
    assert not _untranslated_english_fragments(source, output)
    # The exemption must not hide English elsewhere in this sentence.
    source = "Our input is serialized as a large database. " + source
    assert _untranslated_english_fragments(source, "large database " + output)


def test_ordinary_quoted_prose_and_references_still_require_translation():
    for example in [
        "[ABC] and [DEF] introduced the estimator [XYZ].",
        "Compared with [1] and [2], this paper obtains better results.",
        "The cost of [MODEL] is lower than expected.",
        "[4] A | B [6] C | D [7]",
    ]:
        assert not literal_source_values(f"We report “{example}”.")


def test_adjacent_styled_fields_are_separate_when_slots_contain_delimiters():
    from scisvc.text_normalization import without_engine_apparatus

    fields = ["HEAD", "tree height", "coast", "ROW", "blue ridge village", "ROW"]
    value = "".join(
        f"{{v{i}}}<style id='{i + 20}'>{word}</style>" for i, word in enumerate(fields, 1)
    )
    english = f"Please use the following input “{value}”."
    output = f"请使用如下输入“{value.replace('</style>', ' </style>')}”。"
    values = literal_source_values(english)
    assert values
    source = without_engine_apparatus(english)
    translated = without_engine_apparatus(output)
    assert not _untranslated_english_fragments(source, translated, values)
    assert _untranslated_english_fragments(source, translated.replace("coast", "peak"), values)
    assert _untranslated_english_fragments(source, translated + " blue ridge village", values)


def test_dotted_technical_names_retain_the_qualifier_and_its_punctuation():
    from scisvc.quality.fields import validate_text_integrity

    source = "We compared Pixel.cpu with FFT.fast and Pixel.cpu again."
    request, slots = protect(source)
    assert list(slots.values()) == ["Pixel.cpu", "FFT.fast", "Pixel.cpu"]
    assert restore(request, slots) == source
    target = "我们先比较了 Pixel.cpu 和 FFT.fast，随后再次测量了 Pixel.cpu。"
    validate_text_integrity(source, target)
    for invalid in ("Pixel", "Pixel。cpu", "Pixel.gpu", "Pixel.cpuX", "Pixel.cpu Pixel.cpu"):
        with pytest.raises(ServiceError) as mismatch:
            validate_text_integrity(source, target.replace("Pixel.cpu", invalid, 1))
        assert mismatch.value.code == "PROTECTED_CONTENT_MISMATCH"

    styled = "See Mini<style id='2'>.</style>cpp for details."
    masked, names = protect(styled)
    assert list(names.values()) == ["Mini<style id='2'>.</style>cpp"]
    assert restore(masked, names) == styled
    plain = "E.g. training. We review Fig. 2 and A.B. See below."
    visible, _ = protect(plain)
    assert "E.g." in visible and "training. We review Fig." in visible
