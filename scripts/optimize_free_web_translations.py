"""Post-process free web PDF translations into cleaner reading copies.

This script deliberately keeps the layout-preserved PDFs untouched. It extracts
text from the accepted mono translated PDFs, removes common publisher/header
artifacts, normalizes terminology, and writes clean Markdown/DOCX companions
plus a QA report for manual review.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape

try:
    import fitz
except ImportError as exc:  # pragma: no cover - environment guard
    raise SystemExit("PyMuPDF/fitz is required to run this script.") from exc


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = ROOT / "pdf2zh_files"
DEFAULT_OUTPUT_DIR = ROOT / "pdf2zh_files" / "optimized_free_web_translations"


@dataclass(frozen=True)
class Paper:
    index: int
    title: str
    service: str

    @property
    def stem(self) -> str:
        return f"paper{self.index}"

    @property
    def output_prefix(self) -> str:
        return f"{self.index:02d}_{self.title}_{self.service}"


PAPERS = [
    Paper(1, "细胞表面受限DNAzyme协调-促进精确细胞鉴定", "FreeCombo"),
    Paper(2, "新型DNA纳米花生物传感技术迈向新一代分子诊断", "Google"),
    Paper(3, "模块化DNA水凝胶疫苗_优化纳米佐剂和肿瘤靶向", "Google"),
    Paper(4, "无标签磷酸转移DNA酶_流感病毒现场检测", "Google"),
    Paper(5, "DNA纳米材料融合快速乳腺癌诊断", "Google"),
    Paper(6, "滚环DNA酶反馈编程自主指数扩增", "Bing"),
    Paper(7, "透明质酸包覆DNA纳米花_胰腺癌基因治疗", "Bing"),
]


SOURCE_OVERRIDES = {
    # The Bing layout PDF is cleaner on the first page but leaves many body
    # paragraphs untranslated. The earlier free-combo round has much better
    # Chinese coverage, so use it as the reading-copy base and repair its
    # common MT terminology below.
    1: ROOT
    / "pdf2zh_files"
    / "free_translation_rounds"
    / "paper1.no_watermark.zh.mono.free.pdf",
}


GLOSSARY_ROWS = [
    ("DNAzyme", "DNAzyme（DNA酶）", "首次或标题处保留英文缩写，正文统一为 DNAzyme"),
    ("DNA nanoflower / DNF", "DNA纳米花（DNF）", "DNF 统一大写"),
    ("rolling circle amplification / RCA", "滚环扩增（RCA）", "避免“滚圈循环”等误译"),
    ("ctDNA", "循环肿瘤DNA（ctDNA）", "保留缩写"),
    ("homogeneous", "均相", "检测平台语境不用“同质”"),
    ("in vivo / in vitro", "体内 / 体外", "避免“内部/外围”"),
    ("programmability", "可编程性", "避免“惯性性”等错译"),
    ("false-positive output", "假阳性输出", "避免“假手术”等错译"),
    ("point-of-care testing / POCT", "即时检测（POCT）", "统一术语"),
    ("immunogenic cell death / ICD", "免疫原性细胞死亡（ICD）", "保留缩写"),
    ("tumor microenvironment / TME", "肿瘤微环境（TME）", "保留缩写"),
]


REPLACEMENTS = [
    (re.compile(r"\b[Dd][Nn][Ff]\b"), "DNF"),
    (re.compile(r"DNA\s*纳米花\s*\(\s*dnf\s*\)", re.I), "DNA纳米花（DNF）"),
    (re.compile(r"DNA\s*nanoflower\s*\(\s*dnf\s*\)", re.I), "DNA纳米花（DNF）"),
    (re.compile(r"(?<!聚合)DNA\s*酶"), "DNAzyme"),
    (re.compile(r"DNAzymes"), "DNAzyme"),
    (re.compile(r"DNAzyme\s*协调"), "DNAzyme 协调"),
    (re.compile(r"滚圈循环|滚圈扩增"), "滚环扩增"),
    (re.compile(r"指数放大"), "指数扩增"),
    (re.compile(r"同质双信号|同质双"), "均相双"),
    (re.compile(r"同质检测|同质平台|同质荧光"), "均相检测"),
    (re.compile(r"均质免提取|同质免提取"), "均相免提取"),
    (re.compile(r"内部和外围检测|内部和外部检测"), "体内和体外检测"),
    (re.compile(r"惯性性"), "可编程性"),
    (re.compile(r"分子识别辅助反应"), "分子识别刺激响应"),
    (re.compile(r"电子位移能力"), "电子转移能力"),
    (re.compile(r"逻辑损伤"), "逻辑运算"),
    (re.compile(r"可修复的精准细胞鉴定"), "可行的精确细胞鉴定"),
    (re.compile(r"细胞表面确定的?DNAzyme"), "细胞表面受限的 DNAzyme"),
    (re.compile(r"通用DNA\s*序列"), "通用DNA探针"),
    (re.compile(r"芭芭拉由"), "同时避免由"),
    (re.compile(r"假手术"), "假阳性输出"),
    (re.compile(r"相时的准确性"), "相当的准确性"),
    (re.compile(r"此前的识别能力"), "优越的识别能力"),
    (re.compile(r"突发细胞"), "癌细胞"),
    (re.compile(r"流式\s*细胞其术"), "流式细胞术"),
    (re.compile(r"误报率高"), "假阳性率更低"),
    (re.compile(r"基于模型体的逻辑设备"), "基于适配体的逻辑设备"),
    (re.compile(r"肤色细胞"), "白血病细胞"),
    (re.compile(r"显着"), "显著"),
    (re.compile(r"抽象的"), "摘要"),
    (re.compile(r"^摘要的[:：]?", re.M), "摘要："),
    (re.compile(r"^介绍$", re.M), "引言"),
    (re.compile(r"^Introduction$", re.M), "引言"),
    (re.compile(r"ABSTRACT[:：]?", re.I), "摘要："),
    (re.compile(r"Keywords?[:：]?", re.I), "关键词："),
    (re.compile(r"dual circulating tumor DNA", re.I), "双循环肿瘤DNA"),
    (re.compile(r"DNA nanohydrogel", re.I), "DNA纳米水凝胶"),
    (re.compile(r"DNA@Cu2\+\s*nanoshpere", re.I), "DNA@Cu2+纳米球"),
    (re.compile(r"homogeneous\s+fluorescence", re.I), "均相荧光"),
    (re.compile(r"homogeneous\s+uorescenc\s*e", re.I), "均相荧光"),
    (re.compile(r"breast cancer profiling", re.I), "乳腺癌分析"),
    (re.compile(r"■\s*AUTHOR INFORMATION", re.I), "作者信息"),
    (re.compile(r"\bAUTHOR INFORMATION\b", re.I), "作者信息"),
    (re.compile(r"uorescenc\s*e", re.I), "fluorescence"),
    (re.compile(r"ampli\s*cation", re.I), "amplification"),
    (re.compile(r"speci\s*c", re.I), "specific"),
    (re.compile(r"pro\s*ling", re.I), "profiling"),
    (re.compile(r"identi\s*cation", re.I), "identification"),
    (re.compile(r"\bRT\s*-\s*qPCR\b", re.I), "RT-qPCR"),
    (re.compile(r"\s+"), " "),
]


NOISE_PATTERNS = [
    re.compile(r"^Downloaded via ", re.I),
    re.compile(r"^See https?://pubs\.acs\.org/", re.I),
    re.compile(r"^(Article Recommendations|Supporting Information|Read Online|ACCESS|Metrics & More)$", re.I),
    re.compile(r"^How to cite:", re.I),
    re.compile(r"^如何引用[:：]", re.I),
    re.compile(r"^Cite This:", re.I),
    re.compile(r"^在线阅读$", re.I),
    re.compile(r"^使用权$", re.I),
    re.compile(r"^指标及更多$", re.I),
    re.compile(r"^研究文章$", re.I),
    re.compile(r"^Research Article$", re.I),
    re.compile(r"^Review$", re.I),
    re.compile(r"^Article$", re.I),
    re.compile(r"^Analytical Chemistry$", re.I),
    re.compile(r"^Very Important Paper$", re.I),
    re.compile(r"^(www\.|https?://doi\.org/|doi\.org/)", re.I),
    re.compile(r"(www\.advmat\.de|www\.afm-journal\.de|www\.acsnano\.org)", re.I),
    re.compile(r"^Advanced Functional Materials[,，]?\s*20\d{2}", re.I),
    re.compile(r"^ACS Nano\s+20\d{2}", re.I),
    re.compile(r"^J\. Am\. Chem\. Soc\.\s+20\d{2}", re.I),
    re.compile(r"^Angew\. Chem\. Int\. Ed\.\s+20\d{2}", re.I),
    re.compile(r"^Trends in Biotechno\s*logy$", re.I),
    re.compile(r"^©\s*\d{4}", re.I),
    re.compile(r"^\d+\s+(共|of|中\s*的)\s*\d+", re.I),
    re.compile(r"^\d+\s*/\s*\d+$"),
]


SPACED_PREFIX_PATTERNS = [
    re.compile(
        r"^O\s*A\s*s\s+a\s*r\s*e\s+g\s*o\s*v\s*e\s*r\s*n\s*e\s*d\s+b\s*y\s+t\s*h\s*e\s+a\s*p\s*p\s*l\s*i\s*c\s*a\s*b\s*l\s*e\s+C\s*r\s*e\s*a\s*t\s*i\s*v\s*e\s+C\s*o\s*m\s*m\s*o\s*n\s*s\s+L\s*i\s*c\s*e\s*n\s*s\s*e?\s*",
        re.I,
    ),
    re.compile(
        r"^O\s*A\s*文\s*章\s*受\s*适\s*用\s*的\s*创\s*作\s*共\s*用\s*许\s*可\s*协\s*议\s*C\s*r\s*e\s*a\s*t\s*i\s*v\s*e\s+C\s*o\s*m\s*m\s*o\s*n\s*s\s+L\s*i\s*c\s*e\s*n\s*s\s*e?\)?\s*约\s*束\s*",
        re.I,
    ),
]


HEADING_PATTERNS = [
    re.compile(r"^(摘要|关键词|引言|简介|结论|讨论|材料与方法|方法|结果|参考文献|致谢)[:：]?$"),
    re.compile(r"^\d+(\.\d+)*\s+[\u4e00-\u9fffA-Za-z].{0,80}$"),
    re.compile(r"^图\s*\d+\."),
    re.compile(r"^表\s*\d+\."),
]


def extract_pages(pdf_path: Path) -> list[str]:
    doc = fitz.open(pdf_path)
    try:
        return [page.get_text() for page in doc]
    finally:
        doc.close()


def normalize_line(line: str) -> tuple[str, dict[str, int]]:
    stats: dict[str, int] = {}
    line = (
        line.replace("\u00ad", "")
        .replace("‐", "-")
        .replace("−", "-")
        .replace("–", "-")
        .replace("“", '"')
        .replace("”", '"')
        .replace("‘", "'")
        .replace("’", "'")
        .strip()
    )
    line = strip_spaced_prefixes(line)
    for pattern, replacement in REPLACEMENTS:
        line, count = pattern.subn(replacement, line)
        if count:
            stats[pattern.pattern] = stats.get(pattern.pattern, 0) + count
    line = re.sub(r"\s+([,.;:!?，。；：！？])", r"\1", line)
    line = re.sub(r"([（(])\s+", r"\1", line)
    line = re.sub(r"\s+([）)])", r"\1", line)
    return line.strip(), stats


def strip_spaced_prefixes(text: str) -> str:
    for pattern in SPACED_PREFIX_PATTERNS:
        text = pattern.sub("", text).strip()
    return text


def is_noise_line(line: str) -> bool:
    if not line:
        return True
    compact = line.strip()
    if len(compact) <= 2 and re.fullmatch(r"[\W_]+", compact):
        return True
    collapsed = re.sub(r"\s+", "", compact).lower()
    spaced_noise_markers = (
        "downloadedfrom",
        "wileyonlinelibrary",
        "termsandconditions",
        "rulesofuse",
        "creativecommonslicense",
        "advancedonlinelibrary",
        "onlinelibrary.wiley.com",
    )
    if any(marker in collapsed for marker in spaced_noise_markers):
        return True
    return any(pattern.search(compact) for pattern in NOISE_PATTERNS)


def is_heading(line: str) -> bool:
    compact = line.strip()
    return any(pattern.match(compact) for pattern in HEADING_PATTERNS)


def likely_paragraph_end(line: str) -> bool:
    return bool(re.search(r"[。！？；.!?;]([)\]）】\"']*)$", line))


def clean_text(pages: Iterable[str]) -> tuple[str, dict]:
    paragraphs: list[str] = []
    current: list[str] = []
    replacement_stats: dict[str, int] = {}
    removed_lines: list[str] = []

    def flush() -> None:
        nonlocal current
        if current:
            paragraph = " ".join(current).strip()
            paragraph = re.sub(r"\s+", " ", paragraph)
            paragraph = strip_spaced_prefixes(paragraph)
            if paragraph:
                if is_noise_line(paragraph):
                    removed_lines.append(paragraph)
                else:
                    paragraphs.append(paragraph)
            current = []

    for page_text in pages:
        for raw_line in page_text.splitlines():
            line, stats = normalize_line(raw_line)
            for key, count in stats.items():
                replacement_stats[key] = replacement_stats.get(key, 0) + count
            if is_noise_line(line):
                if line:
                    removed_lines.append(line)
                continue
            if is_heading(line):
                flush()
                paragraphs.append(line)
                continue
            current.append(line)
            if likely_paragraph_end(line) or len(" ".join(current)) > 420:
                flush()
        flush()

    text = "\n\n".join(paragraphs)
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    report = {
        "paragraphs": len(paragraphs),
        "removed_line_count": len(removed_lines),
        "removed_line_examples": removed_lines[:20],
        "replacement_stats": replacement_stats,
    }
    return text, report


def text_metrics(text: str) -> dict:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    real_badglyph = sum(1 for char in text if ord(char) in (0xFFFD, 0x25A1))
    english_lines = [
        line.strip()
        for line in text.splitlines()
        if len(line.strip()) > 80
        and len(re.findall(r"[A-Za-z]", line))
        / max(len(re.sub(r"\s+", "", line)), 1)
        > 0.55
    ]
    return {
        "chars": len(text),
        "cjk_chars": cjk,
        "latin_chars": latin,
        "real_badglyph": real_badglyph,
        "english_heavy_line_count": len(english_lines),
        "english_heavy_examples": english_lines[:10],
    }


def markdown_for_paper(paper: Paper, clean: str, source_pdf: Path, report: dict) -> str:
    service_note = f"免费 Web 前端翻译服务：{paper.service}"
    header = [
        f"# {paper.title}",
        "",
        f"- 来源文件：`{source_pdf.name}`",
        f"- {service_note}",
        f"- 后处理时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 清理页眉/页脚/下载声明：{report['removed_line_count']} 行",
        "",
        "## 正文",
        "",
    ]
    return "\n".join(header) + clean


def write_docx(path: Path, title: str, paragraphs: list[str]) -> None:
    def paragraph_xml(text: str, style: str | None = None) -> str:
        style_xml = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{style_xml}<w:r><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"

    body = [
        paragraph_xml(title, "Title"),
    ]
    for paragraph in paragraphs:
        if not paragraph.strip():
            continue
        style = "Heading1" if is_heading(paragraph.strip()) else None
        body.append(paragraph_xml(paragraph.strip(), style))

    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    {''.join(body)}
    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>
  </w:body>
</w:document>
"""
    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/><w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="SimSun" w:hAnsi="Times New Roman"/><w:sz w:val="22"/></w:rPr></w:style>
  <w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:rPr><w:b/><w:rFonts w:ascii="Times New Roman" w:eastAsia="SimHei" w:hAnsi="Times New Roman"/><w:sz w:val="32"/></w:rPr></w:style>
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>
</w:styles>
"""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""
    doc_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/styles.xml", styles_xml)


def write_glossary(path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["term", "preferred_translation", "note"])
        writer.writerows(GLOSSARY_ROWS)


def write_summary(records: list[dict], output_dir: Path) -> None:
    json_path = output_dir / "optimization_report.json"
    md_path = output_dir / "optimization_report.md"
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Free Web Translation Optimization Report",
        "",
        "| # | Service | Paragraphs | Removed lines | Replacements | CJK | Latin | English-heavy lines | Bad glyphs |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for record in records:
        replacements = sum(record["clean_report"]["replacement_stats"].values())
        metrics = record["metrics"]
        lines.append(
            "| {index} | {service} | {paragraphs} | {removed} | {replacements} | {cjk} | {latin} | {english_lines} | {bad} |".format(
                index=record["index"],
                service=record["service"],
                paragraphs=record["clean_report"]["paragraphs"],
                removed=record["clean_report"]["removed_line_count"],
                replacements=replacements,
                cjk=metrics["cjk_chars"],
                latin=metrics["latin_chars"],
                english_lines=metrics["english_heavy_line_count"],
                bad=metrics["real_badglyph"],
            )
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Original layout-preserved PDFs were not modified.",
            "- The cleaned DOCX/Markdown files are reading copies produced from the accepted mono text PDFs.",
            "- English-heavy lines usually indicate affiliations, citations, keywords, or remaining machine-translation residue; review examples in the JSON report.",
        ]
    )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def optimize(source_dir: Path, output_dir: Path) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("*_cleaned.md", "*_cleaned.docx"):
        for stale_path in output_dir.glob(pattern):
            stale_path.unlink()
    records: list[dict] = []
    for paper in PAPERS:
        source_pdf = SOURCE_OVERRIDES.get(
            paper.index, source_dir / f"{paper.stem}.no_watermark.zh.mono.pdf"
        )
        if not source_pdf.exists():
            records.append(
                {
                    "index": paper.index,
                    "service": paper.service,
                    "source_pdf": str(source_pdf),
                    "status": "missing",
                }
            )
            continue

        pages = extract_pages(source_pdf)
        clean, clean_report = clean_text(pages)
        metrics = text_metrics(clean)
        markdown = markdown_for_paper(paper, clean, source_pdf, clean_report)
        md_path = output_dir / f"{paper.output_prefix}_cleaned.md"
        docx_path = output_dir / f"{paper.output_prefix}_cleaned.docx"
        md_path.write_text(markdown, encoding="utf-8")
        write_docx(docx_path, paper.title, markdown.splitlines())

        records.append(
            {
                "index": paper.index,
                "title": paper.title,
                "service": paper.service,
                "source_pdf": str(source_pdf),
                "markdown": str(md_path),
                "docx": str(docx_path),
                "page_count": len(pages),
                "clean_report": clean_report,
                "metrics": metrics,
                "status": "ok",
            }
        )

    write_glossary(output_dir / "term_glossary.csv")
    write_summary(records, output_dir)
    return records


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    records = optimize(args.source_dir, args.output_dir)
    ok_count = sum(1 for record in records if record.get("status") == "ok")
    print(f"Optimized {ok_count}/{len(records)} papers.")
    print(f"Output: {args.output_dir}")
    return 0 if ok_count == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
