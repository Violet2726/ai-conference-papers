from scisvc.classification.figures import FigureTextProvenance, figure_retention_applies
from scisvc.classification.provenance import bibliography_row_key


def _figure_provenance(document_lines, figure_pages):
    keys = [bibliography_row_key(line) for line in document_lines]
    provenance = FigureTextProvenance(keys, "\n".join(keys))
    for page, lines in figure_pages.items():
        provenance.register_page(page, lines)
    return provenance


def test_figure_provenance_proves_only_figure_only_occurrences():
    # Adam gen-1925: legend lines occur only inside figures and
    # retain whole; a word that also occurs as its own body line
    # cannot prove which copy a callback row is and fails open.
    document = [
        "Adam+dropout",
        "iterations over entire dataset",
        "Adam",
        "Adam",
        "We evaluate the optimizer on the full training set.",
    ]
    provenance = _figure_provenance(
        document, {5: ["Adam+dropout", "iterations over entire dataset", "Adam"]}
    )

    assert provenance.proves_figure_row("Adam{v1}dropout")
    assert provenance.proves_figure_row("iterations over entire dataset")
    assert not provenance.proves_figure_row("Adam")
    assert not provenance.proves_figure_row("We evaluate the optimizer on the full training set.")
    assert provenance.registered_rows == 3
    assert provenance.retained_lines_by_page() == {
        5: ["Adam+dropout", "iterations over entire dataset", "Adam"]
    }


def test_figure_provenance_span_proof_across_protected_segments():
    # Protection hides "MNIST" and "+" behind markers, so the row
    # key cannot equal the source line; the visible segment is
    # unique to the figure and proves the row the same way.
    document = [
        "MNIST Multilayer Neural Network + dropout",
        "The network is trained on the full dataset for evaluation.",
    ]
    provenance = _figure_provenance(document, {6: ["MNIST Multilayer Neural Network + dropout"]})

    assert provenance.proves_figure_row("{v1} Multilayer Neural Network {v2}dropout")
    # A segment that also occurs in body text vetoes the proof.
    quoting = _figure_provenance(
        document + ["Multilayer Neural Network dropout results follow."],
        {6: ["MNIST Multilayer Neural Network + dropout"]},
    )
    assert not quoting.proves_figure_row("{v1} Multilayer Neural Network {v2}dropout")


def test_figure_provenance_proves_merged_figure_lines():
    # A row merging two legend lines is contiguous in neither
    # the figure text nor the document text (both join lines
    # with separators): the same seam tolerance as the
    # bibliography proof, with occurrence counts still agreeing
    # over exact plus seam occurrences. An exact body copy of
    # the merged text vetoes it.
    document = [
        "training loss curve",
        "validation loss curve",
        "We evaluate the optimizer on the full training set.",
    ]
    provenance = _figure_provenance(document, {5: ["training loss curve", "validation loss curve"]})
    assert provenance.proves_figure_row("training loss curve validation loss curve")
    quoting = _figure_provenance(
        document + ["training loss curve validation loss curve"],
        {5: ["training loss curve", "validation loss curve"]},
    )
    assert not quoting.proves_figure_row("training loss curve validation loss curve")


def test_figure_retention_sentence_bound_and_caption_label():
    # Sentence-shaped prose inside a figure box (annotation, or
    # body text a misdetected box swallowed) still translates, and
    # captions are prose wherever they sit.
    annotation = "The red curve shows the training loss over the full run."
    caption = "Figure 1: Training cost on the full dataset."
    document = [annotation, caption, "training cost"]
    provenance = _figure_provenance(document, {5: [annotation, "training cost"]})

    assert not provenance.proves_figure_row(annotation)
    assert figure_retention_applies("training cost", "fallback_line", provenance)
    assert not figure_retention_applies(caption, "figure_caption", provenance)
    assert not figure_retention_applies("training cost", "title", provenance)
    # Nothing registered yet (layout has not reached the page):
    # no proof, the row fails open to translation.
    assert not figure_retention_applies("training cost", "fallback_line", FigureTextProvenance())


def test_panel_caption_headings_translate_like_the_caption():
    # CLIP Figure 1: the detector drew a caption box over panel
    # "(1)" only, so "(1)" translated while "(2)"/"(3)" registered
    # as figure interior and retained. Enumerated panel headings
    # are caption prose by shape, box or no box; plain labels and
    # notation under a marker stay figure text.
    panels = [
        "(1) Contrastive pre-training",
        "(2) Create dataset classifier from label text",
        "(3) Use for zero-shot prediction",
        "(a) Training loss curves",
    ]
    labels = ["Text Encoder", "(a) Accuracy", "(1) x + y"]
    provenance = _figure_provenance(panels + labels, {1: panels + labels})

    for panel in panels:
        assert not provenance.proves_figure_row(panel)
        assert not figure_retention_applies(panel, "fallback_line", provenance)
    for label in labels:
        assert provenance.proves_figure_row(label)


def _paged_figure_provenance(page_lines, figure_pages):
    provenance = FigureTextProvenance(
        document_page_line_keys=[
            [bibliography_row_key(line) for line in lines] for lines in page_lines
        ]
    )
    for page, lines in figure_pages.items():
        provenance.register_page(page, lines)
    return provenance


def test_figure_proof_is_page_scoped_when_page_known():
    # CLIP Figure 5: "HatefulMemes" is a figure label on one page
    # and a whole body/table line on others, so document-scoped
    # proof failed and the model translated that one label while
    # retaining its siblings. On its own page every occurrence is
    # the figure line, and that proves it; without a page the
    # conservative document scope still fails open.
    body = "We evaluate on the full training set for this comparison."
    provenance = _paged_figure_provenance(
        [
            ["HatefulMemes", body],
            ["HatefulMemes", "CIFAR10", "Score (%)", body],
            ["HatefulMemes", body],
        ],
        {1: ["HatefulMemes", "CIFAR10", "Score (%)"]},
    )

    assert provenance.proves_figure_row("HatefulMemes", 1)
    assert figure_retention_applies("HatefulMemes", "fallback_line", provenance, 1)
    assert not provenance.proves_figure_row("HatefulMemes")
    assert not provenance.proves_figure_row("HatefulMemes", 0)
    assert not provenance.proves_figure_row("HatefulMemes", 99)


def test_same_page_body_copy_vetoes_figure_proof():
    # A short body heading sharing the figure label's text on the
    # same page is claimed by a text box and never registers, so
    # the page counts disagree and neither copy is retained on
    # geometry alone.
    provenance = _paged_figure_provenance(
        [["Accuracy", "Accuracy", "training cost"]],
        {0: ["Accuracy", "training cost"]},
    )

    assert not provenance.proves_figure_row("Accuracy", 0)
    assert provenance.proves_figure_row("training cost", 0)


def test_figure_segment_and_merged_rows_prove_against_registry():
    # DDPM Figure 9: the column labels arrive as "Source Rec.",
    # the head of the registered line "Source Rec. λ=0.1 …", and
    # merged rows join whole registered lines. Boundaries come
    # from the registry sequence of the row's page; a same-page
    # body copy of the segment vetoes it, and a caption label
    # never retains however the proof reads.
    registered = ["Source Rec. λ=0.1 λ=0.2", "Rec. Source", "1000 steps"]
    provenance = _paged_figure_provenance(
        [["body text here", *registered]],
        {0: registered},
    )

    assert provenance.proves_figure_row("Source Rec.", 0)
    assert provenance.proves_figure_row("Rec. Source 1000 steps", 0)
    assert not figure_retention_applies("Source Rec.", "figure_caption", provenance, 0)

    quoting = _paged_figure_provenance(
        [["Source Rec.", *registered]],
        {0: registered},
    )
    assert not quoting.proves_figure_row("Source Rec.", 0)


def test_identify_pages_requires_two_agreeing_whole_lines():
    provenance = _paged_figure_provenance(
        [
            ["Introduction", "HatefulMemes", "body"],
            ["HatefulMemes", "CIFAR10", "Score (%)"],
            ["HatefulMemes", "CIFAR100"],
        ],
        {},
    )

    # Two whole-line rows agreeing on one page identify it;
    # slices and single matches do not, and rows whose pages
    # disagree identify nothing. A label set repeated across
    # pages leaves every such page a candidate, and retention
    # then requires proof on all of them.
    assert provenance.identify_pages(["{v1}.0", "CIFAR10", "Score (%)"]) == {1}
    assert provenance.identify_pages(["CIFAR10"]) == frozenset()
    assert provenance.identify_pages(["CIFAR10", "CIFAR100"]) == frozenset()
    assert provenance.identify_pages(["a body slice", "another slice"]) == frozenset()
    assert provenance.identify_pages(["HatefulMemes", "CIFAR10"]) == {1}


def test_candidate_pages_must_all_prove():
    # Repeated figure label sets leave several candidate pages;
    # the row retains only when it is figure text on every one,
    # so a body copy on any candidate vetoes the batch verdict
    # and the coverage gate (which knows the true page) agrees.
    provenance = _paged_figure_provenance(
        [
            ["HatefulMemes", "CIFAR10"],
            ["HatefulMemes", "CIFAR10"],
            ["HatefulMemes", "HatefulMemes", "CIFAR10"],
        ],
        {0: ["HatefulMemes", "CIFAR10"], 1: ["HatefulMemes", "CIFAR10"]},
    )

    assert figure_retention_applies("HatefulMemes", "fallback_line", provenance, frozenset({0, 1}))
    assert not figure_retention_applies(
        "HatefulMemes", "fallback_line", provenance, frozenset({0, 1, 2})
    )


def test_register_page_replaces_instead_of_double_counting():
    # Layout may run over a page twice; counting its figure lines
    # twice would break occurrence equality and unprove every
    # label on the page.
    provenance = _paged_figure_provenance(
        [["HatefulMemes", "CIFAR10"]],
        {0: ["HatefulMemes", "CIFAR10"]},
    )
    provenance.register_page(0, ["HatefulMemes", "CIFAR10"])

    assert provenance.registered_rows == 2
    assert provenance.proves_figure_row("HatefulMemes", 0)
    assert provenance.retained_lines_by_page() == {0: ["HatefulMemes", "CIFAR10"]}


def test_layout_registration_resolves_absolute_page_by_content():
    # The engine splits a long paper into part PDFs whose pages
    # renumber from zero, so a later part's page 1 is not the
    # document's page 1. Registering by the engine's number let
    # parts 2 and 3 overwrite part 1's figure registration, and
    # the coverage gate then judged CLIP's Figure 1 "Encoder"
    # labels against another part's lines and failed the paper.
    # Registration matches the layout page's line inventory
    # against the seeded document instead.
    body = "We evaluate on the full training set for this comparison."
    pages = [
        ["Encoder", "Image", body],
        ["HatefulMemes", "CIFAR10", body],
        ["training cost", "validation cost", body],
    ]
    provenance = _paged_figure_provenance(pages, {})

    def keys(page):
        return [bibliography_row_key(line) for line in pages[page]]

    # Part 1 registers its page 1 (document page 1); part 2 then
    # registers its own page 1, which is document page 2. The
    # second registration must not clobber the first.
    assert provenance.register_layout_page(1, keys(1), ["HatefulMemes"]) == (1,)
    assert provenance.register_layout_page(1, keys(2), ["training cost"]) == (2,)
    assert provenance.proves_figure_row("HatefulMemes", 1)
    assert provenance.proves_figure_row("training cost", 2)
    assert provenance.retained_lines_by_page() == {
        1: ["HatefulMemes"],
        2: ["training cost"],
    }

    # A page whose inventory matches nothing seeded registers
    # nothing rather than overwriting a page it is not.
    assert (
        provenance.register_layout_page(
            0, [bibliography_row_key("unrelated page content here")], ["Encoder"]
        )
        == ()
    )
    assert not provenance.proves_figure_row("Encoder", 0)


def test_two_token_figure_label_pair_proves_single_token_row():
    # Stacked diagram labels the source extraction merges into
    # one line ("Image Encoder") reach the callback as separate
    # rows; either token of the registered pair proves. A
    # same-page body whole-line copy of the token vetoes it, and
    # one token sliced from a longer registered line still does
    # not prove.
    body = "We evaluate on the full training set for this comparison."
    provenance = _paged_figure_provenance(
        [["Image Encoder", body]],
        {0: ["Image Encoder"]},
    )
    assert provenance.proves_figure_row("Encoder", 0)
    assert provenance.proves_figure_row("Image", 0)

    quoting = _paged_figure_provenance(
        [["Image Encoder", "Encoder", body]],
        {0: ["Image Encoder"]},
    )
    assert not quoting.proves_figure_row("Encoder", 0)

    longer = _paged_figure_provenance(
        [["Image Text Encoder", body]],
        {0: ["Image Text Encoder"]},
    )
    assert not longer.proves_figure_row("Encoder", 0)
    assert longer.proves_figure_row("Text Encoder", 0)
