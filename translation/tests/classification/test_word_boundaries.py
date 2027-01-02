import json

from scisvc.classification.surface import (
    DocumentVocabulary,
    join_continuation_slices,
    rejoin_line_break_hyphens,
)
from scisvc.translation.translator import BoundedOpenAITranslator
from tests.translation.support import _batch_texts, _translator_with_completion


def test_line_break_hyphens_rejoin_before_the_model_sees_the_row():
    # Real ICML 2026 p1: "ev- idence" reached the model split and the
    # finished translation kept a bare "ev" fragment, despite a prompt
    # sentence asking the model to rejoin. The split is undone in the
    # input instead; genuine compounds keep their hyphen.
    assert rejoin_line_break_hyphens("shared ev- idence") == "shared evidence"
    assert (
        rejoin_line_break_hyphens("a naï- vely pro- cessed résumé") == "a naïvely processed résumé"
    )
    assert rejoin_line_break_hyphens("Promo- tion of Science") == "Promotion of Science"
    assert rejoin_line_break_hyphens("HIDDEN- BENCH") == "HIDDEN-BENCH"
    assert rejoin_line_break_hyphens("ViT- L/16") == "ViT-L/16"
    assert rejoin_line_break_hyphens("pages 10- 20") == "pages 10- 20"
    # Style tags inside the break are layout: preserved, break removed.
    assert (
        rejoin_line_break_hyphens("ev-</style> <style id='1'>idence")
        == "ev</style><style id='1'>idence"
    )
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    protected, _markers = translator._protect_engine_input(
        "we provide shared ev- idence that pre- trained models work"
    )
    assert "evidence" in protected and "pretrained" in protected
    assert "ev-" not in protected
    # A compound the document writes hyphenated intact keeps its
    # hyphen at the break; only the break whitespace goes. The
    # broken occurrence itself is not proof.
    vocabulary = DocumentVocabulary.from_document_text(
        "pre-training and state-of-the-art results, often with compromises"
    )
    assert (
        rejoin_line_break_hyphens("pre- training and ev- idence", vocabulary)
        == "pre-training and evidence"
    )
    broken_only = DocumentVocabulary.from_document_text("focused on pre-\ntraining")
    assert not broken_only.attests_hyphenated("pre-training")
    assert rejoin_line_break_hyphens("pre- training", broken_only) == "pretraining"
    # CLIP gen-0320: the layout also breaks names and identifiers at
    # their own boundaries -- a case boundary ("Con- VIRT"), a
    # hyphenated surname ("Fei- Fei"), a version number
    # ("ResNet- 50") -- and those shapes kept the break space into
    # the finished PDF. The document's own writing decides each:
    # joined intact attested drops the hyphen, hyphenated intact
    # attested keeps it, and unattested shapes still lose the space
    # (a compound broken at its own hyphen, never a syllable split).
    names = DocumentVocabulary.from_document_text("ConVIRT and Fei-Fei and ResNet-50 and GPT-3")
    assert rejoin_line_break_hyphens("and Con- VIRT (Zhang", names) == ("and ConVIRT (Zhang")
    assert rejoin_line_break_hyphens("Fei- Fei, L.", names) == "Fei-Fei, L."
    assert rejoin_line_break_hyphens("ResNet- 50 on", names) == "ResNet-50 on"
    assert rejoin_line_break_hyphens("GPT- 3 model", names) == "GPT-3 model"
    assert rejoin_line_break_hyphens("and Con- VIRT") == "and Con-VIRT"
    assert rejoin_line_break_hyphens("BERT- based") == "BERT-based"
    assert rejoin_line_break_hyphens("COVID- 19") == "COVID-19"
    assert rejoin_line_break_hyphens("state-of-the-art- based") == ("state-of-the-art-based")


def test_continuation_seam_restores_the_split_word():
    # CLIP gen-2320 merged requests carried the layout hyphen inside
    # the seam word ("more of-ten", "compro-mises") and, where each
    # slice's seam style tags were markerised separately, markers
    # inside it ("super-<marker><marker>vision", "pre-<marker>
    # <marker>training"). The raw slices join first and the seam
    # word is restored under the line-break evidence rule.
    vocabulary = DocumentVocabulary.from_document_text(
        "pre-training and state-of-the-art results, often with compromises"
    )
    join = join_continuation_slices
    assert join("slightly more of-", "ten than not", "", vocabulary) == (
        "slightly more often than not"
    )
    assert join("not without compro-", "mises. Both works", "", vocabulary) == (
        "not without compromises. Both works"
    )
    # A close-and-reopen style pair at the seam is one run
    # interrupted by the break; it folds out of the joined word.
    assert (
        join(
            "<style id='1'>natural language super-</style>",
            "<style id='1'>vision</style>. Although",
            "",
            vocabulary,
        )
        == "<style id='1'>natural language supervision</style>. Although"
    )
    # The document attests "pre-training" intact, so its hyphen is
    # the compound's own and stays; unattested, it goes.
    assert (
        join(
            "<style id='1'>focused on pre-</style>",
            "<style id='1'>training as a method</style>",
            "",
            vocabulary,
        )
        == "<style id='1'>focused on pre-training as a method</style>"
    )
    assert join("focused on pre-", "training as a method", "") == (
        "focused on pretraining as a method"
    )
    assert join("the state-of-the-", "art results", "", vocabulary) == (
        "the state-of-the-art results"
    )
    # A chain broken at its last hyphen keeps it when a suffix of
    # the chain attests intact with the continuation.
    suffix_vocabulary = DocumentVocabulary.from_document_text("art-based methods")
    assert join("state-of-the-art-", "based methods", "", suffix_vocabulary) == (
        "state-of-the-art-based methods"
    )
    # A capital continuation and a numeric range keep the hyphen,
    # and ordinary word-boundary seams keep the caller's separator.
    assert join("HIDDEN-", "BENCH results", "", vocabulary) == "HIDDEN-BENCH results"
    assert join("pages 10-", "20 in total", "", vocabulary) == "pages 10-20 in total"
    # The seam shares the in-row evidence rule: a name the document
    # writes joined loses the seam hyphen at its case boundary, and
    # an identifier split from its version number keeps it.
    names = DocumentVocabulary.from_document_text("ConVIRT and ResNet-50")
    assert join("and Con-", "VIRT (Zhang", "", names) == "and ConVIRT (Zhang"
    assert join("the ResNet-", "50 backbone", "", names) == "the ResNet-50 backbone"
    assert join("applied during", "training to prevent", " ", vocabulary) == (
        "applied during training to prevent"
    )


def test_glued_line_joins_restore_spaces_from_document_evidence():
    # CLIP p9: every visual-line join in one paragraph lost its
    # space, and the glued cluster reached the model verbatim. The
    # PDF text layer carries the spaces, so the document itself
    # proves each split; unproven tokens stay untouched.
    vocabulary = DocumentVocabulary.from_document_text(
        "In addition to studying the average performance of zero-shot "
        "CLIP and few-shot regression, we examine individual datasets. "
        "This helps specify the text is about the content of the image. "
        "The multi-class loss Sohn (2016) proposed works inside the "
        "readable range, and perception of representations matters."
    )
    restored = vocabulary.restore_glued_spaces(
        "Inaddition tostudyingthe average performance ofzero-shot CLIP "
        "helpsspecify the textisaboutthecontentofthe image, and the "
        "multi-class lossSohn (2016) result"
    )
    assert restored == (
        "In addition to studying the average performance of zero-shot "
        "CLIP helps specify the text is about the content of the "
        "image, and the multi-class loss Sohn (2016) result"
    )
    # Document words and their inflections are never split, however
    # segmentable they look; a token with no spaced phrase in the
    # document has no proof and stays glued.
    assert vocabulary.restore_glued_spaces("inside readable") == "inside readable"
    assert vocabulary.restore_glued_spaces("datasets") == "datasets"
    assert vocabulary.restore_glued_spaces("promptengineering") == "promptengineering"
    # Layout apparatus is not prose: tags and genuine hyphenated
    # compounds pass through unchanged. A placeholder welded to a
    # letter is the same dropped word boundary as a glued cluster
    # -- the hidden citation or formula stood between words -- so
    # it is spaced from the prose on both sides.
    row = "<style id='1'>Inaddition</style> {v1}zero-shot"
    assert vocabulary.restore_glued_spaces(row) == (
        "<style id='1'>In addition</style> {v1} zero-shot"
    )
    assert (
        vocabulary.restore_glued_spaces(
            "factorization tricks{v4}and conditional computation {v5}while"
        )
        == "factorization tricks {v4} and conditional computation {v5} while"
    )
    assert vocabulary.restore_glued_spaces("{v1}We used values") == ("{v1} We used values")
    # A style boundary inside a number is not spaced: protection
    # owns that repair, and "2 . 0" would invent a boundary.
    assert vocabulary.restore_glued_spaces("more than 2<style id='1'>.</style>0 BLEU") == (
        "more than 2<style id='1'>.</style>0 BLEU"
    )
    # A style run welded to a following capital is a dropped word
    # boundary (section number, author superscript); a lowercase
    # continuation may be one word split by the boundary.
    assert (
        vocabulary.restore_glued_spaces("<style id='1'>3.1</style>Encoder: the stack")
        == "<style id='1'>3.1</style> Encoder: the stack"
    )
    assert vocabulary.restore_glued_spaces("natural language super</style>vision") == (
        "natural language super</style>vision"
    )
    # A cluster containing a single-letter word segments too:
    # "Inallbutafewcases" (Attention p.2) reached the model whole
    # while every part had to be at least two letters.
    attention = DocumentVocabulary.from_document_text(
        "In all but a few cases, such attention mechanisms are used "
        "in conjunction with a recurrent network. English constituency "
        "parsing with a large training data set."
    )
    assert (
        attention.restore_glued_spaces("Inallbutafewcases{v2}however, such attention mechanisms")
        == "In all but a few cases {v2} however, such attention mechanisms"
    )
    assert attention.restore_glued_spaces("6.3 English ConstituencyParsing") == (
        "6.3 English Constituency Parsing"
    )
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    translator.document_vocabulary = vocabulary
    protected, _markers = translator._protect_engine_input("Inaddition tostudyingthe results")
    assert "In addition to studying the results" in protected


def test_batch_title_hints_restore_glued_spaces(monkeypatch):
    # BabelDOC's batch prompt carries the first and most recent
    # titles as context; they bypassed the row input path, so a
    # glued heading ("6.3 English ConstituencyParsing", Attention)
    # was repeated as context in every batch under it while the
    # heading row itself was restored.
    seen = []

    def completion(messages, *, json_mode=False):
        seen.append(messages[-1]["content"])
        rows = _batch_texts(messages[-1]["content"])
        return json.dumps(
            {row_id: "我们评估这些方法在留出数据上的表现。" for row_id in rows},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.document_vocabulary = DocumentVocabulary.from_document_text(
        "English constituency parsing with a large training data set "
        "and the encoder and decoder stacks of the model."
    )
    prompt = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n"
        "## Contextual Hints for Better Translation\n"
        "1. First title in full text: Attention Is All You Need\n"
        "2. The most recent title is: 6.3 English ConstituencyParsing"
        "## Here is the input:\n\n"
        + json.dumps(
            [
                {
                    "id": 0,
                    "input": "We evaluate the methods on held-out data in this study.",
                    "layout_label": "plain text",
                }
            ]
        )
    )
    translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert "6.3 English Constituency Parsing" in seen[0]
    assert "ConstituencyParsing" not in seen[0]


def test_capacity_and_device_names_require_an_attested_document_boundary():
    from scisvc.classification.surface import DocumentVocabulary

    vocabulary = DocumentVocabulary.from_document_text(
        "The system uses 8×80G A100 GPUs. We used Quadro RTX 8000 for training."
    )
    assert vocabulary.restore_glued_spaces("{v1}GA100 GPUs") == "{v1} G A100 GPUs"
    assert vocabulary.restore_glued_spaces("RTX8000for training") == "RTX 8000 for training"
    assert vocabulary.restore_glued_spaces("QuadroRTX8000for training") == (
        "Quadro RTX 8000 for training"
    )
    assert vocabulary.restore_glued_spaces("RTX9000for training") == "RTX9000for training"
    assert vocabulary.restore_glued_spaces("doi.org/test/GA100") == "doi.org/test/GA100"
    mixed = DocumentVocabulary.from_document_text(
        "The 4×80G A100 GPUs were compared with a GA100 chip."
    )
    assert mixed.restore_glued_spaces("{v1}GA100") == "{v1} GA100"


def test_verified_spaces_keep_prose_out_of_numeric_placeholders():
    from scisvc.classification.surface import DocumentVocabulary
    from scisvc.protection import protect

    words = DocumentVocabulary.from_document_text(
        "A minibatch size 10. Sequences around 10K. We use step 2.5, version 20 and version20."
    )
    repaired = words.restore_glued_spaces("minibatch size10. Length around10K, step2.5, version20.")
    assert repaired == "minibatch size 10. Length around 10K, step 2.5, version20."
    assert words.restore_glued_spaces("size10,step2.5,without version20") == (
        "size 10,step 2.5,without version20"
    )
    prompt, _ = protect(repaired)
    assert "size " in prompt and "around " in prompt
    assert words.restore_glued_spaces("https://example.org/size10 file-size10 size11") == (
        "https://example.org/size10 file-size10 size11"
    )


def test_prose_attached_to_numbered_names_requires_one_unambiguous_spelling():
    from scisvc.classification.surface import DocumentVocabulary
    from scisvc.protection import protect

    doc = DocumentVocabulary.from_document_text(
        "Both A2B-DEV and Z3-ALT contain data. For Z3-ALT the code uses "
        "the score for A2B-DEV. We study with A12 and withA12 separately."
    )
    assert doc.restore_glued_spaces("forA2B-DEV andZ3-ALT") == "for A2B-DEV and Z3-ALT"
    styled = "<style id='1'>Z3-ALT</style><style id='2'>contain data.</style>"
    fixed = doc.restore_glued_spaces(styled)
    assert " contain data" in protect(fixed)[0]
    assert doc.restore_glued_spaces("withA12 andZ3-NEW") == "withA12 andZ3-NEW"
    address = "https://example.org/forA2B-DEV"
    assert doc.restore_glued_spaces(address) == address


def test_a_sequence_can_cross_identifiers_and_several_styled_runs():
    doc = DocumentVocabulary.from_document_text(
        "Scores for U2 and K4 datasets in Table A.3 support this. "
        "After replacing all convolutional layers in the Trans-\nformer. Jean-\nLuc."
    )
    assert doc.restore_glued_spaces("U2andK4datasets") == "U2 and K4 datasets"
    text = "Table<style id='3'>A.3</style><style id='5'>support</style>"
    assert doc.restore_glued_spaces(text) == (
        "Table<style id='3'> A.3</style><style id='5'> support</style>"
    )
    assert doc.restore_glued_spaces("Jean-Luc") == "Jean-Luc"


def test_missing_space_between_expressions_must_be_attested_by_the_source():
    from scisvc.classification.surface import DocumentVocabulary
    from scisvc.protection import protect

    plain = "A node differs from x, y represents its label."
    row = "A node differs from {v1},{v2}represents its label."
    words = DocumentVocabulary.from_document_text(plain)
    restored = words.restore_glued_spaces(row)
    assert restored == "A node differs from {v1}, {v2} represents its label."
    assert list(protect(restored)[1].values()) == ["{v1}", "{v2}"]
    for doc in ("", plain.replace("x, y", "x,y"), plain + " " + plain.replace("x, y", "x,y")):
        restored = DocumentVocabulary.from_document_text(doc).restore_glued_spaces(row)
        assert "{v1},{v2}" in restored
    assert "({v1},{v2})" in words.restore_glued_spaces(
        "A node differs from ({v1},{v2}) represents its label."
    )


def test_neighboring_formula_definitions_require_the_printed_operands_and_aside():
    raw = "Normalize at p,\nµ₁ (alternatively u) is then estimated."
    line = "Normalize at {v1},{v2}(alternatively {v3}) is then estimated."
    forms = {"{v1}": "p", "{v2}": "μ1", "{v3}": "u"}

    def recover(pdf, values=forms, text=line):
        return DocumentVocabulary.from_document_text(pdf).restore_glued_spaces(text, values)

    spaced = recover(raw)
    assert spaced == line.replace("},{", "}, {")
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    translator.document_vocabulary = DocumentVocabulary.from_document_text(raw)
    protected, markers = translator._protect_engine_input(line, formulas=forms)
    assert list(markers.values()) == list(forms)
    first, second, _ = markers
    assert f"{first}, {second}" in protected
    for other in [
        raw.replace(",\n", ","),
        raw + " " + raw.replace(",\n", ","),
        raw.replace("µ₁", "µ₂"),
        raw.replace("alternatively", "or"),
        raw.replace(" u)", " v)"),
        "p, µ₁",
    ]:
        assert recover(other) == line
    assert recover(raw, {}) == recover(raw, {"{v1}": "p", "{v2}": "μ1"}) == line
    wrapped = line.replace("{v1},{v2}", "({v1},{v2})")
    assert recover(raw, text=wrapped) == wrapped


def test_repeated_clause_shape_requires_each_distinct_pair_to_be_attested():
    words = DocumentVocabulary.from_document_text(
        "When larger than m, x is reset. When larger than n, y is reset."
    )
    raw = "When larger than {v1},{v2}is reset."
    for a, b in [("m", "x"), ("n", "y")]:
        assert "}, {" in words.restore_glued_spaces(raw, {"{v1}": a, "{v2}": b})
    for values in [{"{v1}": "n", "{v2}": "x"}, {"{v2}": "x"}]:
        assert "},{" in words.restore_glued_spaces(raw, values)


def test_commas_do_not_break_numbers_or_hide_a_real_unspaced_identifier():
    from scisvc.classification.surface import DocumentVocabulary

    words = DocumentVocabulary.from_document_text(
        "We use about 10,000 examples. We compare set 42 and set42,too."
    )
    address = "https://example.org/item,about10,000,notes"
    assert words.restore_glued_spaces(address) == address
    assert words.restore_glued_spaces("about10,000,or set42,too") == "about 10,000,or set42,too"


def test_literal_url_breaks_are_independent_of_the_prose_vocabulary():
    vocab = DocumentVocabulary.from_document_text("PublicResults evaluation")
    text = "Read the evalua- tion at https://example.org/Public- Results-Data."
    assert rejoin_line_break_hyphens(text, vocab) == (
        "Read the evaluation at https://example.org/Public-Results-Data."
    )


def test_numbered_items_are_separate_from_prose_but_not_from_identifiers():
    from scisvc.classification.surface import DocumentVocabulary

    read = DocumentVocabulary().restore_glued_spaces
    assert read("Consider two cases:1. The first has no noise.2. The next has noise.") == (
        "Consider two cases: 1. The first has no noise. 2. The next has noise."
    )
    for text in (
        "Set field:1. The limit is low.",
        "Run namespace:1. The other version is beta.8. Compare the results.",
        "Read https://example.org/model:1. The current entry is stable.2. Compare.",
        "We test v1.2. Nothing else changes.",
    ):
        assert read(text) == text


def test_adjacent_slots_follow_printed_lists_and_surrounding_equations():
    from scisvc.protection import restore

    row = (
        "For each feature {v1},{v2},{v3}, and {v4}, we compute the norm. "
        "For the ratio {v5}({v6}){v7},{v8} denotes the offset."
    )
    readings = dict(
        zip(
            (f"{{v{i}}}" for i in range(1, 9)),
            ("u", "v", "w", "z", "q(t) =", "a − b", "/(c + d)", "x"),
            strict=True,
        )
    )
    raw = (
        "For each feature u, v, w, and z, we compute the norm. "
        "For the ratio q(t) = (a −b)/(c +d), x denotes the offset."
    )
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    words = translator.document_vocabulary = DocumentVocabulary.from_document_text(raw)
    spaced = words.restore_glued_spaces(row, readings)
    assert spaced == row.replace("},{", "}, {")
    masked, names = translator._protect_engine_input(row, formulas=readings)
    assert list(names.values()) == ["{v1}", "{v2}", "{v3}", "{v4}", "{v5}({v6}){v7}", "{v8}"]
    assert restore(masked, names) == spaced

    for document in (
        raw.replace("u, v", "u,v"),
        raw + " " + raw.replace("v, w", "v,w"),
        raw.replace("w, and z", "w, and t"),
        raw.replace("feature", "example"),
    ):
        layout = DocumentVocabulary.from_document_text(document)
        assert "{v1},{v2}" in layout.restore_glued_spaces(row, readings)
    for document in (
        raw.replace("d), x", "d),x"),
        raw.replace("−b", "−r"),
        raw.replace("denotes", "indicates"),
    ):
        layout = DocumentVocabulary.from_document_text(document)
        assert "{v7},{v8}" in layout.restore_glued_spaces(row, readings)
