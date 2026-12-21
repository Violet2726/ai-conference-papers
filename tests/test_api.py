import asyncio
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import httpx
import psutil
import pydantic
import pymupdf
import pytest
from conftest import TOKEN_ONE, TOKEN_TWO
from fastapi.testclient import TestClient
from scripts.test_support import LocalOpenAIModel

from scisvc import catalog as catalog_module
from scisvc import output_inspection
from scisvc import providers as providers_module
from scisvc import translation_quality as translation_quality_module
from scisvc.app import _task_response, create_app
from scisvc.catalog import PaperCatalog
from scisvc.cli import _engine_smoke
from scisvc.config import Settings
from scisvc.database import Database
from scisvc.errors import ServiceError
from scisvc.jobs import (
    TaskManager,
    _asset_warmup_environment,
    _normalize_no_proxy,
    _provider_worker_payload,
)
from scisvc.models import (
    PaperSource,
    ProviderInput,
    TranslationRequest,
    UploadSource,
    Usage,
    quality_review_from_metrics,
)
from scisvc.output_inspection import _unchanged_english_run
from scisvc.paragraph_validation import validate_paragraph
from scisvc.providers import CompletionUsage, ModelGateway, RequestBudget, check_provider
from scisvc.security import validate_download_url, validate_provider_url
from scisvc.translation_quality import (
    _untranslated_english_fragments,
    _validate_preserved_numbers,
    _validate_translation_field,
)


def _pdf_bytes() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "A real PDF file for upload-contract verification.")
    data = document.tobytes()
    document.close()
    return data


def _upload(http, token, content, key=None):
    return http.post(
        "/v1/uploads",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/pdf",
            "X-Filename": "paper.pdf",
            "X-Upload-Idempotency-Key": key or str(uuid4()),
        },
        content=content,
    )


def test_integrity_only_validation_rejects_deleted_balanced_rich_tags():
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "Proceedings of the <style>conference</style> in 2025.",
            "Proceedings of the conference in 2025.",
            layout_label="venue",
            required=False,
            integrity_only=True,
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_numbered_identifier_check_reports_the_changed_identifier():
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            "Use ResNet20 for this benchmark.", "使用 ResNet21 进行此基准测试。"
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_identifiers": {"ResNet20": 1},
        "unexpected_identifiers": {"ResNet21": 1},
    }


def test_month_name_localized_as_number_is_not_an_invented_value():
    _validate_preserved_numbers(
        "Top Leaderboard Systems (Dec 10th, 2018)",
        "排行榜领先系统（2018年12月10日）",
    )
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "Top Leaderboard Systems (Dec 10th, 2018)",
            "排行榜领先系统（2018年12月12日）",
        )


def test_numbered_identifier_check_ignores_style_split_before_suffix_digit():
    source = "The β-ELBO3 objective uses a reduced regularizer."
    translated = "β-ELBO<style id='3'>3</style>目标采用了较弱的正则项。"
    _validate_preserved_numbers(source, translated)

    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(source, "β-ELBO<style id='3'>4</style>目标采用了较弱的正则项。")
    assert error.value.details["missing_identifiers"] == {"ELBO3": 1}
    assert error.value.details["unexpected_identifiers"] == {"ELBO4": 1}


def test_style_split_decimal_point_counts_as_the_whole_value():
    # Real ViT abstract: the decimal point is its own style run, and
    # tracking validation compares tag-free source text with tagged
    # output; both sides must count 88.55%, not 88 and 55%.
    source = "The best model reaches the accuracy of 88.55% on ImageNet."
    translated = "最佳模型在 ImageNet 上的准确率达到 88<style id='1'>.</style>55%。"
    _validate_preserved_numbers(source, translated)
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source, "最佳模型在 ImageNet 上的准确率达到 88<style id='1'>.</style>56%。"
        )
    assert error.value.details["missing_numeric_tokens"] == {"88.55%": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"88.56%": 1}


def test_leading_footnote_number_can_separate_from_source_word():
    source = "3Analogously to the β-VAE (Higgins et al., 2016)."
    translated = (
        "3<style id='2'>类似于</style>β<style id='5'>-VAE (</style>"
        "<style id='7'>Higgins et al.</style><style id='9'>, </style>"
        "<style id='11'>2016</style><style id='13'>).</style>"
    )
    _validate_preserved_numbers(source, translated)

    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            "3Analogously to β-VAE.", "4<style id='2'>类似于</style>β-VAE。"
        )
    assert error.value.details["unexpected_numeric_tokens"] == {"4": 1}


def test_title_and_abstract_repairs_fit_after_marker_recovery(monkeypatch):
    calls = []
    title_source = "Token-Level Methods for Robust Reasoning"
    abstract_source = (
        "First work studies models. Second work tests methods. Third work reports 95% gains."
    )

    class StubGateway:
        def __init__(self, provider, budget, base_url):
            self.budget = budget
            self.base_url = base_url

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def complete(self, messages, request_kind, json_mode=False):
            calls.append((request_kind, messages))
            ticket = self.budget.begin(messages, request_kind)
            if request_kind == "title_abstract":
                result = json.dumps(
                    {
                        "title": "稳健推理的方法",
                        "abstract": "目前摘要仅译出第一句，其余两句内容被遗漏。95%",
                    },
                    ensure_ascii=False,
                )
            elif request_kind == "marker_repair":
                payload = json.loads(messages[1]["content"])
                marker = re.search(r"⟪SVC[^⟫]+⟫", payload["source"]["abstract"]).group()
                result = json.dumps(
                    {
                        "title": payload["candidate"]["title"],
                        "abstract": "目前摘要仅译出第一句，其余两句内容被遗漏。" + marker,
                    },
                    ensure_ascii=False,
                )
            else:
                assert request_kind == "title_abstract_repair"
                payload = json.loads(messages[1]["content"])
                if payload["details"].get("missing_title_qualifiers"):
                    result = "用于稳健推理的词元级方法"
                else:
                    assert payload["details"] == {
                        "source_sentences": 3,
                        "translated_sentences": 1,
                    }
                    marker = re.search(r"⟪SVC[^⟫]+⟫", payload["source"]).group()
                    result = (
                        "第一项研究考察模型。第二项研究测试方法。第三项研究报告了 "
                        + marker
                        + " 的提升。"
                    )
            self.budget.complete(ticket, CompletionUsage(1, 1))
            return result, None

    monkeypatch.setattr(providers_module, "ModelGateway", StubGateway)
    provider = ProviderInput(
        base_url="https://models.example/v1",
        api_key="unit-test-key",
        model="unit-test-model",
    )
    title, abstract, usage = providers_module.translate_title_abstract(
        provider, provider.base_url, title_source, abstract_source
    )

    assert title == "用于稳健推理的词元级方法"
    assert abstract == "第一项研究考察模型。第二项研究测试方法。第三项研究报告了 95% 的提升。"
    assert [kind for kind, _ in calls] == [
        "title_abstract",
        "marker_repair",
        "title_abstract_repair",
        "title_abstract_repair",
    ]
    assert usage.model_requests == 4


def test_quality_review_names_every_reason_with_source_pages():
    review = quality_review_from_metrics(
        {
            "quality_flags": [
                "possible_untranslated_pages",
                "alignment_unverified",
                "upstream_fallback_used",
            ],
            "possible_untranslated_pages": [2],
            "alignment_unverified_pages": [1, 2],
            "identifier_fidelity_pages": [2],
            "pdf_unsearchable_pages": [2],
            "pdf_rule_collision_pages": [2],
            "page_mapping": [
                {"output_page": 1, "source_page": 19},
                {"output_page": 2, "source_page": 20},
            ],
        }
    )
    assert review.level == "review"
    assert [(r.code, r.source_pages, r.output_pages) for r in review.reasons] == [
        ("possible_untranslated", [20], [2]),
        ("alignment_unverified", [19, 20], [1, 2]),
        ("identifier_fidelity", [20], [2]),
        ("pdf_text_not_fully_searchable", [20], [2]),
        ("pdf_rule_collision", [20], [2]),
        ("upstream_fallback_used", [], []),
    ]


def _alignment_record(page, **overrides):
    record = {
        "pdf_output": "monolingual",
        "output_page": page,
        "source_page": page,
        "unverified_source_block_indices": [3],
        "unverified_output_block_indices": [],
        "candidate_scan_truncated": False,
        "unverified_source_characters": 15,
        "source_page_characters": 4000,
        "unverified_source_char_share": 0.0038,
        "largest_unverified_source_block_words": 2,
        "unverified_output_characters": 0,
        "output_page_characters": 2000,
        "unverified_output_char_share": 0.0,
    }
    record.update(overrides)
    return record


def test_alignment_review_grades_by_magnitude_not_page_presence():
    # A heading fragment (0.4% of the page) stays a metrics diagnostic;
    # it must not turn the task into "needs review".
    small = quality_review_from_metrics(
        {
            "alignment_unverified_pages": [1],
            "final_pdf_alignment_unverified": [_alignment_record(1)],
        }
    )
    assert small.level == "ok"
    assert small.reasons == []

    # Material magnitude keeps the page and carries the magnitude into
    # the contract; the same page recorded for both outputs counts once.
    large_record = _alignment_record(
        4,
        unverified_source_block_indices=list(range(10)),
        unverified_output_block_indices=list(range(24)),
        unverified_source_characters=2000,
        source_page_characters=3573,
        unverified_source_char_share=0.5598,
        largest_unverified_source_block_words=102,
        unverified_output_characters=1036,
        unverified_output_char_share=0.6163,
    )
    review = quality_review_from_metrics(
        {
            "alignment_unverified_pages": [1, 4],
            "final_pdf_alignment_unverified": [
                _alignment_record(1),
                large_record,
                {**large_record, "pdf_output": "bilingual"},
            ],
        }
    )
    assert review.level == "review"
    (reason,) = review.reasons
    assert reason.code == "alignment_unverified"
    assert reason.output_pages == [4]
    assert reason.unverified_block_count == 34
    assert reason.unverified_source_char_share == 0.5598


def test_alignment_review_fails_closed_on_large_block_and_unknown_magnitude():
    # One body-paragraph block flags its page however dense the page is.
    paragraph = quality_review_from_metrics(
        {
            "alignment_unverified_pages": [5],
            "final_pdf_alignment_unverified": [
                _alignment_record(
                    5,
                    unverified_source_characters=366,
                    source_page_characters=20000,
                    unverified_source_char_share=0.0183,
                    largest_unverified_source_block_words=52,
                )
            ],
        }
    )
    assert paragraph.reasons[0].output_pages == [5]

    # A large unmapped output side flags even with no source blocks.
    output_side = quality_review_from_metrics(
        {
            "alignment_unverified_pages": [12],
            "final_pdf_alignment_unverified": [
                _alignment_record(
                    12,
                    unverified_source_block_indices=[],
                    unverified_output_block_indices=[4, 5],
                    unverified_source_characters=0,
                    unverified_source_char_share=0.0,
                    largest_unverified_source_block_words=0,
                    unverified_output_characters=900,
                    unverified_output_char_share=0.45,
                )
            ],
        }
    )
    assert output_side.reasons[0].output_pages == [12]
    assert output_side.reasons[0].unverified_block_count == 2

    # Truncated candidate scan and pre-magnitude metrics keep flagging,
    # with magnitude reported as unknown rather than small.
    for records in (
        [_alignment_record(2, candidate_scan_truncated=True)],
        [{"output_page": 2, "unverified_source_block_indices": [1]}],
        [],
    ):
        review = quality_review_from_metrics(
            {"alignment_unverified_pages": [2], "final_pdf_alignment_unverified": records}
        )
        assert review.level == "review"
        assert review.reasons[0].output_pages == [2]
    legacy = quality_review_from_metrics({"alignment_unverified_pages": [2]})
    assert legacy.reasons[0].unverified_block_count is None
    assert legacy.reasons[0].unverified_source_char_share is None


def test_quality_review_ok_and_retained_only():
    assert quality_review_from_metrics({}).level == "ok"
    retained = quality_review_from_metrics({"quality_flags": ["no_translatable_content"]})
    assert retained.level == "retained_only"
    assert [r.code for r in retained.reasons] == ["no_translatable_content"]


def test_quality_review_names_low_adherence_terminology():
    # Adherence was measured into metrics and then ignored; a term
    # rendered a different way in most of its rows now asks for a
    # look, naming the term and its counts. It is a review prompt
    # only -- the task still succeeded and no page is blamed, since
    # the row corpus carries no page attribution.
    review = quality_review_from_metrics(
        {
            "glossary_adherence": {
                "han_row_adherence": 0.7947,
                "low_adherence_term_count": 2,
                "low_adherence_terms": [
                    {
                        "src": "tractable",
                        "tgt": "可解",
                        "source_rows": 3,
                        "rendered_rows": 0,
                    },
                    {
                        "src": "denoising",
                        "tgt": "去噪",
                        "source_rows": 5,
                        "rendered_rows": 2,
                    },
                ],
            }
        }
    )
    assert review.level == "review"
    (reason,) = review.reasons
    assert reason.code == "terminology_inconsistent"
    assert reason.terminology_term_count == 2
    assert [(t.src, t.tgt, t.source_rows, t.rendered_rows) for t in reason.terminology_terms] == [
        ("tractable", "可解", 3, 0),
        ("denoising", "去噪", 5, 2),
    ]
    assert reason.source_pages == [] and reason.output_pages == []
    # Aggregate adherence alone, metrics recorded before low-adherence
    # terms existed, and an empty list never flag a paper.
    for metrics in (
        {"glossary_adherence": {"han_row_adherence": 0.5}},
        {"glossary_adherence": {"low_adherence_term_count": 0, "low_adherence_terms": []}},
        {"glossary_adherence": None},
    ):
        assert quality_review_from_metrics(metrics).level == "ok"


def test_quality_review_is_null_until_the_task_succeeds():
    row = {
        "id": str(uuid4()),
        "status": "failed",
        "error_code": "TRANSLATION_COVERAGE_FAILED",
        "error_message": "not translated completely",
        "metrics": {"quality_flags": []},
        "created_at": "2026-12-20T00:00:00Z",
        "updated_at": "2026-12-20T00:00:00Z",
        "expires_at": "2026-12-27T00:00:00Z",
        "source_sha256": "0" * 64,
        "source_pages": 27,
        "source_type": "upload",
        "source_ref": "paper.pdf",
        "provider_model": "model",
        "provider_host": "api.example.com",
        "target_language": "zh-CN",
        "outputs": ["monolingual"],
    }
    # A failed task has no output to judge; level "ok" would be a lie.
    assert _task_response(row).quality_review is None
    assert _task_response({**row, "status": "running"}).quality_review is None
    succeeded = _task_response({**row, "status": "succeeded", "artifacts": {}})
    assert succeeded.quality_review is not None
    assert succeeded.quality_review.level == "ok"


def test_final_pdf_check_caches_windows_for_one_output_block_mapped_to_many_sources(monkeypatch):
    source_blocks = [
        "The model predicts graph labels accurately across every benchmark dataset.",
        "The method improves retrieval quality across each difficult evaluation dataset.",
    ]
    merged_output = "这段文字准确描述了第一个模型的预测结果。该方法也提升了检索质量。"
    original_english_words = output_inspection._english_words
    output_scans = []

    def count_output_scans(block, *, retained=False):
        if block == merged_output and not retained:
            output_scans.append(block)
        return original_english_words(block, retained=retained)

    monkeypatch.setattr(output_inspection, "_english_words", count_output_scans)

    assert _unchanged_english_run(source_blocks, [merged_output]) == (0, "", -1, -1)
    assert output_scans == [merged_output]


def test_final_pdf_check_detects_an_unanchored_short_residue_in_either_order():
    long_source = (
        "We optimize the model parameters using stochastic gradient descent across "
        "diverse training datasets."
    )
    short_source = "The result is good."
    short_residue = "\u7ed3\u679c is good\u3002"
    translated_long_source = (
        "\u6211\u4eec\u4f7f\u7528\u968f\u673a\u68af"
        "\u5ea6\u4e0b\u964d\u4f18\u5316\u6a21\u578b\u53c2\u6570\u3002"
    )

    assert output_inspection._english_words(short_source, retained=True) != (
        output_inspection._english_words(short_residue, retained=True)
    )
    assert not any(
        re.match(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+", block)
        for block in (long_source, short_source, short_residue, translated_long_source)
    )
    assert not any(
        output_inspection._english_words(source, retained=True)
        == output_inspection._english_words(output, retained=True)
        for source in (long_source, short_source)
        for output in (short_residue, translated_long_source)
    )

    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [long_source, short_source],
        [translated_long_source, short_residue],
    )
    assert (count, excerpt, source_index) == (2, "is good", 1)
    count, excerpt, source_index, _word_offset = _unchanged_english_run(
        [long_source, short_source],
        [short_residue, translated_long_source],
    )
    assert (count, excerpt, source_index) == (2, "is good", 1)


def test_final_pdf_check_indexes_many_retained_titles_once_for_a_merged_block(monkeypatch):
    body = "The new model is effective."
    title = "The New York Times"
    source_blocks = [body, *([title] * 24)]
    merged_output = "该模型有效。" + " ".join([title] * 24)
    original_title_matches = output_inspection._retained_title_matches
    match_scans = []

    def count_title_match_scans(text, title_patterns):
        match_scans.append(text)
        return original_title_matches(text, title_patterns)

    monkeypatch.setattr(output_inspection, "_retained_title_matches", count_title_match_scans)

    assert _unchanged_english_run(source_blocks, [merged_output]) == (0, "", -1, -1)
    assert match_scans == [merged_output]


def test_task_source_copy_recovers_if_task_directory_disappears(monkeypatch, tmp_path):
    source = tmp_path / "upload.pdf"
    destination = tmp_path / "tasks" / "job-id" / "source.pdf"
    source.write_bytes(b"publisher PDF")
    original_copyfile = shutil.copyfile
    attempts = 0

    def lose_destination_once(source_path, destination_path):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            destination.parent.rmdir()
            raise FileNotFoundError(2, "No such file or directory", str(destination_path))
        return original_copyfile(source_path, destination_path)

    monkeypatch.setattr("scisvc.jobs.shutil.copyfile", lose_destination_once)

    TaskManager._copy_file(source, destination)

    assert attempts == 2
    assert destination.read_bytes() == b"publisher PDF"
    assert source.read_bytes() == b"publisher PDF"


def test_provider_secret_is_write_only_and_hidden_from_repr():
    secret = "provider-secret-do-not-print"
    provider = ProviderInput(
        base_url="https://api.example.test/v1",
        api_key=secret,
        model="translator-model",
    )
    assert secret not in repr(provider)
    assert provider.api_key.get_secret_value() == secret
    assert provider.model_dump(mode="json")["api_key"] == "**********"


@pytest.mark.asyncio
async def test_private_model_urls_can_be_disabled(settings):
    url = await validate_provider_url("http://127.0.0.1:11434/v1", settings)
    assert url == "http://127.0.0.1:11434/v1"
    restricted = settings.model_copy(update={"allow_private_provider_urls": False})
    with pytest.raises(ServiceError) as error:
        await validate_provider_url("https://127.0.0.1/v1", restricted)
    assert error.value.code == "PROVIDER_URL_NOT_ALLOWED"


def test_openreview_query_urls_are_allowed_but_nonstandard_ports_are_not():
    url = "https://openreview.net/pdf?id=paper-id&download=1"
    assert validate_download_url(url, ["openreview.net"]) == url
    with pytest.raises(ServiceError) as error:
        validate_download_url("https://openreview.net:8443/pdf?id=paper-id", ["openreview.net"])
    assert error.value.code == "PAPER_SOURCE_UNAVAILABLE"
    with pytest.raises(ServiceError):
        validate_download_url(
            "https://openreview.net.attacker.test/pdf?id=paper-id", ["openreview.net"]
        )
    with pytest.raises(ServiceError):
        validate_download_url("https://cdn.openreview.net/pdf?id=paper-id", ["openreview.net"])


def test_main_openreview_ids_with_leading_hyphen_or_underscore_are_valid():
    for paper_id in (
        "iclr-2023--CoNloheTs",
        "iclr-2023-_i0-12XqVJZ",
        "cvpr-2023-Dave_TimeBalance_Temporally-Invariant_and_Temporally-Distinctive_Video_Representations_for_Semi-Supervised_Action_Recognition_CVPR_2023_paper",
    ):
        value = PaperSource.model_validate(
            {
                "type": "paper",
                "paper_id": paper_id,
                "snapshot_ref": "a" * 40,
                "manifest_sha256": "b" * 64,
            }
        )
        assert value.paper_id == paper_id


def test_paper_catalog_reuses_hash_verified_snapshot_shards(tmp_path):
    ids = ("iclr-2023--CoNloheTs", "iclr-2023-_i0-12XqVJZ")
    shard = "".join(
        json.dumps(
            {
                "id": paper_id,
                "title": "Snapshot paper",
                "pdf_url": f"https://openreview.net/pdf?id={paper_id}",
                "url": f"https://openreview.net/forum?id={paper_id}",
            }
        )
        + "\n"
        for paper_id in ids
    ).encode()
    shard_digest = hashlib.sha256(shard).hexdigest()
    manifest = json.dumps(
        {"files": [{"path": "papers/iclr/2023.jsonl", "sha256": shard_digest}]}
    ).encode()
    manifest_digest = hashlib.sha256(manifest).hexdigest()
    counts = {"manifest": 0, "shard": 0}

    def respond(request):
        if request.url.path.endswith("manifest.json"):
            counts["manifest"] += 1
            return httpx.Response(200, content=manifest)
        if request.url.path.endswith("papers/iclr/2023.jsonl"):
            counts["shard"] += 1
            return httpx.Response(200, content=shard)
        return httpx.Response(404)

    settings = Settings(
        data_dir=tmp_path,
        paper_snapshot_ref="a" * 40,
        paper_manifest_sha256=manifest_digest,
    )
    catalog = PaperCatalog(settings, httpx.MockTransport(respond))

    async def resolve_both():
        first = await catalog.resolve(ids[0])
        second = await catalog.resolve(ids[1])
        return first, second

    first, second = asyncio.run(resolve_both())
    assert first["paper_id"] == ids[0]
    assert second["paper_id"] == ids[1]
    assert counts == {"manifest": 1, "shard": 1}


def test_paper_catalog_bounds_the_cached_id_index(monkeypatch):
    monkeypatch.setattr(catalog_module, "MAX_SHARD_INDEX_ENTRIES", 1)
    raw = (
        json.dumps({"id": "icml-2025-first"}) + "\n" + json.dumps({"id": "icml-2025-second"})
    ).encode()
    with pytest.raises(ServiceError) as error:
        PaperCatalog._shard_offsets(raw)
    assert error.value.code == "PAPER_SNAPSHOT_INVALID"


def test_provider_request_budgets_record_unknown_and_partial_usage():
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="local-model",
        model="lab-model",
        max_model_requests=2,
        max_prompt_tokens=4000,
        max_completion_tokens=512,
        max_output_tokens_per_request=128,
    )
    budget = RequestBudget(provider)
    first = budget.begin([{"role": "user", "content": "Translate this sentence."}])
    budget.complete(first, CompletionUsage(11, 7))
    second = budget.begin([{"role": "user", "content": "A request that may time out."}])
    budget.unresolved(second, error_code="PROVIDER_TIMEOUT")
    assert sum(row.get("timeouts", 0) for row in budget.request_profile().values()) == 1
    usage = budget.usage()
    assert usage.status == "partial"
    assert usage.model_requests == 2
    assert usage.unreported_requests == 1
    assert usage.prompt_tokens == 11
    assert usage.completion_tokens == 7
    with pytest.raises(ServiceError) as error:
        budget.begin([{"role": "user", "content": "This must not be sent."}])
    assert error.value.code == "MODEL_BUDGET_EXCEEDED"


def test_hyphen_split_identifier_matches_faithful_rendering():
    # PDF line breaks split identifiers in the source ("Kinet- ics700");
    # the faithful "Kinet-ics700" is the same identifier, not an invention.
    _validate_preserved_numbers(
        "On Kinet- ics700, CLIP wins by 14.5%.",
        "在 Kinet-ics700 上，CLIP 以 14.5% 胜出。",
    )
    # Same split before a digit: "baseline ResNet- 50 model".
    _validate_preserved_numbers(
        "manual tuning on the baseline ResNet- 50 model for 1 epoch.",
        "在基准 ResNet-50 模型上训练 1 个 epoch 时手动调优。",
    )
    # A line-start multiplier is a value, not a footnote marker.
    _validate_preserved_numbers("4X efficiency gain", "4X 效率增益")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("On Kinetics700.", "在 Kinetics701 上。")


def test_declared_reasoning_effort_is_task_adaptive_for_any_model_name():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="any-reasoning-model",
        supports_reasoning_effort=True,
        max_output_tokens_per_request=256,
        max_completion_tokens=512,
    )
    gateway = ModelGateway(provider)
    try:
        for request_kind in (
            "title_abstract",
            "title_fragment",
            "glossary",
            "paragraph_batch",
            "paragraph_fallback",
            "paragraph_repair",
            "paragraph_sentence_repair",
        ):
            gateway.complete(
                [{"role": "user", "content": "Translate the academic content."}],
                request_kind=request_kind,
            )
        gateway.complete(
            [{"role": "user", "content": "Restore the supplied markers."}],
            request_kind="marker_repair",
        )
        gateway.complete(
            [{"role": "user", "content": "Check the connection."}],
            request_kind="provider_check",
        )
        assert [request["reasoning_effort"] for request in model.requests] == [
            "medium",
            "low",
            "low",
            "medium",
            "medium",
            "medium",
            "medium",
            "low",
            "none",
        ]
    finally:
        gateway.close()
        model.close()


def test_finished_worker_releases_its_shared_provider_concurrency_slot(tmp_path):
    provider = ProviderInput(
        base_url="https://api.example.test/v1",
        api_key="same-lab-account-key",
        model="lab-model",
        timeout_seconds=5,
        max_requests_per_minute=6000,
        max_parallel_requests=1,
    )
    database_path = tmp_path / "service.sqlite3"
    first_budget = RequestBudget(
        provider,
        rate_limit_database=str(database_path),
        rate_limit_owner="cancelled-worker",
    )
    first = ModelGateway(provider, first_budget)
    try:
        reservation, _wait = first._gate.acquire(0)
        assert reservation.id

        database = Database(database_path)
        database.initialize()
        database.finish_abandoned_model_requests("cancelled-worker")

        second_budget = RequestBudget(
            provider,
            rate_limit_database=str(database_path),
            rate_limit_owner="next-worker",
        )
        second = ModelGateway(provider, second_budget)
        try:
            next_reservation, wait_seconds = second._gate.acquire(0)
            assert next_reservation.id
            assert wait_seconds < 0.25
            second._gate.cancel(next_reservation)
        finally:
            second.close()
    finally:
        first.close()


def test_provider_parallel_limit_accepts_sixteen_and_rejects_seventeen():
    provider = ProviderInput(
        base_url="https://api.openai.com/v1",
        api_key="parallel-test-key",
        model="gpt-6-luna",
        max_parallel_requests=16,
    )
    assert provider.max_parallel_requests == 16
    with pytest.raises(pydantic.ValidationError):
        ProviderInput(
            base_url=provider.base_url,
            api_key="parallel-test-key",
            model=provider.model,
            max_parallel_requests=17,
        )


def test_model_gateway_refuses_an_individually_oversized_tpm_reservation():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_tokens_per_minute=128,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    gateway = ModelGateway(provider)
    try:
        with pytest.raises(ServiceError) as error:
            gateway.complete([{"role": "user", "content": "A request."}], request_kind="test")
        assert error.value.code == "MODEL_BUDGET_EXCEEDED"
        assert not model.requests
        assert gateway.budget.usage().model_requests == 0
    finally:
        gateway.close()
        model.close()


def test_title_abstract_validation_allows_source_acronyms_and_method_names():
    _validate_translation_field(
        "SERAL improves PVR and uses the Actor-Critic method.",
        "SERAL 可提升 PVR，并采用 Actor-Critic 方法。",
        "abstract",
    )
    # Number is not identity: writing the singular of a source plural
    # retained the term (a real abstract's "大语言模型（LLM）" against a
    # source spelling only "LLMs" cost a repair round, and the repair
    # could fail the field), while a genuinely invented word is
    # still rejected.
    _validate_translation_field(
        "Multi-agent LLMs outperform single models across categories.",
        "多智能体大语言模型（LLM）在各 category 上优于单个 model。",
        "abstract",
    )
    # A retained benchmark name inside Chinese prose is the same word
    # as in the source, however identifier masking would treat the
    # two contexts.
    _validate_translation_field(
        "We introduce HIDDENBENCH, a 65-task benchmark for collective reasoning.",
        "我们提出 HIDDENBENCH，这是一个用于集体推理的 65 任务基准。",
        "abstract",
    )
    with pytest.raises(ServiceError) as error:
        _validate_translation_field(
            "The formulation of gravitational laws shaped later thought.",
            "引力定律的 formulization 影响了后续思想。",
            "abstract",
        )
    assert error.value.details["unexpected_english_tokens"] == ["formulization"]


def test_parse_only_engine_smoke_skips_translation_coverage_check(tmp_path):
    # Long unchanged English prose: parse-only reconstructs the
    # source without translating, so the final untranslated-English
    # check must not fail it (a one-sentence fixture stayed under
    # the 10-word window and masked this on real papers).
    document = pymupdf.open()
    page = document.new_page()
    page.insert_textbox(
        (72, 72, 540, 720),
        "We study uncertainty in image classification and demonstrate that "
        "the proposed method improves calibration quality across every "
        "benchmark considered in this work. The results include detailed "
        "ablations of the training objective and the inference procedure, "
        "together with a discussion of the limitations that remain open "
        "for future research on robust and reliable prediction systems.",
        fontsize=11,
    )
    source = tmp_path / "english-only.pdf"
    source.write_bytes(document.tobytes())
    document.close()
    output_dir = tmp_path / "parse-only"
    result = asyncio.run(
        _engine_smoke(source, output_dir, 10 * 1024 * 1024, 120, 200 * 1024 * 1024)
    )
    assert result == 0
    assert list((output_dir / "output").glob("*.pdf"))


def test_capabilities_are_public_and_auth_is_required_for_private_operations(settings, clients):
    app = create_app(settings)
    schema = app.openapi()
    upload_parameters = schema["paths"]["/v1/uploads"]["post"]["parameters"]
    assert any(
        parameter.get("name") == "X-Upload-Idempotency-Key" and parameter.get("required")
        for parameter in upload_parameters
    )
    assert (
        schema["paths"]["/v1/uploads"]["post"]["responses"]["422"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/ErrorBody"
    )
    with TestClient(app) as http:
        capabilities = http.get("/v1/capabilities")
        assert capabilities.status_code == 200
        assert capabilities.json()["translations"]["full_pdf"] is True
        assert capabilities.json()["translations"]["reasoning_effort_declaration"] is True
        assert capabilities.json()["limits"]["max_parallel_model_requests"] == 16
        assert (
            "Text inside figures may remain untranslated; figure captions "
            "are translated. Image-only table cells may remain untranslated."
            in capabilities.json()["limitations"]
        )
        assert (
            "Natural-language pseudocode may remain in English to preserve its layout."
            in capabilities.json()["limitations"]
        )
        assert http.get("/v1/translations/00000000-0000-0000-0000-000000000000").status_code == 401
        assert (
            http.get(
                "/v1/translations/00000000-0000-0000-0000-000000000000",
                headers={"Authorization": f"Bearer {TOKEN_TWO}"},
            ).status_code
            == 404
        )


def test_invalid_model_configuration_does_not_echo_the_api_key(settings, clients):
    app = create_app(settings)
    secret = "TOP-SECRET-INPUT-MUST-NOT-APPEAR"
    with TestClient(app) as http:
        response = http.post(
            "/v1/providers/check",
            headers={"Authorization": f"Bearer {TOKEN_ONE}"},
            json={"provider": {"api_key": secret}},
        )
    assert response.status_code == 422
    assert secret not in response.text
    assert response.json()["error"]["code"] == "INVALID_REQUEST"


def test_failed_text_translation_returns_known_model_usage(settings, clients, monkeypatch):
    usage = Usage(
        prompt_tokens=120,
        completion_tokens=30,
        total_tokens=150,
        status="complete",
        model_requests=1,
        unreported_requests=0,
        estimated_cost_usd=0.000027,
        cost_estimate_source="caller_supplied_rates",
    )

    def fail_translation(*_args, **_kwargs):
        raise ServiceError("MODEL_OUTPUT_INCOMPLETE", "The title was incomplete.", 422, usage)

    monkeypatch.setattr("scisvc.app.translate_title_abstract", fail_translation)
    app = create_app(settings)
    with TestClient(app) as http:
        response = http.post(
            "/v1/translations/text",
            headers={"Authorization": f"Bearer {TOKEN_ONE}"},
            json={
                "provider": {
                    "base_url": "http://127.0.0.1:1/v1",
                    "api_key": "temporary-provider-key",
                    "model": "gpt-6-luna",
                    "input_usd_per_million_tokens": 0.1,
                    "output_usd_per_million_tokens": 0.5,
                },
                "title": "A scientific title",
                "abstract": "A short scientific abstract.",
                "rights_confirmed": True,
            },
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "MODEL_OUTPUT_INCOMPLETE"
    assert response.json()["usage"] == usage.model_dump(mode="json")


def test_upload_stream_checks_pdf_header_and_owner_scope(settings, clients):
    settings.max_pending_uploads_per_client = 1
    app = create_app(settings)
    headers = {
        "Authorization": f"Bearer {TOKEN_ONE}",
        "Content-Type": "application/pdf",
        "X-Filename": "../../private-paper.pdf",
        "X-Upload-Idempotency-Key": str(uuid4()),
    }
    with TestClient(app) as http:
        bad = http.post("/v1/uploads", headers=headers, content=b"not a PDF file")
        assert bad.status_code == 422
        response = http.post("/v1/uploads", headers=headers, content=_pdf_bytes())
        assert response.status_code == 200
        assert response.json()["file_name"] == "private-paper.pdf"
        upload_id = response.json()["upload_id"]
        record = clients.get_upload("researcher-one", upload_id)
        assert record is not None
        assert record["file_name"] == "private-paper.pdf"
        assert clients.get_upload("researcher-two", upload_id) is None
        # An upload not yet submitted is pending work: never evicted, so a
        # full quota still rejects explicitly.
        blocked = http.post(
            "/v1/uploads",
            headers={**headers, "X-Upload-Idempotency-Key": str(uuid4())},
            content=_pdf_bytes(),
        )
        assert blocked.status_code == 429
        # Once a task has used it, the retained upload is a reuse cache: a
        # full quota evicts it instead of rejecting every later paper.
        clients.mark_upload_used("researcher-one", upload_id)
        replacement = http.post(
            "/v1/uploads",
            headers={**headers, "X-Upload-Idempotency-Key": str(uuid4())},
            content=_pdf_bytes(),
        )
        assert replacement.status_code == 200, replacement.text
        assert clients.get_upload("researcher-one", upload_id) is None
        replacement_id = replacement.json()["upload_id"]
        assert clients.get_upload("researcher-one", replacement_id) is not None
        deleted = http.delete(
            f"/v1/uploads/{replacement_id}", headers={"Authorization": f"Bearer {TOKEN_ONE}"}
        )
        assert deleted.status_code == 204
        assert clients.get_upload("researcher-one", replacement_id) is None


def test_upload_quota_evicts_oldest_first_and_by_bytes(settings, clients):
    pdf = _pdf_bytes()
    settings.max_pending_uploads_per_client = 2
    settings.max_pending_upload_bytes_per_client = len(pdf)
    app = create_app(settings)
    headers = {
        "Authorization": f"Bearer {TOKEN_ONE}",
        "Content-Type": "application/pdf",
        "X-Filename": "paper.pdf",
    }
    with TestClient(app) as http:
        ids = []
        for _ in range(3):
            response = http.post(
                "/v1/uploads",
                headers={**headers, "X-Upload-Idempotency-Key": str(uuid4())},
                content=pdf,
            )
            assert response.status_code == 200, response.text
            ids.append(response.json()["upload_id"])
            clients.mark_upload_used("researcher-one", ids[-1])
        # Byte quota holds one PDF: each new upload evicted its predecessor,
        # so only the newest retained upload remains reusable.
        assert clients.get_upload("researcher-one", ids[0]) is None
        assert clients.get_upload("researcher-one", ids[1]) is None
        assert clients.get_upload("researcher-one", ids[2]) is not None
        assert clients.upload_usage("researcher-one") == (1, len(pdf))


def test_upload_retry_reuses_the_same_pdf_without_duplicate_storage(settings, clients):
    app = create_app(settings)
    upload_key = str(uuid4())
    headers = {
        "Authorization": f"Bearer {TOKEN_ONE}",
        "Content-Type": "application/pdf",
        "X-Upload-Idempotency-Key": upload_key,
        "X-Filename": "research-source.pdf",
    }
    pdf = _pdf_bytes()
    with TestClient(app) as http:
        first = http.post("/v1/uploads", headers=headers, content=pdf)
        repeated = http.post("/v1/uploads", headers=headers, content=pdf)

        assert first.status_code == 200, first.text
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["upload_id"] == first.json()["upload_id"]
        assert clients.upload_usage("researcher-one")[0] == 1

        different = pymupdf.open()
        different.new_page().insert_text((72, 72), "A different PDF body.")
        different_bytes = different.tobytes()
        different.close()
        conflict = http.post("/v1/uploads", headers=headers, content=different_bytes)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "UPLOAD_IDEMPOTENCY_MISMATCH"
        assert clients.upload_usage("researcher-one")[0] == 1


def test_upload_eviction_is_lru_and_sized_to_the_incoming_file(settings, clients):
    pdf = _pdf_bytes()
    small = b"%PDF-1.4\n%%EOF\n"
    settings.max_pending_uploads_per_client = 2
    settings.max_pending_upload_bytes_per_client = 2 * len(pdf) + len(small)
    app = create_app(settings)
    with TestClient(app) as http:
        first = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        second = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        # Both retained uploads are used; the first was reused most recently,
        # so it is not the eviction victim despite being created first.
        with clients.connect() as conn:
            conn.execute(
                "UPDATE uploads SET used_at=? WHERE id=?",
                ("2026-01-01T00:00:00+00:00", second),
            )
            conn.execute(
                "UPDATE uploads SET used_at=? WHERE id=?",
                ("2026-01-02T00:00:00+00:00", first),
            )
        # A small incoming file fits the byte quota beside both retained
        # uploads; only the count quota forces one eviction, of the LRU one.
        third = _upload(http, TOKEN_ONE, small)
        assert third.status_code == 200, third.text
        assert clients.get_upload("researcher-one", first) is not None
        assert clients.get_upload("researcher-one", second) is None
        assert clients.get_upload("researcher-one", third.json()["upload_id"]) is not None


def test_global_upload_quota_evicts_used_cache_not_first_uploads(settings, clients):
    pdf = _pdf_bytes()
    small = b"%PDF-1.4\n%%EOF\n"
    settings.max_pending_upload_bytes_total = len(pdf)
    app = create_app(settings)
    with TestClient(app) as http:
        cached = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        clients.mark_upload_used("researcher-one", cached)
        # Another client's first upload reclaims the used cache instead of
        # being rejected by the global quota.
        incoming = _upload(http, TOKEN_TWO, small)
        assert incoming.status_code == 200, incoming.text
        assert clients.get_upload("researcher-one", cached) is None
        assert clients.get_upload("researcher-two", incoming.json()["upload_id"]) is not None


def test_request_fingerprint_covers_every_provider_field():
    def request(api_key="fixture-key", **provider_overrides):
        return TranslationRequest(
            source=UploadSource(type="upload", upload_id=uuid4()),
            provider=ProviderInput(
                base_url="https://model.example.test/v1",
                api_key=api_key,
                model="fixture-model",
                **provider_overrides,
            ),
            idempotency_key=uuid4(),
            rights_confirmed=True,
        )

    base = TaskManager._request_hash(request(), "upload:x")
    # The reasoning-effort declaration changes model behavior and cost;
    # reusing an idempotency key with it flipped is a different request.
    assert TaskManager._request_hash(request(supports_reasoning_effort=True), "upload:x") != base
    # The API key itself is not part of the identity: rotating it on a
    # retry of the same request stays the same request.
    assert TaskManager._request_hash(request(api_key="rotated-key"), "upload:x") == base


def test_worker_provider_payload_round_trips_every_field():
    # The full-PDF worker rebuilds ProviderInput from this payload; a
    # field dropped here silently reverts to its default in the worker
    # (supports_reasoning_effort did, so declared reasoning effort
    # never reached full-text translation). Non-default values for
    # every field make any future omission fail this test.
    provider = ProviderInput(
        base_url="https://model.example.test/v1/",
        api_key="fixture-key",
        model="fixture-model",
        timeout_seconds=42,
        input_usd_per_million_tokens=1.5,
        output_usd_per_million_tokens=2.5,
        max_model_requests=123,
        max_requests_per_minute=45,
        max_tokens_per_minute=67890,
        max_parallel_requests=3,
        max_prompt_tokens=111111,
        max_completion_tokens=22222,
        max_output_tokens_per_request=3333,
        max_cost_usd=4.5,
        supports_reasoning_effort=True,
    )
    payload = _provider_worker_payload(provider)
    rebuilt = ProviderInput.model_validate(payload)
    assert rebuilt.supports_reasoning_effort is True
    assert rebuilt.api_key.get_secret_value() == "fixture-key"
    expected = provider.model_dump(mode="json", exclude={"api_key"})
    expected["base_url"] = "https://model.example.test/v1"
    assert rebuilt.model_dump(mode="json", exclude={"api_key"}) == expected


def test_failed_upload_never_evicts_retained_cache(settings, clients):
    pdf = _pdf_bytes()
    settings.max_pending_uploads_per_client = 1
    app = create_app(settings)
    with TestClient(app) as http:
        cached = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        clients.mark_upload_used("researcher-one", cached)
        # An invalid replacement is received and rejected before any
        # eviction: the retained cache survives the failed upload.
        invalid = _upload(http, TOKEN_ONE, b"not a PDF file")
        assert invalid.status_code == 422, invalid.text
        assert clients.get_upload("researcher-one", cached) is not None
        # A valid replacement still evicts it and takes its place.
        replacement = _upload(http, TOKEN_ONE, pdf)
        assert replacement.status_code == 200, replacement.text
        assert clients.get_upload("researcher-one", cached) is None


def test_insufficient_eviction_candidates_evict_nothing(settings, clients):
    pdf = _pdf_bytes()
    settings.max_pending_uploads_per_client = 2
    settings.max_pending_upload_bytes_per_client = 2 * len(pdf)
    app = create_app(settings)
    with TestClient(app) as http:
        used = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        pending = _upload(http, TOKEN_ONE, pdf).json()["upload_id"]
        clients.mark_upload_used("researcher-one", used)
        # The byte quota now holds a single PDF. Evicting the one used
        # upload still cannot make room beside the pending one, so the
        # upload is rejected with the retained cache intact instead of
        # partially evicting and then rejecting anyway.
        settings.max_pending_upload_bytes_per_client = len(pdf)
        blocked = _upload(http, TOKEN_ONE, pdf)
        assert blocked.status_code == 429, blocked.text
        assert clients.get_upload("researcher-one", used) is not None
        assert clients.get_upload("researcher-one", pending) is not None


def test_deleted_upload_key_stays_bound_to_its_bytes(settings, clients):
    pdf = _pdf_bytes()
    key = str(uuid4())
    app = create_app(settings)
    with TestClient(app) as http:
        upload_id = _upload(http, TOKEN_ONE, pdf, key).json()["upload_id"]
        deleted = http.delete(
            f"/v1/uploads/{upload_id}", headers={"Authorization": f"Bearer {TOKEN_ONE}"}
        )
        assert deleted.status_code == 204
        # The same key with different bytes must not silently revive the
        # upload_id pointing at another paper.
        conflict = _upload(http, TOKEN_ONE, b"%PDF-1.4\n%%EOF\n", key)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "UPLOAD_IDEMPOTENCY_MISMATCH"
        # The same bytes revive it under the same id.
        revived = _upload(http, TOKEN_ONE, pdf, key)
        assert revived.status_code == 200, revived.text
        assert revived.json()["upload_id"] == upload_id


def test_expired_upload_submission_reports_expired_not_missing(settings, clients):
    app = create_app(settings)
    with TestClient(app) as http:
        upload_id = _upload(http, TOKEN_ONE, _pdf_bytes()).json()["upload_id"]
        with clients.connect() as conn:
            conn.execute(
                "UPDATE uploads SET expires_at=? WHERE id=?",
                ("2020-01-01T00:00:00+00:00", upload_id),
            )
        response = http.post(
            "/v1/translations",
            headers={"Authorization": f"Bearer {TOKEN_ONE}"},
            json={
                "source": {"type": "upload", "upload_id": upload_id},
                "provider": {
                    "base_url": "https://api.openai.com/v1",
                    "api_key": "test-provider-key",
                    "model": "test-model",
                },
                "idempotency_key": str(uuid4()),
                "outputs": ["monolingual"],
                "rights_confirmed": True,
            },
        )
        assert response.status_code == 410, response.text
        assert response.json()["error"]["code"] == "UPLOAD_EXPIRED"


def test_sqlite_job_lifecycle_is_owner_scoped_and_persists_no_provider_key(settings, clients):
    now = datetime.now(UTC)
    job_id = "2a59f23b-e8e6-4dcc-bb90-b39f2a4e937e"
    row = clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "idempotency-hash",
            "request_hash": "request-hash",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "private-upload-id",
            "source_sha256": "a" * 64,
            "source_pages": None,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual", "monolingual"],
        }
    )
    assert row["status"] == "queued"
    assert clients.get_job("researcher-two", job_id) is None
    clients.set_running(job_id)
    clients.set_progress(job_id, "Translate paragraphs", 47, 8)
    clients.set_succeeded(
        job_id,
        {"prompt_tokens": 80, "completion_tokens": 40, "total_tokens": 120},
        {"processing_seconds": 5.2, "peak_memory_bytes": 1000000},
        {"bilingual": "output/paper.dual.pdf"},
        8,
        (now + timedelta(hours=24)).isoformat(),
    )
    finished = clients.get_job("researcher-one", job_id)
    assert finished["status"] == "succeeded"
    assert finished["progress_percent"] == 100
    assert finished["source_pages"] == 8
    assert finished["metrics"]["peak_memory_bytes"] == 1000000
    raw_database = clients.path.read_bytes()
    assert b"provider-secret" not in raw_database


def test_task_history_cursor_pages_every_task_once(settings, clients):
    base = datetime(2026, 12, 14, tzinfo=UTC)
    # Three jobs share one timestamp: the (created_at, id) keyset must
    # page through the tie group without repeats or skips, and another
    # client's jobs never enter the walk.
    stamps = [base, base, base, base - timedelta(hours=1), base - timedelta(hours=2)]
    ids = []
    for index, stamp in enumerate(stamps):
        job_id = str(uuid4())
        ids.append(job_id)
        clients.insert_job(
            {
                "id": job_id,
                "client_id": "researcher-one",
                "idempotency_hash": f"history-{index}",
                "request_hash": "request-hash",
                "created_at": stamp.isoformat(),
                "updated_at": stamp.isoformat(),
                "expires_at": (stamp + timedelta(hours=24)).isoformat(),
                "source_type": "upload",
                "source_ref": "private-upload-id",
                "source_sha256": "a" * 64,
                "source_pages": None,
                "source_info": {"type": "upload", "label": "Uploaded PDF"},
                "provider_model": "model-id",
                "provider_host": "api.example.test",
                "target_language": "zh-CN",
                "start_page": None,
                "end_page": None,
                "outputs": ["monolingual"],
            }
        )
    clients.insert_job(
        {
            "id": str(uuid4()),
            "client_id": "researcher-two",
            "idempotency_hash": "history-other",
            "request_hash": "request-hash",
            "created_at": base.isoformat(),
            "updated_at": base.isoformat(),
            "expires_at": (base + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "private-upload-id",
            "source_sha256": "a" * 64,
            "source_pages": None,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["monolingual"],
        }
    )
    expected = [
        job_id
        for _, job_id in sorted(
            zip(stamps, ids, strict=True),
            key=lambda pair: (pair[0].isoformat(), pair[1]),
            reverse=True,
        )
    ]
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {TOKEN_ONE}"}
    with TestClient(app) as http:
        capabilities = http.get("/v1/capabilities").json()
        assert capabilities["translations"]["task_history_cursor"] is True
        walked: list[str] = []
        params: dict[str, object] = {"limit": 2}
        while True:
            page = http.get("/v1/translations", headers=headers, params=params)
            assert page.status_code == 200, page.text
            items = page.json()
            if not items:
                break
            walked.extend(item["id"] for item in items)
            params = {
                "limit": 2,
                "before_created_at": items[-1]["created_at"],
                "before_id": items[-1]["id"],
            }
        assert walked == expected
        # A half cursor is a contract error, not a silent first page.
        half = http.get(
            "/v1/translations",
            headers=headers,
            params={"before_created_at": base.isoformat()},
        )
        assert half.status_code == 422
        assert half.json()["error"]["code"] == "INVALID_CURSOR"
        # Out-of-range limits are rejected instead of silently clamped.
        for bad_limit in (0, 51):
            rejected = http.get("/v1/translations", headers=headers, params={"limit": bad_limit})
            assert rejected.status_code == 422


def test_worker_environment_does_not_inherit_provider_or_cloud_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-the-document-worker")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "must-not-reach-the-document-worker")
    environment = TaskManager.worker_environment()
    assert "OPENAI_API_KEY" not in environment
    assert "AWS_SECRET_ACCESS_KEY" not in environment
    assert environment["PYTHONUTF8"] == "1"
    from pathlib import Path

    # Workers must resolve the same home (and BabelDOC asset cache) as
    # the service process that warmed the assets.
    assert environment["HOME"] == str(Path.home())
    assert (Path(environment["PYTHONPATH"]) / "scisvc").is_dir()


def test_queued_task_can_be_cancelled_and_its_private_files_removed(settings, clients):
    now = datetime.now(UTC)
    job_id = "3b1744a2-3215-4a97-8a8f-9533da91ef54"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "cancel-idempotency",
            "request_hash": "cancel-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "upload-private",
            "source_sha256": "b" * 64,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    task_dir = settings.task_root / job_id
    task_dir.mkdir(parents=True)
    (task_dir / "source.pdf").write_bytes(b"private source")
    manager = TaskManager(settings, clients)
    manager.pending.append(job_id)
    cancelled = asyncio.run(manager.cancel("researcher-one", job_id))
    assert cancelled["status"] == "cancelled"
    assert job_id not in manager.pending
    assert not task_dir.exists()


def test_missing_artifact_kind_keeps_surviving_output(settings, clients):
    now = datetime.now(UTC)

    def succeeded_job(job_id, artifacts, files):
        clients.insert_job(
            {
                "id": job_id,
                "client_id": "researcher-one",
                "idempotency_hash": f"idempotency-{job_id}",
                "request_hash": f"request-{job_id}",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "source_type": "upload",
                "source_ref": "upload-private",
                "source_sha256": "d" * 64,
                "source_info": {"type": "upload", "label": "Uploaded PDF"},
                "provider_model": "model-id",
                "provider_host": "api.example.test",
                "target_language": "zh-CN",
                "start_page": None,
                "end_page": None,
                "outputs": ["bilingual", "monolingual"],
            }
        )
        clients.set_running(job_id)
        clients.set_succeeded(job_id, {}, {}, artifacts, 8, (now + timedelta(hours=24)).isoformat())
        task_dir = settings.task_root / job_id
        for relative in files:
            path = task_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"%PDF-1.4 surviving")
        return task_dir

    manager = TaskManager(settings, clients)
    for root in (settings.task_root, settings.upload_root, settings.intake_root):
        root.mkdir(parents=True, exist_ok=True)

    # One output file lost: cleanup must keep the task succeeded and the
    # surviving PDF downloadable instead of expiring the whole task.
    partial_id = "4c2a1b3d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
    partial_dir = succeeded_job(
        partial_id,
        {"bilingual": "output/paper.dual.pdf", "monolingual": "output/paper.zh.pdf"},
        ["output/paper.dual.pdf"],
    )
    asyncio.run(manager.cleanup_once())
    row = clients.get_job("researcher-one", partial_id)
    assert row["status"] == "succeeded"
    assert row["artifacts"] == {"bilingual": "output/paper.dual.pdf"}
    assert (partial_dir / "output/paper.dual.pdf").is_file()
    _, path = asyncio.run(manager.acquire_artifact("researcher-one", partial_id, "bilingual"))
    assert path.is_file()
    asyncio.run(manager.release_artifact(partial_id))
    with pytest.raises(ServiceError) as missing:
        asyncio.run(manager.acquire_artifact("researcher-one", partial_id, "monolingual"))
    assert missing.value.code == "ARTIFACT_NOT_READY"

    # Downloading the missing kind first prunes only that kind.
    download_id = "5d3b2c4e-6f7a-4b8c-9d0e-1f2a3b4c5d6e"
    download_dir = succeeded_job(
        download_id,
        {"bilingual": "output/paper.dual.pdf", "monolingual": "output/paper.zh.pdf"},
        ["output/paper.zh.pdf"],
    )
    with pytest.raises(ServiceError) as gone:
        asyncio.run(manager.acquire_artifact("researcher-one", download_id, "bilingual"))
    assert gone.value.code == "ARTIFACT_EXPIRED"
    row = clients.get_job("researcher-one", download_id)
    assert row["status"] == "succeeded"
    assert row["artifacts"] == {"monolingual": "output/paper.zh.pdf"}
    assert (download_dir / "output/paper.zh.pdf").is_file()

    # No surviving output: the task expires and its directory is removed.
    empty_id = "6e4c3d5f-7a8b-4c9d-0e1f-2a3b4c5d6e7f"
    empty_dir = succeeded_job(
        empty_id,
        {"bilingual": "output/paper.dual.pdf", "monolingual": "output/paper.zh.pdf"},
        [],
    )
    (empty_dir / "output").mkdir(parents=True, exist_ok=True)
    asyncio.run(manager.cleanup_once())
    row = clients.get_job("researcher-one", empty_id)
    assert row["status"] == "expired"
    assert row["error_code"] == "ARTIFACT_MISSING"
    assert not empty_dir.exists()


@pytest.mark.asyncio
async def test_task_directory_removal_respects_active_downloads_and_delete(settings, clients):
    now = datetime.now(UTC)

    def succeeded_job(job_id, expires):
        clients.insert_job(
            {
                "id": job_id,
                "client_id": "researcher-one",
                "idempotency_hash": f"idempotency-{job_id}",
                "request_hash": f"request-{job_id}",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "expires_at": expires.isoformat(),
                "source_type": "upload",
                "source_ref": "upload-private",
                "source_sha256": "e" * 64,
                "source_info": {"type": "upload", "label": "Uploaded PDF"},
                "provider_model": "model-id",
                "provider_host": "api.example.test",
                "target_language": "zh-CN",
                "start_page": None,
                "end_page": None,
                "outputs": ["bilingual", "monolingual"],
            }
        )
        clients.set_running(job_id)
        artifacts = {"bilingual": "output/paper.dual.pdf", "monolingual": "output/paper.zh.pdf"}
        clients.set_succeeded(job_id, {}, {}, artifacts, 8, expires.isoformat())
        task_dir = settings.task_root / job_id
        for relative in artifacts.values():
            path = task_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"%PDF-1.4 retained")
        return task_dir

    manager = TaskManager(settings, clients)
    for root in (settings.task_root, settings.upload_root, settings.intake_root):
        root.mkdir(parents=True, exist_ok=True)

    # Retention expires while a download is active: a second acquire is
    # refused as expired, but the in-progress download keeps its file;
    # cleanup removes the tree only after the reader releases it.
    expiring_id = "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    expiring_dir = succeeded_job(expiring_id, now + timedelta(hours=1))
    _, downloading = await manager.acquire_artifact("researcher-one", expiring_id, "bilingual")
    with clients.connect() as conn:
        conn.execute(
            "UPDATE jobs SET expires_at=? WHERE id=?",
            ((now - timedelta(hours=1)).isoformat(), expiring_id),
        )
    with pytest.raises(ServiceError) as expired:
        await manager.acquire_artifact("researcher-one", expiring_id, "monolingual")
    assert expired.value.code == "ARTIFACT_EXPIRED"
    assert downloading.is_file()
    await manager.cleanup_once()
    assert downloading.is_file()
    await manager.release_artifact(expiring_id)
    await manager.cleanup_once()
    assert not expiring_dir.exists()

    # A download acquired while delete is terminating the worker blocks
    # the removal instead of losing its file mid-download.
    deleting_id = "8b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e"
    deleting_dir = succeeded_job(deleting_id, now + timedelta(hours=1))
    manager.processes[deleting_id] = object()
    original_terminate = manager._terminate

    async def acquire_during_terminate(process):
        await manager.acquire_artifact("researcher-one", deleting_id, "bilingual")

    manager._terminate = acquire_during_terminate
    try:
        with pytest.raises(ServiceError) as in_use:
            await manager.delete("researcher-one", deleting_id)
    finally:
        manager._terminate = original_terminate
        manager.processes.pop(deleting_id, None)
    assert in_use.value.code == "TASK_IN_USE"
    assert (deleting_dir / "output/paper.dual.pdf").is_file()
    await manager.release_artifact(deleting_id)
    await manager.delete("researcher-one", deleting_id)
    assert not deleting_dir.exists()
    assert clients.get_job("researcher-one", deleting_id) is None

    # Cancel racing a concurrent delete reports the cancellation rather
    # than returning a missing task.
    racing_id = "9c3d4e5f-6a7b-4c8d-9e0f-1a2b3c4d5e6f"
    clients.insert_job(
        {
            "id": racing_id,
            "client_id": "researcher-one",
            "idempotency_hash": f"idempotency-{racing_id}",
            "request_hash": f"request-{racing_id}",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
            "source_type": "upload",
            "source_ref": "upload-private",
            "source_sha256": "f" * 64,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    clients.set_running(racing_id)
    (settings.task_root / racing_id).mkdir(parents=True, exist_ok=True)
    manager.processes[racing_id] = object()

    async def delete_during_terminate(process):
        manager.processes.pop(racing_id, None)
        await manager.delete("researcher-one", racing_id)

    manager._terminate = delete_during_terminate
    try:
        cancelled = await manager.cancel("researcher-one", racing_id)
    finally:
        manager._terminate = original_terminate
    assert cancelled["status"] == "cancelled"
    assert cancelled["error_code"] == "TASK_CANCELLED"


@pytest.mark.asyncio
async def test_cancel_terminates_the_worker_process_tree(settings, clients):
    now = datetime.now(UTC)
    job_id = "7f899d2b-c90c-48a9-885b-93b2a0f64078"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "process-tree-idempotency",
            "request_hash": "process-tree-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "process-tree-upload",
            "source_sha256": "c" * 64,
            "source_info": {"type": "upload", "label": "Process tree"},
            "provider_model": "model-id",
            "provider_host": "127.0.0.1",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    clients.set_running(job_id)
    child_script = "import time; time.sleep(60)"
    launch_script = (
        "import subprocess,sys,time; "
        f"child=subprocess.Popen([sys.executable,'-c',{child_script!r}]); "
        "print(child.pid, flush=True); time.sleep(60)"
    )
    process_options = (
        {"start_new_session": True}
        if sys.platform != "win32"
        else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    )
    process = subprocess.Popen(
        [sys.executable, "-c", launch_script],
        stdout=subprocess.PIPE,
        **process_options,
    )
    assert process.stdout
    child_pid = int(process.stdout.readline())
    manager = TaskManager(settings, clients)
    manager.processes[job_id] = process
    cancelled = await manager.cancel("researcher-one", job_id)
    assert cancelled["status"] == "cancelled"
    assert process.returncode is not None
    for _ in range(30):
        if not psutil.pid_exists(child_pid):
            break
        try:
            if psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        await asyncio.sleep(0.1)
    assert (
        not psutil.pid_exists(child_pid)
        or psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE
    )


def test_asset_warmup_environment_normalizes_ipv6_no_proxy(monkeypatch):
    assert (
        _normalize_no_proxy("localhost,::1,[::1],[fd00::1],fd00::2/128,127.0.0.1")
        == "localhost,::1,fd00::1,fd00::2/128,127.0.0.1"
    )
    # Windows treats the two environment variable names as the same key.
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    with _asset_warmup_environment():
        assert os.environ["NO_PROXY"] == "::1,localhost"
        # httpx accepts the normalized list when building proxy mounts.
        httpx.AsyncClient()
    assert os.environ["NO_PROXY"] == "[::1],localhost"


def test_startup_marks_interrupted_tasks_failed(settings, clients):
    now = datetime.now(UTC)
    job_id = "db418c26-4473-47de-ae68-21eb8a8cba88"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "restart-idempotency",
            "request_hash": "restart-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "restart-upload",
            "source_sha256": "d" * 64,
            "source_info": {"type": "upload", "label": "Interrupted task"},
            "provider_model": "model-id",
            "provider_host": "127.0.0.1",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    clients.set_running(job_id)
    task_dir = settings.task_root / job_id
    task_dir.mkdir(parents=True)
    (task_dir / "source.pdf").write_bytes(b"interrupted source")
    manager = TaskManager(settings, clients)

    async def startup_and_shutdown():
        await manager.start()
        deadline = time.monotonic() + 60
        while not manager.ready and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        assert manager.ready
        await manager.stop()

    asyncio.run(startup_and_shutdown())
    task = clients.get_job("researcher-one", job_id)
    assert task["status"] == "failed"
    assert task["error_code"] == "WORKER_RESTARTED"
    assert not task_dir.exists()
    if sys.platform != "win32":
        assert stat.S_IMODE(settings.data_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(settings.task_root.stat().st_mode) == 0o700
        assert stat.S_IMODE(settings.upload_root.stat().st_mode) == 0o700


@pytest.mark.asyncio
async def test_only_one_service_process_can_own_a_data_directory(settings, clients):
    first = TaskManager(settings, clients)
    second = TaskManager(settings, clients)
    await first.start()
    try:
        with pytest.raises(RuntimeError, match="already owns this data directory"):
            await second.start()
    finally:
        await first.stop()


def test_cors_requires_explicit_origins(tmp_path):
    with pytest.raises(pydantic.ValidationError):
        Settings(data_dir=tmp_path / "shared", cors_origins="*")


def test_default_task_workspace_budget_allows_full_paper_intermediates(monkeypatch, tmp_path):
    monkeypatch.delenv("MAX_TASK_WORKSPACE_BYTES", raising=False)
    settings = Settings(_env_file=None, data_dir=tmp_path / "workspace-budget")

    assert settings.max_task_workspace_bytes == 2 * 1024 * 1024 * 1024


def test_long_titlecase_run_generates_only_bounded_source_phrases(monkeypatch):
    original = translation_quality_module._bounded_titlecase_phrases
    inspected_runs = []

    def record_bounded_work(run, *, maximum_words=12):
        phrases = original(run, maximum_words=maximum_words)
        inspected_runs.append((len(run), len(phrases)))
        return phrases

    monkeypatch.setattr(
        translation_quality_module,
        "_bounded_titlecase_phrases",
        record_bounded_work,
    )

    def title_word(index):
        suffix = ""
        while True:
            suffix = chr(ord("a") + index % 26) + suffix
            index //= 26
            if index == 0:
                return f"Term{suffix}"

    title_run = " ".join(title_word(index) for index in range(1000))
    source = f"We evaluate The {title_run} Corpus carefully."

    assert _untranslated_english_fragments(source, "我们评估了相关语料库。") == []
    assert inspected_runs
    assert all(phrase_count <= run_length * 11 for run_length, phrase_count in inspected_runs)


def test_runon_phrase_lookup_has_a_fixed_token_length_work_bound():
    class CountingPhraseIndex(dict):
        lookups = 0

        def get(self, key, default=None):
            self.lookups += 1
            return super().get(key, default)

    source_phrases = CountingPhraseIndex(
        {f"{index:05d}" + "b" * 8: "a source phrase" for index in range(5000)}
    )
    expected = "the model predicts graph labels accurately"
    source_phrases["a" * 120] = expected

    assert (
        translation_quality_module._best_joined_source_phrase("a" * 128, source_phrases) == expected
    )
    assert source_phrases.lookups <= 128 * 129 // 2


def test_source_phrase_containment_uses_bounded_ngrams_not_pairwise_scans():
    independent = {f"term{index} noun{index} method{index} result{index}" for index in range(1000)}
    phrases = independent | {
        "the model predicts graph",
        "the model predicts graph labels accurately",
    }

    leaves = translation_quality_module._maximal_source_phrase_leaves(phrases)

    assert independent <= leaves
    assert "the model predicts graph labels accurately" in leaves
    assert "the model predicts graph" not in leaves


def test_cross_origin_preflight_requires_an_explicit_cors_origin(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "private-network-cors",
        cors_origins="https://ai-conference-papers-web.vercel.app",
    )
    http = TestClient(create_app(settings))
    allowed = http.options(
        "/v1/session",
        headers={
            "Origin": "https://ai-conference-papers-web.vercel.app",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == (
        "https://ai-conference-papers-web.vercel.app"
    )
    denied = http.options(
        "/v1/session",
        headers={
            "Origin": "https://untrusted.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers
    http.close()


def test_deployment_defaults_agree_with_code_defaults():
    # Compose, the .env example, and the code defaults are three
    # copies of one resource contract; they drifted once already
    # (the preview origin missing from CORS, the memory cap
    # unexplained against the worker cap). One PDF worker runs at
    # a time -- MAX_ACTIVE_JOBS bounds queued plus running work --
    # so the container cap is sized from one worker, not four.
    root = Path(__file__).resolve().parents[1]
    compose = (root / "compose.yaml").read_text(encoding="utf-8")
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    settings = Settings(_env_file=None)

    def env_value(name):
        match = re.search(rf"^{name}=(.+)$", env_example, re.MULTILINE)
        assert match, name
        return match.group(1).strip()

    assert env_value("CORS_ORIGINS") == settings.cors_origins
    assert (
        "https://ai-conference-papers-web-git-d-8dd966-"
        "violets-projects-1e3f4f5c.vercel.app"
    ) in settings.cors_origin_list
    assert int(env_value("MAX_WORKER_MEMORY_BYTES")) == settings.max_worker_memory_bytes
    assert int(env_value("MAX_ACTIVE_JOBS")) == settings.max_active_jobs

    mem_limit = re.search(r"mem_limit:\s*(\d+)g", compose)
    tmpfs = re.search(r"tmpfs:.*?size=(\d+)g", compose, re.DOTALL)
    assert mem_limit and tmpfs
    gib = 1024**3
    assert int(mem_limit.group(1)) * gib >= (
        settings.max_worker_memory_bytes + int(tmpfs.group(1)) * gib + gib
    )


def test_openai_compatible_provider_wire_contract_over_real_http():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["content-length"])
            request = json.loads(self.rfile.read(length))
            seen.append((self.path, self.headers.get("authorization"), request))
            response = {
                "id": "chatcmpl-contract-test",
                "object": "chat.completion",
                "created": 1,
                "model": request["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "translation": "该结果没有证明因果关系，证据仍存在不确定性。 "
                                    "SERVICE-CHECK-UNCERTAINTY"
                                },
                                ensure_ascii=False,
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 8, "total_tokens": 19},
            }
            payload = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider_key = "wire-test-provider-key"
    provider = ProviderInput(
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        api_key=provider_key,
        model="gpt-6-luna",
        supports_reasoning_effort=True,
    )
    try:
        usage, translated = check_provider(provider, provider.base_url)
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
    assert translated.startswith("该结果没有证明因果关系")
    assert translated.endswith("SERVICE-CHECK-UNCERTAINTY")
    assert usage.prompt_tokens == 11
    assert usage.completion_tokens == 8
    assert len(seen) == 1
    assert seen[0][0] == "/v1/chat/completions"
    assert seen[0][1] == f"Bearer {provider_key}"
    assert seen[0][2]["model"] == "gpt-6-luna"
    assert seen[0][2]["reasoning_effort"] == "none"
    assert seen[0][2]["messages"][0]["role"] == "system"


def test_provider_check_rejects_an_english_echo_even_when_http_succeeds():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            response = {
                "id": "echo-check",
                "object": "chat.completion",
                "created": 1,
                "model": request["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "translation": "The result does not prove causality; "
                                    "the evidence remains uncertain. SERVICE-CHECK-UNCERTAINTY"
                                }
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            }
            payload = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider = ProviderInput(
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        api_key="temporary-test-key",
        model="echo-model",
    )
    try:
        with pytest.raises(ServiceError) as error:
            check_provider(provider, provider.base_url)
        assert error.value.code == "MODEL_CAPABILITY_CHECK_FAILED"
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_reader_paper_context_filters_history_and_validates(settings, clients):
    # Upload tasks submitted from a paper's reader page carry the
    # catalog association on the task record; history filtered by
    # paper_id returns paper-source and reader-context uploads for
    # that paper only, never another client's or another paper's.
    base = datetime(2026, 12, 14, tzinfo=UTC)
    paper_id = "neurips-2017-attention-is-all-you-need"
    rows = [
        (
            "reader-upload",
            {
                "type": "upload",
                "reader_paper_id": paper_id,
                "reader_paper_title": "Attention Is All You Need",
            },
        ),
        ("paper-source", {"type": "paper", "paper_id": paper_id}),
        ("other-paper", {"type": "upload", "reader_paper_id": "icml-2021-clip"}),
        ("plain-upload", {"type": "upload"}),
    ]
    ids = {}
    for index, (label, source_info) in enumerate(rows):
        job_id = str(uuid4())
        ids[label] = job_id
        stamp = base - timedelta(hours=index)
        clients.insert_job(
            {
                "id": job_id,
                "client_id": "researcher-one",
                "idempotency_hash": f"reader-{index}",
                "request_hash": "h",
                "created_at": stamp.isoformat(),
                "updated_at": stamp.isoformat(),
                "expires_at": (stamp + timedelta(hours=24)).isoformat(),
                "source_type": source_info["type"],
                "source_ref": "ref",
                "source_sha256": "a" * 64,
                "source_pages": None,
                "source_info": source_info,
                "provider_model": "m",
                "provider_host": "api.example.test",
                "target_language": "zh-CN",
                "start_page": None,
                "end_page": None,
                "outputs": ["monolingual"],
            }
        )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {TOKEN_ONE}"}
    with TestClient(app) as http:
        caps = http.get("/v1/capabilities").json()
        assert caps["translations"]["reader_paper_context"] is True
        page = http.get("/v1/translations", headers=headers, params={"paper_id": paper_id})
        assert page.status_code == 200, page.text
        assert [item["id"] for item in page.json()] == [ids["reader-upload"], ids["paper-source"]]
        assert page.json()[0]["source"]["reader_paper_id"] == paper_id
    # Title without id, and a malformed id, are rejected at the model.
    with pytest.raises(pydantic.ValidationError):
        UploadSource(type="upload", upload_id=uuid4(), reader_paper_title="Orphan title")
    with pytest.raises(pydantic.ValidationError):
        UploadSource(type="upload", upload_id=uuid4(), reader_paper_id="not a paper id")


@pytest.mark.parametrize(
    ("failure", "code"),
    [(httpx.ConnectError, "PAPER_SOURCE_UNAVAILABLE"), (httpx.ReadTimeout, "PAPER_SOURCE_TIMEOUT")],
)
def test_pdf_download_transport_errors_are_safe_and_remove_partial_files(tmp_path, failure, code):
    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"%PDF-1.7"
            raise failure("private transport detail")

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=Interrupted()))
    catalog = PaperCatalog(Settings(data_dir=tmp_path), transport)
    destination = tmp_path / "source.pdf"
    with pytest.raises(ServiceError) as error:
        asyncio.run(catalog.download({"pdf_url": "https://openreview.net/pdf?id=x"}, destination))
    assert error.value.code == code
    assert "private transport detail" not in str(error.value)
    assert not destination.exists()


def test_cleanup_prunes_translation_cache_after_retention(settings, clients):
    # Cache files hold paper text: they expire with the artifact
    # retention period, while a fresh cache (a retry may still come)
    # survives cleanup.
    manager = TaskManager(settings, clients)
    cache_root = settings.translation_cache_root
    cache_root.mkdir(parents=True)
    fresh = cache_root / ("a" * 64 + ".jsonl")
    stale = cache_root / ("b" * 64 + ".jsonl")
    fresh.write_text("{}\n", encoding="utf-8")
    stale.write_text("{}\n", encoding="utf-8")
    stale_at = time.time() - (settings.artifact_retention_hours + 1) * 3600
    os.utime(stale, (stale_at, stale_at))
    asyncio.run(manager.cleanup_once())
    assert fresh.is_file()
    assert not stale.exists()
