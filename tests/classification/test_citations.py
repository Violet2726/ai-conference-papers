from scisvc.classification.citations import _is_bibliographic_reference
from scisvc.classification.decision import classify_row


def test_formal_bibliography_entries_stay_verifiable_but_body_citations_translate():
    reference = (
        "Fragoso, T. M., Bertoli, W., and Louzada, F. "
        "Bayesian model averaging: A systematic review "
        "and conceptual classification. International Statistical Review, 86(1): 1–28, 2018."
    )
    reference_with_doi = (
        "Rainforth, T., Foster, A., Ivanova, D. R., and Smith, F. B. "
        "Modern Bayesian Experimental Design. Statistical Science, 39(1):100–114, 2024. "
        "doi: 10.1214/23-STS915."
    )
    reference_column_fragment = (
        "Blundell, C., Cornebise, J., Kavukcuoglu, K., and Wierstra, D. "
        "Weight uncertainty in neural network. In Proceedings of the 32nd International "
        "Conference on Machine Learning"
    )
    reference_column_continuation = (
        "Learning, volume 37 of Proceedings of Machine Learning Research, pp. 1613–1622, "
        "Lille, France, 07–09 Jul 2015. PMLR. Chen, P.-H., Wei, W., Hsieh, C.-J., and Dai, B. "
        "Overcoming catastrophic forgetting by Bayesian generative regularization."
    )
    reference_compound_surname = (
        "Bickford Smith, F., Kirsch, A., Farquhar, S., Gal, Y., Foster, A., and Rainforth, T. "
        "Prediction-oriented Bayesian active learning. In Proceedings of The 26th International "
        "Conference on Artificial Intelligence and Statistics, volume 206 of Proceedings of "
        "Machine Learning Research, pp. 7331–7348. PMLR, 25–27 Apr 2023."
    )
    body = "Fragoso et al. (2018) discuss Bayesian model averaging in our analysis."
    # Author-list + year shape (ACL/NAACL/NeurIPS bibliographies): no
    # surname-initial pattern, hyphen-split surnames, venue acronyms,
    # and technical reports must still be recognized, or every entry
    # reaches the model, stays English, and fails the Han gate, repair,
    # and sentence decomposition in turn.
    author_list = (
        "Yukun Zhu, Ryan Kiros, Rich Zemel, Ruslan Salakhut- dinov, Raquel Urtasun, "
        "Antonio Torralba, and Sanja Fidler. 2015. Aligning books and movies: Towards "
        "story-like visual explanations by watching movies and reading books. In "
        "Proceedings of the IEEE international conference on computer vision, pages 19–27."
    )
    author_list_venue_acronym = (
        "Minjoon Seo, Aniruddha Kembhavi, Ali Farhadi, and Hannaneh Hajishirzi. 2017. "
        "Bidirectional attention flow for machine comprehension. In ICLR."
    )
    author_list_technical_report = (
        "Alec Radford, Karthik Narasimhan, Tim Salimans, and Ilya Sutskever. 2018. "
        "Improving language understanding with unsupervised learning. "
        "Technical report, OpenAI."
    )
    author_list_body = (
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. 2019. "
        "introduced BERT in this paper and we build on their findings throughout "
        "the following sections of our analysis."
    )

    assert _is_bibliographic_reference(author_list)
    assert classify_row(author_list).preserve
    assert not classify_row(author_list).should_translate
    # Author-title-venue-year shape (ICLR bibliography): the year
    # closes the entry, and venue/year may hide behind protection
    # markers. Unrecognized, these entries reached the model while
    # their neighbours were retained, then failed the final
    # unchanged-English check on the kept author names.
    author_title_venue = (
        "Qiang Wang, Bei Li, Tong Xiao, Jingbo Zhu, Changliang Li, Derek F. "
        "Wong, and Lidia S. Chao. Learning deep transformer models for "
        "machine translation. In ACL, 2019."
    )
    author_title_arxiv = (
        "Huiyu Wang, Yukun Zhu, Bradley Green, Hartwig Adam, Alan Yuille, "
        "and Liang-Chieh Chen. Axial-deeplab: Stand-alone axial-attention "
        "for panoptic segmentation. arXiv preprint arXiv:2003.07853, 2020b."
    )
    author_title_marker_venue = (
        "Xiaolong Wang, Ross Girshick, Abhinav Gupta, and Kaiming He. "
        "Non-local neural networks. In , ."
    )
    # The same entry cut mid-surname with the venue and year visible
    # (the pdf_unicode serialization) must agree with the
    # marker-hidden form above: retained, not sent to the model.
    # In the ViT full-paper run only this entry on the bibliography
    # page was translated, over its retained neighbours. A longer
    # lowercase opener is prose, not surname debris, and translates.
    author_title_leading_debris = "ta, and Kaiming He. Non-local neural networks. In CVPR, 2018."
    leading_debris_body = "accuracy, and Kaiming He. Non-local neural networks. In CVPR, 2018."
    assert _is_bibliographic_reference(author_title_leading_debris, "plain text")
    assert classify_row(author_title_leading_debris, "plain text").preserve
    assert not classify_row(author_title_leading_debris, "plain text").should_translate
    assert not _is_bibliographic_reference(leading_debris_body, "plain text")
    assert classify_row(leading_debris_body, "plain text").should_translate
    assert _is_bibliographic_reference(author_title_venue)
    assert classify_row(author_title_venue).preserve
    assert not classify_row(author_title_venue).should_translate
    # Question-mark title plus a full-version tail, and the same
    # entry with extraction-glued author conjunction and names (the
    # flattened pdf_unicode spacing): both representations must be
    # retained, or the model echoes the entry and the language gate
    # fails the whole document (LoRA full-paper run, page 13).
    author_title_question_full_version = (
        "Zeyuan Allen-Zhu and Yuanzhi Li. What Can ResNet Learn "
        "Efficiently, Going Beyond Kernels? In NeurIPS, 2019. "
        "Full version available at http://arxiv.org/abs/1905.10337."
    )
    author_title_question_glued = (
        "ZeyuanAllen-ZhuandYuanzhiLi. WhatCanResNetLearnEfficiently, "
        "GoingBeyondKernels? InNeurIPS, 2019. "
        "Fullversionavailableat http://arxiv.org/abs/1905.10337."
    )
    # Glued conjunction before the last author ("andNandodeFreitas")
    # in an otherwise ordinary title-year entry.
    author_title_year_glued_conjunction = (
        "MishaDenil, BabakShakibi, Laurent Dinh, Marc’Aurelio Ranzato, "
        "andNandodeFreitas. Predicting parameters in deep learning, 2014."
    )
    for entry in (
        author_title_question_full_version,
        author_title_question_glued,
        author_title_year_glued_conjunction,
    ):
        assert _is_bibliographic_reference(entry, "plain text")
        assert classify_row(entry, "plain text").preserve
        assert not classify_row(entry, "plain text").should_translate
    # A question title and full-version mention in body prose after
    # an author mention still translate: the author segment is not
    # exclusively name-shaped.
    question_body = (
        "We thank Smith and Lee. What can models learn? In this "
        "paper, 2024. Full version available at our website."
    )
    assert not _is_bibliographic_reference(question_body, "plain text")
    assert classify_row(question_body, "plain text").should_translate
    # Continuation fragments whose tail is an arXiv identifier, a
    # URL, or page numbers: the entry was split before its author
    # segment, so only the publication tail remains. Unrecognized,
    # the model echoes the fragment and the language gate fails the
    # whole document (LoRA full-paper run, page 13 paragraph 3).
    continuation_fragments = [
        "insic Dimensionality Explains the Effectiveness of Language "
        "Model Fine-Tuning. arXiv:2012.13255 [cs], December 2020. "
        "URL http://arxiv.org/abs/2012.13255.",
        "ms deep learning. arXiv preprint arXiv:2001.04413, 2020a.",
        "mohammadi, and San- jeev Khudanpur. Semi-orthogonal low-rank "
        "matrix factorization for deep neural networks. In "
        "Interspeech, pp.3743–3747,2018.",
        "ks. In 2016 IEEE International Conference on Acoustics, "
        "Speech and Signal Processing (ICASSP), pp. 5005–5009.IEEE,2016.",
    ]
    for fragment in continuation_fragments:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert classify_row(fragment, "plain text").preserve
    # Journal-on venue with volume(issue):pages tail, and a backtick
    # accent fragment inside a surname.
    journal_on_entry = (
        "Jian-Feng Cai, Emmanuel J Cand`es, and Zuowei Shen. A "
        "singular value thresholding algorithm for matrix completion. "
        "SIAM Journal on optimization, 20(4):1956–1982, 2010."
    )
    assert _is_bibliographic_reference(journal_on_entry, "plain text")
    assert classify_row(journal_on_entry, "plain text").preserve
    # A lowercase body continuation that merely cites an arXiv
    # identifier still translates.
    citing_body = (
        "results improve over the baseline. arXiv:2012.13255 is "
        "cited for the dataset split we follow in our experiments here."
    )
    assert not _is_bibliographic_reference(citing_body, "plain text")
    assert classify_row(citing_body, "plain text").should_translate
    assert _is_bibliographic_reference(author_title_arxiv)
    assert _is_bibliographic_reference(author_title_marker_venue)
    # Body prose after an author mention is not a reference entry.
    author_mention_body = (
        "John Smith, Jane Doe, and Richard Roe. We study translation "
        "quality in depth. In this paper we show improvements across "
        "every benchmark we evaluate."
    )
    assert not _is_bibliographic_reference(author_mention_body)
    assert classify_row(author_mention_body).should_translate
    assert _is_bibliographic_reference(author_list_venue_acronym)
    assert _is_bibliographic_reference(author_list_technical_report)
    assert not _is_bibliographic_reference(author_list_body)
    # Inverted bibliography names ("Surname, Given, Surname, Given")
    # split into single-token pairs; unrecognized, their titles were
    # translated while neighbouring entries stayed English. The
    # marker-split surname ("Schl[[V1]]uter") and the marker-hidden
    # volume(issue):pages shell are the same entry shapes.
    inverted = (
        "Srivastava, Nitish, Hinton, Geoffrey, Krizhevsky, Alex, "
        "Sutskever, Ilya, and Salakhutdinov, Ruslan. Dropout: A simple "
        "way to prevent neural networks from overfitting. J. Mach. "
        "Learn. Res., ( ): – , January ."
    )
    inverted_marker_surname = (
        "Wiesler, Simon, Richard, Alexander, Schl[[V19]]uter, "
        "Ralf, and Ney, Hermann. Mean-normalized stochastic gradient "
        "for large-scale deep learning. In International Conference on "
        "Acoustics, Speech, and Signal Processing, pp. – , Florence, "
        "Italy, May ."
    )
    inverted_title_stump = (
        "Duchi, John, Hazan, Elad, and Singer, Yoram. Adaptive "
        "subgradient methods for online learning and stochastic"
    )
    assert _is_bibliographic_reference(inverted)
    assert _is_bibliographic_reference(inverted_marker_surname)
    assert _is_bibliographic_reference(inverted_title_stump)
    # An issue range ("13(5-6):69-117") is the same volume(issue):
    # pages apparatus in both serializations: marker-hidden it
    # leaves the "( - ): –" skeleton, in pdf_unicode the numbers
    # stay. Either form unrecognized sends the entry to the model,
    # which translates the title while neighbours stay English
    # (BatchNorm full-paper run).
    issue_range = (
        "Hyvärinen, A. and Oja, E. Independent component analysis: "
        "Algorithms and applications. Neural Netw., 13(5-6):69–117, "
        "May 2000."
    )
    issue_range_skeleton = (
        "Hyvarinen, A. and Oja, E. Independent component analysis: "
        "Algorithms and applications. Neural Netw., ( - ): – , May ."
    )
    assert _is_bibliographic_reference(issue_range, "plain text")
    assert classify_row(issue_range, "plain text").preserve
    assert _is_bibliographic_reference(issue_range_skeleton, "plain text")
    assert classify_row(issue_range_skeleton, "plain text").preserve
    # A bare ratio after a heading-shaped segment is body prose,
    # not volume:pages apparatus.
    ratio_body = (
        "Practical Benefits and Limitations. The most significant "
        "benefit comes from the reduction in memory and storage "
        "usage. For a large Transformer trained with Adam, we "
        "reduce that usage by up to 12:30 in practice."
    )
    assert not _is_bibliographic_reference(ratio_body, "plain text")
    assert classify_row(ratio_body, "plain text").should_translate
    # The same entry split before its author segment leaves only
    # the hidden volume:pages skeleton as a continuation fragment;
    # body prose carrying the skeleton shape still translates.
    volume_pages_fragment = "optimization. J. Mach. Learn. Res., : – ,July . - ."
    assert _is_bibliographic_reference(volume_pages_fragment, "plain text")
    assert classify_row(volume_pages_fragment, "plain text").preserve
    skeleton_body = (
        "We sweep the ratio, : – , and report the best setting for "
        "each model in the table that follows here."
    )
    assert not _is_bibliographic_reference(skeleton_body, "plain text")
    assert classify_row(skeleton_body, "plain text").should_translate
    # An odd single-word concept list is not an inverted author
    # list, and a complete body sentence after paired names (no
    # publication apparatus, proper ending) stays translatable.
    concept_list_body = (
        "Precision, Recall, and Accuracy. We report all three metrics "
        "for every model in the comparison that follows here."
    )
    paired_names_body = (
        "Smith, John, Doe, Jane. Translation quality improves across "
        "every benchmark we evaluate in this study."
    )
    assert not _is_bibliographic_reference(concept_list_body)
    assert classify_row(concept_list_body).should_translate
    assert not _is_bibliographic_reference(paired_names_body)
    assert classify_row(paired_names_body).should_translate
    assert _is_bibliographic_reference(reference)
    assert _is_bibliographic_reference(reference_with_doi)
    assert _is_bibliographic_reference(reference_column_fragment)
    assert _is_bibliographic_reference(reference_column_continuation)
    assert _is_bibliographic_reference(reference_compound_surname)
    assert classify_row(reference_column_continuation).preserve
    assert not classify_row(reference_column_continuation).should_translate
    assert classify_row(reference).preserve
    assert not _is_bibliographic_reference(body)
    assert classify_row(body).should_translate


def test_author_shaped_fragments_require_structural_provenance():
    # Without document-level bibliography provenance, author-shaped rows
    # are ambiguous with title-cased concept lists and must be translated.
    # Exact whole-line bibliography evidence is handled by the adapter.
    fragments = [
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K",
        "eet Singh, Julian Michael, Felix Hill, Ome",
        "Elad Ben Zaken, Shauli Ravfogel, and Yoav Goldbe",
        "asimhan, Tim Salimans, and Ilya Sutskeve",
    ]
    for fragment in fragments:
        assert not _is_bibliographic_reference(fragment, "plain text")
        assert not classify_row(fragment, "plain text").preserve
        assert classify_row(fragment, "plain text").should_translate
    # A comma list of single-word concepts is not an author list, a
    # lowercase prose word after the names makes the row body text,
    # and a title-labelled heading still translates.
    assert not _is_bibliographic_reference("Precision, Recall, and Accuracy", "plain text")
    body = "Jacob Devlin, Ming-Wei Chang, and Kenton Lee introduced BERT in this work"
    assert not _is_bibliographic_reference(body, "plain text")
    assert classify_row(body, "plain text").should_translate
    heading = "Input Embeddings, Output Embeddings, and Attention Layers"
    assert not _is_bibliographic_reference(heading, "title")
    assert classify_row(heading, "title").should_translate

    # Authors. Title, YEAR. entries (plain natbib) match neither the
    # author-year nor the author-title-venue shape. Unrecognized,
    # the model translates the title and may complete the entry from
    # memory with an identifier the source never contained.
    title_year = (
        "Levy, and Samuel R. Bowman. Superglue: A stickier benchmark for "
        "general-purpose language understanding systems, 2019."
    )
    title_year_marker_hidden = (
        "Levy, and Samuel R. Bowman. Superglue: A stickier benchmark for "
        "general-purpose language understanding systems, ."
    )
    short_title_year = (
        "Jimmy Lei Ba, Jamie Ryan Kiros, and Geoffrey E. Hinton. Layer normalization, 2016."
    )
    for entry in (title_year, title_year_marker_hidden, short_title_year):
        assert _is_bibliographic_reference(entry, "plain text")
        assert classify_row(entry, "plain text").preserve
        assert not classify_row(entry, "plain text").should_translate
    # Body prose after an author mention stays translatable even
    # when it ends in a comma-year.
    mention = "John Smith, Jane Doe, and Richard Roe. We study translation quality in depth, 2019."
    assert not _is_bibliographic_reference(mention, "plain text")
    assert classify_row(mention, "plain text").should_translate

    # Authors. Title. <publication tail> entries continue past the
    # venue with pages, a DOI, a URL, or an arXiv identifier, so the
    # venue-anchored shape misses them; the model then translates
    # the title and can write a protected identifier literally
    # beside its marker, failing the identifier gate.
    publication_tails = [
        "Greg Yang and Edward J. Hu. Feature Learning in Infinite-Width "
        "Neural Networks. arXiv:2011.14522 [cond-mat] May 2021. "
        "URL http://arxiv.org/abs/2011.14522. arXiv: 2011.14522.",
        "Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, "
        "Llion Jones, Aidan N Gomez, Łukasz Kaiser, and Illia "
        "Polosukhin. Attention is all you need. In Proceedings of the "
        "31st International Conference on Neural Information "
        "Processing Systems, pp. 6000-6010, 2017.",
        "Victor Zhong, Caiming Xiong, and Richard Socher. Seq2sql: "
        "Generating structured queries from natural language using "
        "reinforcement learning. CoRR, abs/1709.00103, 2017.",
    ]
    for entry in publication_tails:
        assert _is_bibliographic_reference(entry, "plain text")
        assert classify_row(entry, "plain text").preserve
        assert not classify_row(entry, "plain text").should_translate
    # Body prose after an author mention has no publication
    # apparatus in its tail and stays translatable.
    # A long collaboration's author segment exceeds the old length
    # cap (22 authors, 331 characters) while remaining exclusively
    # name-shaped; the entry must still be retained whole instead
    # of partially translated.
    long_authors = (
        "Thomas Wolf, Lysandre Debut, Victor Sanh, Julien Chaumond, "
        "Clement Delangue, Anthony Moi, Pierric Cistac, Tim Rault, "
        "Remi Louf, Morgan Funtowicz, Joe Davison, Sam Shleifer, "
        "Patrick von Platen, Clara Ma, Yacine Jernite, Julien Plu, "
        "Canwen Xu, Teven Le Scao, Sylvain Gugger, Mariama Drame, "
        "Quentin Lhoest, and Alexander M. Rush. Transformers: "
        "State-of-the-art natural language processing. In Proceedings "
        "of the 2020 Conference on Empirical Methods in Natural "
        "Language Processing: System Demonstrations, pp. 38-45, "
        "Online, October 2020. Association for Computational "
        "Linguistics. URL https://www.aclweb.org/anthology/"
        "2020.emnlp-demos.6."
    )
    assert _is_bibliographic_reference(long_authors, "plain text")
    assert classify_row(long_authors, "plain text").preserve
    assert not classify_row(long_authors, "plain text").should_translate
    for body_tail in (
        "John Smith, Jane Doe, and Richard Roe. Translation quality "
        "improves steadily. In this paper we evaluate every benchmark.",
        "John Smith, Jane Doe, and Richard Roe. Translation quality "
        "improves steadily. In Section 3 we describe the procedure.",
    ):
        assert not _is_bibliographic_reference(body_tail, "plain text")
        assert classify_row(body_tail, "plain text").should_translate
