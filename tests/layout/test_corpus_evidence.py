from scripts.corpus.evaluate import _pairs


def test_margin_numbers_never_produce_a_spurious_value():
    pairs = [("1525", "因果关系")]
    text = "1525 次观测未证明因果\n关系。\n51\n52\n53"
    assert _pairs(text, pairs) == dict(paired=1, missing=[], unexpected_or_repeated=0)
    assert _pairs(text.replace("1525", "11525"), pairs)["missing"] == ["1525"]
    assert _pairs(text + "\n1525", pairs)["unexpected_or_repeated"] == 1


def test_cooccurrence_without_the_correct_assignment_is_insufficient():
    pairs = [("1510", "样本"), ("1511", "试验")]
    assert _pairs("1511 个样本。1510 次试验。", pairs)["paired"] == 0
    assert _pairs("1510 个样本。1511 次试验。", pairs)["paired"] == 2
