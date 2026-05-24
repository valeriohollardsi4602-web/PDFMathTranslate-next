from pathlib import Path

import pytest
from pdfminer.pdfexceptions import PDFValueError

from pdf2zh.high_level import _download_pdf_to_temp, translate


def test_translate_keeps_local_temp_pdf(monkeypatch, tmp_path):
    source_pdf = tmp_path / "sample.pdf"
    source_pdf.write_bytes(b"%PDF-1.7\n")

    def fake_translate_file_with_engine(file, output, options, compatible=False):
        assert Path(file) == source_pdf
        assert Path(output) == tmp_path
        mono_pdf = tmp_path / "sample-mono.pdf"
        dual_pdf = tmp_path / "sample-dual.pdf"
        mono_pdf.write_bytes(b"mono")
        dual_pdf.write_bytes(b"dual")
        return str(mono_pdf), str(dual_pdf)

    monkeypatch.setattr(
        "pdf2zh.translation_engine.translate_file_with_engine",
        fake_translate_file_with_engine,
    )

    translate(
        [str(source_pdf)],
        output=str(tmp_path),
        service="google",
        engine="babeldoc",
    )

    assert source_pdf.exists()


def test_download_pdf_to_temp_rejects_declared_oversized_file(monkeypatch):
    calls = {}

    class DummyResponse:
        headers = {"Content-Length": "5"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"12345"

    def fake_get(url, **kwargs):
        calls.update(kwargs)
        return DummyResponse()

    monkeypatch.setattr("pdf2zh.high_level._max_download_bytes", lambda: 4)
    monkeypatch.setattr("pdf2zh.high_level.requests.get", fake_get)

    with pytest.raises(PDFValueError, match="exceeds 4 bytes"):
        _download_pdf_to_temp("https://example.com/sample.pdf")

    assert calls["stream"] is True
