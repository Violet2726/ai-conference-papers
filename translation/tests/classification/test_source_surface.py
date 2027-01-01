import json

from scisvc.classification.surface import DocumentVocabulary
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.routing import RowContext
from scisvc.translation.translator import BoundedOpenAITranslator
from tests.translation.support import _batch_prompt, _translator_with_completion


def test_declined_optional_translation_preserves_the_original_glyph_composition():
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    translator.document_vocabulary = DocumentVocabulary.from_document_text(
        "Revised: 14 March 2022\nAccepted: 05 May 2022"
    )
    for original in (
        "<style id='1'>Revised: </style>14March 2022<style id='3'>Accepted: </style>05 May 2022",
        "{v1}Repository",
    ):
        normalized = translator._restore_input_spaces(original)
        assert normalized != original
        protected, markers = translator._protect_engine_input(original)
        for draft in ("", protected, normalized, "遗漏标记 [[V999]]"):
            result = validate_candidate(
                translator, original, protected, draft, markers, layout_label="plain text"
            )
            assert result == original == translator.do_translate(original)


def test_retained_rows_output_rejoined_surface():
    # Rows retained without reaching the model (affiliation footnote,
    # references) kept the extraction's line-break split verbatim:
    # a real first page printed "Promo- tion of Science" in the
    # finished PDF. Retention keeps the source words, not its layout
    # breaks.
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    footnote = (
        "3Japan Society for the Promo- tion of Science, Tokyo, Japan. "
        "Correspondence to: Yuxuan Li <yuxuanll@andrew.cmu.edu>."
    )
    translator._batch_rows = {footnote: RowContext("abandon")}
    output = translator.do_translate(footnote)
    assert "Promotion of Science" in output
    assert "Promo- tion" not in output


def test_reflow_for_a_rejoined_word_also_repairs_model_input_boundaries():
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    original = "{v1}Japan Society for the Promo- tion of Science, Tokyo, Japan."
    expected = "{v1} Japan Society for the Promotion of Science, Tokyo, Japan."
    translator._batch_rows = {original: RowContext("abandon")}
    protected, markers = translator._protect_engine_input(original)
    assert translator.do_translate(original) == expected
    assert (
        validate_candidate(translator, original, protected, "", markers, layout_label="abandon")
        == expected
    )
    # A late optional fallback must not replace a translation already
    # accepted under a different label, even when the fallback was reflowed.
    cache = translator.translations
    translated = "{v1} 日本学术振兴会，日本东京。"
    cache.remember(original, "plain text", translated)
    for retained in (original, expected):
        cache.remember(original, "abandon", retained)
        assert cache.lookup(original, "plain text") == translated


def test_policy_retained_rows_return_byte_identical_source(monkeypatch):
    # BabelDOC keeps a paragraph's original glyph composition only
    # when the returned text equals its input exactly; any edit
    # forces reflow typesetting, whose Latin word spacing drops
    # spaces in narrow justified columns. Retained CLIP reference
    # entries printed "andStar", "Conferenceon", "preprintarXiv"
    # and "MITpress" after their line-break hyphens were rejoined,
    # while byte-identical entries kept the original spacing and
    # hyphenation. Policy-retained rows therefore return untouched
    # on both the single-row and batch paths; the evidence-retained
    # footnote above keeps its rejoined surface because its
    # paragraph may reflow alongside translated neighbours.
    def completion(messages, *, json_mode=False):
        raise AssertionError("retained rows must not reach the model")

    translator = _translator_with_completion(monkeypatch, completion)
    translator.bibliography_only_selection = True
    entry = (
        "Buolamwini, J. and Gebru, T. Gender shades: Intersec- tional "
        "accuracy disparities. In <style id='1'>Conference on fairness, "
        "accountability and transparency</style>, pp. 77-91, 2018."
    )
    translator._batch_rows = {entry: RowContext("plain text")}
    assert translator.do_translate(entry) == entry
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt([{"id": 0, "input": entry, "layout_label": "plain text"}]),
            {"request_json_mode": True},
        )
    )
    assert result == [{"id": 0, "output": entry}]


def test_source_surface_restores_heading_numbering_and_name_separation():
    from scisvc.translation.source import _restore_source_surface

    # Real ICML 2026 p1 defects: "1. Introduction" came back as
    # "1。引言" and the venue footer glued "MachineLearning".
    assert _restore_source_surface("1. Introduction", "1。引言") == "1. 引言"
    assert _restore_source_surface("1. Introduction", "1引言") == "1. 引言"
    assert _restore_source_surface("3.2 Method Overview", "3.2 方法概述") == "3.2 方法概述"
    assert _restore_source_surface("A.1 Proof Details", "A.1。证明细节") == "A.1 证明细节"
    footer = (
        "Proceedings of the 43rd International Conference on Machine "
        "Learning, Seoul, South Korea. PMLR 306, 2026."
    )
    fixed = _restore_source_surface(footer, "MachineLearning 国际会议，SouthKorea。")
    assert fixed == "Machine" + chr(0xA0) + "Learning 国际会议，South" + chr(0xA0) + "Korea。"
    # Style tags inside the glue do not hide it.
    assert (
        _restore_source_surface(footer, "Machine</style><style id='2'>Learning，首尔。")
        == "Machine" + chr(0xA0) + "</style><style id='2'>Learning，首尔。"
    )
    # A glued form the source itself uses is content, not damage.
    assert (
        _restore_source_surface("We study MachineLearning models.", "MachineLearning模型")
        == "MachineLearning 模型"
    )
    # Han-Latin/digit boundaries get publishing separation; the model
    # glues about half of them ("深度RL方法", "Q函数", "第3章").
    assert (
        _restore_source_surface(
            "deep RL methods use Q functions, see chapter 3 and GPT-4",
            "深度RL方法使用Q函数，见第3章与GPT-4模型。",
        )
        == "深度 RL 方法使用 Q 函数，见第 3 章与 GPT-4 模型。"
    )
    # Already-separated and Han-only text is untouched.
    assert _restore_source_surface("deep RL", "深度 RL 方法。") == "深度 RL 方法。"
    # An echoed optional row loses its line-break split too, and
    # plain spaces the source writes plainly stay plain: retained
    # rows keep the source text, not a respaced variant of it.
    assert (
        _restore_source_surface(
            "Japan Society for the Promotion of Science",
            "Japan Society for the Promo- tion of Science",
        )
        == "Japan Society for the Promotion of Science"
    )
    # A plain space at a source layout break is stripped by
    # typesetting; only there does the separation become
    # non-breaking even though the model returned it correctly.
    assert (
        _restore_source_surface(
            "Conference on Machine</style> <style>Learning, Seoul.",
            "Machine Learning 国际会议，首尔。",
        )
        == "Machine" + chr(0xA0) + "Learning 国际会议，首尔。"
    )
    # Real SAC paper: the citation author run's spaces are layout,
    # not glyphs, so reflowed typesetting printed "Mnihet al." /
    # "Mnih etal." from correct restored text. Inside a short style
    # run of a translated row the separation becomes non-breaking;
    # an echoed row and a long retained run stay exactly as written.
    source = (
        "games (</style><style id='3'>Mnih et al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>) to control"
    )
    translated = (
        "游戏（</style><style id='3'>Mnih et al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>）到控制"
    )
    nbsp = chr(0xA0)
    assert _restore_source_surface(source, translated) == (
        "游戏（</style><style id='3'>Mnih" + nbsp + "et" + nbsp + "al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>）到控制"
    )
    assert _restore_source_surface(source, source) == source
    long_run = (
        "译文<style id='1'>Proceedings of the International Conference "
        "on Machine Learning</style>。"
    )
    assert _restore_source_surface("Proceedings of the conference.", long_run) == long_run
    # Extraction can glue the citation in the source row itself
    # ("Ziebartetal., 2008"); the fused form is repaired wherever
    # it lands, while a real word containing "etal" is untouched.
    assert (
        _restore_source_surface(
            "term (Ziebartetal., 2008; Toussaint, 2009)",
            "项（Ziebartetal., 2008；Toussaint, 2009）",
        )
        == "项（Ziebart" + nbsp + "et" + nbsp + "al., 2008；Toussaint, 2009）"
    )
    assert (
        _restore_source_surface("Metal. Petal, example.", "Metal. Petal, 例子。")
        == "Metal. Petal, 例子。"
    )
    # A year opening a sentence is not a section number.
    assert (
        _restore_source_surface("2026. Copyright by the author(s).", "2026。作者版权所有。")
        == "2026。作者版权所有。"
    )


def test_source_surface_restores_misdecoded_defined_as_symbol():
    from scisvc.translation.source import _restore_source_surface

    # The defined-as glyph is decoded by the engine as a comma
    # between two formula placeholders; the document text layer
    # carries the true symbol and proves the repair. A genuine
    # comma between placeholders has no symbol in its document
    # span and is left alone, as is any pair the document cannot
    # prove.
    document = (
        "simplifyournotation,wheregt≜∇ft(θt)andgt,iastheith"
        "element.Alsowedefineγ≜β21√β2.Ourfollowingtheorem"
        "boundedforanym,n∈{1,...,T},andβ1,β2"
    )
    source = (
        "simplify our notation, where {v6},{v7}({v8}) and {v9} as the "
        "ith element. Also, we define {v24},{v25}. Our following theorem"
    )
    translated = (
        "简化记号，其中 {v6}，{v7}({v8})，且 {v9} 为 ith 元素。另外定义 {v24},{v25}。以下定理"
    )
    fixed = _restore_source_surface(source, translated, document)
    assert "{v6} := {v7}" in fixed
    assert "{v24} := {v25}" in fixed
    genuine = "bounded, for any {v11},{v12}, and {v13} satisfy"
    assert (
        _restore_source_surface(genuine, "有界，对于任意 {v11}，{v12}，且 {v13} 满足", document)
        == "有界，对于任意 {v11}，{v12}，且 {v13} 满足"
    )
    # Without document evidence nothing is guessed.
    assert _restore_source_surface(source, translated) == translated
