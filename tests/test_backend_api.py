from __future__ import annotations

import io
import json

import pytest

import pdf2zh.backend as backend
from pdf2zh.backend import celery_app, flask_app


def test_translate_endpoint_rejects_missing_file():
    client = flask_app.test_client()

    response = client.post("/v1/translate", data={"data": "{}"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "missing multipart file field 'file'"


def test_translate_endpoint_rejects_invalid_json():
    client = flask_app.test_client()

    response = client.post(
        "/v1/translate",
        data={
            "file": (io.BytesIO(b"%PDF-1.7\n"), "sample.pdf"),
            "data": "{bad",
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid JSON in form field 'data'"


def test_translate_endpoint_reports_missing_celery_backend_when_unavailable():
    if celery_app is not None:
        pytest.skip("Celery is installed in this runtime.")
    client = flask_app.test_client()

    response = client.post(
        "/v1/translate",
        data={
            "file": (io.BytesIO(b"%PDF-1.7\n"), "sample.pdf"),
            "data": json.dumps({"lang_in": "en", "lang_out": "zh"}),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 503
    assert response.get_json()["error"] == "Celery backend is not available."


def test_translate_endpoint_rejects_uploads_over_configured_limit(monkeypatch):
    class DummyTranslateTask:
        def delay(self, *_args, **_kwargs):
            raise AssertionError("oversized upload should not be queued")

    monkeypatch.setattr(backend, "celery_app", object())
    monkeypatch.setattr(backend, "translate_task", DummyTranslateTask())
    monkeypatch.setattr(backend, "_max_upload_bytes", lambda: 4)
    client = flask_app.test_client()

    response = client.post(
        "/v1/translate",
        data={
            "file": (io.BytesIO(b"12345"), "sample.pdf"),
            "data": json.dumps({"lang_in": "en", "lang_out": "zh"}),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 413
    assert "exceeds 4 bytes" in response.get_json()["error"]


def test_result_endpoint_rejects_unknown_format_without_touching_celery():
    client = flask_app.test_client()

    response = client.get("/v1/translate/task-id/html")

    assert response.status_code == 400
    assert response.get_json()["error"] == "format must be either 'mono' or 'dual'"
