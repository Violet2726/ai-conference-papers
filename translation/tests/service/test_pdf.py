"""Optional Linux integration tests use real isolation, the engine, and a local HTTP model."""

import hashlib
import json
import os
import threading
from pathlib import Path
from uuid import uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient
from scripts.test_support import LocalOpenAIModel, paper_pdf, reference_paper_pdf, reference_papers

from scisvc.app import create_app
from tests.service.support import configure, headers, pdf, wait

pytestmark = pytest.mark.engine
ASSETS = os.environ.get("SCISVC_TEST_ASSETS")


@pytest.fixture
def live(tmp_path):
    if not ASSETS:
        pytest.skip("Set SCISVC_TEST_ASSETS to a verified local BabelDOC asset root")
    model = LocalOpenAIModel(reference_papers=reference_papers())
    try:
        settings, tokens = configure(
            tmp_path / "private",
            model,
            pdf_enabled=True,
            assets_dir=Path(ASSETS),
            bwrap_path=os.environ.get("SCISVC_TEST_BWRAP"),
            max_pdf_bytes=4 * 1024 * 1024,
            max_pending_uploads_per_client=2,
            max_pdf_pages=10,
        )
        with TestClient(create_app(settings)) as client:
            assert client.get("/v1/capabilities").json()["pdf"]
            yield client, *tokens, model, settings
    finally:
        model.close()


def upload(client, token, data, key=None, *, consent=True):
    h = headers(token, key) | {"Content-Type": "application/pdf"}
    if consent:
        h["X-Rights-Confirmed"] = "true"
    return client.post("/v1/uploads", headers=h, content=data)


def make_document(variant):
    with pymupdf.open() as doc:
        page = doc.new_page()
        if variant != "blank":
            page.insert_text((80, 100), "Synthetic test document for preflight.")
        if variant == "protected":
            return doc.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=str(uuid4()), owner_pw=str(uuid4())
            )
        if variant == "many":
            for _ in range(10):
                doc.new_page()
        if variant == "attachment":
            doc.embfile_add("synthetic.txt", b"A harmless embedded attachment for preflight.")
        return doc.tobytes()


def three_pages(profile):
    with pymupdf.open() as doc, pymupdf.open(stream=paper_pdf(), filetype="pdf") as paper:
        doc.new_page().insert_text((60, 75), "Excluded opening page. OutOfRangeAlpha.")
        chart = paper[0]
        for x, angle in ((96, 33), (203, -26)):
            anchor = pymupdf.Point(x, 320)
            chart.insert_text(anchor, "A-36", morph=(anchor, pymupdf.Matrix(angle)))
        doc.insert_pdf(paper)
        doc.new_page().insert_text((60, 75), "Excluded final page. OutOfRangeOmega.")
        doc.set_toc([[1, "Outside", 1], [2, "Selected page", 2], [1, "Excluded", 3]])
        stream = doc.get_new_xref()
        doc.update_object(stream, "<</N 3 /Private (OutOfRangeStream)>>")
        doc.update_stream(stream, profile)
        doc.xref_set_key(
            doc.pdf_catalog(),
            "OutputIntents",
            f"[<</Type/OutputIntent/S/GTS_PDFA1/DestOutputProfile {stream} 0 R "
            f"/Info(OutOfRangePrinter)/PrivatePage {doc[0].xref} 0 R>>]",
        )
        return doc.tobytes()


def test_upload_is_private_metered_and_replayable(live):
    client, user, other, model, settings = live
    key = uuid4()
    doc = paper_pdf()
    missing = upload(client, user, doc, key, consent=False)
    assert missing.status_code == 422
    for datum, code in [
        (b"not a file", "INVALID_PDF"),
        (b"%PDF-1.4\nincomplete", "INVALID_PDF"),
        (make_document("protected"), "INVALID_PDF"),
        (make_document("blank"), "UNSUPPORTED_SCANNED_PDF"),
        (make_document("attachment"), "INVALID_PDF"),
        (make_document("many"), "PDF_PAGE_LIMIT_EXCEEDED"),
        (b"%PDF-" + b"A" * settings.max_pdf_bytes, "PDF_TOO_LARGE"),
    ]:
        res = upload(client, user, datum)
        assert res.json()["code"] == code, res.text
        assert not list(settings.intake_root.iterdir())
        assert not list(settings.upload_root.iterdir())
    first = upload(client, user, doc, key)
    assert first.status_code == 201, first.text
    info = first.json()
    assert info["sha256"] == hashlib.sha256(doc).hexdigest()
    assert upload(client, user, doc, key).json() == info
    assert client.get(f"/v1/operations/{key}", headers=headers(user)).json()["upload"] == info
    assert upload(client, user, doc + b" ", key).status_code == 409
    uid = info["upload_id"]
    url = "/v1/uploads/" + uid
    assert client.delete(url, headers=headers(other)).status_code == 404
    assert client.post("/v1/translations", headers=headers(other), json=pdf(uid)).status_code == 404
    assert (
        client.post("/v1/translations", headers=headers(user, key), json=pdf(uid)).status_code
        == 409
    )
    assert upload(client, user, doc).status_code == 201
    assert upload(client, user, doc).status_code == 429
    assert len(list(settings.upload_root.iterdir())) == 2
    assert client.delete(url, headers=headers(user)).status_code == 204
    assert upload(client, user, doc, key).status_code == 410
    assert client.get(f"/v1/operations/{key}", headers=headers(user)).status_code == 410
    assert not model.requests


def test_preview_sends_only_selected_page_and_preserves_numbering(live, tmp_path, monkeypatch):
    from PIL import ImageCms
    from scripts import benchmark_checkpoint

    client, user, other, model, settings = live
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    document = three_pages(profile)
    info = upload(client, user, document).json()
    uid = info["upload_id"]
    assert info["pages"] == 3
    for first, last in ((2, 1), (0, 1), (3, 4)):
        res = client.post(
            "/v1/translations",
            headers=headers(user),
            json=pdf(uid, pages=dict(first=first, last=last)),
        )
        assert res.status_code == 422, res.text
    assert not model.requests
    key = uuid4()
    checksum = hashlib.sha256(document).hexdigest()
    monkeypatch.setattr(benchmark_checkpoint, "PUBLIC_SAMPLES", {checksum})
    benchmark_checkpoint.record_benchmark(
        client.app.state.manager, checksum, tmp_path / "checkpoint.json"
    )
    request = pdf(uid, pages={"first": 2, "last": 2}, outputs=["bilingual", "monolingual"])
    response = client.post("/v1/translations", headers=headers(user, key), json=request)
    assert response.status_code == 202, response.text
    rid = response.json()["id"]
    task = wait(client, user, rid, timeout=120)
    assert task["status"] == "succeeded", task
    assert task["source_pages"] == 3
    assert task["quality"]["page_mapping"] == [{"source_page": 2, "output_page": 1}]
    assert task["quality"]["coverage"]["checked_pages"] == 1
    assert task["usage"]["model_requests"] == len(model.requests) > 0
    benchmark_checkpoint.check_usage(tmp_path, checksum, task["usage"])
    for prompt in model.requests:
        assert "outofrange" not in json.dumps(prompt).lower()
    assert (
        client.post("/v1/translations", headers=headers(user, key), json=request).json()["id"]
        == rid
    )
    assert len(model.requests) == task["usage"]["model_requests"]
    for kind in request["outputs"]:
        path = f"/v1/translations/{rid}/artifacts/{kind}"
        assert client.get(path, headers=headers(other)).status_code == 404
        res = client.get(path, headers=headers(user))
        assert res.status_code == 200
        assert res.headers["X-Content-SHA256"] == hashlib.sha256(res.content).hexdigest()
        with pymupdf.open(stream=res.content, filetype="pdf") as out:
            assert out.page_count == 1
            assert "OutOfRange" not in out[0].get_text()
            intent = out.xref_get_key(out.pdf_catalog(), "OutputIntents")
            assert intent[0] == "array" and "/DestOutputProfile" in intent[1]
            for ref in range(1, out.xref_length()):
                assert "OutOfRange" not in out.xref_object(ref)
            assert any(
                out.xref_stream(ref) == profile
                for ref in range(1, out.xref_length())
                if out.xref_get_key(ref, "N") == ("int", "3") and out.xref_is_stream(ref)
            )
            assert "贝叶斯" in out[0].get_text()
            dx = 612 if kind == "bilingual" else 0
            labels = [
                line
                for block in out[0].get_text("dict", flags=0)["blocks"]
                for line in block["lines"]
                if line["bbox"][0] >= dx and "".join(s["text"] for s in line["spans"]) == "A-36"
            ]
            assert len(labels) == 2
            assert labels[0]["dir"][1] < 0 < labels[1]["dir"][1]
            for x, line in zip((96, 203), labels, strict=True):
                assert line["spans"][0]["origin"] == pytest.approx((dx + x, 320), abs=0.01)

            assert out.get_toc() == [[1, "Selected page", 1]]
            assert out[0].get_pixmap().width > 500
    assert not list(settings.intake_root.iterdir())
    assert client.delete("/v1/translations/" + rid, headers=headers(user)).status_code == 204
    assert not list(settings.task_root.iterdir())


@pytest.mark.parametrize("paper", reference_papers(), ids=lambda p: p["title"][:20])
def test_reference_text_survives_the_engine(live, paper):
    client, user, _, model, _settings = live
    info = upload(client, user, reference_paper_pdf(paper)).json()
    result = client.post(
        "/v1/translations",
        headers=headers(user),
        json=pdf(info["upload_id"], pages="all", outputs=["monolingual"]),
    )
    assert result.status_code == 202, result.text
    task = wait(client, user, result.json()["id"], timeout=120)
    assert task["status"] == "succeeded", task
    assert not model.unmatched_sources
    assert task["quality"]["semantic_review"] == "not_performed"
    res = client.get(
        "/v1/translations/" + task["id"] + "/artifacts/monolingual", headers=headers(user)
    )
    with pymupdf.open(stream=res.content, filetype="pdf") as output:
        text = "".join(output[0].get_text().split())
        assert "".join(paper["title_zh"].split())[:10] in text


def test_printed_attributions_and_short_cells_survive_both_editions(live):
    client, user, _, model, _ = live
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=700)
        page.insert_text((30, 38), "A Bayesian Method for Robust Classification", fontsize=16)
        names = [
            "Ana Garcia",
            "University of Edinburgh",
            "Jean Morel",
            "School of Materials Science",
        ]
        for i, line in enumerate(names):
            y = 65 + i * 18
            page.insert_text((30, y), line, fontsize=9)
            if i % 2 == 0:
                page.draw_circle((105, y - 4), 4, fill=(0.1, 0.6, 0.2), color=None)
        page.insert_text((30, 151), "Abstract", fontsize=12)
        page.insert_textbox(
            (30, 169, 468, 230),
            "We study uncertainty in classification and show that it does not establish "
            "causality in the observed experiment.",
            fontsize=10,
        )
        for y in [250, 267, 348]:
            page.draw_line((65, y), (382, y), width=0.65)
        rows = [
            ("System", "Normalized", "Score"),
            ("A", "Yes", "9.12"),
            ("B", "No", "8.93"),
            ("C", "Yes", "8.13"),
            ("D", "No", "9.56"),
        ]
        for i, row in enumerate(rows):
            for x, value in zip([78, 184, 313], row, strict=True):
                page.insert_text((x, 262 + i * 19), value, fontsize=10)
        # Deliberately supply no translations of binary labels or attribution.
        for label, target in zip(rows[0], ["系统", "标准化", "分数"], strict=True):
            model._register_reference(label, target)
        page.draw_rect((30, 590, 68, 616), fill=(0.25,), color=None)
        page.insert_text(
            (75, 600),
            "© 2026 Ana Garcia and Jean Morel\nLicensed under CC BY 4.0\n"
            "International Conference on Materials (2026).\nEditors: Ana Garcia and Jean Morel.",
            fontsize=9,
        )
        page.insert_text(
            (75, 655), "Proceedings in Materials Science\nExample University Press", fontsize=9
        )
        uid = upload(client, user, doc.tobytes()).json()["upload_id"]
        kinds = ["monolingual", "bilingual"]
        response = client.post(
            "/v1/translations", headers=headers(user), json=pdf(uid, pages="all", outputs=kinds)
        )
        assert response.status_code == 202
        task = wait(client, user, response.json()["id"], timeout=120)
        assert task["status"] == "succeeded", task
        assert not model.unmatched_sources
        for kind in kinds:
            data = client.get(
                f"/v1/translations/{task['id']}/artifacts/{kind}", headers=headers(user)
            ).content
            with pymupdf.open(stream=data, filetype="pdf") as output:
                target = output[0]
                dx = page.rect.width if kind == "bilingual" else 0
                for top, bottom in [(50, 126), (582, 682)]:
                    src = page.get_pixmap(clip=(0, top, 500, bottom), dpi=144)
                    dst = target.get_pixmap(clip=(dx, top, dx + 500, bottom), dpi=144)
                    assert src.digest == dst.digest
                for i, expected in enumerate(["是", "否", "是", "否"], 1):
                    y = 262 + i * 19
                    value = target.get_text(clip=(dx + 174, y - 13, dx + 243, y + 5))
                    assert value.strip() == expected
                    score = target.get_text(clip=(dx + 300, y - 13, dx + 366, y + 5))
                    assert score.strip() == rows[i][2]


def test_cancel_during_pdf_model_call_settles_before_terminal_status(live, monkeypatch):
    client, user, _, model, settings = live
    dispatched, release = threading.Event(), threading.Event()
    answer = model.answer

    def delay(request):
        dispatched.set()
        assert release.wait(30)
        return answer(request)

    monkeypatch.setattr(model, "answer", delay)
    uid = upload(client, user, paper_pdf()).json()["upload_id"]
    rid = client.post("/v1/translations", headers=headers(user), json=pdf(uid)).json()["id"]
    try:
        assert dispatched.wait(90)
        path = "/v1/translations/" + rid
        client.post(path + "/cancel", headers=headers(user)).raise_for_status()
        task = wait(client, user, rid)
        assert task["status"] == "cancelled"
        assert task["usage"]["unreported_requests"] == 1 and task["usage_state"] == "unknown"
        assert not task["available_outputs"] and task["quality"] is None
        with client.app.state.db.connect() as conn:
            slot = conn.execute(
                "SELECT finished_at, actual_tokens FROM model_rate_reservations WHERE owner_id=?",
                (rid,),
            ).fetchone()
            assert slot and slot["finished_at"] and slot["actual_tokens"] is None
        assert not list(settings.intake_root.iterdir())
        assert len(model.requests) == 1
    finally:
        release.set()


def test_benchmark_cannot_record_an_unlisted_pdf(live, tmp_path):
    from scripts.benchmark_checkpoint import PUBLIC_SAMPLES, record_benchmark

    client, user, _, model, _ = live
    output = tmp_path / "checkpoint.json"
    manager = client.app.state.manager
    with pytest.raises(ValueError, match="Unknown benchmark"):
        record_benchmark(manager, hashlib.sha256(paper_pdf()).hexdigest(), output)
    record_benchmark(manager, min(PUBLIC_SAMPLES), output)
    uid = upload(client, user, paper_pdf()).json()["upload_id"]
    response = client.post("/v1/translations", headers=headers(user), json=pdf(uid))
    assert response.status_code == 409
    assert not model.requests and not output.exists()
