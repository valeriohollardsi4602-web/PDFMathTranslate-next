"""Check translated reflow outputs against an Elsevier-style submission checklist."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

import fitz


ROOT = Path(__file__).resolve().parents[1]
REFLOW_SCRIPT = ROOT / "scripts" / "reflow_translated_article.py"
SPEC = importlib.util.spec_from_file_location("reflow_translated_article", REFLOW_SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Cannot load {REFLOW_SCRIPT}")
reflow = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = reflow
SPEC.loader.exec_module(reflow)


def nonwhite_ratio(page: fitz.Page) -> float:
    pix = page.get_pixmap(matrix=fitz.Matrix(0.2, 0.2), alpha=False)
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


def pdf_metrics(pdf_path: Path) -> dict:
    doc = fitz.open(pdf_path)
    try:
        page_records = []
        text = ""
        for index, page in enumerate(doc, start=1):
            page_text = page.get_text()
            text += "\n" + page_text
            page_records.append(
                {
                    "page": index,
                    "chars": len(page_text),
                    "cjk_chars": len(re.findall(r"[\u4e00-\u9fff]", page_text)),
                    "latin_chars": len(re.findall(r"[A-Za-z]", page_text)),
                    "nonwhite_ratio": nonwhite_ratio(page),
                }
            )
    finally:
        doc.close()

    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    total = max(len(text.strip()), 1)
    return {
        "page_count": len(page_records),
        "chars": len(text),
        "cjk_chars": cjk,
        "latin_chars": latin,
        "cjk_ratio": round(cjk / total, 4),
        "latin_ratio": round(latin / total, 4),
        "blank_pages": [
            record["page"] for record in page_records if record["nonwhite_ratio"] < 0.003
        ],
        "low_text_pages": [record["page"] for record in page_records if record["chars"] < 40],
        "pages": page_records,
    }


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def check_output_dir(output_dir: Path) -> dict:
    pdf_path = output_dir / "translated_reflow_journal.pdf"
    tex_path = output_dir / "translated_reflow_journal.tex"
    docx_path = output_dir / "translated_reflow.docx"
    md_path = output_dir / "translated_reflow.md"
    report_path = output_dir / "reflow_report.json"
    log_path = output_dir / "translated_reflow_journal.log"

    tex = read_text(tex_path)
    log = read_text(log_path)
    report = {}
    if report_path.exists():
        report = json.loads(read_text(report_path))

    pdf_report = pdf_metrics(pdf_path) if pdf_path.exists() else {}
    source_translated = Path(report.get("translated_pdf", "")) if report.get("translated_pdf") else None
    untranslated_pages = (
        reflow.find_untranslated_body_pages(source_translated)
        if source_translated and source_translated.exists()
        else []
    )
    placeholder_pages = reflow.find_placeholder_glyph_pages(pdf_path) if pdf_path.exists() else []
    overfull_count = len(re.findall(r"Overfull \\\\hbox", log))
    warnings = []
    if not pdf_path.exists():
        warnings.append("missing_pdf")
    if not docx_path.exists():
        warnings.append("missing_docx")
    if not md_path.exists():
        warnings.append("missing_markdown")
    if "Horticulture Research" in tex or "Postharvest Biology" in tex:
        warnings.append("stale_sample_journal_header")
    if r"\usepackage{multicol}" in tex:
        warnings.append("not_single_column")
    if r"\linenumbers" not in tex:
        warnings.append("missing_line_numbers")
    if untranslated_pages:
        warnings.append("untranslated_body_pages")
    if placeholder_pages:
        warnings.append("placeholder_glyphs")
    if pdf_report.get("blank_pages"):
        warnings.append("blank_pages")
    if overfull_count > 15:
        warnings.append("many_overfull_boxes")
    if pdf_report.get("latin_ratio", 0) > 0.55 and pdf_report.get("cjk_ratio", 0) < 0.25:
        warnings.append("high_english_residue")

    return {
        "output_dir": str(output_dir),
        "pdf_path": str(pdf_path) if pdf_path.exists() else None,
        "docx_path": str(docx_path) if docx_path.exists() else None,
        "markdown_path": str(md_path) if md_path.exists() else None,
        "tex_path": str(tex_path) if tex_path.exists() else None,
        "source_pdf": report.get("source_pdf"),
        "translated_pdf": report.get("translated_pdf"),
        "paragraph_count": report.get("paragraph_count", 0),
        "figure_count": report.get("figure_count", 0),
        "pdf_metrics": pdf_report,
        "untranslated_body_pages": untranslated_pages,
        "placeholder_glyph_pages": placeholder_pages,
        "overfull_hbox_count": overfull_count,
        "elsevier_submission_checks": {
            "single_column": r"\usepackage{multicol}" not in tex,
            "line_numbers": r"\linenumbers" in tex,
            "editable_docx": docx_path.exists(),
            "latex_source": tex_path.exists(),
            "no_sample_journal_header": "Horticulture Research" not in tex
            and "Postharvest Biology" not in tex,
            "references_heading_present": "参考文献" in tex or "References" in tex,
            "figures_numbered": all(
                (figure.get("caption") or "").startswith(f"图{figure.get('index')}.")
                for figure in report.get("figures", [])
            ),
        },
        "warnings": warnings,
        "status": "PASS" if not warnings else "REVIEW",
    }


def find_output_dirs(root: Path) -> list[Path]:
    return sorted({path.parent for path in root.rglob("translated_reflow_journal.pdf")})


def write_markdown(records: list[dict], path: Path) -> None:
    lines = [
        "# Elsevier Submission Quality Report",
        "",
        "| Status | Output | Pages | CJK ratio | Latin ratio | Figures | Overfull | Warnings |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for record in records:
        metrics = record.get("pdf_metrics", {})
        warnings = ", ".join(record["warnings"]) or "none"
        lines.append(
            "| {status} | {name} | {pages} | {cjk} | {latin} | {figures} | {overfull} | {warnings} |".format(
                status=record["status"],
                name=Path(record["output_dir"]).name,
                pages=metrics.get("page_count", 0),
                cjk=metrics.get("cjk_ratio", 0),
                latin=metrics.get("latin_ratio", 0),
                figures=record.get("figure_count", 0),
                overfull=record.get("overfull_hbox_count", 0),
                warnings=warnings.replace("|", "\\|"),
            )
        )
    lines.extend(
        [
            "",
            "Checklist basis: Elsevier initial submissions generally accept a manuscript PDF for review, while journals may require editable source files; use the journal Guide for Authors as the final authority.",
            "This local check verifies single-column manuscript layout, line numbering, editable DOCX/LaTeX source, non-empty pages, translation coverage, and stale sample metadata removal.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_dirs = find_output_dirs(args.root)
    records = [check_output_dir(output_dir) for output_dir in output_dirs]
    json_path = args.output_json or args.root / "elsevier_quality_report.json"
    md_path = args.output_md or args.root / "elsevier_quality_report.md"
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(records, md_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    return 1 if any(record["status"] != "PASS" for record in records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
