"""Run low-cost PDF translation regression checks with free web translators."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_SITE = ROOT / "pdf2zh" / "build" / "site-packages"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if RUNTIME_SITE.exists() and str(RUNTIME_SITE) not in sys.path:
    sys.path.append(str(RUNTIME_SITE))

import pymupdf  # noqa: E402

from pdf2zh.high_level import translate  # noqa: E402


GENERATED_NAME_MARKERS = (
    ".zh.",
    ".visual_safe",
    ".no_watermark",
    "-mono",
    "-dual",
    "translated_reflow",
)
PLACEHOLDER_RE = re.compile(r"(\{\{\s*v\d+\s*\}\}|\{\s*v\d+\s*\}|</?b\d+>)")


def parse_pages(page_spec: str) -> list[int] | None:
    if not page_spec:
        return None
    pages: list[int] = []
    for part in page_spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text) if start_text else 1
            end = int(end_text) if end_text else start
            pages.extend(range(start - 1, end))
        else:
            pages.append(int(part) - 1)
    return sorted(set(pages))


def find_source_pdfs(input_root: Path) -> list[Path]:
    candidates = []
    for pdf in input_root.rglob("*.pdf"):
        lowered = pdf.name.lower()
        if any(marker in lowered for marker in GENERATED_NAME_MARKERS):
            continue
        candidates.append(pdf)
    return sorted(candidates)


def count_nonwhite_ratio(pdf_path: Path, page_index: int) -> float:
    doc = pymupdf.open(pdf_path)
    try:
        if page_index >= doc.page_count:
            return 0.0
        pix = doc[page_index].get_pixmap(matrix=pymupdf.Matrix(0.25, 0.25), alpha=False)
        samples = pix.samples
        pixels = max(len(samples) // 3, 1)
        nonwhite = sum(
            1
            for index in range(0, len(samples), 3)
            if samples[index] < 245
            or samples[index + 1] < 245
            or samples[index + 2] < 245
        )
        return round(nonwhite / pixels, 4)
    finally:
        doc.close()


def text_metrics(pdf_path: Path, page_index: int) -> dict:
    doc = pymupdf.open(pdf_path)
    try:
        if page_index >= doc.page_count:
            text = ""
        else:
            text = doc[page_index].get_text()
    finally:
        doc.close()

    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    total = max(len(text.strip()), 1)
    return {
        "chars": len(text),
        "cjk_chars": cjk,
        "latin_chars": latin,
        "cjk_ratio": round(cjk / total, 4),
        "latin_ratio": round(latin / total, 4),
        "visible_placeholder_count": len(PLACEHOLDER_RE.findall(text)),
        "preview": " ".join(text.split())[:240],
    }


def text_layer_pdf_path(pdf_path: Path) -> Path:
    visual_safe_suffix = ".visual_safe"
    if pdf_path.suffix.lower() != ".pdf" or not pdf_path.stem.endswith(visual_safe_suffix):
        return pdf_path
    text_pdf = pdf_path.with_name(
        f"{pdf_path.stem[: -len(visual_safe_suffix)]}{pdf_path.suffix}"
    )
    return text_pdf if text_pdf.exists() else pdf_path


def run_one(
    pdf: Path,
    service: str,
    output_root: Path,
    pages: list[int] | None,
    args: argparse.Namespace,
) -> dict:
    run_dir = output_root / service / pdf.stem
    run_dir.mkdir(parents=True, exist_ok=True)
    page_index = pages[0] if pages else 0
    started = time.perf_counter()
    record = {
        "input_pdf": str(pdf),
        "service": service,
        "output_dir": str(run_dir),
        "pages": [page + 1 for page in pages] if pages else None,
    }
    try:
        result_files = translate(
            files=[str(pdf)],
            output=str(run_dir),
            pages=pages,
            lang_in=args.lang_in,
            lang_out=args.lang_out,
            service=service,
            thread=args.thread,
            engine=args.engine,
            fallback=True,
            layout_match=args.layout_match,
            visual_safe_pdf=args.visual_safe_pdf,
            ignore_cache=args.ignore_cache,
        )
        mono_pdf, dual_pdf = [Path(path) for path in result_files[0]]
        mono_text_pdf = text_layer_pdf_path(mono_pdf)
        dual_text_pdf = text_layer_pdf_path(dual_pdf)
        record.update(
            {
                "ok": True,
                "seconds": round(time.perf_counter() - started, 2),
                "mono_pdf": str(mono_pdf),
                "dual_pdf": str(dual_pdf),
                "mono_text_pdf": str(mono_text_pdf),
                "dual_text_pdf": str(dual_text_pdf),
                "mono_metrics": text_metrics(mono_text_pdf, page_index),
                "dual_metrics": text_metrics(dual_text_pdf, page_index),
                "mono_nonwhite_ratio": count_nonwhite_ratio(mono_pdf, page_index),
                "dual_nonwhite_ratio": count_nonwhite_ratio(dual_pdf, page_index),
            }
        )
    except Exception as exc:
        record.update(
            {
                "ok": False,
                "seconds": round(time.perf_counter() - started, 2),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        )
    return record


def write_markdown(records: Iterable[dict], path: Path) -> None:
    lines = [
        "# Free Translation Regression Report",
        "",
        "| Status | Service | Input | Seconds | CJK ratio | Latin ratio | Nonwhite | Notes |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for record in records:
        status = "OK" if record.get("ok") else "FAIL"
        input_name = Path(record["input_pdf"]).name
        if record.get("ok"):
            metrics = record["mono_metrics"]
            notes = metrics["preview"].replace("|", "\\|")
            lines.append(
                "| {status} | {service} | {input_name} | {seconds} | {cjk} | {latin} | {nonwhite} | {notes} |".format(
                    status=status,
                    service=record["service"],
                    input_name=input_name,
                    seconds=record["seconds"],
                    cjk=metrics["cjk_ratio"],
                    latin=metrics["latin_ratio"],
                    nonwhite=record["mono_nonwhite_ratio"],
                    notes=notes,
                )
            )
        else:
            notes = f"{record.get('error_type')}: {record.get('error')}".replace("|", "\\|")
            lines.append(
                f"| {status} | {record['service']} | {input_name} | {record['seconds']} | 0 | 0 | 0 | {notes} |"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-root", type=Path, default=ROOT / "pdf2zh_files")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=ROOT / "pdf2zh_files" / "free_translation_regression",
    )
    parser.add_argument("--services", default="free", help="Comma-separated services.")
    parser.add_argument("--pages", default="1", help="1-based page spec, e.g. 1,3-4.")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--lang-in", default="en")
    parser.add_argument("--lang-out", default="zh")
    parser.add_argument("--thread", type=int, default=1)
    parser.add_argument("--engine", choices=["babeldoc", "legacy"], default="babeldoc")
    parser.add_argument("--layout-match", choices=["original-box", "none"], default="original-box")
    parser.add_argument("--ignore-cache", action="store_true")
    parser.add_argument("--visual-safe-pdf", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    pages = parse_pages(args.pages)
    services = [service.strip() for service in args.services.split(",") if service.strip()]
    pdfs = find_source_pdfs(args.input_root)
    if args.limit:
        pdfs = pdfs[: args.limit]
    args.output_root.mkdir(parents=True, exist_ok=True)

    records = [
        run_one(pdf, service, args.output_root, pages, args)
        for pdf in pdfs
        for service in services
    ]
    json_path = args.output_root / "report.json"
    md_path = args.output_root / "report.md"
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(records, md_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    return 1 if any(not record.get("ok") for record in records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
