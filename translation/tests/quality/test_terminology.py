from scisvc.glossary import _supported_glossary_terms
from scisvc.quality.adherence import _glossary_adherence


def test_glossary_terms_carrying_protected_values_are_not_injected():
    # "ResNet-50 -> ResNet-50" can only instruct the model to write
    # the value literally beside its marker; the marker already
    # preserves it. Plain terminology entries survive.
    source = "We train ResNet-50 with multi-head attention and report the F1 score."
    terms = _supported_glossary_terms(
        [
            {"src": "ResNet-50", "tgt": "ResNet-50"},
            {"src": "F1 score", "tgt": "F1 分数"},
            {"src": "multi-head attention", "tgt": "多头注意力"},
        ],
        source,
    )
    assert terms == [{"src": "multi-head attention", "tgt": "多头注意力"}]


def test_glossary_adherence_counts_renderings_without_gating():
    glossary = [
        {"src": "diffusion model", "tgt": "扩散模型"},
        {"src": "denoising", "tgt": "去噪"},
        {"src": "CIFAR-10", "tgt": "CIFAR-10"},
        {"src": "absent term", "tgt": "缺席术语"},
    ]
    rows = [
        ("The diffusion model improves denoising.", "扩散模型改善了降噪。"),
        ("A diffusion model is trained.", "训练了一个扩散模型。"),
        # Synonym rendering: counted as not rendered, never rejected.
        ("The diffusion model samples quickly.", "该生成模型采样很快。"),
        ("Denoising steps matter.", "降噪步骤很重要。"),
        ("Denoising is repeated.", "反复降噪。"),
        ("Denoising again here.", "此处再次降噪。"),
        ("Results on CIFAR-10 improve.", "CIFAR-10 上的结果有所改善。"),
        # Retained unchanged rows are not translations and must not
        # count for or against adherence.
        ("The diffusion model reference.", "The diffusion model reference."),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence == {
        "terms_evaluated": 3,
        "terms_without_translated_source_rows": 1,
        "source_rows": 8,
        "rendered_rows": 3,
        "row_adherence": round(3 / 8, 4),
        "han_rendering_terms": 2,
        "han_source_rows": 7,
        "han_rendered_rows": 2,
        "han_row_adherence": round(2 / 7, 4),
        "terms_never_rendered": 1,
        "terms_never_rendered_frequent": 1,
        # Named for the quality review: denoising recurs in four rows
        # and its glossary rendering appears in none, while diffusion
        # model (two of three rows) is ordinary variation.
        "low_adherence_term_count": 1,
        "low_adherence_terms": [
            {"src": "denoising", "tgt": "去噪", "source_rows": 4, "rendered_rows": 0}
        ],
    }
    assert _glossary_adherence([], rows) is None


def test_technical_occurrences_and_styled_author_attributions_have_separate_owners():
    from scisvc.glossary import term_evidence
    from scisvc.translation.term_candidates import row_terms

    terms = [{"src": "kernel", "tgt": "核函数"}]
    cited = "(<style id='1'>Kernel</style>, <style id='2'>2018</style>; Stone et al., 2019)"
    assert not row_terms(cited, terms)
    assert row_terms(f"The kernel {cited} is smooth.", terms) == {"kernel": "核函数"}
    assert row_terms("Kernel\n\n(2020)", terms) == {"kernel": "核函数"}
    assert "kernel" in term_evidence("An efficient (kernel) method")
    assert "Kernel" in term_evidence("Kernel (small sample)")
    rows = [
        (f"A kernel {cited}.", f"核函数 {cited}。"),
        ("Kernel (2017) compared them.", "Kernel (2017) 做了比较。"),
        (f"See prior work {cited}.", f"见前人工作 {cited}。"),
        ("Other work (Kernel, 2023).", "其他工作 (Kernel, 2023)。"),
    ]
    report = _glossary_adherence(terms, rows)
    assert (report["source_rows"], report["rendered_rows"]) == (1, 1)
    assert not report["low_adherence_terms"]


def test_grammatical_variants_require_positive_evidence_in_every_row():
    terms = [
        {"src": "significantly", "tgt": "显著地"},
        {"src": "compared", "tgt": "比较"},
        {"src": "substantially", "tgt": "大幅地"},
    ]
    rows = [
        ("Compared with A, B rises significantly.", "与 A 相比，B 显著上升。"),
        ("C is significantly faster compared to D.", "相较于 D，C 显著更快。"),
        ("We compared losses. Both fell significantly.", "我们比较了损失，二者均显著下降。"),
        ("Rates fell substantially.", "比率大幅下降。"),
        ("Loss increased substantially.", "损失大幅增加。"),
        ("This substantially boosts precision.", "这大幅提高了精确度。"),
    ]
    result = _glossary_adherence(terms, rows)
    assert (result["rendered_rows"], result["source_rows"]) == (1, 9)
    assert result["low_adherence_terms"] == []
    for source, target, missing in [
        ("Compared with B, A is faster.", "A 更快。", "compared"),
        ("We compared distributions.", "我们与以往相比有进步。", "compared"),
        ("A rose significantly.", "A 上升。", "significantly"),
        ("Distances declined substantially.", "距离略有缩短。", "substantially"),
    ]:
        review = _glossary_adherence(terms, [*rows, (source, target)])
        assert [entry["src"] for entry in review["low_adherence_terms"]] == [missing]


def test_comparative_construction_does_not_excuse_technical_terms():
    terms = [{"src": "contrastive learning", "tgt": "对比学习"}]
    rows = [(f"We use contrastive learning {n}.", "与基线相比效果较好。") for n in range(3)]
    assert _glossary_adherence(terms, rows)["low_adherence_term_count"] == 1


def test_low_adherence_terms_grade_minority_rendering_only():
    glossary = [
        {"src": "tractable", "tgt": "可解"},
        {"src": "variational bound", "tgt": "变分界"},
        {"src": "rare term", "tgt": "罕见术语"},
        {"src": "AdamW", "tgt": "AdamW"},
    ]
    rows = [
        # tractable: three rows, three renderings, none the glossary
        # one -- the inconsistency the review must name.
        ("The posterior is tractable.", "该后验分布是可处理的。"),
        ("Tractable inference helps.", "可计算的推断有帮助。"),
        ("It remains tractable here.", "此处仍可估计。"),
        # variational bound: half the rows use the rendering; a
        # pronominalised or synonymous other half is not flagged.
        ("The variational bound tightens.", "变分界收紧。"),
        ("The variational bound is loose.", "该界较松。"),
        ("A variational bound follows.", "由此得到变分界。"),
        ("The variational bound holds.", "该下界成立。"),
        # rare term: never rendered, but only two rows -- one
        # pronominalisation explains it, so it stays unflagged.
        ("A rare term appears.", "出现了一个词。"),
        ("The rare term returns.", "该词再次出现。"),
        # Proper names kept in the source language are not the
        # consistency signal that can fail.
        ("AdamW optimizes.", "优化器进行优化。"),
        ("AdamW converges.", "优化器收敛。"),
        ("AdamW restarts.", "优化器重启。"),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence["low_adherence_term_count"] == 1
    assert adherence["low_adherence_terms"] == [
        {"src": "tractable", "tgt": "可解", "source_rows": 3, "rendered_rows": 0}
    ]


def test_glossary_renderings_are_canonical_and_measured_fairly():
    # Parenthetical glosses and slash alternatives are not one
    # rendering; the supported glossary keeps the main form only,
    # while a slash mirroring the source term is one rendering.
    source = "Low-rank adaptation adapts RoBERTa with an encoder/decoder stack."
    terms = _supported_glossary_terms(
        [
            {"src": "Low-rank adaptation", "tgt": "低秩适配（LoRA）"},
            {"src": "encoder/decoder", "tgt": "编码器/解码器"},
        ],
        source,
    )
    assert terms == [
        {"src": "Low-rank adaptation", "tgt": "低秩适配"},
        {"src": "encoder/decoder", "tgt": "编码器/解码器"},
    ]
    # Spacing around Latin fragments and a dropped gloss are
    # typesetting, not inconsistency; a synonym still misses.
    glossary = [
        {"src": "adaptation", "tgt": "低秩适配（LoRA）"},
        {"src": "RoBERTa model", "tgt": "RoBERTa 模型"},
        {"src": "fine-tuning", "tgt": "微调"},
    ]
    rows = [
        ("The adaptation works.", "低秩适配有效。"),
        ("The RoBERTa model wins.", "RoBERTa模型胜出。"),
        ("Fine-tuning helps.", "精细调整有帮助。"),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence["han_rendered_rows"] == 2
    assert adherence["han_source_rows"] == 3
    assert adherence["terms_never_rendered_frequent"] == 0


def test_glossary_rendering_form_rules_reject_unusable_shapes():
    # Renderings whose shape cannot be used at every mention are
    # dropped or canonicalised before injection, deterministically:
    # a lone acronym expanded into Han (the body keeps the acronym,
    # so the entry manufactures the inconsistency adherence then
    # reports), a proper name with a category noun glued on, and a
    # trailing modifier particle. Composite acronym renderings are
    # compositional, not expansions, and survive for model review.
    source = (
        "OCR and AI help; ZS CLIP transfers. The Youtube-BB split and "
        "the pre-trained encoder are evaluated."
    )
    terms = _supported_glossary_terms(
        [
            {"src": "OCR", "tgt": "光学字符识别"},
            {"src": "AI", "tgt": "人工智能"},
            {"src": "ZS CLIP", "tgt": "零样本CLIP"},
            {"src": "Youtube-BB", "tgt": "YouTube-BB 数据集"},
            {"src": "pre-trained", "tgt": "预训练的"},
        ],
        source,
    )
    assert terms == [
        {"src": "ZS CLIP", "tgt": "零样本CLIP"},
        {"src": "Youtube-BB", "tgt": "Youtube-BB"},
        {"src": "pre-trained", "tgt": "预训练"},
    ]


def test_glossary_filter_shares_classification_affiliation_vocabulary():
    # The glossary filter and row routing must agree on what an
    # affiliation is: accented and academy affiliations are retained
    # untranslated by classification, so they must not enter the
    # glossary as terms either. Ordinary terms still pass.
    source = (
        "Researchers at Université de Montréal and the Chinese Academy "
        "of Sciences study attention mechanisms in depth."
    )
    terms = _supported_glossary_terms(
        [
            {"src": "Université de Montréal", "tgt": "蒙特利尔大学"},
            {"src": "Chinese Academy of Sciences", "tgt": "中国科学院"},
            {"src": "attention mechanisms", "tgt": "注意力机制"},
        ],
        source,
    )
    assert terms == [{"src": "attention mechanisms", "tgt": "注意力机制"}]


def test_protected_units_do_not_create_impossible_rendering_targets():
    # Literal units are restored after generation. They cannot also be
    # translated as prose in the same slots.
    candidates = [
        {"src": "ms", "tgt": "毫秒"},
        {"src": "kHz", "tgt": "千赫"},
        {"src": "milliseconds", "tgt": "毫秒"},
        {"src": "median delay", "tgt": "中位延迟"},
    ]
    source = "The median delay was 55 ms. We use milliseconds and sample at 20 kHz."
    assert _supported_glossary_terms(candidates, source) == candidates[2:]


def test_composite_terms_respect_protected_abbreviations():
    source = "The HMC approximate posterior differs from the MAP estimate."
    items = [
        {"src": "HMC approximate posterior", "tgt": "哈密顿蒙特卡洛近似后验"},
        {"src": "HMC approximate posterior", "tgt": "HMC 近似后验"},
        {"src": "MAP estimate", "tgt": "最大后验估计"},
        {"src": "approximate posterior", "tgt": "近似后验"},
    ]
    assert _supported_glossary_terms(items, source) == [items[1], items[3]]


def test_author_introduced_multiword_name_survives_a_font_and_footnote_boundary():
    from scisvc.protection import introduced_name, protect, restore

    title = "Example Toolkit: Evaluating arbitrary data"
    assert not introduced_name(title, "We evaluate the benefits of an example toolkit.")
    name = introduced_name(title, "This work presents Example Toolkit1, a library for research.")
    assert name == "Example Toolkit"
    line = "<style id='1'>This work presents Example</style>{v3}<style id='4'>, a library.</style>"
    protected, tokens = protect(line, name=name, formulas={"{v3}": "Toolkit1"})
    assert "Example" not in protected
    assert restore(protected, tokens) == line
    assert "Example" in protect(line, name=name, formulas={"{v3}": "x"})[0]
    assert "Example Toolkit" in protect(title, name=name)[1].values()


def test_one_mixed_case_abbreviation_is_never_half_transliterated():
    from scisvc.protection import protect, restore
    from scisvc.translation.recovery import restore_model_text

    source = "TreeQA and MapIR compare WordCount features in Core."
    view, slots = protect(source)
    assert list(slots.values()) == ["TreeQA", "MapIR"]
    assert "WordCount features in Core" in view and restore(view, slots) == source
    draft = "TreeQA 和 MapIR 比较了 Core 中的 WordCount 特征。"
    assert restore_model_text(None, draft, view, slots)[0] == draft
    terms = [
        {"src": "TreeQA", "tgt": "树QA"},
        {"src": "TreeQA model", "tgt": "树QA 模型"},
        {"src": "MapIR model", "tgt": "MapIR 模型"},
    ]
    assert _supported_glossary_terms(terms, "The TreeQA model and the MapIR model.") == terms[2:]


def test_project_prefix_needs_literal_evidence_and_preserves_the_title_boundary():
    from scisvc.protection import introduced_name, protect, restore

    title = "grid-tune (adaptive grid tuning) for ranking"
    for text in (
        "Every grid-tune setting is reported.",
        "Links https://grid-tune.org/ and https://host.test/?q=/grid-tune",
        "We use https://host.test/users/grid-tune-v2 and `grid-tune-kit`.",
        "See https://host.test/users/Grid-Tune",
    ):
        assert not introduced_name(title, text)
    for text in (
        "The package `grid-tune` is available.",
        'Install <code class="project">grid-tune</code>.',
        "Code at https://host.test/users/grid-tune.git?ref=3",
    ):
        assert introduced_name(title, text) == "grid-tune"
    body = "Use grid-tune, grid-tune-large and grid-tune.net with a_grid-tune option."
    view, slots = protect(body, name="grid-tune")
    assert view.startswith("Use [[V1]], grid-tune-large and grid-tune.net")
    assert [s for s in slots.values() if "grid-tune" in s] == ["grid-tune"]
    assert restore(view, slots) == body
    for suffix in ("Mining language models", " 3D reconstruction"):
        source = "Rank-4U:" + suffix
        name = introduced_name(source, "See `Rank-4U` for details.")
        view, slots = protect(source, name=name)
        assert slots["[[V1]]"] == name and view.startswith("[[V1]]:")
        assert restore(view, slots) == source


def test_partial_translation_requires_independent_evidence_for_a_method_heading():
    from scisvc.protection import section_model_name

    fragment = (
        "3.2. Example Toolkit\nTable 2. Our Example Toolkit is trained on paired observations."
    )
    assert section_model_name(fragment) == "Example Toolkit"
    assert not section_model_name(fragment.replace("Our", "The"))
    assert not section_model_name("2. Related Work\nOur Related Work is organized as follows.")
    assert not section_model_name(
        fragment + "\n4. Other Toolkit\nOur Other Toolkit outperforms prior versions."
    )


def test_historical_author_references_have_the_same_identity_protection():
    from scisvc.protection import protect, restore

    for value in ("(Laplace, 1774)", "Lovelace (1843)"):
        text = "An example from " + value + " is given below."
        protected, slots = protect(text)
        assert value in slots.values() and restore(protected, slots) == text


def test_distinguish_reference_misses_from_variation_using_whole_aligned_terms():
    glossary = [{"src": "Error analysis", "tgt": "误差分析"}]
    rows = [
        ("3. Error analysis", "3. 错误分析"),
        ("We conduct error analysis.", "我们开展错误分析。"),
        ("A.2. Error analysis", "A.2. 错误分析"),
    ]
    report = _glossary_adherence(glossary, rows)
    assert report["rendered_rows"] == 0 and report["terms_never_rendered"] == 1
    assert report["low_adherence_terms"] == []
    for change in (
        ("A.2. Error analysis", "A.2. 误差剖析"),
        ("An error analysis", "这类分析"),
        ("3. Error analysis", "错误"),
    ):
        report = _glossary_adherence(glossary, [*rows, change])
        assert report["low_adherence_term_count"] == 1


def test_nested_terms_are_checked_where_they_actually_stand_alone():
    from scisvc.glossary import source_phrases
    from scisvc.translation.term_candidates import row_terms

    terms = [
        {"src": "latent state", "tgt": "隐状态"},
        {"src": "latent state model", "tgt": "潜在状态模型"},
    ]
    rows = [
        ("A latent state model.", "一种潜在状态模型。"),
        ("We fit the latent state model.", "我们拟合潜在状态模型。"),
        ("Results for the latent state model.", "潜在状态模型的结果。"),
    ]
    assert row_terms(rows[0][0], terms) == {"latent state model": "潜在状态模型"}
    assert row_terms("The latent state models.", terms) == {"latent state models": "潜在状态模型"}
    combined = ("A latent state model with a latent state.", "具有隐状态的潜在状态模型。")
    assert len(row_terms(combined[0], terms)) == 2
    assert source_phrases("one two three", ["one two", "two three"]) == {
        "one two": "one two",
        "two three": "two three",
    }
    review = _glossary_adherence(terms, [*rows, combined])
    assert review["source_rows"] == review["rendered_rows"] == 5
    assert review["low_adherence_terms"] == []
    mismatch = [(f"Latent state of process {n}.", "另一种状态。") for n in range(3)]
    review = _glossary_adherence(terms, [*rows, *mismatch])
    assert review["low_adherence_terms"][0]["src"] == "latent state"


def test_repeated_plural_phrases_own_their_rows_during_review_too():
    from scisvc.translation.term_candidates import row_terms

    terms = [
        {"src": "state", "tgt": "状态"},
        {"src": "state model", "tgt": "状态模型"},
        {"src": "bag of words", "tgt": "词袋"},
        {"src": "words", "tgt": "词"},
    ]
    rows = [
        ("Compare two state models.", "比较两个状态模型。"),
        ("A state model and two state models.", "一个状态模型与两个状态模型。"),
        ("Other state models use bags of words.", "其他状态模型使用词袋。"),
        ("A standalone state.", "独立状态。"),
    ]
    assert row_terms(rows[2][0], terms) == {"state models": "状态模型", "bags of words": "词袋"}
    report = _glossary_adherence(terms, rows)
    assert report["source_rows"] == report["rendered_rows"] == 5
    assert not report["low_adherence_terms"]
    missing = [(src, dst.replace("状态模型", "模型")) for src, dst in rows]
    report = _glossary_adherence(terms, missing)
    assert [t["src"] for t in report["low_adherence_terms"]] == ["state model"]


def test_bound_parts_of_compounds_do_not_instruct_the_opposite_reading():
    from scisvc.glossary import _supported_glossary_terms
    from scisvc.translation.term_candidates import row_terms

    terms = [{"src": "convex", "tgt": "凸"}]
    for dash in ("-", "‐", "‑"):
        text = f"We solve a non{dash}convex problem."
        assert not _supported_glossary_terms(terms, text)
        assert not row_terms(text, terms)
        assert not _glossary_adherence(terms, [(text, "求解非凸问题。")])["source_rows"]
    assert row_terms("- convex functions", terms) == {"convex": "凸"}
    assert row_terms("Non-convex and convex.", terms) == {"convex": "凸"}


def test_aspect_only_variation_needs_an_independent_source_term_and_exact_shared_core():
    terms = [{"src": "calibrating", "tgt": "校准"}, {"src": "calibrated", "tgt": "经过校准"}]
    rows = [
        ("While calibrating.", "校准期间。"),
        ("Try calibrating.", "试试校准。"),
        ("A calibrated device.", "经过校准的设备。"),
        ("Calibrated data.", "校准后的数据。"),
        ("Each is calibrated.", "分别对其进行校准。"),
    ]
    stats = _glossary_adherence(terms, rows)
    assert stats["rendered_rows"] == 3 and stats["source_rows"] == 5
    assert stats["low_adherence_terms"] == []
    assert _glossary_adherence(terms, rows[1:])["low_adherence_term_count"] == 1
    assert (
        _glossary_adherence([*terms[:1], {"src": "calibrated", "tgt": "尚未校准"}], rows)[
            "low_adherence_term_count"
        ]
        == 1
    )
    assert (
        _glossary_adherence(terms, rows + [("A calibrated sensor.", "纠正后的传感器。")])[
            "low_adherence_term_count"
        ]
        == 1
    )
    # The verb cannot supply the missing participle in the same row.
    mixed = ("Calibrating a calibrated sensor.", "校准传感器。")
    assert _glossary_adherence(terms, [*rows, mixed])["low_adherence_term_count"] == 1


def test_adverbial_rendering_needs_independent_evidence_and_one_core_per_mention():
    terms = [{"src": "global", "tgt": "全局"}, {"src": "globally", "tgt": "全局上"}]
    base = [("Global scale.", "全局尺度。"), ("A global optimum.", "全局最优解。")]
    rows = [
        ("Globally it is stable.", "全局上是稳定的。"),
        ("Optimize globally.", "进行全局优化。"),
        ("It converges globally.", "它全局收敛。"),
        ("A global code is used globally.", "在全局范围内使用全局编码。"),
    ]
    review = _glossary_adherence(terms, base + rows)
    assert (review["rendered_rows"], review["source_rows"]) == (4, 7)
    assert not review["low_adherence_terms"]
    for unsupported in (
        rows,
        [base[0], base[0], *rows],
        [*base, *rows, ("Apply globally.", "在局部应用。")],
        [*base, *rows, ("A global code is used globally.", "使用全局编码。")],
        [*base, *rows, ("Globally sparse and globally stable.", "全局稀疏且稳定。")],
        [*base, *rows, ("A global minimum.", "局部最小值。")],
    ):
        assert _glossary_adherence(terms, unsupported)["low_adherence_term_count"] == 1
    for bad_base in ([], [{"src": "global", "tgt": "整体"}], [{"src": "local", "tgt": "全局"}]):
        review = _glossary_adherence([*bad_base, terms[1]], base + rows)
        assert "globally" in {term["src"] for term in review["low_adherence_terms"]}


def test_a_single_stem_cannot_attest_two_adverbs():
    terms = [{"src": "significantly", "tgt": "显著地"}]
    rows = [
        ("It rises significantly.", "显著上升。"),
        ("It falls significantly.", "显著下降。"),
        ("Significantly faster and significantly larger.", "显著更快且更大。"),
    ]
    assert _glossary_adherence(terms, rows)["low_adherence_term_count"] == 1
