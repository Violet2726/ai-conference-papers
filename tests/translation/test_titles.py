import json
import re

import pymupdf
import pytest

from scisvc.classification.rows import paragraph_input, title_fragment_context
from scisvc.inspection.tracking import inspect_translation_tracking
from scisvc.translation.contents import _translated_fixed_label
from scisvc.translation.document import DocumentContext
from tests.translation.support import _translator_with_completion


@pytest.mark.parametrize("layout_label", ["title", "plain text", "fallback_line"])
@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Abstract", "摘要"),
        ("Keywords", "关键词"),
        ("References", "参考文献"),
        # Numbered structural headings carry one fixed label word and
        # numbering, no prose: the model returned "B.3. Theorem 1"
        # mostly unchanged and the coverage gate failed the whole
        # SAC paper at Save PDF.
        ("B.3. Theorem 1", "B.3. 定理 1"),
        ("Theorem 1", "定理 1"),
        ("Lemma 2.1", "引理 2.1"),
        ("Appendix B", "附录 B"),
        ("Algorithm 1", "算法 1"),
        ("Proof", "证明"),
        ("A. Proof of Theorem 1", "A. 定理 1 的证明"),
    ],
)
def test_fixed_labels_are_translated_without_model_retry(
    monkeypatch, layout_label, source, translation
):
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [
            {
                "id": 0,
                "input": f"<style id='1'>{source}</style>",
                "layout_label": layout_label,
            }
        ]
    )
    calls = 0

    def completion(_messages, *, json_mode=False):
        nonlocal calls
        calls += 1
        raise AssertionError("A standard heading should not need a model request.")

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()

    # The paired style tags are layout apparatus and come back
    # verbatim around the fixed translation; dropping them failed
    # the coverage gate with PROTECTED_CONTENT_MISMATCH (SAC B.1).
    assert result == [{"id": 0, "output": f"<style id='1'>{translation}</style>"}]
    assert calls == 0


def test_structural_heading_with_title_prose_still_goes_to_the_model():
    # Only the whole-row label+numbering form is deterministic; a
    # heading carrying an actual title is prose to translate.
    assert _translated_fixed_label("Definition 1 (Markov Decision Process)") is None
    assert _translated_fixed_label("Theorem 1: Convergence of the Algorithm") is None
    assert _translated_fixed_label("B.3. Proof of the Main Result") is None


def test_document_labels_are_preserved_and_excluded_from_translation_coverage(
    monkeypatch, tmp_path
):
    header = "Do BNNs Actually Behave Like Bayesian Models?"
    document = pymupdf.open()
    for _ in range(4):
        page = document.new_page()
        page.insert_text((72, 28), header)
        page.insert_text((72, 120), "We study Bayesian models.")
    document_labels = DocumentContext.read(document).labels
    document.close()
    assert "do bnns actually behave like bayesian models?" in document_labels

    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [
            {"id": 0, "input": header, "layout_label": "plain text"},
            {"id": 1, "input": "We study Bayesian models.", "layout_label": "plain text"},
        ]
    )
    observed_rows = []
    completion_calls = 0

    def completion(messages, *, json_mode=False):
        nonlocal completion_calls
        completion_calls += 1
        rows = paragraph_input(messages[-1]["content"])[1]
        observed_rows.extend(rows)
        return json.dumps([{"id": 1, "output": "我们研究贝叶斯模型。"}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translator.document_labels = document_labels
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        assert translator.do_translate(header) == header
    finally:
        translator.gateway.close()

    assert completion_calls == 1
    assert [row["input"] for row in observed_rows] == ["We study Bayesian models."]
    assert result == [
        {"id": 0, "output": header},
        {"id": 1, "output": "我们研究贝叶斯模型。"},
    ]

    work_dir = tmp_path / "running-header-tracking"
    work_dir.mkdir()
    record = {
        "page": [
            {
                "paragraph": [
                    {
                        "pdf_unicode": header,
                        "output": header,
                        "multi_paragraph_index": 0,
                        "llm_translate_trackers": [{"input": prompt}],
                    },
                    {
                        "pdf_unicode": "We study Bayesian models.",
                        "output": "我们研究贝叶斯模型。",
                        "multi_paragraph_index": 1,
                        "llm_translate_trackers": [{"input": prompt}],
                    },
                ]
            }
        ]
    }
    (work_dir / "translate_tracking.json").write_text(json.dumps(record), encoding="utf-8")
    metrics, flags, error = inspect_translation_tracking(
        work_dir,
        required=True,
        expected_pages=1,
        final_translation_pages={
            "monolingual": ["Do BNNs Actually Behave Like Bayesian Models? 我们研究贝叶斯模型。"],
            "bilingual": ["Do BNNs Actually Behave Like Bayesian Models? 我们研究贝叶斯模型。"],
        },
        document_labels=document_labels,
    )
    assert error is None
    assert flags == []
    assert metrics["preserved_document_label_paragraphs"] == 1


def test_split_title_is_translated_as_a_unit_and_distributed_by_fragment(monkeypatch):
    title = "Do Bayesian Neural Networks Actually Behave Like Bayesian Models?"
    fragments = [
        {"id": 0, "input": "Do Baye", "layout_label": "fallback_line"},
        {
            "id": 1,
            "input": "sian Neural Networks Actually Behave Like Bayesian Models?",
            "layout_label": "title",
        },
        {"id": 2, "input": "We compare the model with a baseline."},
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        fragments
    )
    calls = []

    def completion(messages, *, json_mode=False):
        try:
            payload = json.loads(messages[-1]["content"])
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and set(payload) == {"title", "abstract"}:
            calls.append("title")
            request = payload
            assert request["title"] == title
            assert request["abstract"] == ""
            return json.dumps(
                {
                    "title": "贝叶斯神经网络的行为真的像贝叶斯模型吗？",
                    "abstract": "",
                },
                ensure_ascii=False,
            )
        calls.append("paragraphs")
        rows = paragraph_input(messages[-1]["content"])[1]
        assert [row["id"] for row in rows] == [2]
        return json.dumps([{"id": 2, "output": "我们将模型与基线进行比较。"}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        fallback_prompt = (
            "Role block.\n\n## Structure Rules\nKeep text.\n"
            "## Context / Hints\nFirst title in the full text: sian Neural Networks.\n"
            "Now translate the following text:\n\nDo Baye"
        )
        fallback = translator.do_llm_translate(fallback_prompt)
    finally:
        translator.gateway.close()
    assert calls == ["title", "paragraphs"]
    assert fallback == "贝叶斯"
    assert [row["output"] for row in result] == [
        "贝叶斯",
        "神经网络的行为真的像贝叶斯模型吗？",
        "我们将模型与基线进行比较。",
    ]


def test_heading_shares_the_paragraph_batch_request(monkeypatch):
    # A standalone heading used to cost its own title/abstract-shaped
    # request (31 of 146 on the BERT full paper) and its field-level
    # Han heuristic rejected the faithful concise rendering below.
    # Now it rides the paragraph batch: one request for heading plus
    # prose, and a repeated heading in a later batch is a row-cache
    # hit instead of another paid request.
    rows = [
        {"id": 0, "input": "5 Ablation Studies", "layout_label": "title"},
        {
            "id": 1,
            "input": "We ablate each component of the model.",
            "layout_label": "plain text",
        },
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(messages)
        payload = json.loads(messages[-1]["content"].split("## Here is the input:")[-1])
        marker = re.search(r"\[\[V[1-9][0-9]*\]\]", payload[0]["input"]).group()
        outputs = {
            0: f"{marker} 消融研究",
            1: "我们对模型的每个组件进行消融实验。",
        }
        return json.dumps(
            [{"id": row["id"], "output": outputs[row["id"]]} for row in payload],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        repeat = json.loads(
            translator.do_llm_translate(
                "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
                + json.dumps([rows[0]]),
                {"request_json_mode": True},
            )
        )
    finally:
        translator.gateway.close()
    assert len(calls) == 1
    assert [row["output"] for row in result] == ["5 消融研究", "我们对模型的每个组件进行消融实验。"]
    assert repeat == [{"id": 0, "output": "5 消融研究"}]


def test_echoed_heading_is_repaired_not_accepted(monkeypatch):
    # Merging headings into the batch must not weaken the gate: an
    # echoed heading goes through the same bounded repair as prose.
    rows = [{"id": 0, "input": "5 Ablation Studies", "layout_label": "title"}]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(json_mode)
        if json_mode:
            request = json.loads(messages[-1]["content"])
            marker = re.search(r"\[\[V[1-9][0-9]*\]\]", request["protected_source"]).group()
            return json.dumps({"translation": f"{marker} 消融研究"}, ensure_ascii=False)
        payload = json.loads(messages[-1]["content"].split("## Here is the input:")[-1])
        return json.dumps([{"id": 0, "output": payload[0]["input"]}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert calls == [False, True]
    assert result == [{"id": 0, "output": "5 消融研究"}]


@pytest.mark.parametrize("layout_label", ["fallback_line", "abandon"])
def test_layout_labels_do_not_suppress_readable_prose_translation(monkeypatch, layout_label):
    source = "We evaluate predictive uncertainty in this setting."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": layout_label}]
    )
    observed = {}

    def completion(messages, *, json_mode=False):
        rows = paragraph_input(messages[-1]["content"])[1]
        observed["row"] = rows[0]
        return json.dumps(
            [{"id": rows[0]["id"], "output": "我们评估该情境下的预测不确定性。"}],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert observed["row"]["input"] == source
    assert result == [{"id": 0, "output": "我们评估该情境下的预测不确定性。"}]


def test_title_ending_with_a_preposition_translates_the_complete_method(monkeypatch):
    pair = [
        {"id": 0, "input": "Discovering Long Term Interests in", "layout_label": "title"},
        {"id": 1, "input": "Recommendation Systems", "layout_label": "title"},
    ]
    prompt = "Role.\n## Structure Rules\nKeep IDs.\n## Here is the input:\n" + json.dumps(pair)
    full = "在推荐系统中发现长期兴趣"

    def complete(messages, *, json_mode=False):
        data = json.loads(messages[-1]["content"])
        assert data["title"] == "Discovering Long Term Interests in Recommendation Systems"
        return json.dumps({"title": full, "abstract": ""})

    translator = _translator_with_completion(monkeypatch, complete)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert [x["id"] for x in result] == [0, 1]
    assert all(x["output"] for x in result)
    assert "".join(x["output"] for x in result) == full
    for prefix, suffix in (
        ("Scientific Abstracts", "Related Work"),
        ("Diversity in Recommenders", "Experimental Results"),
        ("Discovering Long Term Interests in", "Abstract"),
    ):
        pair[0]["input"], pair[1]["input"] = prefix, suffix
        assert title_fragment_context(pair) == ([], set())
