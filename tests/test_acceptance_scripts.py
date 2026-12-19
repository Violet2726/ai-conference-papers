import sys

import httpx
import pytest
from scripts.real_translation_acceptance import (
    output_page_numbers,
    parse_args,
    wait_for_service_ready,
)


def test_acceptance_page_range_maps_source_pages_to_output_pages():
    assert output_page_numbers([2], 2) == [1]
    assert output_page_numbers([2, 3], 2) == [1, 2]
    assert output_page_numbers([1, 2], None) == [1, 2]


def test_real_acceptance_render_page_defaults_to_requested_page_range(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "real_translation_acceptance.py",
            "--mode",
            "pdf",
            "--start-page",
            "8",
            "--end-page",
            "8",
            "--input-price",
            "0.1",
            "--output-price",
            "0.5",
            "--max-cost-usd",
            "10000",
            "--confirm-rights",
        ],
    )

    assert parse_args().render_page == [8]


def test_real_acceptance_defaults_do_not_add_small_request_or_cost_caps(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "real_translation_acceptance.py",
            "--mode",
            "pdf",
            "--start-page",
            "8",
            "--end-page",
            "8",
            "--confirm-rights",
        ],
    )

    args = parse_args()

    assert args.parallel == 16
    assert args.max_requests == 10000
    assert args.max_prompt_tokens == 5_000_000
    assert args.max_completion_tokens == 1_000_000
    assert args.max_output_tokens == 16_384
    assert args.input_price is None
    assert args.output_price is None
    assert args.max_cost_usd is None


def test_real_acceptance_cost_cap_requires_provider_prices(monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "real_translation_acceptance.py",
            "--mode",
            "pdf",
            "--start-page",
            "8",
            "--end-page",
            "8",
            "--max-cost-usd",
            "2",
            "--confirm-rights",
        ],
    )

    with pytest.raises(SystemExit):
        parse_args()
    assert "requires both token prices" in capsys.readouterr().err


def test_acceptance_readiness_retries_connection_refused(monkeypatch):
    class StartingService:
        attempts = 0

        def get(self, url, *, timeout):
            self.attempts += 1
            request = httpx.Request("GET", url)
            if self.attempts < 3:
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(200, request=request)

    client = StartingService()
    monkeypatch.setattr("scripts.real_translation_acceptance.time.sleep", lambda _delay: None)

    wait_for_service_ready(client, "http://127.0.0.1:8000", timeout_seconds=5)

    assert client.attempts == 3
