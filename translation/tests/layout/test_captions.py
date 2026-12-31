from types import SimpleNamespace

from scisvc.translation.geometry import merge_text_fragments
from scisvc.translation.layout import TextBoxLayoutModel


def test_only_an_unowned_final_line_can_complete_a_numbered_caption():
    first = (12, 10, 284, 19, "Figure 8. Relative errors across the held-out")
    last = (12.5, 21, 44, 30, "splits.")
    header = (80, 30, 212, 40, "Name      Mean      Accuracy")

    def edge(start=first, end=last, *, other=header, owner=None, rules=()):
        caption = SimpleNamespace(cls=1, xyxy=(11, 9, 285, 19.5))
        boxes = [caption]
        if owner:
            boxes.append(SimpleNamespace(cls=0, xyxy=owner))
        merge_text_fragments(
            boxes, {0: "plain text", 1: "figure_caption"}, [start, end, other], [], rules
        )
        return caption.xyxy[3]

    assert edge(rules=[(75, 221, 30)]) == 29
    assert edge(start=(*first[:4], "Figure 8. Test results.")) == 19.5
    assert edge(end=(*last[:4], "Results.")) == 19.5
    assert edge(end=(130, 21, 164, 30, "splits.")) == 19.5
    assert edge(other=(85, 23, 213, 30, "0.43     85%")) == 19.5
    assert edge(owner=[10, 20, 55, 35]) == 19.5
    assert edge(rules=[(10, 275, 20)]) == 19.5


def test_caption_slices_merge_only_across_an_open_sentence():
    # A caption sliced after its first line (source-region
    # shrinking over per-block regions, CLIP Figure 2 / Table 1)
    # rejoins when the text shows one open sentence across the
    # boundary. A complete one-line caption above a body paragraph
    # the detector box over-extended over (CLIP Figure 6) stays
    # separate, as do panel headings and side-by-side captions.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    names = {0: "figure_caption", 1: "table_caption", 2: "plain text"}
    boxes = [
        Box([54.4, 232.7, 290.1, 242.7], 0),
        Box([54.6, 243.6, 291.1, 319.4], 0),
        # Panel heading caption box inside the figure, far above.
        Box([56.3, 68.6, 137.3, 76.3], 0),
        # Table caption sliced mid-word, remainder listed first.
        Box([54.9, 145.5, 291.1, 188.4], 1),
        Box([54.4, 134.6, 291.4, 144.6], 1),
        # Complete caption over a body paragraph: no merge.
        Box([54.9, 305.7, 291.0, 314.7], 0),
        Box([55.4, 316.8, 289.6, 391.5], 0),
        # Side-by-side captions in two columns never merge.
        Box([54.0, 450.0, 290.0, 480.0], 0),
        Box([306.0, 450.0, 542.0, 480.0], 0),
    ]
    blocks = [
        (
            54.9,
            233.0,
            290.0,
            242.0,
            "Figure 2. CLIP is much more efficient at zero-shot transfer",
            0,
            0,
        ),
        (
            55.4,
            245.0,
            290.0,
            318.0,
            "than our image caption baseline. Although highly expressive,",
            1,
            0,
        ),
        (56.3, 68.6, 137.3, 76.3, "(1) Contrastive pre-training", 2, 0),
        (
            55.4,
            146.0,
            290.0,
            187.0,
            "fication results. CLIP improves performance on all datasets.",
            3,
            0,
        ),
        (
            54.9,
            135.0,
            290.0,
            144.0,
            "Table 1. Comparing CLIP to prior zero-shot image classi-",
            4,
            0,
        ),
        (
            54.9,
            305.7,
            291.0,
            314.7,
            "Figure 6. Zero-shot CLIP outperforms few-shot linear probes.",
            5,
            0,
        ),
        (
            55.4,
            316.8,
            289.6,
            391.5,
            "Zero-shot CLIP matches the average performance of a probe.",
            6,
            0,
        ),
        (54.0, 452.0, 290.0, 478.0, "Figure 7. Left panel shows the", 7, 0),
        (306.0, 452.0, 542.0, 478.0, "accuracy of the right panel.", 8, 0),
    ]
    merged = merge_text_fragments(boxes, names, blocks, [])
    figure = [box.xyxy for box in merged if box.cls == 0]
    table = [box.xyxy for box in merged if box.cls == 1]
    assert [54.4, 232.7, 291.1, 319.4] in figure
    assert [56.3, 68.6, 137.3, 76.3] in figure
    assert [54.9, 305.7, 291.0, 314.7] in figure
    assert [55.4, 316.8, 289.6, 391.5] in figure
    assert [54.0, 450.0, 290.0, 480.0] in figure
    assert [306.0, 450.0, 542.0, 480.0] in figure
    assert len(figure) == 6
    assert table == [[54.4, 134.6, 291.4, 188.4]]


def test_shrunk_caption_slices_rejoin_before_paragraph_building():
    # End to end through handle_document: the detector bounds the
    # caption as one box, source-region shrinking slices it at the
    # extraction-block boundary after the lead-in line, and the
    # slices rejoin into one caption box.
    class Box:
        def __init__(self, xyxy, cls):
            self.xyxy = list(xyxy)
            self.cls = cls

    class Result:
        names = {0: "figure_caption", 1: "isolate_formula", 2: "plain text"}
        boxes = [
            Box([54.0, 230.0, 291.0, 320.0], 0),
            Box([54.0, 100.0, 291.0, 130.0], 1),
            Box([54.0, 340.0, 291.0, 420.0], 2),
        ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            page = type("Page", (), {"page_number": 0})()
            yield page, Result()

    class DocumentPage:
        cropbox = type("Rect", (), {"width": 612.0})()

        def get_text(self, kind):
            if kind == "words":
                return [
                    (54.0, 232.0, 120.0, 242.0, "Figure", 0, 0, 0),
                    (125.0, 232.0, 290.0, 242.0, "transfer", 0, 0, 1),
                    (54.0, 244.0, 120.0, 254.0, "than", 1, 0, 0),
                    (125.0, 244.0, 290.0, 318.0, "baseline.", 1, 0, 1),
                    (54.0, 345.0, 290.0, 415.0, "Body", 2, 0, 0),
                ]
            assert kind == "blocks"
            return [
                (
                    54.0,
                    232.0,
                    290.0,
                    242.0,
                    "Figure 2. The model transfers much more efficiently",
                    0,
                    0,
                ),
                (
                    54.0,
                    244.0,
                    290.0,
                    318.0,
                    "than the caption baseline on every dataset here.",
                    1,
                    0,
                ),
                (
                    54.0,
                    345.0,
                    290.0,
                    415.0,
                    "Body prose that continues the discussion of results.",
                    2,
                    0,
                ),
            ]

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return DocumentPage()

    model = TextBoxLayoutModel(Model())
    _page, result = next(model.handle_document(["p"], Document(), None, False))
    captions = [box.xyxy for box in result.boxes if box.cls == 0]
    assert len(captions) == 1
    assert captions[0][1] <= 232.0 and captions[0][3] >= 318.0


def test_rejoin_only_an_unfinished_sentence_inside_the_same_printed_block():
    def join(end, block):
        boxes = [
            SimpleNamespace(cls=0, xyxy=rect) for rect in ([20, 34, 223, 46], [20, 48, 220, 60])
        ]
        words = [
            (21, 35, 55, 45, "We", 0, 0, 0),
            (58, 35, 127, 45, "need", 0, 0, 1),
            (129, 35, 160, 45, "to", 0, 0, 2),
            (164, 35, 222, 45, end, 0, 0, 3),
            (21, 49, 53, 59, "late", block, 1, 0),
            (55, 49, 153, 59, "consistently.", block, 1, 1),
        ]
        return [box.xyxy for box in merge_text_fragments(boxes, {0: "plain text"}, [], words)]

    assert join("trans-", 0) == [[20, 34, 223, 60]]
    assert len(join("trans-", 1)) == 2
    assert len(join("stop.", 0)) == 2
