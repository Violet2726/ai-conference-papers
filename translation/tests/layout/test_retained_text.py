import pymupdf
import pytest

from scisvc.errors import ServiceError
from scisvc.protection import restore
from scisvc.quality.numbers import _validate_preserved_numbers
from scisvc.translation.contents import _render_dotted_leaders
from scisvc.translation.document import DocumentContext
from scisvc.translation.markers import _drop_literal_marker_duplicates, _duplicated_literals


def test_literal_duplicate_beside_marker_is_dropped_not_repaired():
    markers = {"[[V1]]": "ResNet-50", "[[V2]]": "4"}
    # A literal copy glued to its marker occupies the slot the marker
    # restores, so removing it cannot change the sentence. This used
    # to fail the identifier gate and burn repair requests on dense
    # paragraphs (CLIP generalization).
    assert _drop_literal_marker_duplicates("使用 ResNet-50[[V1]] 模型", markers) == (
        "使用 [[V1]] 模型"
    )
    assert _drop_literal_marker_duplicates("使用[[V1]] ResNet-50 模型", markers) == (
        "使用[[V1]] 模型"
    )
    assert _drop_literal_marker_duplicates("第[[V2]]4 页", markers) == "第[[V2]] 页"
    # Parenthesised copies beside the marker are the same slot too,
    # including hyphen-free spellings and multiplier suffixes.
    assert _drop_literal_marker_duplicates("训练[[V1]]（ResNet-50）模型", markers) == (
        "训练[[V1]]模型"
    )
    assert _drop_literal_marker_duplicates("训练 ResNet50（[[V1]]）模型", markers) == (
        "训练 [[V1]]模型"
    )
    assert _drop_literal_marker_duplicates("效率提升[[V2]]（4x）", markers) == "效率提升[[V2]]"
    # A distant copy carries its own semantic role: deleting it to
    # satisfy a count check leaves a dangling fragment ("即  的四倍
    # 模型", "效率提升 x") while the gate passes. It stays in place,
    # the numeric/identifier gate rejects the restored text, and the
    # bounded repair is told which literals to remove by rewriting.
    distant = "训练[[V1]]，即 ResNet-50 的四倍模型"
    assert _drop_literal_marker_duplicates(distant, markers, "train [[V1]]") == distant
    assert _duplicated_literals(distant, markers, "train [[V1]]") == ["ResNet-50"]
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "train the ResNet-50 model",
            restore(distant, markers),
        )
    multiplier = "[[V2]]X 效率提升 4x"
    assert _drop_literal_marker_duplicates(multiplier, markers, "[[V2]]X efficiency") == multiplier
    assert _duplicated_literals(multiplier, markers, "[[V2]]X efficiency") == ["4x"]
    # An unprotected literal in the source is real text: never
    # dropped and never named as duplication.
    kept = "ResNet-50 与[[V1]]"
    assert _drop_literal_marker_duplicates(kept, markers, "ResNet-50 and [[V1]]") == kept
    assert _duplicated_literals(kept, markers, "ResNet-50 and [[V1]]") == []
    # Tagged originals are layout, never stripped as literals.
    tagged = {"[[V3]]": "<style>ResNet-50</style>"}
    assert _drop_literal_marker_duplicates("[[V3]]ResNet-50", tagged) == "[[V3]]ResNet-50"


@pytest.mark.parametrize("slot", ["[[V1]]", "[[V31]]", "[[layers_V7]]"])
def test_echo_depends_on_visible_text_only(slot):
    markers = {slot: "1", "[[V11]]": "CNN"}
    source = f"See page {slot} for [[V11]]."
    adjacent = f"在第{slot}1页查看[[V11]]。"
    distant = f"在第{slot}页查看[[V11]]，见第1页。"
    assert _drop_literal_marker_duplicates(adjacent, markers, source) == adjacent.replace(
        "1页", "页"
    )
    assert _duplicated_literals(distant, markers, source) == ["1"]
    assert _duplicated_literals(f"{slot}和[[V11]]", markers, source) == []
    assert _duplicated_literals(distant, markers, source + " See also page 1.") == []


@pytest.mark.parametrize(
    ("value", "other"),
    [
        ("4", "4.5"),
        ("4", "0.4"),
        ("4", "4,500"),
        ("4", "4–8"),
        ("4", "4%"),
        ("4", "-4"),
        ("-4", "4"),
        ("4", "4×10"),
        ("4", "Recall@4"),
        ("CNN", "CNN-LSTM"),
        ("CNN", "Fast-CNN"),
    ],
)
def test_echo_never_removes_or_reports_part_of_another_value(value, other):
    source, markers = "Check [[V2]].", {"[[V2]]": value}
    for candidate in (f"检查[[V2]] {other}。", f"检查{other}[[V2]]。", f"检查{other}（[[V2]]）。"):
        assert _drop_literal_marker_duplicates(candidate, markers, source) == candidate
        assert _duplicated_literals(candidate, markers, source) == []


def test_removing_a_repeated_number_keeps_the_source_multiplier():
    markers = {"[[V1]]": "4"}
    clean = _drop_literal_marker_duplicates("加速[[V1]]4×。", markers, "A [[V1]]× speedup.")
    assert restore(clean, markers) == "加速4×。"


def test_mathematical_ellipses_are_not_expanded_as_contents_leaders():
    source = "Let X = (x1, x2, . . . , xn) and H = (h1, h2, . . . , hn)."
    translated = "令 X = (x1, x2, . . . , xn)，H = (h1, h2, . . . , hn)。"

    assert _render_dotted_leaders(source, translated) == translated


def test_circled_stage_numbers_are_not_parsed_as_contents_page_numbers():
    source = (
        "<style id='1'>2.1 Method</style><style id='3'>❶</style>"
        "<style id='5'>2.2 Stage</style><style id='7'>2</style>"
        "<style id='9'>2.3 Training</style><style id='11'>3</style>"
    )
    translated = (
        source.replace("2.1 Method", "2.1 方法")
        .replace("2.2 Stage", "2.2 阶段")
        .replace("2.3 Training", "2.3 训练")
    )

    assert _render_dotted_leaders(source, translated) == translated


def test_detached_author_requires_affiliation_in_original_block():
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 100), "Feng Liu\nThe University of Melbourne")
        page.insert_text((60, 210), "Related Work\nThe University of Melbourne")
        page.insert_text((60, 310), "John Doe")
        page.insert_text((60, 365), "Nora Smith Jr.\nnora@example.org\nFaculty of Engineering")
        labels = DocumentContext.read(document).labels
        assert {"feng liu", "nora smith jr."} <= labels
        assert not {"related work", "john doe"} & labels


def test_a_leading_label_and_its_colon_can_be_duplicated_as_one_unit():
    markers = {"[[V3]]": "AB-CD"}
    candidate = "[[V3]]：AB-CD：双向检索"
    assert (
        _drop_literal_marker_duplicates(candidate, markers, "[[V3]]: Retrieval")
        == "[[V3]]：双向检索"
    )
    for original in ("[[V3]] vs. a baseline", "[[V3]]: AB-CD: a benchmark"):
        assert _drop_literal_marker_duplicates(candidate, markers, original) == candidate


def test_adjacent_printed_name_and_its_own_pdf_run_are_one_value():
    names = {
        "[[V2]]": "</style><style id='7'> RADAR </style><style id='8'>",
        "[[V3]]": "</style><style id='9'>SONAR </style><style id='10'>",
    }
    source = "We compare [[V2]]and [[V3]]sensors."
    clean = "我们比较[[V2]]和[[V3]]传感器。"
    text = "我们比较[[V2]]RADAR和SONAR[[V3]]传感器。"
    assert _drop_literal_marker_duplicates(text, names, source) == clean
    assert restore(clean, names).count("RADAR") == restore(clean, names).count("SONAR") == 1
    for answer in ("RADAR-X", "RADARs", "RADAR@3", "radar", "βRADAR"):
        other = clean.replace("[[V2]]", "[[V2]]" + answer)
        assert _drop_literal_marker_duplicates(other, names, source) == other
    # An unbound name or an additional copy in the source can be intentional.
    item = clean.replace("[[V2]]", "[[V2]]RADAR")
    for original in ("", "RADAR " + source, source + " [[V2]]"):
        assert _drop_literal_marker_duplicates(item, names, original) == item
    assert _drop_literal_marker_duplicates(item, {**names, "[[V5]]": "RADAR"}, source) == item
    for raw in ("<sup>RADAR</sup>", "<style id='3'>RADAR count</style>", "<style>RADAR</style>"):
        assert _drop_literal_marker_duplicates(item, {**names, "[[V2]]": raw}, source) == item
