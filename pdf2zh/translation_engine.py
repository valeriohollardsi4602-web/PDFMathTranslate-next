"""Unified translation engine orchestration for pdf2zh entrypoints."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
import shutil
import tempfile
from asyncio import CancelledError
from pathlib import Path
from typing import Callable, Optional

from pdfminer.pdfexceptions import PDFValueError

from pdf2zh.translation_options import TranslationOptions
from pdf2zh.translator import OpenAITranslator
from pdf2zh.translator import normalize_translation_text
from pdf2zh.translator_registry import create_translator

logger = logging.getLogger(__name__)

ENGINE_BABELDOC = "babeldoc"
ENGINE_LEGACY = "legacy"
SUPPORTED_ENGINES = {ENGINE_BABELDOC, ENGINE_LEGACY}


class EngineStatus:
    def __init__(self, desc: str):
        self.n = 0
        self.total = 1
        self.desc = desc


def normalize_engine(engine: str | None) -> str:
    engine = (engine or ENGINE_BABELDOC).strip().lower()
    aliases = {
        "babel": ENGINE_BABELDOC,
        "babeldoc": ENGINE_BABELDOC,
        "yadt": ENGINE_BABELDOC,
        "high-fidelity": ENGINE_BABELDOC,
        "hires": ENGINE_BABELDOC,
        "pdf2zh": ENGINE_LEGACY,
        "old": ENGINE_LEGACY,
        "legacy": ENGINE_LEGACY,
    }
    engine = aliases.get(engine, engine)
    if engine not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported translation engine: {engine}")
    return engine


def pages_to_babeldoc_pages(pages: Optional[list[int]]) -> str:
    """Convert internal 0-based page indexes to BabelDOC 1-based page spec."""
    if not pages:
        return ""
    return ",".join(str(page + 1) for page in pages)


def supports_rich_text_translate(translator) -> bool:
    return isinstance(translator, OpenAITranslator) or bool(
        getattr(translator, "CustomPrompt", False)
    )


def translate_stream_with_engine(
    stream: bytes,
    options: TranslationOptions,
) -> tuple[bytes, bytes]:
    engine = normalize_engine(options.engine)
    if engine == ENGINE_LEGACY:
        return _translate_stream_legacy(stream, options)

    try:
        return _translate_stream_babeldoc(stream, options)
    except Exception as exc:
        if not options.fallback:
            raise
        logger.warning(
            "BabelDOC stream translation failed, falling back to legacy engine: %s",
            exc,
            exc_info=True,
        )
        _notify_status(
            options.callback,
            f"BabelDOC failed; falling back to legacy engine: {exc}",
        )
        return _translate_stream_legacy(stream, options)


def translate_file_with_engine(
    file: str,
    output: str | Path,
    options: TranslationOptions,
    *,
    compatible: bool = False,
) -> tuple[str, str]:
    engine = normalize_engine(options.engine)
    if engine == ENGINE_LEGACY:
        return _translate_file_legacy(file, output, options, compatible=compatible)

    try:
        result = _translate_file_babeldoc(file, output, options, compatible=compatible)
        _run_visual_qa_if_requested(file, result[0], options)
        return result
    except Exception as exc:
        if not options.fallback:
            raise
        logger.warning(
            "BabelDOC file translation failed for %s, falling back to legacy engine: %s",
            file,
            exc,
            exc_info=True,
        )
        _notify_status(
            options.callback,
            f"BabelDOC failed; falling back to legacy engine: {exc}",
        )
        result = _translate_file_legacy(file, output, options, compatible=compatible)
        _run_visual_qa_if_requested(file, result[0], options)
        return result


def _translate_stream_legacy(
    stream: bytes,
    options: TranslationOptions,
) -> tuple[bytes, bytes]:
    from pdf2zh.high_level import _translate_stream_with_options
    from pdf2zh.model_loader import get_current_model

    if options.model is None:
        options.model = get_current_model()

    return _translate_stream_with_options(stream, options)


def _translate_file_legacy(
    file: str,
    output: str | Path,
    options: TranslationOptions,
    *,
    compatible: bool = False,
) -> tuple[str, str]:
    from pdf2zh.high_level import (
        _read_pdf_bytes,
        _translate_stream_with_options,
        _write_output_pdfs,
    )
    from pdf2zh.model_loader import get_current_model

    if options.model is None:
        options.model = get_current_model()

    filename = Path(file).stem
    raw_stream = _read_pdf_bytes(file, compatible)
    mono_stream, dual_stream = _translate_stream_with_options(raw_stream, options)
    return _write_output_pdfs(str(output), filename, mono_stream, dual_stream)


def _translate_stream_babeldoc(
    stream: bytes,
    options: TranslationOptions,
) -> tuple[bytes, bytes]:
    with tempfile.TemporaryDirectory(prefix="pdf2zh-babeldoc-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        input_path = tmp_path / "input.pdf"
        input_path.write_bytes(stream)
        mono_path, dual_path = _translate_file_babeldoc(
            str(input_path),
            tmp_path,
            options,
            compatible=False,
        )
        return Path(mono_path).read_bytes(), Path(dual_path).read_bytes()


def _translate_file_babeldoc(
    file: str,
    output: str | Path,
    options: TranslationOptions,
    *,
    compatible: bool = False,
) -> tuple[str, str]:
    babeldoc_high_level, babeldoc_translate, BabelDocConfig, WatermarkOutputMode = (
        _load_babeldoc()
    )
    babeldoc_high_level.init()

    prepared_file, cleanup = _prepare_babeldoc_input(file, compatible)
    try:
        translator = create_translator(
            options.service,
            options.lang_in,
            options.lang_out,
            envs=options.envs,
            prompt=options.prompt,
            ignore_cache=options.ignore_cache,
        )
        output_dir = None if output in ("", None) else output
        config = BabelDocConfig(
            input_file=str(prepared_file),
            font=None,
            pages=pages_to_babeldoc_pages(options.pages),
            output_dir=output_dir,
            doc_layout_model=_babeldoc_layout_model(options.model),
            translator=translator,
            debug=False,
            lang_in=options.lang_in,
            lang_out=options.lang_out,
            no_dual=False,
            no_mono=False,
            qps=max(int(options.thread or 1), 1),
            formular_font_pattern=options.vfont or None,
            formular_char_pattern=options.vchar or None,
            use_rich_pbar=False,
            disable_rich_text_translate=not supports_rich_text_translate(translator),
            skip_clean=compatible or options.skip_subset_fonts,
            report_interval=0.5,
            watermark_output_mode=WatermarkOutputMode.NoWatermark,
            layout_match=options.layout_match,
        )
        result = _run_async_babeldoc(
            babeldoc_translate,
            config,
            options.callback,
            options.cancellation_event,
        )
        if not result.mono_pdf_path or not result.dual_pdf_path:
            raise PDFValueError("BabelDOC did not produce both mono and dual PDFs.")
        _normalize_output_pdf_text_maps(result.mono_pdf_path)
        _normalize_output_pdf_text_maps(result.dual_pdf_path)
        mono_pdf_path = str(result.mono_pdf_path)
        dual_pdf_path = str(result.dual_pdf_path)
        if options.visual_safe_pdf:
            mono_pdf_path = _create_visual_safe_pdf(
                mono_pdf_path,
                scale=options.visual_safe_scale,
            )
            dual_pdf_path = _create_visual_safe_pdf(
                dual_pdf_path,
                scale=options.visual_safe_scale,
            )
        return mono_pdf_path, dual_pdf_path
    finally:
        if cleanup:
            cleanup()


def _load_babeldoc():
    from babeldoc import high_level as babeldoc_high_level
    from babeldoc.high_level import async_translate as babeldoc_translate
    from babeldoc.translation_config import TranslationConfig as BabelDocConfig
    from babeldoc.translation_config import WatermarkOutputMode

    return babeldoc_high_level, babeldoc_translate, BabelDocConfig, WatermarkOutputMode


def _babeldoc_layout_model(model):
    return model if hasattr(model, "handle_document") else None


def _visual_safe_pdf_path(pdf_path: str | Path) -> Path:
    pdf_path = Path(pdf_path)
    return pdf_path.with_name(f"{pdf_path.stem}.visual_safe.pdf")


def _create_visual_safe_pdf(pdf_path: str | Path, *, scale: float = 2.0) -> str:
    """Rasterize pages into a sibling PDF for viewers with fragile CJK font support."""
    import pymupdf

    source_path = Path(pdf_path)
    output_path = _visual_safe_pdf_path(source_path)
    scale = max(float(scale or 2.0), 1.0)

    source_doc = None
    output_doc = None
    try:
        source_doc = pymupdf.open(source_path)
        output_doc = pymupdf.open()
        matrix = pymupdf.Matrix(scale, scale)
        for page in source_doc:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            output_page = output_doc.new_page(
                width=page.rect.width,
                height=page.rect.height,
            )
            output_page.insert_image(page.rect, pixmap=pixmap)
        output_doc.save(output_path, deflate=True, garbage=4)
        logger.info("Created visual-safe PDF: %s", output_path)
        return str(output_path)
    except Exception as exc:
        logger.warning(
            "Unable to create visual-safe PDF for %s: %s",
            pdf_path,
            exc,
            exc_info=True,
        )
        return str(source_path)
    finally:
        if output_doc is not None:
            output_doc.close()
        if source_doc is not None:
            source_doc.close()


_CMAP_HEX_RE = re.compile(r"<([0-9A-Fa-f]+)>")


def _normalize_output_pdf_text_maps(pdf_path: str | Path | None) -> int:
    """Normalize generated PDF ToUnicode maps so copied/extracted text is clean."""
    if not pdf_path:
        return 0

    import pymupdf

    doc = None
    replacements = 0
    try:
        doc = pymupdf.open(pdf_path)
        for xref in range(1, doc.xref_length()):
            replacements += _ensure_identity_cid_to_gid_map(doc, xref)
            key_type, key_value = doc.xref_get_key(xref, "ToUnicode")
            if key_type != "xref":
                continue
            try:
                cmap_xref = int(key_value.split()[0])
            except (IndexError, ValueError):
                continue
            cmap_bytes = doc.xref_stream(cmap_xref)
            if not cmap_bytes:
                continue
            cmap_text = cmap_bytes.decode("latin1", errors="ignore")
            normalized, count = _normalize_tounicode_cmap(cmap_text)
            if count:
                doc.update_stream(cmap_xref, normalized.encode("latin1"))
                replacements += count
        if replacements:
            doc.saveIncr()
            logger.info(
                "Updated %s PDF text/font mappings in %s",
                replacements,
                pdf_path,
            )
        return replacements
    except Exception as exc:
        logger.warning(
            "Unable to normalize PDF text/font mappings in %s: %s",
            pdf_path,
            exc,
            exc_info=True,
        )
        return 0
    finally:
        if doc is not None:
            doc.close()


def _normalize_tounicode_cmap(cmap_text: str) -> tuple[str, int]:
    output_lines = []
    replacements = 0
    block = None

    for line in cmap_text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.endswith("beginbfchar"):
            block = "bfchar"
        elif stripped.endswith("beginbfrange"):
            block = "bfrange"
        elif stripped.endswith("endbfchar") or stripped.endswith("endbfrange"):
            block = None

        if block == "bfchar":
            line, count = _normalize_cmap_hex_targets(line, skip=1)
            replacements += count
        elif block == "bfrange":
            line, count = _normalize_bfrange_line(line)
            replacements += count

        output_lines.append(line)

    return "".join(output_lines), replacements


def _ensure_identity_cid_to_gid_map(doc, xref: int) -> int:
    try:
        subtype = doc.xref_get_key(xref, "Subtype")
    except Exception:
        return 0
    if subtype != ("name", "/CIDFontType2"):
        return 0
    try:
        current = doc.xref_get_key(xref, "CIDToGIDMap")
    except Exception:
        current = None
    if current and current[0] != "null":
        return 0
    doc.xref_set_key(xref, "CIDToGIDMap", "/Identity")
    return 1


def _normalize_bfrange_line(line: str) -> tuple[str, int]:
    tokens = list(_CMAP_HEX_RE.finditer(line))
    if len(tokens) < 3:
        return line, 0

    if "[" in line and "]" in line:
        return _normalize_cmap_hex_targets(line, skip=2)

    start_code, end_code = tokens[0].group(1), tokens[1].group(1)
    if start_code.lower() != end_code.lower():
        return line, 0

    return _normalize_cmap_hex_targets(line, skip=2)


def _normalize_cmap_hex_targets(line: str, *, skip: int) -> tuple[str, int]:
    token_index = 0
    replacements = 0

    def replace(match: re.Match) -> str:
        nonlocal token_index, replacements
        token_index += 1
        if token_index <= skip:
            return match.group(0)

        normalized = _normalize_utf16be_hex(match.group(1))
        if normalized is None:
            return match.group(0)
        replacements += 1
        return f"<{normalized}>"

    return _CMAP_HEX_RE.sub(replace, line), replacements


def _normalize_utf16be_hex(hex_text: str) -> str | None:
    if len(hex_text) % 4:
        return None
    try:
        text = bytes.fromhex(hex_text).decode("utf-16-be")
    except (UnicodeDecodeError, ValueError):
        return None

    normalized = normalize_translation_text(text)
    if normalized == text:
        return None
    return normalized.encode("utf-16-be").hex().upper()


def _prepare_babeldoc_input(
    file: str,
    compatible: bool,
) -> tuple[Path, Optional[Callable[[], None]]]:
    if not compatible:
        return Path(file), None

    from pdf2zh.high_level import convert_to_pdfa

    tmp_dir = Path(tempfile.mkdtemp(prefix="pdf2zh-pdfa-"))
    tmp_path = tmp_dir / f"{Path(file).stem}-pdfa.pdf"
    convert_to_pdfa(file, str(tmp_path))

    def cleanup() -> None:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return tmp_path, cleanup


def _run_async_babeldoc(
    babeldoc_translate,
    config,
    callback,
    cancellation_event,
):
    async def runner():
        from babeldoc.main import create_progress_handler

        result = None
        progress_context, progress_handler = create_progress_handler(config)
        with progress_context:
            async for event in babeldoc_translate(config):
                progress_handler(event)
                if callback:
                    callback(progress_context)
                if cancellation_event and cancellation_event.is_set():
                    config.cancel_translation()
                    raise CancelledError("task cancelled")
                if config.debug:
                    logger.debug(event)
                if event["type"] == "finish":
                    result = event["translate_result"]
                    break
                if event["type"] == "error":
                    raise PDFValueError(event.get("error", "BabelDOC translation error"))
        if result is None:
            raise PDFValueError("BabelDOC translation did not finish.")
        return result

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(runner())

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(lambda: asyncio.run(runner())).result()


def _run_visual_qa_if_requested(
    original_file: str,
    translated_file: str,
    options: TranslationOptions,
) -> None:
    if not options.visual_qa_pages:
        return
    try:
        from pdf2zh.visual_qa import format_visual_qa_report, run_visual_qa

        report = run_visual_qa(
            original_file,
            translated_file,
            pages=options.visual_qa_pages,
        )
        logger.info("Visual QA report:\n%s", format_visual_qa_report(report))
    except Exception:
        logger.warning("Visual QA failed.", exc_info=True)


def _notify_status(callback, desc: str) -> None:
    if not callback:
        return
    try:
        callback(EngineStatus(desc))
    except Exception:
        logger.debug("Progress callback rejected engine status.", exc_info=True)


def copy_result_pair(
    mono_path: str | Path,
    dual_path: str | Path,
    output_dir: str | Path,
    stem: str,
) -> tuple[str, str]:
    """Copy a result pair to legacy -mono/-dual filenames."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    mono_target = output_dir / f"{stem}-mono.pdf"
    dual_target = output_dir / f"{stem}-dual.pdf"
    shutil.copy2(mono_path, mono_target)
    shutil.copy2(dual_path, dual_target)
    return str(mono_target), str(dual_target)
