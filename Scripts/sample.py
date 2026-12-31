"""Deterministic additional coverage from the pinned SDK's published details."""
import random
import re


def sampled_queries(store):
    rng = random.Random(910483)
    rows = []

    def add(**fields):
        if fields not in rows:
            rows.append(fields)

    order = ["title", "oldest", "relevance"]
    offset = 0
    for i, edition in enumerate(store.manifest["editions"]):
        record = store.record(offset + rng.randrange(edition["records"]), full=True)
        if record["evidence"]["source"] != edition["key"]:
            raise ValueError("edition boundaries changed")
        offset += edition["records"]
        words = re.findall(r"\w[\w+-]{2,}", record["title"])
        add(q=record["id"])
        add(q=record["title"])
        add(q=record.get("doi") or record.get("url") or record["id"])
        add(q=record.get("pdf_url") or record["id"])
        if record.get("authors"):
            add(author=rng.choice(record["authors"]), sort="year")
        if len(words) > 2:
            phrase = " ".join(words[:3])
            add(q=phrase, years=[edition["year"]], venues=[edition["venue"]])
            add(q=f'title:"{phrase}"', include_inactive=True)
            add(q=f"-survey {words[-1]} OR {words[0]}", sort=rng.choice(order))
            add(q=" ".join(words[:8]), explore=True, expand=bool(i % 2))
        add(editions=[edition["key"]], presentations=[record.get("presentation") or "__unknown__"],
            topics=[record.get("topic") or "__unknown__"], tracks=[record.get("track") or "__unknown__"])

    for trial in range(82):
        record = store.record(rng.randrange(store.size), full=True)
        source = record["title"] + " " + (record["abstract"] or "")
        words = re.findall(r"\w[\w+-]{3,}", source)
        if not words:
            continue
        a, b = rng.choice(words), rng.choice(words)
        variants = [f'abstract:"{a} {b}"', a[:4] + "*", f"title:{a} OR abstract:{b}", f"{a} -{b}", f"{a} {b}"]
        add(q=rng.choice(variants), expand=bool(trial % 2), sort=rng.choice(["relevance", "title", "year", "oldest"]))

    for author in ["Yoshua Bengio", "Léon Bottou", "Yann LeCun", "Jürgen Schmidhuber", "Wiebe Van der Hoek",
                   "Li Fei-Fei", "Geoffrey Hinton", "O’Neil", "O'Neil", "J. Wang", "Wang J", "Müller", "张伟", "Jiawei Han"]:
        add(author=author)
    for text in [
        "title:LLM abstract:RAG", "large language models for writing code", "topic:vision OR title:3D",
        "C++", "self-supervised", "β-VAE", "AI for science", "RAG", "MoE", "LoRA", "GAN", "CLIP", "🤖", "C#", "K-means",
        "ImageNet", "NLP", "few shot learning", "Q-Learning", "CoT", "software agents", "graph", "symbolic",
        '"three dimensions"', "transformer?", "强化学习", "T5", "café", "r.a.g.", "a*", "title:ret*", "vision-language models",
        "How to improve retrieval quality?", "What are the risks of data leakage in deep learning?",
    ]:
        for explore in (True, False):
            add(q=text, explore=explore, expand=True)
    return rows
