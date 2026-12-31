import pytest

from scisvc.classification.annotations import _is_proceedings_masthead
from scisvc.classification.citations import _is_bibliographic_reference
from scisvc.classification.decision import classify_row
from scisvc.classification.people import is_author_line
from scisvc.quality.fields import _is_refusal


def test_refusal_detection_is_source_aware_and_author_lines_are_preserved():
    assert _is_refusal("我无法翻译这段内容。", "Please translate this paragraph.")
    assert not _is_refusal(
        "本文讨论模型回答‘我无法帮助’的情形。",
        "The paper quotes the reply, 'I cannot help.'",
    )
    assert is_author_line("Gábor Pituk 1 Vik Shirvaikar 1 Tom Rainforth 1")
    assert is_author_line("J. R. Smith, G. T. Jones")
    contact_line = (
        "1Department of Statistics, University of Oxford, Oxford, UK.\n"
        "Correspondence to: Gábor Pituk <pitukgabor@gmail.com>."
    )
    assert is_author_line(contact_line, allow_single=True)
    assert classify_row(contact_line, "abandon").evidence


@pytest.mark.parametrize("layout_label", ["fallback_line", "plain text"])
@pytest.mark.parametrize(
    "source",
    [
        "{v1} for every",
        "{v1}<style id='2'>,</style>{v4}. If {v5}({v6}), n",
        "where {v1}and {v2}.",
        "Therefore, <style id='1'>H</style>{v3}<style id='4'>H</style>{v6}with probability one.",
    ],
)
def test_formula_placeholders_in_prose_are_not_affiliation_markers(source, layout_label):
    row = classify_row(source, layout_label)

    assert row.evidence is None
    assert row.should_translate


@pytest.mark.parametrize("layout_label", ["fallback_line", "plain text"])
def test_author_name_with_formula_style_marker_is_still_retainable_in_fallback(layout_label):
    row = classify_row("John Smith{v1}", layout_label)

    assert row.evidence == "marked_name"
    assert not row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        # One table's three column headers (DDPM gen-1030): the
        # slash joins English unit words, the placeholder inside
        # the parentheses is a formula, and the lowercase prose
        # label was already required. All three are the same kind
        # of row and must share one fate.
        "Rate (bits/dim)",
        "Distortion (RMSE {v1})",
        "Reverse process time ({v1})",
        "Accuracy (%)",
        "Time (s)",
        "Loss (nats/token)",
        "Speed (m/s)",
        "Acceleration (m/s^2)",
        "Throughput (tokens/s)",
        "Distortion (RMSE)",
        "Memory (GB)",
        "Sample rate (kHz)",
        "mean accuracy (AUC)",
        "Reasoning Error (17 / 50)",
        "Syntax Failures (3/10)",
        "bits/dim",
        "precision/recall",
    ],
)
def test_parenthetical_unit_labels_are_required_prose(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence is None
    assert not row.preserve
    assert row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        # Real name and institution rows keep their retention
        # evidence: the unit-label rule must not turn an author
        # echo into a coverage failure. A bare acronym in
        # parentheses is institution-shaped when the label is a
        # name-shaped multi-word title, metric-shaped only when
        # it is not.
        "John Smith{v1}",
        "Jane Doe {v1}",
        "Alice Liddell{v1} {v2}",
        "John Smith (MIT)",
        "John Smith (MIT){v1}",
        "Mary Ann Smith (MIT)",
        "Department of Computer Science (MIT)",
        "University of Oxford{v1}",
        "Google DeepMind{v1}",
        "Meta AI{v1}",
        # Division between variables is still math-only; only a
        # slash joining English words lost that evidence.
        "x/y",
        "p(x)/q(x)",
        "f (1 / 2)",
        "log (1 / 2)",
    ],
)
def test_name_and_formula_rows_are_not_unit_labels(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence is not None
    assert not row.should_translate


def test_math_only_fallback_rows_are_preserved_but_math_prose_is_translated():
    formula = "δ ← min{g, (Aj − τ)/k, mina:ca>0 Ra/ca}"
    prose = "If J < D(Ew), no sufficiently small alternative can exist."

    formula_row = classify_row(formula, "fallback_line")
    prose_row = classify_row(prose, "fallback_line")

    assert formula_row.evidence == "no_prose"
    assert not formula_row.should_translate
    assert prose_row.evidence is None
    assert prose_row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        "+ Freq-Exponential (Gu et al., 2020)",
        "+ Freq-Chi-Square (Gu et al., 2020)",
        "+ BMI-adaptive (Xu et al., 2021)",
        "+ MixCrossEntropy (Li and Lu, 2021)",
        "+ CBMI-adaptive (Zhang et al., 2022a)",
        "+ SPL (Wan et al., 2020)",
    ],
)
def test_cited_method_table_labels_are_retained_in_fallback_rows(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence == "no_prose"
    assert row.preserve
    assert not row.should_translate


def test_prose_mentioning_a_cited_method_is_still_translated():
    source = "We compare + Freq-Exponential (Gu et al., 2020) with our method."
    row = classify_row(source, "fallback_line")

    assert row.evidence is None
    assert not row.preserve
    assert row.should_translate


def test_formal_proceedings_masthead_is_preserved_but_body_prose_is_translated():
    masthead = (
        "Proceedings of the61st Annual Meeting of the Association for Computational Linguistics "
        "Volume 2: Short Papers, pages 841–850 July9-14, 2023©2023 Association for Computational "
        "Linguistics"
    )
    row = classify_row(masthead, "abandon")

    assert row.evidence == "proceedings_masthead"
    assert row.preserve
    assert not row.should_translate

    prose = (
        "Proceedings of the annual meeting, which span several research areas and report "
        "findings from 2023, also illustrate how these methods generalize."
    )
    prose_row = classify_row(prose, "abandon")

    assert not _is_proceedings_masthead(prose)
    assert not prose_row.preserve


def test_abandon_figure_legend_is_not_required_prose():
    # Figure-interior legends are capitalized phrase lists, which the
    # phrase-list heuristic reads as required prose; the layout
    # engine's abandon verdict is the stronger structural evidence.
    # The row still reaches the model, but an empty or echoed result
    # retains the source instead of failing the whole paper.
    for legend in (
        "TL;DR Summarization Win Rate vs Reference",
        "DPO (Ours) Unlikelihood PPO (Our impl.)",
    ):
        row = classify_row(legend, "abandon")
        assert row.evidence == "layout_abandon"
        assert not row.should_translate
    # The same text as body prose stays required.
    assert classify_row("DPO (Ours) Unlikelihood PPO (Our impl.)", "plain text").should_translate
    # A footnote URL fragment split across lines is lowercase-shaped,
    # so the lowercase-prose screen used to return no evidence before
    # the abandon verdict was reached; the model's empty result then
    # failed a whole 27-page paper at the coverage gate.
    fragment = classify_row("gingface.co/CarperAI/openai_summarize_tld", "abandon")
    assert fragment.evidence == "layout_abandon"
    assert not fragment.should_translate
    assert classify_row("gingface.co/CarperAI/openai_summarize_tld", "plain text").should_translate


def test_reference_continuation_fragments_are_retained():
    # Extraction splits bibliography entries across rows, leaving a
    # continuation row that begins mid-surname or mid-title and ends
    # in publication apparatus, with no author segment for the
    # whole-entry shapes to recognize. Sent to the model, the
    # fragment invites completion from memory (an arXiv identifier
    # the source never contained), the identifier gate rejects it,
    # and repair and sentence decomposition fail the same way.
    continuations = [
        "achini. The webnlg challenge: Generating text from rdf data. "
        "In Proceedings of International Conference on Natural "
        "Language Generation , pp. – , .",
        "obust deep learning. arXiv preprint , b.",
        "cond-mat May . : .",
        "aining of Deep Bidirectional Transformers for Language Understanding. cs May b. : .",
        "eit, Llion Jones, Aidan N Gomez, and Illia Polosukhin. "
        "Attention is all you need. In Proceedings of the st "
        "International Conference on Neural Information Processing "
        "Systems , pp. – , .",
        "mohammadi, and Sanjeev Khudanpur. Semi-orthogonal low-rank "
        "matrix factorization for deep neural networks. "
        "In Interspeech , – , .",
        # Author segment present, but the journal volume/pages shell
        # matches no whole-entry tail shape.
        "Jian-Feng Cai, Emmanuel J Candes, and Zuowei Shen. "
        "A singular value thresholding algorithm for matrix "
        "completion. Journal on optimization , ( ): – , .",
    ]
    for fragment in continuations:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert classify_row(fragment, "plain text").preserve
        assert not classify_row(fragment, "plain text").should_translate
    # Body prose that cites a proceedings volume opens like prose
    # and stays translatable, as do headings and captions carrying
    # the same apparatus.
    body_rows = [
        "We evaluate on the benchmark described in Proceedings of "
        "the workshop, pp. 10–20, and report accuracy.",
        "accuracy improves over the baseline. In Proceedings of the "
        "workshop, pp. – , we describe the method in detail.",
        "The method was published in Proceedings of the conference, "
        "pp. – , and improves accuracy on every dataset we tried.",
    ]
    for body in body_rows:
        assert not _is_bibliographic_reference(body, "plain text")
        assert classify_row(body, "plain text").should_translate
    heading = "deep learning. arXiv preprint , a."
    assert not _is_bibliographic_reference(heading, "title")
    assert not _is_bibliographic_reference(heading, "figure_caption")


def test_reference_title_fragments_are_retained():
    # A bibliography row cut inside the title carries no publication
    # apparatus: only an author segment and a title stump, or a
    # title stump ending in the hidden-year shell. The model echoes
    # the stump as names and one stump fails whole-document coverage.
    fragments = [
        "Zeyuan Allen-Zhu and Yuanzhi Li. Backwa",
        "Adina Williams, Nikita Nangia, and Samuel Bowman. A b",
        "William B. Dolan and Ch",
        "t and Jason Weston. A unified a",
        "-efficient fine-tuning for transformer-based masked language-models, .",
        "aining of deep bidirectional transformers for language understanding, a.",
        "- standing by Generative Pre-Training. pp. , a.",
    ]
    for fragment in fragments:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert classify_row(fragment, "plain text").preserve
        assert not classify_row(fragment, "plain text").should_translate
    # Body sentences after a name, and lowercase body continuations,
    # stay translatable.
    body_rows = [
        "John Smith. Translation quality improves steadily on every benchmark.",
        "where represents the columns of corresponding to the top- singular vectors.",
        "attention to the effect of",
        "We make an important observation from Figure .",
    ]
    for body in body_rows:
        assert not _is_bibliographic_reference(body, "plain text")
        assert classify_row(body, "plain text").should_translate


def test_formula_placeholders_do_not_create_a_hidden_year_reference():
    source = "lower-semicontinuous, and {v1}-convex on {v2},{v3}."
    rendered = "lower-semicontinuous, and \u03bc-convex on X, \u03bc \u2265 0."
    engine_row = classify_row(source, "plain text")
    rendered_row = classify_row(rendered, "plain text")

    assert not _is_bibliographic_reference(source, "plain text")
    assert engine_row.should_translate
    assert rendered_row.should_translate
    assert not engine_row.preserve and not rendered_row.preserve

    # A lone terminal placeholder can still represent a hidden reference
    # year; placeholders inside the sentence invalidate that weak cue.
    hidden_year = "-efficient fine-tuning for transformer-based masked language-models, {v1}."
    assert _is_bibliographic_reference(hidden_year, "plain text")


@pytest.mark.parametrize(
    "source",
    [
        "at",
        "below",
        "corresponding",
        "corresponding2D",
        "corresponding 2D",
        "Existing",
        "from",
        "From",
        "new",
        "New",
        "Samples",
        "versus",
    ],
)
def test_confirmed_short_prose_fragments_are_required(source):
    assert classify_row(source, "plain text").should_translate


def test_split_residual_fragment_is_not_classified_as_nonprose():
    classification = classify_row("a t", "plain text")

    assert not classification.preserve
    assert classification.should_translate


def test_repeated_affiliation_with_detached_final_superscript():
    assert classify_row("Dingyang Chen1 Qi Zhang 1", "title").evidence == "marked_name"
    assert classify_row("Dingyang Chen1 Qi Zhang 39", "title").should_translate
    assert classify_row("7 Related Work 39", "title").should_translate


def test_figure_architecture_tuple_does_not_hide_legend_prose():
    assert classify_row("[SEGNN,SEGNN]", "fallback_line").preserve
    assert classify_row("(b) Ogbn-arxiv & GAT", "fallback_line").preserve
    assert classify_row("(c) Ogbn-products & SAGE", "fallback_line").preserve
    assert classify_row("(c) Ogbn-products & SAGE results", "fallback_line").should_translate
    assert classify_row("[SEGNN,SEGNN] with transfer learning", "fallback_line").should_translate


def test_numbered_heading_with_superscript_is_not_an_author():
    row = classify_row("B.2. <style id='1'>S</style>{v3}-Symmetric MGs", "title")
    assert row.evidence is None
    assert row.should_translate


def test_bibliography_column_with_abbreviated_venues():
    column = " ".join(
        f"[{n}] Jane Doe, Alan Smith, and John Lee. Scene parsing. In {venue}, 2020."
        for n, venue in enumerate(["CVPR", "MMSP", "ECCV", "ICCV"], start=1)
    )
    assert _is_bibliographic_reference(column)
    assert not _is_bibliographic_reference(
        "In CVPR, 2020, the authors introduced a new method for scene parsing."
    )


def test_prompt_json_schema_example_is_retained_but_json_prose_translates():
    example = '{"Search Query": ["xxx"], "Intent Inference": "xxx", "User Tag": "xxxx"}'
    row = classify_row(example, "fallback_line")
    assert row.preserve
    assert row.evidence == "no_prose"
    prose = (
        '{"Search Query": ["find a cat"], "Intent Inference": '
        '"user seeks animals", "User Tag": "pet"}'
    )
    assert classify_row(prose, "fallback_line").should_translate
    other = '{"topics":["xxx","xxxx"],"summary":"xxx"}'
    assert classify_row(other, "fallback_line").preserve
    mixed = '{"topics":["xxx"],"summary":"this is real explanatory text"}'
    assert classify_row(mixed, "fallback_line").should_translate


def test_split_dataset_model_legend_tail_is_retained():
    assert classify_row("ogbn-arxiv &", "fallback_line").preserve
    assert classify_row("(b) Ogbn-arxiv &", "fallback_line").preserve
    assert classify_row(
        "ogbn-arxiv & because the dataset is large", "fallback_line"
    ).should_translate


def test_chart_label_needs_geometry_not_a_benchmark_dictionary():
    from scisvc.classification.figures import FigureTextProvenance, figure_retention_applies
    from scisvc.classification.provenance import bibliography_row_key

    for word in ("Questions", "River-Basin", "forest-samples", "minesweeper"):
        assert not classify_row(word, "fallback_line").preserve
        key = bibliography_row_key(word)
        geometry = FigureTextProvenance(document_page_line_keys=[[key], [key]])
        geometry.register_page(0, [word])
        assert figure_retention_applies(word, "fallback_line", geometry, 0)
        assert not figure_retention_applies(word, "fallback_line", geometry, 1)
        assert not figure_retention_applies(word, "title", geometry, 0)
        assert classify_row(word, "title").should_translate
        assert classify_row(
            f"We evaluate {word} on the benchmark.", "fallback_line"
        ).should_translate


def test_hyphenated_acronym_method_label_is_not_sent_as_prose():
    row = classify_row("CLUSTER-GCNII", "fallback_line")

    assert row.evidence == "no_prose"
    assert row.preserve
    assert not row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        "TOP (remove valid and test nodes)",
        "CLUSTER (remove valid and test nodes)",
    ],
)
def test_plot_legend_explanation_is_not_misclassified_as_a_function_call(source):
    row = classify_row(source, "fallback_line")

    assert not row.preserve
    assert row.should_translate


def test_research_institute_author_row_is_preserved_as_affiliation():
    row = classify_row("Ruoxi Sun CSIRO’s Data61 Adelaide, SA, Australia", "plain text")
    assert row.evidence == "affiliation"
    assert not row.should_translate
    assert (
        classify_row("Adele Smith RND Labs Denver, CO, USA", "plain text").evidence == "affiliation"
    )
    assert classify_row(
        "Ruoxi Sun CSIRO’s Data61 shows higher scores on the benchmark.", "plain text"
    ).should_translate
    assert classify_row(
        "CSIRO’s Data61 has introduced a new security framework.",
        "plain text",
    ).should_translate


def test_qualified_artifact_names_are_not_translated_as_table_words():
    for identifier in (
        "research-lab/main-model-small",
        "group/runner_2.7",
        "org/Case-Sensitive",
        "lab/model{v1}small-v2",
    ):
        assert classify_row(identifier, "fallback_line").evidence == "no_prose"
    assert classify_row(
        "Compare research-lab/main-model-small with the baseline.", "fallback_line"
    ).should_translate
