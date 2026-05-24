from pathlib import Path

import pytest

from babeldoc.document_il import il_version_1
from babeldoc.document_il.midend.typesetting import Typesetting, TypesettingUnit
from pdf2zh.translation_engine import (
    ENGINE_BABELDOC,
    ENGINE_LEGACY,
    _create_visual_safe_pdf,
    _normalize_tounicode_cmap,
    _visual_safe_pdf_path,
    normalize_engine,
    pages_to_babeldoc_pages,
    translate_file_with_engine,
    translate_stream_with_engine,
)
from pdf2zh.translation_options import TranslationOptions


def test_pages_to_babeldoc_pages_converts_zero_based_pages():
    assert pages_to_babeldoc_pages([0, 1, 4]) == "1,2,5"
    assert pages_to_babeldoc_pages(None) == ""
    assert pages_to_babeldoc_pages([]) == ""


def test_normalize_engine_defaults_and_aliases():
    assert normalize_engine(None) == ENGINE_BABELDOC
    assert normalize_engine("babel") == ENGINE_BABELDOC
    assert normalize_engine("old") == ENGINE_LEGACY
    with pytest.raises(ValueError):
        normalize_engine("unknown")


def test_tounicode_cmap_normalization_fixes_compatibility_targets():
    cmap = """
1 beginbfchar
<0001> <F9BA>
endbfchar
3 beginbfrange
<0002> <0002> <F967>
<0003> <0003> <F9E9>
<0004> <0005> <F900>
endbfrange
2 beginbfrange
<0006> <0007> [<F98A> <F97E>]
endbfrange
"""

    normalized, count = _normalize_tounicode_cmap(cmap)

    assert count == 5
    assert "<0001> <4E86>" in normalized
    assert "<0002> <4E0D>" in normalized
    assert "<0003> <91CC>" in normalized
    assert "<0004> <0005> <F900>" in normalized
    assert "<0006> <0007> [<529B> <91CF>]" in normalized


def test_visual_safe_pdf_uses_sibling_path_and_preserves_page_count(tmp_path):
    import pymupdf

    source_pdf = tmp_path / "sample.zh.dual.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=120)
    page.insert_text((20, 60), "测试 visual safe")
    doc.save(source_pdf)
    doc.close()

    output_pdf = Path(_create_visual_safe_pdf(source_pdf, scale=1.0))

    assert output_pdf == _visual_safe_pdf_path(source_pdf)
    assert output_pdf.exists()
    output_doc = pymupdf.open(output_pdf)
    try:
        assert output_doc.page_count == 1
    finally:
        output_doc.close()


def test_stream_babeldoc_falls_back_to_legacy(monkeypatch):
    options = TranslationOptions(engine=ENGINE_BABELDOC, fallback=True)

    def fail_babeldoc(stream, options):
        raise RuntimeError("boom")

    def legacy(stream, options):
        return b"mono", b"dual"

    monkeypatch.setattr("pdf2zh.translation_engine._translate_stream_babeldoc", fail_babeldoc)
    monkeypatch.setattr("pdf2zh.translation_engine._translate_stream_legacy", legacy)

    assert translate_stream_with_engine(b"pdf", options) == (b"mono", b"dual")


def test_stream_babeldoc_can_disable_fallback(monkeypatch):
    options = TranslationOptions(engine=ENGINE_BABELDOC, fallback=False)

    def fail_babeldoc(stream, options):
        raise RuntimeError("boom")

    monkeypatch.setattr("pdf2zh.translation_engine._translate_stream_babeldoc", fail_babeldoc)

    with pytest.raises(RuntimeError):
        translate_stream_with_engine(b"pdf", options)


def test_file_babeldoc_returns_result_paths(monkeypatch, tmp_path):
    input_pdf = tmp_path / "input.pdf"
    input_pdf.write_bytes(b"%PDF-1.7\n")
    mono_pdf = tmp_path / "input.zh.mono.pdf"
    dual_pdf = tmp_path / "input.zh.dual.pdf"
    mono_pdf.write_bytes(b"mono")
    dual_pdf.write_bytes(b"dual")
    options = TranslationOptions(engine=ENGINE_BABELDOC, fallback=False)

    def babeldoc(file, output, options, compatible=False):
        assert Path(file) == input_pdf
        assert output == tmp_path
        assert compatible is False
        return str(mono_pdf), str(dual_pdf)

    monkeypatch.setattr("pdf2zh.translation_engine._translate_file_babeldoc", babeldoc)

    assert translate_file_with_engine(str(input_pdf), tmp_path, options) == (
        str(mono_pdf),
        str(dual_pdf),
    )


class FakeFont:
    font_id = "fake"

    def char_lengths(self, text, font_size):
        return [font_size * 0.5 for _ in text]

    def has_glyph(self, codepoint):
        return codepoint


class FakeFontMapper:
    base_font = FakeFont()


class FakeConfig:
    def __init__(self, layout_match="original-box"):
        self.layout_match = layout_match


def make_typesetter(layout_match="original-box"):
    typesetter = Typesetting.__new__(Typesetting)
    typesetter.font_mapper = FakeFontMapper()
    typesetter.translation_config = FakeConfig(layout_match)
    return typesetter


def make_short_chinese_paragraph(
    *,
    box=None,
    layout_label="title",
    original_line_count=3,
    original_text_length=40,
    has_formula=False,
    unicode_text=None,
):
    style = il_version_1.PdfStyle(
        font_id="fake",
        font_size=10,
        graphic_state=il_version_1.GraphicState(),
    )
    paragraph = il_version_1.PdfParagraph(
        box=box or il_version_1.Box(0, 0, 20, 50),
        pdf_style=style,
        pdf_paragraph_composition=[],
        unicode="短文本短文本短文",
        vertical=False,
        first_line_indent=False,
        layout_label=layout_label,
        xobj_id=-1,
    )
    paragraph._pdf2zh_layout_match_original_box = paragraph.box
    paragraph._pdf2zh_layout_match_original_line_count = original_line_count
    paragraph._pdf2zh_layout_match_original_text_length = original_text_length
    paragraph._pdf2zh_layout_match_has_formula = has_formula
    if unicode_text:
        paragraph.unicode = unicode_text
    units = [
        TypesettingUnit(
            unicode=char,
            font=FakeFont(),
            font_size=10,
            style=style,
            xobj_id=-1,
        )
        for char in paragraph.unicode
    ]
    return paragraph, units


def test_original_box_layout_expands_short_translation_without_large_font_scale():
    paragraph, units = make_short_chinese_paragraph()
    typesetter = make_typesetter()
    base = typesetter._make_layout_candidate(
        paragraph,
        units,
        paragraph.box,
        3,
        1.0,
        1.7,
        True,
        0.0,
    )

    candidate = typesetter._select_original_box_candidate(
        paragraph,
        il_version_1.Page(pdf_paragraph=[paragraph], pdf_figure=[], pdf_character=[]),
        units,
        base,
        True,
    )

    assert candidate.score < base.score
    assert candidate.scale <= 1.18
    assert candidate.line_count >= base.line_count
    assert typesetter._box_within_target(candidate.bbox, paragraph.box)


def test_original_box_layout_aggressively_fills_short_body_text():
    paragraph, units = make_short_chinese_paragraph(
        box=il_version_1.Box(0, 0, 24, 120),
        layout_label="plain text",
        original_line_count=6,
        original_text_length=80,
        unicode_text="鐭枃鏈煭鏂囨湰鐭枃鐭枃鏈煭",
    )
    typesetter = make_typesetter()
    base = typesetter._make_layout_candidate(
        paragraph,
        units,
        paragraph.box,
        6,
        1.0,
        1.7,
        True,
        0.0,
    )

    candidate = typesetter._select_original_box_candidate(
        paragraph,
        il_version_1.Page(pdf_paragraph=[paragraph], pdf_figure=[], pdf_character=[]),
        units,
        base,
        True,
    )

    base_height_coverage = (base.bbox.y2 - base.bbox.y) / (
        paragraph.box.y2 - paragraph.box.y
    )
    candidate_height_coverage = (candidate.bbox.y2 - candidate.bbox.y) / (
        paragraph.box.y2 - paragraph.box.y
    )
    assert candidate is not base
    assert candidate.line_count >= 5
    assert candidate.scale <= 1.28
    assert candidate.character_spacing <= 0.12
    assert candidate_height_coverage > base_height_coverage + 0.25
    assert typesetter._box_within_target(candidate.bbox, paragraph.box)


def test_original_box_layout_skips_formula_paragraphs():
    paragraph, units = make_short_chinese_paragraph(has_formula=True)
    typesetter = make_typesetter()
    base = typesetter._make_layout_candidate(
        paragraph,
        units,
        paragraph.box,
        3,
        1.0,
        1.7,
        True,
        0.0,
    )

    candidate = typesetter._select_original_box_candidate(
        paragraph,
        il_version_1.Page(pdf_paragraph=[paragraph], pdf_figure=[], pdf_character=[]),
        units,
        base,
        True,
    )

    assert candidate is base


def test_character_spacing_does_not_expand_latin_abbreviations():
    style = il_version_1.PdfStyle(
        font_id="fake",
        font_size=10,
        graphic_state=il_version_1.GraphicState(),
    )
    paragraph = il_version_1.PdfParagraph(
        box=il_version_1.Box(0, 0, 80, 30),
        pdf_style=style,
        pdf_paragraph_composition=[],
        unicode="SNP",
        vertical=False,
        first_line_indent=False,
        layout_label="plain text",
        xobj_id=-1,
    )
    units = [
        TypesettingUnit(
            unicode=char,
            font=FakeFont(),
            font_size=10,
            style=style,
            xobj_id=-1,
        )
        for char in paragraph.unicode
    ]
    typesetter = make_typesetter()

    spaced_units, fit = typesetter._layout_typesetting_units(
        units,
        paragraph.box,
        1.0,
        1.7,
        paragraph,
        True,
        character_spacing=0.24,
    )

    assert fit
    assert spaced_units[1].box.x == pytest.approx(spaced_units[0].box.x2)
    assert spaced_units[2].box.x == pytest.approx(spaced_units[1].box.x2)


def test_original_box_layout_can_be_disabled():
    paragraph, units = make_short_chinese_paragraph()
    typesetter = make_typesetter("none")
    base = typesetter._make_layout_candidate(
        paragraph,
        units,
        paragraph.box,
        3,
        1.0,
        1.7,
        True,
        0.0,
    )

    candidate = typesetter._select_original_box_candidate(
        paragraph,
        il_version_1.Page(pdf_paragraph=[paragraph], pdf_figure=[], pdf_character=[]),
        units,
        base,
        True,
    )

    assert candidate is base
