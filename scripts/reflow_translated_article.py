"""Build an editable Word reflow from an existing translated PDF and source figures."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import unicodedata
import urllib.parse
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

import fitz


PANDOC_DATA_DIR = Path(__file__).resolve().parent / "pandoc_data"

SECTION_TITLES = {
    "摘要",
    "引言",
    "结果",
    "讨论",
    "材料与方法",
    "方法",
    "结论",
    "参考文献",
    "致谢",
}

ENGLISH_HEADING_TRANSLATIONS = {
    "Meta-analysis": "Meta分析",
    "Inclusion of characteristic variables": "特征变量纳入",
    "Model selection": "模型选择",
    "Training models": "模型训练",
    "Vase life and relative fresh weight of cut roses": "切花玫瑰瓶插寿命与相对鲜重",
    "Ethylene content measurement": "乙烯含量测定",
    "Statistical analysis": "统计分析",
    "Pulse treatmentVase solution treatment": "",
    "荟萃分析Data extraction": "数据提取",
    "验证实验Experimental group settings": "验证实验分组设置",
    "Experimental design and cut flowers treatment": "实验设计与切花处理",
    "Experimental design and cut owers treatment": "实验设计与切花处理",
    "Morphological observation and water balance": "形态观察与水分平衡",
    "Crimson pigment content detection": "绯红色素含量检测",
    "Cell viability observation": "细胞活力观察",
    "Relative membrane permeability determination": "相对膜透性测定",
    "Antioxidant observation of fresh-cut flowers": "鲜切花抗氧化能力观察",
    "Antioxidant observation of fresh-cut owers": "鲜切花抗氧化能力观察",
    "Antibacterial observation of fresh-cut flowers": "鲜切花抗菌作用观察",
    "Antibacterial observation of fresh-cut owers": "鲜切花抗菌作用观察",
    "Observation of the flower stem bases": "花茎基部观察",
    "Observation of the ower stem bases": "花茎基部观察",
    "Measurement of ethylene contents in petals": "花瓣乙烯含量测定",
    "Real-time quantitative PCR (RT-qPCR) analysis": "实时荧光定量PCR (RT-qPCR) 分析",
    "Effect of SNP on the morphology characteristics of fresh cut roses": "SNP 对鲜切玫瑰形态特征的影响",
    "Impact of SNP on hydration dynamics in fresh cut flowers": "SNP 对鲜切花水分动态的影响",
    "Impact of SNP on hydration dynamics in fresh cut owers": "SNP 对鲜切花水分动态的影响",
    "Cell viability assessment results of fresh cut flowers": "鲜切花细胞活力评估结果",
    "Cell viability assessment results of fresh cut owers": "鲜切花细胞活力评估结果",
    "Effect of SNP on antioxidative capacity in fresh cut flowers": "SNP 对鲜切花抗氧化能力的影响",
    "Effect of SNP on antioxidative capacity in fresh cut owers": "SNP 对鲜切花抗氧化能力的影响",
    "Microbial culture analysis of bacteria from flower stem bases": "花茎基部细菌的微生物培养分析",
    "Microbial culture analysis of bacteria from ower stem bases": "花茎基部细菌的微生物培养分析",
    "Microstructural analysis of stem base cross-sections using stereomicroscopy and SEM": "利用体视显微镜和扫描电镜分析茎基部横切面的微观结构",
    "Identification of characteristic peaks and quantitative analysis of FTIR spectral data": "FTIR 光谱数据特征峰识别与定量分析",
    "Identi cation of characteristic peaks and quantitative analysis ofFTIR spectral data": "FTIR 光谱数据特征峰识别与定量分析",
    "Ethylene contents in cut rose petals": "切花玫瑰花瓣中的乙烯含量",
    "Gene expression levels analysis results using RT-QPCR": "RT-qPCR 基因表达水平分析结果",
    "Correlation analysis results": "相关性分析结果",
    "Optimal concentration of SNP prolonged the vase life and enhancedthe retention of crimson pigment content in fresh cut roses": "最适 SNP 浓度延长鲜切玫瑰瓶插寿命并增强绯红色素保持",
    "Application of SNP at optimal concentrations significantly enhancedthe antioxidant capacity of fresh cut roses": "最适浓度 SNP 处理显著增强鲜切玫瑰的抗氧化能力",
    "Application of SNP at optimal concentrations signi cantly enhancedthe antioxidant capacity of fresh cut roses": "最适浓度 SNP 处理显著增强鲜切玫瑰的抗氧化能力",
    "Application of SNP at optimal concentrations significantly improvedthe water balance in fresh cut roses, primarily through their": "最适浓度 SNP 处理显著改善鲜切玫瑰的水分平衡",
    "Application of SNP at optimal concentrations signi cantly improvedthe water balance in fresh cut roses, primarily through their": "最适浓度 SNP 处理显著改善鲜切玫瑰的水分平衡",
    "Suitable concentration of SNP reduced ethylene yield by suppressingthe expression level of ethylene relative genes in petals": "适宜浓度 SNP 通过抑制花瓣乙烯相关基因表达降低乙烯生成",
}

EXTRA_ENGLISH_HEADING_TRANSLATIONS = {
    "Materials": "材料",
    "Synthesis of QECS": "QECS 合成",
    "Synthesis of OPUL": "OPUL 合成",
    "Synthesis of CA@ZnNPs": "CA@ZnNPs 合成",
    "Preparation of the Q/O/Zn hydrogel": "Q/O/Zn 水凝胶制备",
    "Characterization of hydrogel": "水凝胶表征",
    "Characterization of CA@ZnNPs": "CA@ZnNPs 表征",
    "X-ray photoelectron spectroscopy (XPS) of Q/O/Zn hydrogel": "Q/O/Zn 水凝胶的 X 射线光电子能谱（XPS）",
    "Microstructure and EDS energy spectrum analysis": "微观结构与 EDS 能谱分析",
    "Rheology of hydrogels": "水凝胶流变学",
    "Assay for anti-oxidation activities": "抗氧化活性测定",
    "Antibacterial assay for hydrogel": "水凝胶抗菌试验",
    "Biosafety evaluation": "生物安全性评价",
    "Fruit preservation performance": "水果保鲜性能",
    "FT-IR and 1H NMR": "FT-IR 和 1H NMR",
    "XPS spectrum of the Q/O/Zn hydrogel": "Q/O/Zn 水凝胶的 XPS 光谱",
    "Adhesion, shape adaptation, and self-healing of the Q/O/Znhydrogel": "Q/O/Zn 水凝胶的黏附、自适应形变与自愈性能",
    "Micro-morphology and elemental distribution of the hydrogel (SEM-EDS)": "水凝胶的微观形貌与元素分布（SEM-EDS）",
    "Rheological behavior of hydrogels": "水凝胶流变行为",
    "Antioxidant activity of hydrogels": "水凝胶抗氧化活性",
    "Biocompatibility of hydrogels": "水凝胶生物相容性",
    "Antibacterial activity of hydrogels": "水凝胶抗菌活性",
    "Preservation of fruits": "水果保鲜",
}

ENGLISH_HEADING_TRANSLATIONS.update(EXTRA_ENGLISH_HEADING_TRANSLATIONS)

DEFAULT_CHINESE_FIGURE_CAPTIONS = {
    1: (
        "图1. 四类影响因素下八项生理参数效应量及95%置信区间的森林图。"
        "横坐标表示相对于对照组的相对变化百分比，并以响应比(RR)计算。"
        "水平线表示各亚组效应量及其置信区间，区间越短表示估计越精确；"
        "垂直线0%表示无效应。水平线与垂直线相交表示无显著效应，位于左侧表示负效应，"
        "位于右侧表示正效应。*P < 0.05，**P < 0.01。每条水平线右侧标注样本量(n)。"
        "(a)瓶插寿命；(b)相对鲜重(RFW)；(c)SOD；(d)CAT；(e)POD；"
        "(f)花径；(g)乙烯含量；(h)MDA。"
    ),
    2: (
        "图2. 八项生理参数lnRR的皮尔逊相关性热图与线性关系散点图。"
        "方框大小表示分析所纳入的实验数量。皮尔逊相关系数越接近1表示正相关性越强，"
        "越接近-1表示负相关性越强。P < 0.05 表示具有统计学显著性。"
        "*P < 0.05，**P < 0.01。R2 表示线性拟合结果中的拟合优度。"
    ),
    3: (
        "图3. 八个参数的lnRR之间的线性关系图。P < 0.05表示统计学显著性。"
        "R2表示线性拟合结果中的拟合优度。"
    ),
    4: (
        "图4. 基于机器学习构建的八项参数lnRR最优预测模型及其SHAP值。"
        "(a)瓶插寿命；(b)RFW；(c)CAT；(d)MDA；(e)SOD；(f)花径；"
        "(g)POD；(h)乙烯含量。(a)和(b)采用人工神经网络(ANN)，"
        "(c)和(d)采用支持向量回归(SVR)，(e)采用K近邻(KNN)，"
        "(f)、(g)和(h)采用二次多项式回归(PR_2)。R2表示拟合优度；MSE表示均方误差。"
    ),
    5: (
        "图5. 使用最佳性能模型预测缺失值后的t-SNE分析。"
        "(a)基于物种类型。(b)基于防腐剂类型。椭圆基于95%置信水平构建。"
    ),
    6: (
        "图6. 不同处理组切花玫瑰(R. hybrida L. cv. Carola)在第0、1、4、7、10和13天的俯视图。"
        "俯视图中虚线表示此处进行了脉冲处理。分别于第1、4、7、10天测定不同处理组鲜切玫瑰的八项"
        "生理指标(瓶插寿命、CAT、POD、SOD、MDA、乙烯含量、花径和RFW)。采用单因素方差分析(ANOVA)"
        "分析同一天九个处理组间各参数的差异显著性，随后进行Tukey真实显著差异检验。瓶插寿命、RFW"
        "和花径测试采用五次重复(n = 5)。其余指标测试采用三次重复(n = 3)。标有不同字母的箱线图表示"
        "同一天处理组间存在显著差异(P < 0.05)。箱线图展示了均值(加粗水平线)、上下四分位数(箱体)"
        "和标准差(须线)。各参数中同一处理组不同天数的箱线图均值通过蓝色连线连接。"
    ),
}

FRESH_CUT_PRESERVATION_TITLE_MARKERS = (
    "鲜切花采后保鲜效果与优化策略",
)


def build_mojibake_literal_repairs() -> dict[str, str]:
    """Map common mistaken decodings of fixed Chinese UI/article literals."""
    repairs: dict[str, str] = {}
    literals = SECTION_TITLES | {
        "关键词",
        "关键字",
        "图",
        *FRESH_CUT_PRESERVATION_TITLE_MARKERS,
    }
    for literal in literals:
        utf8 = literal.encode("utf-8")
        for mistaken_encoding in ("gbk", "latin1"):
            broken = utf8.decode(mistaken_encoding, errors="replace")
            if broken != literal:
                repairs[broken] = literal
    return repairs


MOJIBAKE_LITERAL_REPAIRS = build_mojibake_literal_repairs()


LATIN_MAIN_FONT_FALLBACKS = (
    "Times New Roman",
    "Cambria",
    "TeX Gyre Termes",
    "Latin Modern Roman",
)

LATIN_EXT_FONT_FALLBACKS = (
    "Times New Roman",
    "Cambria",
    "TeX Gyre Termes",
    "Noto Serif",
    "Latin Modern Roman",
)

LATIN_EXTENDED_CHARS = (
    "ł",
    "ę",
    "Ł",
    "ś",
    "Ś",
    "ń",
    "Ń",
    "ż",
    "Ż",
    "ź",
    "Ź",
    "ć",
    "Ć",
    "ą",
    "Ą",
    "ó",
    "Ó",
    "ı",
    "İ",
)


@dataclass
class FigureAsset:
    index: int
    page: int
    xref: int
    width: int
    height: int
    path: str
    caption: str = ""


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = remove_control_characters(text)
    text = restore_known_chinese_literals(text)
    text = re.sub(r"\{v\s*\|\s*\*\}", "", text)
    text = re.sub(r"\{v\*\}", "", text)
    text = re.sub(r"【\d+†L\d+(?:-L?\d+)?】", "", text)
    text = text.replace("∗", "*")
    text = text.replace("代表屁用于", "代表用于")
    text = text.replace("◦°C", "°C")
    text = strip_inline_latin_ocr_noise(text)
    text = re.sub(r"[ \t]+", " ", text)
    return restore_chinese_punctuation(text.strip())


def restore_known_chinese_literals(text: str) -> str:
    for broken, readable in MOJIBAKE_LITERAL_REPAIRS.items():
        text = text.replace(broken, readable)
    return text


def remove_control_characters(text: str) -> str:
    return "".join(
        char
        for char in text
        if char in {"\n", "\t"} or unicodedata.category(char)[0] != "C"
    )


def strip_inline_latin_ocr_noise(text: str) -> str:
    """Remove glued OCR fragments from chart labels without touching normal terms."""
    original = text

    def replace_run(match: re.Match[str]) -> str:
        run = match.group(0)
        letters = [char for char in run if char.isalpha()]
        lower_ratio = sum(char.islower() for char in letters) / max(len(letters), 1)
        if len(run) >= 18 and lower_ratio >= 0.75:
            return ""
        return run

    text = re.sub(r"(?<![A-Za-z])[A-Za-z]{18,}(?:\([a-z]\))?", replace_run, text)
    if text != original:
        text = re.sub(r"[ ,，;；:：()（）<>∗*.\-]+$", "", text).strip()
        cjk_positions = [match.start() for match in re.finditer(r"[\u4e00-\u9fff]", text)]
        if cjk_positions:
            first_cjk = cjk_positions[0]
            last_cjk = cjk_positions[-1]
            if re.search(r"[a-z]{8,}", text[:first_cjk]):
                text = text[first_cjk:]
                cjk_positions = [match.start() for match in re.finditer(r"[\u4e00-\u9fff]", text)]
                last_cjk = cjk_positions[-1]
            if re.search(r"[a-z]{8,}", text[last_cjk + 1 :]):
                text = text[: last_cjk + 1]
        text = re.sub(r"(?:在)$", "", text).strip()
        last_sentence_end = max(text.rfind(mark) for mark in "。！？；")
        if last_sentence_end >= 0 and len(text) - last_sentence_end <= 12:
            text = text[: last_sentence_end + 1]
    cjk_positions = [match.start() for match in re.finditer(r"[\u4e00-\u9fff]", text)]
    if cjk_positions:
        first_cjk = cjk_positions[0]
        prefix = text[:first_cjk]
        if prefix and re.search(r"[a-z]{8,}", prefix):
            text = text[first_cjk:].strip()
        cjk_positions = [match.start() for match in re.finditer(r"[\u4e00-\u9fff]", text)]
        if cjk_positions:
            last_cjk = cjk_positions[-1]
            suffix = text[last_cjk + 1 :]
            if suffix and re.search(r"[A-Za-z]{5,}", suffix):
                text = text[: last_cjk + 1].strip()
    return text


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def is_garbled_latin_block(text: str) -> bool:
    if has_cjk(text):
        return False
    normalized = text.strip()
    if not normalized:
        return True
    if "Wu et al" in normalized:
        return True
    if "∗" in normalized or "GroupTreatment" in normalized or "SDSucrose" in normalized:
        return True
    if len(re.findall(r"\([a-z]\)", normalized)) >= 2:
        return True
    alpha_runs = re.findall(r"[A-Za-z]{18,}", normalized)
    if alpha_runs and not re.match(r"^\d+(?:\.\d+)*\.\s", normalized):
        return True
    space_ratio = normalized.count(" ") / max(len(normalized), 1)
    punctuation_ratio = sum(
        not char.isalnum() and not char.isspace() for char in normalized
    ) / max(len(normalized), 1)
    if len(normalized) >= 8 and space_ratio < 0.12 and punctuation_ratio > 0.2:
        return True
    if normalized[0] in {",", "(", ")"} and space_ratio < 0.12:
        return True
    if len(normalized) >= 20 and space_ratio < 0.08 and normalized[0].islower():
        return True
    return False


def restore_chinese_punctuation(text: str) -> str:
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*,\s*(?=[\u4e00-\u9fff])", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*:\s*", "：", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*;\s*", "；", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*\?\s*", "？", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*!\s*", "！", text)
    return text


def is_noise_block(text: str, page_number: int, page_width: float, x0: float) -> bool:
    compact = text.replace("|", "").replace("\n", "").strip()
    if is_garbled_latin_block(remove_control_characters(unicodedata.normalize("NFKC", compact))):
        return True
    normalized = normalize_text(compact)
    if not normalized:
        return True
    if x0 > page_width - 35 and "Downloaded from" in normalized:
        return True
    if normalized.lower().startswith("downloaded from"):
        return True
    if normalized.lower().startswith("downloaded via"):
        return True
    if "sharingguidelines" in normalized:
        return True
    if normalized.startswith("Article Recommendations"):
        return True
    if normalized.startswith("Read Online"):
        return True
    if normalized.startswith("ACCESS") or normalized.startswith("Metrics & More"):
        return True
    if normalized.startswith("Supporting Information"):
        return True
    if normalized.startswith("Check for updates"):
        return True
    if normalized.startswith("1234567890"):
        return True
    if re.fullmatch(r"\d+\|?Horticulture Research, 2025, 12: uhaf227", normalized):
        return True
    if normalized in {str(page_number), "|", f"{page_number}|"}:
        return True
    if normalized == "Horticulture Research, 2025, 12: uhaf227":
        return True
    if normalized.startswith("Received: ") or normalized.startswith("© The Author"):
        return True
    if normalized.startswith("the terms of the Creative Commons"):
        return True
    if normalized.startswith("reproduction in any medium"):
        return True
    if normalized.startswith("https://doi.org/"):
        return True
    if normalized in {"版权所有", "条款"}:
        return True
    if "Oxford University Press" in normalized and page_number in {1, 14, 15}:
        return True
    if is_garbled_latin_block(normalized):
        return True
    return False


def clean_block_text(text: str) -> str:
    lines = [normalize_text(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return ""

    cleaned: list[str] = []
    for line in lines:
        if line in {"|"}:
            continue
        if len(line) == 1 and re.match(r"[A-Za-z0-9/:.\- ]", line):
            continue
        if line.lower().startswith("downloaded from"):
            continue
        if line.lower().startswith("downloaded via"):
            continue
        if "sharingguidelines" in line:
            continue
        if line.startswith(("Article Recommendations", "Read Online", "ACCESS", "Metrics & More")):
            continue
        if line.startswith(("Supporting Information", "Check for updates", "1234567890")):
            continue
        cleaned.append(line)

    if not cleaned:
        return ""

    text = "".join(cleaned)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"([。！？；])\s+", r"\1", text)
    text = text.replace(" ,", ",").replace(" .", ".")
    return normalize_text(text)


def extract_translated_paragraphs(pdf_path: Path) -> list[str]:
    paragraphs: list[str] = []
    doc = fitz.open(pdf_path)
    try:
        for page_number, page in enumerate(doc, start=1):
            for block in page.get_text("blocks"):
                x0, _y0, _x1, _y1, text, *_ = block
                if is_noise_block(text, page_number, page.rect.width, x0):
                    continue
                cleaned = clean_block_text(text)
                if cleaned:
                    paragraphs.append(cleaned)
    finally:
        doc.close()
    return finalize_extracted_paragraphs(split_combined_headings(merge_short_paragraphs(paragraphs)))


def reflow_text_pdf_path(translated_pdf: Path) -> Path:
    """Return the sibling text-layer PDF when given a visual-safe raster PDF."""
    translated_pdf = Path(translated_pdf)
    visual_safe_suffix = ".visual_safe"
    if translated_pdf.suffix.lower() != ".pdf":
        return translated_pdf
    if not translated_pdf.stem.endswith(visual_safe_suffix):
        return translated_pdf

    text_pdf = translated_pdf.with_name(
        f"{translated_pdf.stem[: -len(visual_safe_suffix)]}{translated_pdf.suffix}"
    )
    return text_pdf if text_pdf.exists() else translated_pdf


def find_untranslated_body_pages(
    pdf_path: Path,
    *,
    min_latin_chars: int = 1000,
    max_cjk_chars: int = 20,
) -> list[int]:
    """Return pages that look like retained English body text in a translated PDF."""
    suspicious_pages: list[int] = []
    doc = fitz.open(pdf_path)
    try:
        for page_index, page in enumerate(doc, start=1):
            text = page.get_text()
            latin_chars = len(re.findall(r"[A-Za-z]", text))
            cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
            if latin_chars >= min_latin_chars and cjk_chars <= max_cjk_chars:
                suspicious_pages.append(page_index)
    finally:
        doc.close()
    return suspicious_pages


def find_placeholder_glyph_pages(pdf_path: Path) -> list[int]:
    """Return pages that still contain replacement glyph runs like '???'."""
    suspicious_pages: list[int] = []
    placeholder_run = re.compile(r"\?{3,}|�+")
    doc = fitz.open(pdf_path)
    try:
        for page_index, page in enumerate(doc, start=1):
            text = page.get_text()
            if placeholder_run.search(text):
                suspicious_pages.append(page_index)
    finally:
        doc.close()
    return suspicious_pages


def validate_translated_pdf_coverage(pdf_path: Path) -> None:
    suspicious_pages = find_untranslated_body_pages(pdf_path)
    if not suspicious_pages:
        return
    pages = ", ".join(str(page) for page in suspicious_pages[:10])
    if len(suspicious_pages) > 10:
        pages += ", ..."
    raise ValueError(
        "Translated PDF appears to be partial: pages "
        f"{pages} still look like untranslated English body text. "
        "Translate the full PDF before building SCI journal reflow output."
    )


def finalize_extracted_paragraphs(paragraphs: list[str]) -> list[str]:
    finalized: list[str] = []
    for paragraph in paragraphs:
        cleaned = normalize_text(paragraph)
        cleaned = translate_english_heading(cleaned)
        if is_english_figure_caption_fragment(cleaned):
            continue
        if cleaned and not is_garbled_latin_block(cleaned):
            finalized.append(cleaned)
    return finalized


def is_english_figure_caption_fragment(text: str) -> bool:
    return bool(re.match(r"^(?:Fig\.|Figure)\s*\d+[\.:\s]", text.strip()))


def translate_english_heading(text: str) -> str:
    translated = ENGLISH_HEADING_TRANSLATIONS.get(text)
    if translated is not None:
        return translated

    match = re.match(r"^(\d+(?:\.\d+)*\.)\s*(.+)$", text)
    if not match:
        return text

    number, heading = match.groups()
    normalized_heading = normalize_extracted_english_heading(heading)
    translated_heading = ENGLISH_HEADING_TRANSLATIONS.get(normalized_heading)
    if translated_heading is None:
        translated_heading = ENGLISH_HEADING_TRANSLATIONS.get(heading)
    return f"{number} {translated_heading}" if translated_heading else text


def normalize_extracted_english_heading(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    replacements = {
        " cut owers": " cut flowers",
        "fresh-cut owers": "fresh-cut flowers",
        "fresh cut owers": "fresh cut flowers",
        " ower stem": " flower stem",
        "from ower stem": "from flower stem",
        "Identi cation": "Identification",
        "signi cantly": "significantly",
        "enhancedthe": "enhancedthe",
        "improvedthe": "improvedthe",
        "ofFTIR": "of FTIR",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def separate_figure_captions(paragraphs: list[str]) -> tuple[list[str], dict[int, str]]:
    body: list[str] = []
    captions: dict[int, str] = {}
    caption_pattern = re.compile(r"图\s*(\d+)[\.。．]\s*")

    for paragraph in paragraphs:
        match = caption_pattern.search(paragraph)
        if not match:
            body.append(paragraph)
            continue

        figure_index = int(match.group(1))
        prefix = normalize_text(paragraph[: match.start()])
        caption = normalize_text(paragraph[match.start() :])
        if caption:
            captions[figure_index] = polish_figure_caption(caption)
        if prefix and len(prefix) >= 12 and not is_garbled_latin_block(prefix):
            body.append(prefix)

    return body, captions


def polish_figure_caption(caption: str) -> str:
    caption = re.sub(r"^图\s*(\d+)[\.。．]\s*", r"图\1. ", caption)
    caption = caption.replace("Pearson", "Pearson")
    caption = re.sub(r"\s+", " ", caption).strip()
    caption = caption.replace("，*", "，*").replace(",*", "，*")
    return caption


def attach_figure_captions(
    figures: list[FigureAsset],
    extracted_captions: dict[int, str],
    caption_overrides: dict[int, str] | None = None,
) -> list[FigureAsset]:
    caption_overrides = caption_overrides or {}
    attached: list[FigureAsset] = []
    for figure in figures:
        caption = caption_overrides.get(
            figure.index,
            extracted_captions.get(
                figure.index,
                f"图{figure.index}. 原文第{figure.page}页图像。",
            ),
        )
        attached.append(
            FigureAsset(
                index=figure.index,
                page=figure.page,
                xref=figure.xref,
                width=figure.width,
                height=figure.height,
                path=figure.path,
                caption=caption,
            )
        )
    return attached


def article_figure_caption_overrides(paragraphs: list[str]) -> dict[int, str]:
    """Return canonical captions only for the bundled fresh-cut-flower case."""
    opening_text = " ".join(normalize_text(paragraph) for paragraph in paragraphs[:5])
    if any(marker in opening_text for marker in FRESH_CUT_PRESERVATION_TITLE_MARKERS):
        return DEFAULT_CHINESE_FIGURE_CAPTIONS
    return {}


def extract_source_references(source_pdf: Path) -> list[str]:
    doc = fitz.open(source_pdf)
    try:
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    start = text.lower().find("references")
    if start < 0:
        return []
    references_text = text[start:]
    references_text = re.sub(r"Downloaded from https?://\S+.*?(?=\n)", "", references_text)
    references_text = re.sub(r"\n\s*Wu et al\.\s*\n\|\s*\n\d+\s*\n", "\n", references_text)
    references_text = re.sub(r"(?<=\w)-\n(?=\w)", "", references_text)
    references_text = re.sub(r"© The Author\(s\).*", "", references_text, flags=re.S)
    references_text = re.sub(r"\n+", "\n", references_text)

    lines = [line.strip() for line in references_text.splitlines() if line.strip()]
    references: list[str] = []
    current: list[str] = []
    for line in lines:
        if line == "References":
            continue
        if re.match(r"^(?:\d+\.|\[\d+\])\s+", line):
            if current:
                references.append(normalize_reference_text(" ".join(current)))
            current = [line]
        else:
            current.append(line)
    if current:
        references.append(normalize_reference_text(" ".join(current)))
    return references


def normalize_reference_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = remove_control_characters(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^\[(\d+)\]\s*", r"\1. ", text)
    text = text.replace(" .", ".").replace(" ,", ",")
    return text


def looks_like_reference_section_start(paragraph: str) -> bool:
    if re.match(r"^(?:1\.|\[1\])\s+", paragraph):
        return True
    bracketed_refs = re.findall(r"\[\d+\]", paragraph)
    return len(bracketed_refs) >= 3


def replace_references_with_source(paragraphs: list[str], source_pdf: Path) -> list[str]:
    references = extract_source_references(source_pdf)
    if not references:
        return paragraphs
    if "参考文献" in paragraphs:
        index = paragraphs.index("参考文献")
        return paragraphs[: index + 1] + references
    scan_start = max(len(paragraphs) // 2, 0)
    for index in range(scan_start, len(paragraphs)):
        if looks_like_reference_section_start(paragraphs[index]):
            return paragraphs[:index] + ["参考文献"] + references
    return paragraphs + ["参考文献"] + references


def merge_short_paragraphs(paragraphs: list[str]) -> list[str]:
    merged: list[str] = []
    for paragraph in paragraphs:
        if not merged:
            merged.append(paragraph)
            continue
        prev = merged[-1]
        if should_append_to_previous(prev, paragraph):
            merged[-1] = prev + paragraph
        else:
            merged.append(paragraph)
    return merged


def split_combined_headings(paragraphs: list[str]) -> list[str]:
    split: list[str] = []
    for paragraph in paragraphs:
        matched = False
        for title in sorted(SECTION_TITLES, key=len, reverse=True):
            if paragraph.startswith(title) and paragraph != title:
                remainder = paragraph[len(title) :].strip()
                if remainder and not remainder.startswith(("。", "，", ",", ".")):
                    split.append(title)
                    split.append(remainder)
                    matched = True
                    break
        if not matched:
            split.append(paragraph)
    return split


def should_append_to_previous(prev: str, current: str) -> bool:
    if current in SECTION_TITLES or is_numbered_heading(current):
        return False
    if prev in SECTION_TITLES or is_numbered_heading(prev):
        return False
    if prev.endswith(("。", "！", "？", "；", ":", "：", ".", ")", "）")):
        return False
    if len(current) < 80:
        return True
    return False


def is_numbered_heading(text: str) -> bool:
    return bool(re.match(r"^\d+(?:\.\d+)*\.\s+\S", text))


def extract_figures(
    source_pdf: Path,
    images_dir: Path,
    min_width: int = 500,
    min_height: int = 300,
) -> list[FigureAsset]:
    images_dir.mkdir(parents=True, exist_ok=True)
    figures: list[FigureAsset] = []
    seen: set[int] = set()
    doc = fitz.open(source_pdf)
    try:
        for page_number, page in enumerate(doc, start=1):
            for img in page.get_images(full=True):
                xref = img[0]
                if xref in seen:
                    continue
                seen.add(xref)
                info = doc.extract_image(xref)
                width = int(info.get("width") or 0)
                height = int(info.get("height") or 0)
                if width < min_width or height < min_height:
                    continue
                ext = (info.get("ext") or "png").lower()
                index = len(figures) + 1
                filename = f"figure_{index:02d}_page_{page_number:02d}_xref_{xref}.{ext}"
                out_path = images_dir / filename
                out_path.write_bytes(info["image"])
                figures.append(
                    FigureAsset(
                        index=index,
                        page=page_number,
                        xref=xref,
                        width=width,
                        height=height,
                        path=str(out_path),
                    )
                )
    finally:
        doc.close()
    return figures


def markdown_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|")


def paragraph_to_markdown(paragraph: str) -> str:
    if paragraph in SECTION_TITLES:
        return f"## {paragraph}"
    if re.match(r"^\d+\.\s+", paragraph):
        return paragraph
    if is_numbered_heading(paragraph) and len(paragraph) < 80:
        return f"### {paragraph}"
    return paragraph


def build_markdown(paragraphs: list[str], figures: list[FigureAsset], output_dir: Path) -> str:
    title, _authors, _affiliation, _abstract, _keywords, _body = prepare_article_parts(paragraphs)
    front: list[str] = [
        "---",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        "lang: zh-CN",
        "format: Elsevier-style submission manuscript",
        "---",
        "",
    ]
    body: list[str] = []
    inserted: set[int] = set()
    next_figure = 1

    for paragraph in paragraphs:
        body.append(paragraph_to_markdown(paragraph))
        body.append("")
        if next_figure <= len(figures):
            if re.search(rf"图\s*{next_figure}(?!\d)|图{next_figure}(?!\d)", paragraph):
                body.extend(figure_markdown(figures[next_figure - 1], output_dir))
                inserted.add(next_figure)
                next_figure += 1

    remaining = [figure for figure in figures if figure.index not in inserted]
    if remaining:
        body.extend(["## 图表", ""])
        for figure in remaining:
            body.extend(figure_markdown(figure, output_dir))

    return "\n".join(front + body).rstrip() + "\n"


def figure_markdown(figure: FigureAsset, output_dir: Path) -> list[str]:
    rel_path = Path(figure.path).resolve().relative_to(output_dir.resolve())
    rel = rel_path.as_posix()
    caption = figure.caption or f"图{figure.index}. 原文第{figure.page}页图像。"
    return [
        f"![{markdown_escape(caption)}](./{rel}){{width=95%}}",
        "",
    ]


def write_reference_docx(output_dir: Path) -> Path | None:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        return None
    reference = output_dir / "reference.docx"
    with reference.open("wb") as handle:
        subprocess.run(
            [pandoc, "--print-default-data-file", "reference.docx"],
            check=True,
            stdout=handle,
        )
    patch_docx_fonts(reference)
    return reference


def patch_docx_fonts(docx_path: Path) -> None:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(docx_path, "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}
    styles_name = "word/styles.xml"
    styles = files.get(styles_name)
    if not styles:
        return
    root = ET.fromstring(styles)
    doc_defaults = root.find("w:docDefaults", ns)
    if doc_defaults is None:
        doc_defaults = ET.SubElement(root, f"{{{ns['w']}}}docDefaults")
    rpr_default = doc_defaults.find("w:rPrDefault", ns)
    if rpr_default is None:
        rpr_default = ET.SubElement(doc_defaults, f"{{{ns['w']}}}rPrDefault")
    rpr = rpr_default.find("w:rPr", ns)
    if rpr is None:
        rpr = ET.SubElement(rpr_default, f"{{{ns['w']}}}rPr")
    fonts = rpr.find("w:rFonts", ns)
    if fonts is None:
        fonts = ET.SubElement(rpr, f"{{{ns['w']}}}rFonts")
    fonts.set(f"{{{ns['w']}}}ascii", "Times New Roman")
    fonts.set(f"{{{ns['w']}}}hAnsi", "Times New Roman")
    fonts.set(f"{{{ns['w']}}}eastAsia", "SimSun")
    fonts.set(f"{{{ns['w']}}}cs", "Times New Roman")
    files[styles_name] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in files.items():
            zout.writestr(name, data)


def bundled_pandoc_data_dir() -> Path:
    translation_file = PANDOC_DATA_DIR / "translations" / "zh.yaml"
    if not translation_file.exists():
        raise RuntimeError(
            "Bundled Pandoc Chinese translation data is missing: "
            f"{translation_file}"
        )
    return PANDOC_DATA_DIR


def build_docx(markdown_path: Path, docx_path: Path, reference_docx: Path | None) -> None:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise RuntimeError("pandoc.exe was not found on PATH; cannot generate DOCX.")
    data_dir = bundled_pandoc_data_dir()
    command = [
        pandoc,
        "--data-dir",
        str(data_dir.resolve()),
        str(markdown_path.resolve()),
        "-o",
        str(docx_path.resolve()),
    ]
    if reference_docx:
        command.extend(["--reference-doc", str(reference_docx.resolve())])
    subprocess.run(command, check=True, cwd=markdown_path.parent)


SAMPLE_JOURNAL_METADATA_REPLACEMENTS = (
    (
        re.compile(
            r"\s*\d+\s*\|\s*Horticulture Research,\s*2025,\s*12:\s*uhaf227\b",
            re.IGNORECASE,
        ),
        "",
    ),
    (
        re.compile(
            r"\s*Horticulture Research,\s*2025,\s*12:\s*uhaf227\b",
            re.IGNORECASE,
        ),
        "",
    ),
    (re.compile(r"Horticulture Research", re.IGNORECASE), "journal website"),
    (re.compile(r"Postharvest Biology", re.IGNORECASE), "journal website"),
)


def strip_sample_journal_metadata(text: str) -> str:
    text = remove_control_characters(text)
    for pattern, replacement in SAMPLE_JOURNAL_METADATA_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return re.sub(r"[ \t]{2,}", " ", text)


def latex_escape(text: str) -> str:
    text = strip_sample_journal_metadata(text)
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def latex_url_escape(url: str) -> str:
    return url.replace("%", r"\%").replace("#", r"\#")


def choose_font_family(font_names: tuple[str, ...], template: str) -> str:
    chosen = template.format(font=font_names[-1])
    for font_name in reversed(font_names[:-1]):
        chosen = (
            rf"\IfFontExistsTF{{{font_name}}}"
            rf"{{{template.format(font=font_name)}}}"
            rf"{{{chosen}}}"
        )
    return chosen


def reference_external_url(reference: str) -> str:
    doi = re.search(r"\b10\.\d{4,9}/[^\s]+", reference)
    if doi:
        clean = doi.group(0).rstrip(".,);]")
        return f"https://doi.org/{clean}"
    query = re.sub(r"^\d+\.\s*", "", reference)
    query = re.sub(r"\s+", " ", query).strip()
    return "https://scholar.google.com/scholar?q=" + urllib.parse.quote_plus(query)


def citation_to_latex(content: str) -> str:
    pieces: list[str] = []
    for part in re.split(r"\s*[,，]\s*", content):
        range_match = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
        if range_match:
            start, end = range_match.groups()
            pieces.append(
                rf"\hyperlink{{ref-{start}}}{{{start}}}--\hyperlink{{ref-{end}}}{{{end}}}"
            )
            continue
        if part.isdigit():
            pieces.append(rf"\hyperlink{{ref-{part}}}{{{part}}}")
            continue
        pieces.append(latex_escape(part))
    return r"\textsuperscript{[" + ",".join(pieces) + "]}"


def latex_escape_with_citations(text: str) -> str:
    pattern = re.compile(r"\[(\d+(?:\s*[-–,，]\s*\d+)*)\]")
    result: list[str] = []
    last = 0
    for match in pattern.finditer(text):
        result.append(latex_escape(text[last : match.start()]))
        result.append(citation_to_latex(match.group(1)))
        last = match.end()
    result.append(latex_escape(text[last:]))
    return "".join(result)


def reference_to_latex(reference: str) -> str:
    reference = strip_sample_journal_metadata(reference).strip()
    match = re.match(r"^(\d+)\.\s*(.*)", reference)
    if not match:
        return latex_escape_with_citations(reference) + "\n"
    number, body = match.groups()
    url = latex_url_escape(reference_external_url(reference))
    return (
        rf"\hypertarget{{ref-{number}}}{{}}"
        rf"\noindent\href{{{url}}}{{{number}}}. {latex_escape(body)}"
        "\n"
    )


def journal_short_title(title: str) -> str:
    compact = re.sub(r"[:：].*", "", title).strip()
    if len(compact) > 26:
        return compact[:26] + "..."
    return compact or "Translated article"


def latex_font_preamble() -> list[str]:
    """Return a XeLaTeX font setup for mixed SCI Chinese/Latin manuscripts."""
    return [
        r"\defaultfontfeatures{Ligatures=TeX}",
        choose_font_family(
            LATIN_MAIN_FONT_FALLBACKS,
            r"\setmainfont{{{font}}}",
        ),
        choose_font_family(
            LATIN_EXT_FONT_FALLBACKS,
            r"\newfontfamily\scireflowlatinext{{{font}}}[Ligatures=TeX,Scale=MatchLowercase]",
        ),
        r"\IfFontExistsTF{Noto Serif SC}{\setCJKmainfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Noto Serif SC}}{\IfFontExistsTF{Source Han Serif SC}{\setCJKmainfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Source Han Serif SC}}{\IfFontExistsTF{Microsoft YaHei}{\setCJKmainfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Microsoft YaHei}}{\setCJKmainfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{SimSun}}}}",
        r"\IfFontExistsTF{Noto Sans SC}{\setCJKsansfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Noto Sans SC}}{\IfFontExistsTF{Source Han Sans SC}{\setCJKsansfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Source Han Sans SC}}{\IfFontExistsTF{Microsoft YaHei}{\setCJKsansfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{Microsoft YaHei}}{\setCJKsansfont[AutoFakeBold=2.5,AutoFakeSlant=0.15]{SimSun}}}}",
        r"\xeCJKsetup{CJKecglue={}}",
        *[
            rf"\newunicodechar{{{char}}}{{{{\scireflowlatinext {char}}}}}"
            for char in LATIN_EXTENDED_CHARS
        ],
        r"\newunicodechar{⋅}{\ensuremath{\cdot}}",
        r"\newunicodechar{≪}{\ensuremath{\ll}}",
        r"\newunicodechar{≫}{\ensuremath{\gg}}",
        r"\newunicodechar{∝}{\ensuremath{\propto}}",
        r"\newunicodechar{≃}{\ensuremath{\simeq}}",
        r"\newunicodechar{∼}{\ensuremath{\sim}}",
        r"\newunicodechar{≳}{\ensuremath{\gtrsim}}",
    ]


def split_title_and_authors(paragraph: str) -> tuple[str, str]:
    match = re.search(r"(?=[\u4e00-\u9fff]{2,}\d?[，,])", paragraph)
    if match and match.start() > 12:
        return paragraph[: match.start()].strip(), paragraph[match.start() :].strip()
    return paragraph.strip(), ""


def prepare_article_parts(paragraphs: list[str]) -> tuple[str, str, str, str, str, list[str]]:
    title = paragraphs[0] if paragraphs else "Translated Article"
    authors = ""
    affiliation = ""
    abstract = ""
    keywords = ""
    body_start = 1

    if paragraphs:
        title, authors = split_title_and_authors(paragraphs[0])
    if len(paragraphs) > 1 and "邮箱" in paragraphs[1]:
        affiliation = paragraphs[1]
        body_start = 2

    if "摘要" in paragraphs:
        abstract_index = paragraphs.index("摘要")
        if abstract_index + 1 < len(paragraphs):
            abstract = paragraphs[abstract_index + 1]
            body_start = max(body_start, abstract_index + 2)

    keyword_patterns = (r"^关键词[:：]\s*(.+)", r"^关键字[:：]\s*(.+)")
    for index, paragraph in enumerate(paragraphs):
        if paragraph in {"关键词", "关键字"} and index + 1 < len(paragraphs):
            keywords = paragraphs[index + 1]
            body_start = max(body_start, index + 2)
            break
        for pattern in keyword_patterns:
            match = re.match(pattern, paragraph)
            if match:
                keywords = match.group(1).strip()
                body_start = max(body_start, index + 1)
                break
        if keywords:
            break

    return title, authors, affiliation, abstract, keywords, paragraphs[body_start:]


def paragraph_to_latex(paragraph: str) -> str:
    if paragraph in SECTION_TITLES:
        return f"\\section*{{{latex_escape(paragraph)}}}\n"
    if re.match(r"^\d+\.\s+", paragraph):
        return reference_to_latex(paragraph)
    if is_numbered_heading(paragraph) and len(paragraph) < 90:
        return f"\\subsection*{{{latex_escape(paragraph)}}}\n"
    if len(paragraph) < 45 and not paragraph.endswith(("。", "！", "？", ".", ")")):
        return f"\\subsection*{{{latex_escape(paragraph)}}}\n"
    return latex_escape_with_citations(paragraph) + "\n"


def figure_latex(figure: FigureAsset, output_dir: Path) -> str:
    rel_path = Path(figure.path).resolve().relative_to(output_dir.resolve()).as_posix()
    caption = figure.caption or f"图{figure.index}. 原文第{figure.page}页图像。"
    ratio = figure.width / max(figure.height, 1)
    if ratio >= 1.55:
        image_command = (
            rf"\includegraphics[width=1.04\textwidth,height=0.58\textheight,"
            rf"keepaspectratio]{{\detokenize{{{rel_path}}}}}"
        )
    elif ratio <= 0.85:
        image_command = (
            rf"\includegraphics[height=0.64\textheight,width=0.92\textwidth,"
            rf"keepaspectratio]{{\detokenize{{{rel_path}}}}}"
        )
    else:
        image_command = (
            rf"\includegraphics[width=1.02\textwidth,height=0.68\textheight,"
            rf"keepaspectratio]{{\detokenize{{{rel_path}}}}}"
        )
    return "\n".join(
        [
            r"\vspace{4pt}",
            r"\begin{center}",
            rf"\makebox[\textwidth][c]{{{image_command}}}",
            rf"\captionof{{figure}}{{{latex_escape(caption)}}}",
            r"\end{center}",
            r"\vspace{6pt}",
            "",
        ]
    )


def should_place_figure_after_paragraph(paragraph: str, figure_number: int) -> bool:
    return bool(
        re.search(
            rf"(图|Fig\.?|Figure)\s*{figure_number}(?!\d)",
            paragraph,
            flags=re.IGNORECASE,
        )
    )


def build_latex(paragraphs: list[str], figures: list[FigureAsset], output_dir: Path) -> str:
    title, authors, affiliation, abstract, keywords, body_paragraphs = prepare_article_parts(
        paragraphs
    )
    lines = [
        r"\documentclass[12pt,a4paper]{article}",
        r"% Elsevier-style initial-submission layout",
        r"\usepackage[a4paper,margin=25mm]{geometry}",
        r"\usepackage{fontspec}",
        r"\usepackage{xeCJK}",
        r"\usepackage{newunicodechar}",
        r"\usepackage{graphicx}",
        r"\usepackage{caption}",
        r"\usepackage{amssymb}",
        r"\usepackage{titlesec}",
        r"\usepackage{lineno}",
        r"\usepackage{microtype}",
        r"\usepackage[hidelinks]{hyperref}",
        *latex_font_preamble(),
        r"\linespread{1.45}",
        r"\emergencystretch=3em",
        r"\tolerance=2000",
        r"\setlength{\parindent}{1.5em}",
        r"\setlength{\parskip}{4pt}",
        r"\pagestyle{plain}",
        r"\titleformat{\section}{\large\bfseries}{\thesection}{0.5em}{}",
        r"\titleformat{\subsection}{\normalsize\bfseries}{\thesubsection}{0.5em}{}",
        r"\captionsetup[figure]{font=small,labelfont=bf,justification=justified,singlelinecheck=false}",
        r"\urlstyle{same}",
        r"\begin{document}",
        r"\onecolumn",
        r"\linenumbers",
        r"\modulolinenumbers[5]",
        rf"\begin{{center}}{{\LARGE\bfseries {latex_escape(title)}\par}}\end{{center}}",
    ]
    if authors:
        lines.append(
            rf"\vspace{{6pt}}\begin{{center}}{{\normalsize {latex_escape(authors)}\par}}\end{{center}}"
        )
    if affiliation:
        lines.append(
            rf"\vspace{{4pt}}\begin{{center}}{{\small {latex_escape(affiliation)}\par}}\end{{center}}"
        )
    if abstract:
        lines.extend(
            [
                r"\vspace{10pt}",
                r"\noindent\rule{\textwidth}{0.4pt}",
                r"\vspace{4pt}",
                rf"\noindent\textbf{{摘要}}\quad {latex_escape(abstract)}",
            ]
        )
    if keywords:
        lines.extend(
            [
                r"\vspace{4pt}",
                rf"\noindent\textbf{{关键词}}\quad {latex_escape(keywords)}",
            ]
        )
    if abstract or keywords:
        lines.extend([r"\vspace{4pt}", r"\noindent\rule{\textwidth}{0.4pt}"])
    lines.extend([r"\vspace{10pt}", ""])

    inserted: set[int] = set()
    in_references = False

    def append_figure(figure_index: int) -> None:
        lines.append(figure_latex(figures[figure_index - 1], output_dir))
        inserted.add(figure_index)

    for paragraph in body_paragraphs:
        if paragraph in {"摘要", "关键词", "关键字"} or paragraph == abstract:
            continue
        if paragraph == "参考文献":
            lines.append(paragraph_to_latex(paragraph))
            in_references = True
            lines.append(r"\footnotesize")
            lines.append(r"\sloppy")
            lines.append(r"\setlength{\parindent}{0pt}")
            lines.append(r"\setlength{\parskip}{2pt}")
            continue

        lines.append(paragraph_to_latex(paragraph))
        if not in_references:
            for figure_number in range(1, len(figures) + 1):
                if figure_number not in inserted and should_place_figure_after_paragraph(
                    paragraph, figure_number
                ):
                    append_figure(figure_number)

    remaining = [figure for figure in figures if figure.index not in inserted]
    if remaining:
        lines.append(r"\section*{图表}")
        for figure in remaining:
            lines.append(figure_latex(figure, output_dir))

    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def build_pdf(latex_path: Path, pdf_path: Path) -> None:
    xelatex = shutil.which("xelatex")
    if not xelatex:
        raise RuntimeError("xelatex.exe was not found on PATH; cannot generate PDF.")
    command = [
        xelatex,
        "-interaction=nonstopmode",
        "-halt-on-error",
        f"-output-directory={str(latex_path.parent.resolve())}",
        str(latex_path.resolve()),
    ]
    for _ in range(2):
        subprocess.run(command, check=True, cwd=latex_path.parent)
    built_pdf = latex_path.with_suffix(".pdf")
    if built_pdf.resolve() != pdf_path.resolve():
        shutil.copyfile(built_pdf, pdf_path)


def write_report(
    output_dir: Path,
    source_pdf: Path,
    translated_pdf: Path,
    paragraphs: list[str],
    figures: list[FigureAsset],
    docx_path: Path | None,
    pdf_path: Path | None,
) -> None:
    report = {
        "source_pdf": str(source_pdf),
        "translated_pdf": str(translated_pdf),
        "paragraph_count": len(paragraphs),
        "figure_count": len(figures),
        "docx_path": str(docx_path) if docx_path else None,
        "pdf_path": str(pdf_path) if pdf_path else None,
        "figures": [asdict(figure) for figure in figures],
    }
    (output_dir / "reflow_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-pdf", required=True, type=Path)
    parser.add_argument("--translated-pdf", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--format", choices=["docx", "md", "pdf", "all"], default="docx")
    parser.add_argument("--min-image-width", type=int, default=500)
    parser.add_argument("--min-image-height", type=int, default=300)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_dir = args.output_dir
    images_dir = output_dir / "images"
    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    translated_text_pdf = reflow_text_pdf_path(args.translated_pdf)
    validate_translated_pdf_coverage(translated_text_pdf)
    paragraphs = extract_translated_paragraphs(translated_text_pdf)
    paragraphs, extracted_captions = separate_figure_captions(paragraphs)
    paragraphs = replace_references_with_source(paragraphs, args.source_pdf)
    figures = extract_figures(
        args.source_pdf,
        images_dir,
        min_width=args.min_image_width,
        min_height=args.min_image_height,
    )
    figures = attach_figure_captions(
        figures,
        extracted_captions,
        article_figure_caption_overrides(paragraphs),
    )
    markdown = build_markdown(paragraphs, figures, output_dir)
    markdown_path = output_dir / "translated_reflow.md"
    markdown_path.write_text(markdown, encoding="utf-8")

    docx_path = None
    if args.format in {"docx", "all"}:
        reference = write_reference_docx(output_dir)
        docx_path = output_dir / "translated_reflow.docx"
        build_docx(markdown_path, docx_path, reference)

    pdf_path = None
    if args.format in {"pdf", "all"}:
        latex_path = output_dir / "translated_reflow_journal.tex"
        latex_path.write_text(build_latex(paragraphs, figures, output_dir), encoding="utf-8")
        pdf_path = output_dir / "translated_reflow_journal.pdf"
        build_pdf(latex_path, pdf_path)

    write_report(output_dir, args.source_pdf, translated_text_pdf, paragraphs, figures, docx_path, pdf_path)
    print(f"Markdown: {markdown_path}")
    if docx_path:
        print(f"DOCX: {docx_path}")
    if pdf_path:
        print(f"PDF: {pdf_path}")
    print(f"Figures: {len(figures)}")
    print(f"Paragraphs: {len(paragraphs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
