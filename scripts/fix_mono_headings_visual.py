from __future__ import annotations

import argparse
import io
from pathlib import Path

import fitz
from PIL import Image, ImageDraw, ImageFont


RULES = [
    ("2.6. Characterization of hydrogel", "2.6. 水凝胶表征"),
    ("2.1. Materials", "2.1. 材料"),
    ("2.2. Synthesis of QECS", "2.2. QECS 合成"),
    ("2.3. Synthesis of OPUL", "2.3. OPUL 合成"),
    ("2.4. Synthesis of CA@ZnNPs", "2.4. CA@ZnNPs 合成"),
    ("2.5. Preparation of the Q/O/Zn hydrogel", "2.5. Q/O/Zn 水凝胶制备"),
    ("2.6.1. FT-IR", "2.6.1. 红外光谱"),
    ("1H NMR", "核磁共振"),
    ("2.6.3. Characterization of CA@ZnNPs", "2.6.3. CA@ZnNPs 表征"),
    (
        "2.6.4. X-ray photoelectron spectroscopy (XPS) of Q/O/Zn hydrogel",
        "2.6.4. Q/O/Zn 水凝胶的 X 射线光电子能谱（XPS）",
    ),
    (
        "2.6.5. Hydrogel properties: Self-healing capabilities, vial inversion test,shape adaptation",
        "2.6.5. 水凝胶性质：自愈、倒置试管测试和形状适应",
    ),
    ("2.6.6. Microstructure and EDS energy spectrum analysis", "2.6.6. 微观结构和 EDS 能谱分析"),
    ("2.6.7. Rheology of hydrogels", "2.6.7. 水凝胶流变学"),
    ("2.7. Assay for anti-oxidation activities", "2.7. 抗氧化活性测定"),
    ("2.8. Antibacterial assay for hydrogel", "2.8. 水凝胶抗菌试验"),
    ("2.9. Biosafety evaluation", "2.9. 生物安全性评价"),
    ("2.10. Fruit preservation performance", "2.10. 水果保鲜性能"),
    ("3.1. Characterization of hydrogel", "3.1. 水凝胶表征"),
    ("3.1.1. Characterization of CA@ZnNPs", "3.1.1. CA@ZnNPs 表征"),
    ("3.1.2. FT-IR and 1H NMR", "3.1.2. 红外光谱和核磁共振"),
    ("3.1.3. XPS spectrum of the Q/O/Zn hydrogel", "3.1.3. Q/O/Zn 水凝胶的 XPS 光谱"),
    (
        "3.1.4. Adhesion, shape adaptation, and self-healing of the Q/O/Znhydrogel",
        "3.1.4. Q/O/Zn 水凝胶的黏附、形状适应和自愈",
    ),
    (
        "3.1.5. Micro-morphology and elemental distribution of the hydrogel (SEM-EDS)",
        "3.1.5. 水凝胶的微观形貌和元素分布（SEM-EDS）",
    ),
    ("3.1.6. Rheological behavior of hydrogels", "3.1.6. 水凝胶流变行为"),
    ("3.2. Antioxidant activity of hydrogels", "3.2. 水凝胶抗氧化活性"),
    ("3.3. Biocompatibility of hydrogels", "3.3. 水凝胶生物相容性"),
    ("3.4. Antibacterial activity of hydrogels", "3.4. 水凝胶抗菌活性"),
    ("3.5. Preservation of fruits", "3.5. 水果保鲜"),
]


def translate_heading(text: str) -> str | None:
    for source, target in RULES:
        if text == source:
            return target
    return None


def choose_font_path() -> Path:
    for candidate in (
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
        Path(r"C:\Windows\Fonts\NotoSerifSC-VF.ttf"),
    ):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No usable Chinese font found")


def fit_font(draw: ImageDraw.ImageDraw, font_path: Path, text: str, width: int, height: int, base_px: int):
    lo, hi = 8, max(base_px, 12)
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        font = ImageFont.truetype(str(font_path), mid)
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        if tw <= width and th <= height:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return ImageFont.truetype(str(font_path), best)


def render_text_image(font_path: Path, text: str, rect: fitz.Rect, base_size_pt: float) -> bytes:
    scale = 6
    width = max(1, int(rect.width * scale))
    height = max(1, int(rect.height * scale))
    image = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    font = fit_font(draw, font_path, text, width - 4, height - 2, int(base_size_pt * scale * 1.3))
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = 2
    y = max(0, (height - th) // 2 - bbox[1])
    draw.text((x, y), text, font=font, fill=(0, 0, 0, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("src", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()

    font_path = choose_font_path()
    doc = fitz.open(args.src)
    changes = 0

    for page in doc:
        lines: list[tuple[str, fitz.Rect, float]] = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line.get("spans", []))
                if text.strip():
                    size = max(span.get("size", 8.0) for span in line.get("spans", []))
                    lines.append((text, fitz.Rect(line["bbox"]), size))

        ops: list[tuple[fitz.Rect, str, float]] = []
        i = 0
        while i < len(lines):
            text, rect, size = lines[i]
            if (
                text.startswith(
                    "2.6.5. Hydrogel properties: Self-healing capabilities, vial inversion test,"
                )
                and i + 1 < len(lines)
                and lines[i + 1][0] == "shape adaptation"
            ):
                next_text, next_rect, next_size = lines[i + 1]
                combo_rect = fitz.Rect(rect)
                combo_rect |= next_rect
                combo_rect.x0 -= 1.5
                combo_rect.y0 -= 1.0
                combo_rect.x1 += 1.5
                combo_rect.y1 += 1.0
                ops.append((combo_rect, "2.6.5. 水凝胶性质：自愈、倒置试管测试和形状适应", max(size, next_size)))
                changes += 1
                i += 2
                continue

            if (
                text.startswith("3.1.4. Adhesion, shape adaptation, and self-healing of the Q/O/Zn")
                and i + 1 < len(lines)
                and lines[i + 1][0] == "hydrogel"
            ):
                next_text, next_rect, next_size = lines[i + 1]
                combo_rect = fitz.Rect(rect)
                combo_rect |= next_rect
                combo_rect.x0 -= 1.5
                combo_rect.y0 -= 1.0
                combo_rect.x1 += 1.5
                combo_rect.y1 += 1.0
                ops.append((combo_rect, "3.1.4. Q/O/Zn 水凝胶的黏附、形状适应和自愈", max(size, next_size)))
                changes += 1
                i += 2
                continue

            if (
                text.startswith(
                    "3.1.5. Micro-morphology and elemental distribution of the hydrogel (SEM-"
                )
                and i + 1 < len(lines)
                and lines[i + 1][0] == "EDS)"
            ):
                next_text, next_rect, next_size = lines[i + 1]
                combo_rect = fitz.Rect(rect)
                combo_rect |= next_rect
                combo_rect.x0 -= 1.5
                combo_rect.y0 -= 1.0
                combo_rect.x1 += 1.5
                combo_rect.y1 += 1.0
                ops.append(
                    (combo_rect, "3.1.5. 水凝胶的微观形貌和元素分布（SEM-EDS）", max(size, next_size))
                )
                changes += 1
                i += 2
                continue

            if (
                text.startswith(
                    "3.5.1. Appearance, color, weight loss, decay rate, respiration rate of CO2,"
                )
                and i + 1 < len(lines)
                and lines[i + 1][0] == "pH value, and fruit firmness"
            ):
                next_text, next_rect, next_size = lines[i + 1]
                combo_rect = fitz.Rect(rect)
                combo_rect |= next_rect
                combo_rect.x0 -= 1.5
                combo_rect.y0 -= 1.0
                combo_rect.x1 += 1.5
                combo_rect.y1 += 1.0
                ops.append(
                    (
                        combo_rect,
                        "3.5.1. 外观、颜色、失重、腐烂率、CO2 呼吸速率、pH 值和果实硬度",
                        max(size, next_size),
                    )
                )
                changes += 1
                i += 2
                continue

            if text == "2.6.2." and i + 1 < len(lines) and lines[i + 1][0] == "1H NMR":
                next_text, next_rect, next_size = lines[i + 1]
                combo_rect = fitz.Rect(rect)
                combo_rect |= next_rect
                combo_rect.x0 -= 1.5
                combo_rect.y0 -= 1.0
                combo_rect.x1 += 1.5
                combo_rect.y1 += 1.0
                ops.append((combo_rect, "2.6.2. 核磁共振", max(size, next_size)))
                changes += 1
                i += 2
                continue

            translated = translate_heading(text)
            if translated is not None:
                rect = fitz.Rect(rect)
                rect.x0 -= 1.5
                rect.y0 -= 1.0
                rect.x1 += 1.5
                rect.y1 += 1.0
                ops.append((rect, translated, size))
                changes += 1
            i += 1

        if not ops:
            continue

        for rect, _, _ in ops:
            page.add_redact_annot(rect, fill=(1, 1, 1))
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

        for rect, text, size in ops:
            img = render_text_image(font_path, text, rect, size)
            page.insert_image(rect, stream=img, overlay=True)

    doc.save(args.out, deflate=True, garbage=4)
    doc.close()
    print(args.out.as_posix())
    print(changes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
