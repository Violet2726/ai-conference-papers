"""Identify prose tokens and runs in rich or mask-protected scientific text."""

import re

from scisvc.protection import protect
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.text_shape import (
    CODE_PATTERN,
    FORMULA_PATTERN,
    MARKER_PATTERN,
    URL_PATTERN,
    glued_prose_spans,
)
from scisvc.vocabulary import FUNCTION_WORDS, RESIDUAL_ENGLISH_WORDS


def titlecase_text(text: str) -> str:
    text = flatten_rich_text(text)
    text = CODE_PATTERN.sub(" ", text)
    text = URL_PATTERN.sub(" ", text)
    text = FORMULA_PATTERN.sub(" ", text)
    text = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", text)
    return MARKER_PATTERN.sub(" ", text)


def prose_words(text: str) -> list[str]:
    text = flatten_rich_text(text)
    protected, _ = protect(text)
    protected = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", protected, flags=re.IGNORECASE)
    protected = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", protected)
    # The marker seed is random; its letters must not enter the
    # word set, or residue detection varies between runs. An
    # empty sentinel keeps marker adjacency semantics stable
    # without creating a word both sides can match on.
    words = []
    for segment in MARKER_PATTERN.split(protected):
        words.extend(word.casefold() for word in re.findall(r"[A-Za-z]+", segment))
        words.append("")
    words.pop()
    ordinary = flatten_rich_text(text)
    ordinary = CODE_PATTERN.sub(" ", ordinary)
    ordinary = URL_PATTERN.sub(" ", ordinary)
    ordinary = FORMULA_PATTERN.sub(" ", ordinary)
    ordinary = re.sub(r"<[^>]*>", " ", ordinary)
    words.extend(
        word
        for word in RESIDUAL_ENGLISH_WORDS
        if re.search(
            rf"(?<![A-Za-z]){re.escape(word)}\s*\d+[A-Za-z]?(?![A-Za-z])",
            ordinary,
            re.IGNORECASE,
        )
    )
    return words


def titlecase_runs(text: str) -> list[tuple[tuple[str, ...], tuple[int, ...]]]:
    text = titlecase_text(text)
    runs: list[tuple[tuple[str, ...], tuple[int, ...]]] = []
    current: list[str] = []
    current_positions: list[int] = []

    def flush() -> None:
        if len(current) >= 2 and any(item not in FUNCTION_WORDS for item in current):
            runs.append((tuple(current), tuple(current_positions)))
        current.clear()
        current_positions.clear()

    previous_end = 0
    for word_index, match in enumerate(re.finditer(r"[A-Za-z]+", text)):
        if current and re.search(r"[,;:!?。，；：]", text[previous_end : match.start()]):
            flush()
        word = match.group()
        if word[0].isupper() and word[1:].islower():
            current.append(word.casefold())
            current_positions.append(word_index)
        else:
            flush()
        previous_end = match.end()
    flush()
    return runs


# A translator can leave a sentence fragment in English while
# title-casing it ("... predicts graph labels accurately"). It is not
# a retained title when every corresponding source word was ordinary
# lowercase prose. Keep this check phrase-based instead of extending
# the short-residue vocabulary with individual content words.
def lowercase_runs(text: str) -> list[tuple[str, ...]]:
    runs: list[tuple[str, ...]] = []
    current: list[str] = []
    previous_end = 0
    for match in re.finditer(r"[A-Za-z]+", text):
        if current and re.search(
            r"[.!?;:,，。；：_=←<>±×÷/^ˆ+*()\[\]{}\-‐‑–—]",
            text[previous_end : match.start()],
        ):
            runs.append(tuple(current))
            current.clear()
        word = match.group()
        if word.islower():
            current.append(word.casefold())
        elif current:
            runs.append(tuple(current))
            current.clear()
        previous_end = match.end()
    if current:
        runs.append(tuple(current))
    return runs


def visible_words(text: str) -> list[str]:
    text = CODE_PATTERN.sub(" ", text)
    text = URL_PATTERN.sub(" ", text)
    text = FORMULA_PATTERN.sub(" ", text)
    text = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", text)
    text = MARKER_PATTERN.sub(" ", text)
    return [word.casefold() for word in re.findall(r"[A-Za-z]+", text)]


# Prose glued onto a value ("to1", "The10,000", "L2-regularized")
# is scanned on the raw text, never through protect(): deciding
# visibility with the same span judgment that hid the word from
# the model made protection and this check blind in exactly the
# same places. Morphology alone (text_shape) proves these words
# are prose, so one surviving in the output, backed by the same
# word in the source, is residue however it was protected. Both
# the flattened text and the tag-joined text are scanned, since
# a style boundary can hide the weld from either reading alone.
def glued_words(text: str, *, strip_glosses: bool = False) -> set[str]:
    variants = {flatten_rich_text(text), re.sub(r"<[^>]*>", "", text)}
    words: set[str] = set()
    for variant in variants:
        variant = CODE_PATTERN.sub(" ", variant)
        variant = URL_PATTERN.sub(" ", variant)
        variant = FORMULA_PATTERN.sub(" ", variant)
        variant = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", variant)
        variant = MARKER_PATTERN.sub(" ", variant)
        if strip_glosses:
            # A parenthetical English gloss directly after Han
            # ("正则化（L2-regularized）") is retained terminology,
            # the same allowance multiword glosses already get.
            variant = re.sub(
                r"(?<=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])\s*[（(][^()（）]*[)）]",
                " ",
                variant,
            )
        words.update(variant[start:end].casefold() for start, end in glued_prose_spans(variant))
    return words
