"""Lightweight visual QA helpers for translated PDFs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from pymupdf import Document, Matrix


@dataclass
class PageVisualQA:
    page: int
    original_size: tuple[float, float]
    translated_size: tuple[float, float]
    page_size_match: bool
    text_block_delta: int
    nonwhite_bbox_shift: float | None
    pixel_similarity: float | None
    text_bbox_coverage_ratio: float | None
    text_line_delta: int


@dataclass
class VisualQAReport:
    original_pdf: str
    translated_pdf: str
    pages_checked: int
    pages: list[PageVisualQA]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_visual_qa(
    original_pdf: str | Path,
    translated_pdf: str | Path,
    *,
    pages: int = 1,
    dpi: int = 96,
) -> VisualQAReport:
    original_pdf = str(original_pdf)
    translated_pdf = str(translated_pdf)
    original = Document(original_pdf)
    translated = Document(translated_pdf)
    total = min(max(int(pages), 0), original.page_count, translated.page_count)
    page_reports = []
    for page_index in range(total):
        original_page = original[page_index]
        translated_page = translated[page_index]
        original_image = _render_page(original_page, dpi)
        translated_image = _render_page(translated_page, dpi)
        original_text_bbox = _text_bbox(original_page)
        translated_text_bbox = _text_bbox(translated_page)
        page_reports.append(
            PageVisualQA(
                page=page_index + 1,
                original_size=(original_page.rect.width, original_page.rect.height),
                translated_size=(
                    translated_page.rect.width,
                    translated_page.rect.height,
                ),
                page_size_match=_same_page_size(original_page, translated_page),
                text_block_delta=abs(
                    len(original_page.get_text("blocks"))
                    - len(translated_page.get_text("blocks"))
                ),
                nonwhite_bbox_shift=_bbox_shift(
                    _nonwhite_bbox(original_image),
                    _nonwhite_bbox(translated_image),
                    original_image.shape,
                ),
                pixel_similarity=_pixel_similarity(original_image, translated_image),
                text_bbox_coverage_ratio=_coverage_ratio(
                    translated_text_bbox,
                    original_text_bbox,
                ),
                text_line_delta=abs(
                    _text_line_count(original_page) - _text_line_count(translated_page)
                ),
            )
        )
    return VisualQAReport(original_pdf, translated_pdf, total, page_reports)


def format_visual_qa_report(report: VisualQAReport) -> str:
    lines = [
        f"original: {report.original_pdf}",
        f"translated: {report.translated_pdf}",
        f"pages checked: {report.pages_checked}",
    ]
    for page in report.pages:
        similarity = (
            "n/a" if page.pixel_similarity is None else f"{page.pixel_similarity:.3f}"
        )
        shift = (
            "n/a"
            if page.nonwhite_bbox_shift is None
            else f"{page.nonwhite_bbox_shift:.3f}"
        )
        lines.append(
            "page {page}: size_match={size}, text_blocks_delta={blocks}, "
            "bbox_shift={shift}, pixel_similarity={similarity}, "
            "text_bbox_coverage={text_bbox}, text_line_delta={line_delta}".format(
                page=page.page,
                size=page.page_size_match,
                blocks=page.text_block_delta,
                shift=shift,
                similarity=similarity,
                text_bbox=(
                    "n/a"
                    if page.text_bbox_coverage_ratio is None
                    else f"{page.text_bbox_coverage_ratio:.3f}"
                ),
                line_delta=page.text_line_delta,
            )
        )
    return "\n".join(lines)


def _render_page(page, dpi: int) -> np.ndarray:
    zoom = dpi / 72
    pix = page.get_pixmap(matrix=Matrix(zoom, zoom), alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height,
        pix.width,
        pix.n,
    )


def _same_page_size(a, b, tolerance: float = 1.0) -> bool:
    return (
        abs(a.rect.width - b.rect.width) <= tolerance
        and abs(a.rect.height - b.rect.height) <= tolerance
    )


def _nonwhite_bbox(image: np.ndarray, threshold: int = 245):
    mask = np.any(image < threshold, axis=2)
    coords = np.argwhere(mask)
    if coords.size == 0:
        return None
    y0, x0 = coords.min(axis=0)
    y1, x1 = coords.max(axis=0)
    return x0, y0, x1, y1


def _text_bbox(page):
    blocks = [
        block
        for block in page.get_text("blocks")
        if len(block) >= 5 and str(block[4]).strip()
    ]
    if not blocks:
        return None
    return (
        min(block[0] for block in blocks),
        min(block[1] for block in blocks),
        max(block[2] for block in blocks),
        max(block[3] for block in blocks),
    )


def _coverage_ratio(translated_bbox, original_bbox) -> float | None:
    if translated_bbox is None or original_bbox is None:
        return None
    original_area = max(
        (original_bbox[2] - original_bbox[0])
        * (original_bbox[3] - original_bbox[1]),
        1.0,
    )
    translated_area = max(
        (translated_bbox[2] - translated_bbox[0])
        * (translated_bbox[3] - translated_bbox[1]),
        0.0,
    )
    return translated_area / original_area


def _text_line_count(page) -> int:
    text = page.get_text("dict")
    count = 0
    for block in text.get("blocks", []):
        for line in block.get("lines", []):
            if any(span.get("text", "").strip() for span in line.get("spans", [])):
                count += 1
    return count


def _bbox_shift(a, b, shape) -> float | None:
    if a is None or b is None:
        return None
    height, width = shape[:2]
    scale = max(width, height, 1)
    return max(abs(x - y) for x, y in zip(a, b)) / scale


def _pixel_similarity(a: np.ndarray, b: np.ndarray) -> float | None:
    if a.shape != b.shape:
        return None
    diff = np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))
    return max(0.0, 1.0 - diff / 255.0)
