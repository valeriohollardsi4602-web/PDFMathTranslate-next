import importlib.util
import subprocess
import sys
import shutil
from pathlib import Path

import fitz
import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "reflow_translated_article.py"
SPEC = importlib.util.spec_from_file_location("reflow_translated_article", SCRIPT_PATH)
reflow = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = reflow
SPEC.loader.exec_module(reflow)


def test_clean_block_text_normalizes_compatibility_characters_and_placeholders():
    text = "优化策略：一项{v|*}机器学习方法的研究\n"

    cleaned = reflow.clean_block_text(text)

    assert "策略" in cleaned
    assert "机器" in cleaned
    assert "{v" not in cleaned


def test_restore_chinese_punctuation_after_normalization():
    text = reflow.normalize_text("策略:机器,学习;效果")

    assert text == "策略：机器，学习；效果"


def test_normalize_text_replaces_unsupported_statistical_star():
    text = reflow.normalize_text("P < 0.05,∗∗P < 0.01")

    assert text == "P < 0.05,**P < 0.01"


@pytest.mark.parametrize("heading", ["摘要", "结果", "材料与方法", "参考文献"])
def test_normalize_text_repairs_mojibake_heading_literals(heading):
    broken_heading = heading.encode("utf-8").decode("gbk", errors="replace")

    assert reflow.normalize_text(broken_heading) == heading


def test_split_combined_headings_separates_section_title_prefixes():
    paragraphs = reflow.split_combined_headings(["结果防腐处理方法", "摘要"])

    assert paragraphs == ["结果", "防腐处理方法", "摘要"]


def test_finalize_extracted_paragraphs_translates_common_english_headings():
    paragraphs = reflow.finalize_extracted_paragraphs(
        ["Meta-analysis", "Pulse treatmentVase solution treatment"]
    )

    assert paragraphs == ["Meta分析"]


def test_finalize_extracted_paragraphs_translates_numbered_english_headings():
    paragraphs = reflow.finalize_extracted_paragraphs(
        [
            "2.1. Experimental design and cut owers treatment",
            "3.7. Identi cation of characteristic peaks and quantitative analysis ofFTIR spectral data",
        ]
    )

    assert paragraphs == [
        "2.1. 实验设计与切花处理",
        "3.7. FTIR 光谱数据特征峰识别与定量分析",
    ]


def test_numbered_heading_does_not_promote_numeric_body_fragments():
    assert reflow.is_numbered_heading("2.1. 实验设计与切花处理")
    assert not reflow.is_numbered_heading("0.05 、0.25 、1 、2.5 μg/mL。")
    assert not reflow.is_numbered_heading("2.5 μg/mL SNP 处理组仅为0.063。")


def test_finalize_extracted_paragraphs_drops_english_figure_caption_fragments():
    paragraphs = reflow.finalize_extracted_paragraphs(
        ["Fig. 5. Relative membrane permeability in rose petals", "3.10. Correlation analysis results"]
    )

    assert paragraphs == ["3.10. 相关性分析结果"]


def test_separate_figure_captions_removes_caption_from_body():
    body, captions = reflow.separate_figure_captions(
        ["正文段落。", "图2. 八项生理参数lnRR的Pearson相关性热图。"]
    )

    assert body == ["正文段落。"]
    assert captions[2].startswith("图2. 八项生理参数")


def test_attach_figure_captions_uses_extracted_then_generic_fallback(tmp_path):
    image = tmp_path / "images" / "figure_02.png"
    image.parent.mkdir()
    image.write_bytes(b"fake")
    figure = reflow.FigureAsset(2, 4, 88, 700, 500, str(image))

    attached = reflow.attach_figure_captions([figure], {2: "图2. 自定义图注。"})

    assert attached[0].caption == "图2. 自定义图注。"

    fallback = reflow.attach_figure_captions([figure], {})
    assert fallback[0].caption == "图2. 原文第4页图像。"


def test_fresh_cut_preservation_uses_canonical_chinese_caption_overrides(tmp_path):
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    figures = [
        reflow.FigureAsset(1, 3, 87, 700, 500, str(images_dir / "figure_01.png")),
        reflow.FigureAsset(4, 6, 116, 700, 500, str(images_dir / "figure_04.png")),
    ]
    paragraphs = [
        "鲜切花采后保鲜效果与优化策略：一项基于荟萃分析与机器学习方法的研究",
        "结果",
        "图1显示处理效果，图4显示预测模型。",
    ]

    attached = reflow.attach_figure_captions(
        figures,
        {1: "鍥�1. broken caption", 4: "鍥�4. broken caption"},
        reflow.article_figure_caption_overrides(paragraphs),
    )
    markdown = reflow.build_markdown(paragraphs, attached, tmp_path)
    latex = reflow.build_latex(paragraphs, attached, tmp_path)

    assert attached[0].caption.startswith("图1. 四类影响因素下八项生理参数")
    assert attached[1].caption.startswith("图4. 基于机器学习构建的八项参数")
    assert "鍥" not in markdown
    assert "�" not in markdown
    assert "原文第" not in markdown
    assert "图1. 四类影响因素下八项生理参数" in latex
    assert "图4. 基于机器学习构建的八项参数" in latex


def test_latex_citations_are_superscript_links():
    latex = reflow.latex_escape_with_citations("已有研究[8-10, 12]显示。")

    assert r"\textsuperscript" in latex
    assert r"\hyperlink{ref-8}{8}" in latex
    assert r"\hyperlink{ref-10}{10}" in latex
    assert r"\hyperlink{ref-12}{12}" in latex


def test_reference_latex_has_target_and_external_link():
    reference = "12. Wu YY, Wang YR. Example title. Front Plant Sci. 2023;14:1121436"

    latex = reflow.reference_to_latex(reference)

    assert r"\hypertarget{ref-12}" in latex
    assert r"\href{https://scholar.google.com/scholar?q=" in latex
    assert "Wu YY" in latex


def test_latex_font_preamble_uses_cjk_and_latin_fallbacks():
    preamble = "\n".join(reflow.latex_font_preamble())

    assert r"\IfFontExistsTF{Times New Roman}" in preamble
    assert "TeX Gyre Termes" in preamble
    assert "Noto Serif" in preamble
    assert "Latin Modern Roman" in preamble
    assert "Noto Serif SC" in preamble
    assert "Microsoft YaHei" in preamble
    assert "AutoFakeBold=2.5" in preamble
    assert "\\newunicodechar{\u0142}" in preamble
    assert "\\newunicodechar{\u0119}" in preamble
    assert "\\newunicodechar{\u0141}" in preamble
    assert "\\newunicodechar{\u017a}" in preamble
    assert "\\newunicodechar{\u0131}" in preamble
    assert "\\newunicodechar{\u22c5}{\\ensuremath{\\cdot}}" in preamble


def _build_font_probe_pdf(tmp_path: Path, body: str) -> Path:
    xelatex = shutil.which("xelatex")
    if not xelatex:
        pytest.skip("xelatex is not available")

    tex_path = tmp_path / "font_probe.tex"
    tex_path.write_text(
        "\n".join(
            [
                r"\documentclass[12pt,a4paper]{article}",
                r"\usepackage{fontspec}",
                r"\usepackage{xeCJK}",
                r"\usepackage{newunicodechar}",
                *reflow.latex_font_preamble(),
                r"\begin{document}",
                rf"\noindent {body}",
                r"\end{document}",
            ]
        ),
        encoding="utf-8",
    )
    pdf_path = tex_path.with_suffix(".pdf")
    reflow.build_pdf(tex_path, pdf_path)
    return pdf_path


def test_replace_references_with_source_keeps_english_references(tmp_path):
    pdf_path = tmp_path / "source.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "References\n1. Smith A. Example paper. Journal. 2024;1:1-2\n2. Doe B. Second paper. Journal. 2024;2:3-4",
    )
    doc.save(pdf_path)
    doc.close()

    paragraphs = reflow.replace_references_with_source(["正文", "参考文献", "1. 中文参考文献"], pdf_path)

    assert paragraphs == [
        "正文",
        "参考文献",
        "1. Smith A. Example paper. Journal. 2024;1:1-2",
        "2. Doe B. Second paper. Journal. 2024;2:3-4",
    ]


def test_replace_references_with_source_handles_bracket_numbering_without_heading(tmp_path):
    pdf_path = tmp_path / "source.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "References\n[1] Smith A. Example paper. Journal. 2024;1:1-2\n[2] Doe B. Second paper. Journal. 2024;2:3-4",
    )
    doc.save(pdf_path)
    doc.close()

    paragraphs = reflow.replace_references_with_source(
        ["正文", "[1] 中文参考文献。[2] 第二条。[3] 第三条。"], pdf_path
    )

    assert paragraphs == [
        "正文",
        "参考文献",
        "1. Smith A. Example paper. Journal. 2024;1:1-2",
        "2. Doe B. Second paper. Journal. 2024;2:3-4",
    ]


def test_noise_block_filters_vertical_download_watermark():
    watermark = "D|o|w|n|l|o|a|d|e|d| |f|r|o|m| |h|t|t|p|s|:|/|/"

    assert reflow.is_noise_block(watermark, page_number=2, page_width=595, x0=573)


def test_noise_block_filters_publisher_page_chrome():
    assert reflow.is_noise_block(
        "Downloaded via SHANGHAI UNIV on June 29, 2025 at 14:21:34 (UTC).",
        page_number=1,
        page_width=595,
        x0=72,
    )
    assert reflow.is_noise_block("Article Recommendations", 1, 595, 72)
    assert reflow.is_noise_block("Check for updates 1234567890():,;", 1, 595, 72)


def test_noise_block_filters_garbled_latin_ocr_fragments():
    garbled = "igrereloshowinthfeiz5%foigioloicramterothfoteieinluinfato.T-aisrerethrelaivch(prc)"

    assert reflow.is_noise_block(garbled, page_number=2, page_width=595, x0=80)
    assert not reflow.is_noise_block("Model selection", page_number=2, page_width=595, x0=80)


def test_noise_block_filters_short_chart_label_fragments():
    assert reflow.is_noise_block(",(R).,.Ticin0%tefe.,,.0,.0amleiz(n", 2, 595, 80)
    assert reflow.is_noise_block("(ctala),(e)PO(proid),()", 2, 595, 80)


def test_inline_latin_ocr_tail_is_removed_from_chinese_paragraph():
    text = "切花玫瑰的MDA含量在igreforminreicivlsfoigramtelnrutechinlerninthirSHlu(a)"

    cleaned = reflow.clean_block_text(text)

    assert "igreformin" not in cleaned
    assert cleaned == "切花玫瑰的MDA含量"


def test_inline_latin_ocr_prefix_is_removed_before_chinese_caption():
    text = "inictethit.M,msqrero图5. 使用最佳性能模型预测缺失值后的t-SNE分析。"

    cleaned = reflow.clean_block_text(text)

    assert cleaned.startswith("图5")
    assert "inictethit" not in cleaned


def test_extract_figures_filters_small_images(tmp_path):
    source_pdf = tmp_path / "source.pdf"
    small_png = tmp_path / "small.png"
    large_png = tmp_path / "large.png"

    pix_small = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 100), 0)
    pix_small.clear_with(0xFFFFFF)
    pix_small.save(small_png)
    pix_large = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 700, 500), 0)
    pix_large.clear_with(0xFFFFFF)
    pix_large.save(large_png)

    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.insert_image(fitz.Rect(10, 10, 60, 60), filename=small_png)
    page.insert_image(fitz.Rect(10, 100, 500, 450), filename=large_png)
    doc.save(source_pdf)
    doc.close()

    figures = reflow.extract_figures(source_pdf, tmp_path / "images")

    assert len(figures) == 1
    assert figures[0].width == 700
    assert Path(figures[0].path).exists()


def test_reflow_text_pdf_path_prefers_sibling_text_layer_pdf(tmp_path):
    text_pdf = tmp_path / "article.no_watermark.zh.mono.pdf"
    visual_safe_pdf = tmp_path / "article.no_watermark.zh.mono.visual_safe.pdf"
    text_pdf.write_bytes(b"%PDF-text")
    visual_safe_pdf.write_bytes(b"%PDF-image")

    assert reflow.reflow_text_pdf_path(visual_safe_pdf) == text_pdf


def test_validate_translated_pdf_coverage_rejects_partial_translation(tmp_path):
    pdf_path = tmp_path / "partial.pdf"
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "研究论文 银纳米颗粒延长切花瓶插寿命。")
    page2 = doc.new_page()
    page2.insert_textbox(
        fitz.Rect(72, 72, 520, 760),
        "This page is still untranslated English body text. " * 80,
        fontsize=10,
    )
    doc.save(pdf_path)
    doc.close()

    assert reflow.find_untranslated_body_pages(pdf_path) == [2]


# These sample PDFs are the broken baseline for the font-fallback regression.
@pytest.mark.parametrize(
    "sample_name",
    [
        "tmp_font_test.pdf",
        "tmp_fpdf_NotoSerif.pdf",
        "tmp_fpdf_SimSun.pdf",
    ],
)
def test_find_placeholder_glyph_pages_flags_existing_font_samples(sample_name):
    sample_pdf = Path(__file__).resolve().parents[1] / "pdf2zh_files" / sample_name

    assert reflow.find_placeholder_glyph_pages(sample_pdf) == [1]


def test_font_probe_renders_polish_latin_extended_characters(tmp_path):
    pdf_path = _build_font_probe_pdf(
        tmp_path,
        "中文 pNIPAM-DNA łęŁ żółć ąćęłńóśźż ıİ",
    )

    doc = fitz.open(pdf_path)
    try:
        text = doc[0].get_text()
    finally:
        doc.close()

    for char in "łęŁżółćąćęłńóśźżıİ":
        assert char in text
    assert "?" not in text


def test_reflow_text_pdf_path_keeps_visual_safe_pdf_without_sibling(tmp_path):
    visual_safe_pdf = tmp_path / "article.no_watermark.zh.mono.visual_safe.pdf"
    visual_safe_pdf.write_bytes(b"%PDF-image")

    assert reflow.reflow_text_pdf_path(visual_safe_pdf) == visual_safe_pdf


def test_build_markdown_inserts_figures_near_matching_figure_reference(tmp_path):
    image = tmp_path / "images" / "figure_01.png"
    image.parent.mkdir()
    image.write_bytes(b"fake")
    figure = reflow.FigureAsset(1, 5, 54, 700, 500, str(image))

    markdown = reflow.build_markdown(["结果", "图1显示处理效果。"], [figure], tmp_path)

    assert "## 结果" in markdown
    assert "图1. 原文第5页图像" in markdown
    assert "./images/figure_01.png" in markdown


def test_bundled_pandoc_translation_data_defines_chinese_labels():
    translation_path = reflow.bundled_pandoc_data_dir() / "translations" / "zh.yaml"
    translations = translation_path.read_text(encoding="utf-8")

    assert "Abstract: 摘要" in translations
    assert "Figure: 图" in translations


def test_build_docx_uses_bundled_chinese_pandoc_translations(tmp_path, capfd):
    pandoc = shutil.which("pandoc")
    if not pandoc:
        pytest.skip("pandoc is not available")

    image = tmp_path / "figure.png"
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), 0)
    pixmap.clear_with(0xFFFFFF)
    pixmap.save(image)
    markdown_path = tmp_path / "localized.md"
    markdown_path.write_text(
        "\n".join(
            [
                "---",
                "lang: zh-CN",
                "abstract: 测试内容。",
                "---",
                "",
                "![示例内容](./figure.png){width=95%}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    docx_path = tmp_path / "localized.docx"

    reflow.build_docx(markdown_path, docx_path, None)
    warnings = capfd.readouterr().err
    rendered = subprocess.run(
        [pandoc, str(docx_path), "-t", "plain"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout

    assert "Could not load translations for zh-CN" not in warnings
    assert "has no translation defined" not in warnings
    assert "摘要" in rendered
    assert "Abstract" not in rendered
    assert "Figure" not in rendered


def test_build_latex_uses_two_column_article_and_figures(tmp_path):
    image = tmp_path / "images" / "figure_01.png"
    image.parent.mkdir()
    image.write_bytes(b"fake")
    figure = reflow.FigureAsset(1, 5, 54, 700, 500, str(image))
    paragraphs = [
        "鲜切花保鲜研究吴雨阳1，朱俊1",
        "1天津市动植物抗性重点实验室，电子邮箱：test@example.com",
        "摘要",
        "这是一段摘要。",
        "关键词：鲜切花；保鲜",
        "结果",
        "图1显示处理效果。",
    ]

    latex = reflow.build_latex(paragraphs, [figure], tmp_path)

    assert r"\documentclass[12pt,a4paper]{article}" in latex
    assert r"\usepackage{xeCJK}" in latex
    assert r"\usepackage{newunicodechar}" in latex
    assert r"\usepackage{lineno}" in latex
    assert r"\usepackage[hidelinks]{hyperref}" in latex
    assert r"\linenumbers" in latex
    assert "Elsevier-style initial-submission layout" in latex
    assert "Horticulture Research" not in latex
    assert "Postharvest Biology" not in latex
    assert "关键词" in latex
    assert "Translated reflow" not in latex
    assert r"\captionof{figure}" in latex
    assert "angle=90" not in latex
    assert "figure_01.png" in latex
    assert "这是一段摘要" in latex
