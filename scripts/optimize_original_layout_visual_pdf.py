from __future__ import annotations

import argparse
import json
from io import BytesIO
from dataclasses import dataclass
from pathlib import Path

import fitz
from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class DrawText:
    page: int
    rect: tuple[float, float, float, float]
    text: str
    font_size: float
    font: str
    color: tuple[int, int, int] = (0, 0, 0)
    line_spacing: float = 1.16


@dataclass(frozen=True)
class FillRect:
    page: int | None
    rect: tuple[float, float, float, float]
    color: tuple[int, int, int] = (255, 255, 255)


def _font_path(kind: str) -> Path:
    candidates = {
        "serif": [
            Path(r"C:\Windows\Fonts\NotoSerifSC-VF.ttf"),
            Path(r"C:\Windows\Fonts\simsun.ttc"),
        ],
        "sans": [
            Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
            Path(r"C:\Windows\Fonts\msyh.ttc"),
            Path(r"C:\Windows\Fonts\simhei.ttf"),
        ],
    }
    for path in candidates[kind]:
        if path.exists():
            return path
    raise FileNotFoundError(f"No usable {kind} CJK font found")


def _load_font(kind: str, size_pt: float, scale: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_font_path(kind)), max(1, round(size_pt * scale)))


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in text:
        trial = f"{current}{char}"
        bbox = draw.textbbox((0, 0), trial, font=font)
        if current and bbox[2] - bbox[0] > max_width:
            lines.append(current.rstrip())
            current = char.lstrip()
        else:
            current = trial
    if current:
        lines.append(current.rstrip())
    return lines


def _fill_rect(
    draw: ImageDraw.ImageDraw,
    rect: tuple[float, float, float, float],
    color: tuple[int, int, int],
    scale: float,
) -> None:
    x0, y0, x1, y1 = [round(value * scale) for value in rect]
    draw.rectangle((x0, y0, x1, y1), fill=color)


def _draw_wrapped_text(
    draw: ImageDraw.ImageDraw,
    item: DrawText,
    scale: float,
) -> dict:
    x0, y0, x1, y1 = [round(value * scale) for value in item.rect]
    font = _load_font(item.font, item.font_size, scale)
    max_width = x1 - x0
    lines = _wrap_text(draw, item.text, font, max_width)
    line_height = round(item.font_size * scale * item.line_spacing)
    y = y0
    for line in lines:
        draw.text((x0, y), line, font=font, fill=item.color)
        y += line_height
    return {
        "page": item.page + 1,
        "text": item.text[:80],
        "font_size": item.font_size,
        "lines": len(lines),
        "rect": item.rect,
        "overflow": y > y1,
    }


def _acs_analchem_5c00949_fixes(page_count: int) -> tuple[list[FillRect], list[DrawText]]:
    fills = [
        FillRect(0, (50.5, 101.0, 558.0, 171.5)),
        FillRect(0, (73.0, 174.0, 238.0, 190.5)),
        FillRect(None, (438.0, 760.5, 559.5, 777.5)),
    ]
    texts = [
        DrawText(
            0,
            (51.5, 106.0, 556.0, 150.5),
            "功能化 pNIPAM-DNA 水凝胶比色平台用于可视化检测低分子量可溶性 β-淀粉样寡聚体",
            17.0,
            "serif",
            line_spacing=1.05,
        ),
        DrawText(
            0,
            (51.5, 152.0, 556.0, 168.8),
            "Jia Chen, Xuliang Ouyang, Chenxiao Yu, and Juan Xiang*",
            13.0,
            "serif",
            line_spacing=1.0,
        ),
        DrawText(
            0,
            (75.2, 177.2, 236.0, 189.0),
            "引用本文: Anal. Chem. 2025, 97, 10417-10423",
            8.2,
            "sans",
            line_spacing=1.0,
        ),
    ]
    for page in range(page_count):
        texts.append(
            DrawText(
                page,
                (439.0, 761.4, 559.0, 776.5),
                "https://doi.org/10.1021/acs.analchem.5c00949\nAnal. Chem. 2025, 97, 10417-10423",
                5.8,
                "sans",
                line_spacing=1.02,
            )
        )
    return fills, texts


def _select_fixes(input_pdf: Path, page_count: int) -> tuple[list[FillRect], list[DrawText]]:
    if "acs.analchem.5c00949" in input_pdf.name:
        return _acs_analchem_5c00949_fixes(page_count)
    return [], []


def optimize_visual_pdf(input_pdf: Path, output_pdf: Path, scale: float) -> list[dict]:
    doc = fitz.open(input_pdf)
    fills, texts = _select_fixes(input_pdf, len(doc))
    text_by_page: dict[int, list[DrawText]] = {}
    for item in texts:
        text_by_page.setdefault(item.page, []).append(item)

    report: list[dict] = []
    out = fitz.open()
    matrix = fitz.Matrix(scale, scale)
    try:
        for page_index, page in enumerate(doc):
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            draw = ImageDraw.Draw(image)
            for fill in fills:
                if fill.page is None or fill.page == page_index:
                    _fill_rect(draw, fill.rect, fill.color, scale)
            for item in text_by_page.get(page_index, []):
                report.append(_draw_wrapped_text(draw, item, scale))

            buffer = BytesIO()
            image.save(buffer, format="PNG")
            out_page = out.new_page(width=page.rect.width, height=page.rect.height)
            out_page.insert_image(page.rect, stream=buffer.getvalue())
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        out.save(output_pdf, deflate=True, garbage=4)
    finally:
        out.close()
        doc.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a visual-safe PDF with targeted original-layout font fixes."
    )
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--scale", default=2.5, type=float)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    report = optimize_visual_pdf(args.input, args.output, max(args.scale, 1.0))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
