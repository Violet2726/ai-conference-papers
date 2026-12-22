import pytest

from scisvc.errors import ServiceError
from scisvc.protection import protect, restore
from scisvc.quality.numbers import _validate_preserved_numbers
from scisvc.quality.rich_text import space_rich_boundaries
from scisvc.translation.contents import _render_dotted_leaders


def test_dotted_leaders_do_not_turn_page_numbers_into_decimals():
    # Table-of-contents leaders glue to the page number in extracted
    # text ("Tasks ...... 10"); the value is 10, not .10, on both sides.
    _validate_preserved_numbers("3.1 Tasks . . . . 10", "3.1 任务 ...... 10")
    _validate_preserved_numbers("the rate is .5 here", "这里的比率是 .5")
    # An ellipsis before a fraction is content, not leaders.
    _validate_preserved_numbers("the rate is ... .5 here", "这里的比率是…….5")


def test_contents_row_values_survive_style_run_boundaries():
    # Real GPT-3 contents paragraph: each entry's page number and the
    # next section number sit in adjacent style runs with no space
    # ("6</style><style>2.1"). Flattening every run boundary invented
    # the value 62.1 on the source side, and leaders glued to the
    # page number in the translation read as .82, so a faithful
    # translation failed numeric validation deterministically and the
    # repair prompt told the model to reproduce the invented values.
    source = (
        "<style id='1'>6</style><style id='3'>2.1 Model and Architectures "
        ". . . . . . . . . . </style><style id='5'>8</style>"
        "<style id='7'>2.2 Training Dataset . . . . . . . . . . </style>"
        "<style id='9'>8</style>"
    )
    translated = (
        "<style id='1'>6</style><style id='3'>2.1 模型与架构......</style>"
        "<style id='5'>8</style><style id='7'>2.2 训练数据集......</style>"
        "<style id='9'>8</style>"
    )
    _validate_preserved_numbers(source, translated)
    # Leaders are protected markers, so the model cannot drop them and
    # collapse the entry onto its page number; restored boundaries
    # carry the separation the layout rendered.
    protected, markers = protect(source)
    assert any(". . ." in original for original in markers.values())
    restored = space_rich_boundaries(restore(protected, markers))
    # The separation space sits between runs: inside the next run
    # BabelDOC's typesetting strips it and the values glue again.
    assert "6</style> <style id='3'>2.1" in restored
    assert ". . . </style><style id='5'>8" in restored
    # Wrong or glued values still fail, with the true values named.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source, translated.replace("<style id='9'>8</style>", "<style id='9'>9</style>")
        )
    assert error.value.details["missing_numeric_tokens"] == {"8": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"9": 1}
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            translated.replace("<style id='1'>6</style><style id='3'>2.1", "<style id='3'>62.1"),
        )
    assert error.value.details["missing_numeric_tokens"] == {"2.1": 1, "6": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"62.1": 1}


def test_contents_leaders_render_as_line_fill():
    # BabelDOC reflows a contents paragraph as prose and collapses
    # spaced dot leaders to one dot, so entries run together.
    # Fullwidth-dot fill survives typesetting; its count is the source
    # leader count adjusted for title shrink, so each entry fills
    # its line and the next entry wraps.
    source = (
        "<style id='3'>2.1 Model and Architectures " + ". " * 41 + "</style><style id='5'>8</style>"
        "<style id='7'>2.2 Training Dataset " + ". " * 46 + "</style>"
        "<style id='9'>8</style>"
    )
    translated = (
        "<style id='3'>2.1 模型与架构 " + ". " * 41 + "</style>"
        "<style id='5'>8</style>"
        "<style id='7'>2.2 训练数据集 " + ". " * 46 + "</style>"
        "<style id='9'>8</style>"
    )
    rendered = _render_dotted_leaders(source, translated)
    assert ". ." not in rendered
    assert rendered.count("．") > 41 + 46  # shrink compensated
    assert "2.1 模型与架构" in rendered and "2.2 训练数据集" in rendered
    # Numeric identity is unchanged by the fill rendering.
    _validate_preserved_numbers(source, rendered)
    # A longer translated title reduces the fill, never below three.
    long_title = translated.replace("2.1 模型与架构", "2.1 " + "模型与架构的详细说明" * 6)
    rendered_long = _render_dotted_leaders(source, long_title)
    assert rendered_long.count("．") < rendered.count("．")
    assert "．．．" in rendered_long
    # No leaders, no change; an ellipsis is content, not leaders.
    assert _render_dotted_leaders("plain", "纯文本……") == "纯文本……"


def test_contents_entries_without_leaders_render_as_line_fill():
    # Real GPT-3 appendix contents: entries carry no dotted leaders,
    # the gap to the page number is layout whitespace, and the
    # reflowed translation ran them together ("8 结论 40 A … 43 B …").
    # Alternating title/page style runs with nondecreasing pages are
    # the contents structure; each entry gets the same fill.
    source = (
        "<style id='1'>8 Conclusion </style><style id='3'>40</style>"
        "<style id='5'>A Details of Common Crawl Filtering </style><style id='7'>43</style>"
        "<style id='9'>B Details of Model Training </style><style id='11'>43</style>"
        "<style id='13'>C Details of Test Set Contamination Studies </style>"
        "<style id='15'>43</style>"
    )
    translated = (
        "<style id='1'>8 结论 </style><style id='3'>40</style> "
        "<style id='5'>A Common Crawl 筛选的详细信息 </style><style id='7'>43</style> "
        "<style id='9'>B 模型训练的详细信息 </style><style id='11'>43</style> "
        "<style id='13'>C 测试集污染研究的详细信息 </style><style id='15'>43</style>"
    )
    rendered = _render_dotted_leaders(source, translated)
    assert rendered.count("．") > 60
    for fragment in ("8 结论", "A Common Crawl 筛选的详细信息", "B 模型训练的详细信息"):
        assert fragment in rendered
    _validate_preserved_numbers(source, rendered)
    # Decreasing page numbers are not a contents block: no fill.
    prose_source = source.replace(">43</style>", ">9</style>", 1)
    prose_translated = translated.replace(">43</style>", ">9</style>", 1)
    assert _render_dotted_leaders(prose_source, prose_translated) == prose_translated
    # Fewer than three entries, or a source without the structure,
    # leaves the translation untouched.
    two_entries = translated.split("<style id='9'>")[0]
    assert _render_dotted_leaders(source, two_entries) == two_entries
    assert _render_dotted_leaders("plain source", translated) == translated
