import asyncio
import importlib.util
import json
import os
import shutil
import sys
import threading
import uuid
from asyncio import CancelledError
from email.message import Message
from pathlib import Path
import typing as T
from urllib.parse import unquote, urlparse

import gradio as gr
import requests
import tqdm
from gradio_pdf import PDF
from string import Template
import logging

from pdf2zh import __version__
from pdf2zh.high_level import translate
from pdf2zh.config import ConfigManager
from pdf2zh.model_loader import get_current_model
from pdf2zh.translator import BaseTranslator
from pdf2zh.translation_engine import supports_rich_text_translate
from pdf2zh.translator_registry import (
    choose_default_display_service,
    create_translator,
    get_display_service_map,
    get_translator_class,
)
from babeldoc.docvision.doclayout import OnnxModel
from babeldoc import __version__ as babeldoc_version

logger = logging.getLogger(__name__)
DOWNLOAD_CHUNK_SIZE = 1024 * 1024
DOWNLOAD_TIMEOUT = (10, 60)

BABELDOC_MODEL = OnnxModel.load_available()

PDF_OUTPUT_MODE = "PDF translation only"
SCI_OUTPUT_MODE = "SCI journal PDF + Word"
ALL_OUTPUT_MODE = "All outputs"
output_mode_choices = [PDF_OUTPUT_MODE, SCI_OUTPUT_MODE, ALL_OUTPUT_MODE]


def should_build_sci_reflow(output_mode: str) -> bool:
    return output_mode in {SCI_OUTPUT_MODE, ALL_OUTPUT_MODE}


def default_output_mode() -> str:
    configured = ConfigManager.get("PDF2ZH_OUTPUT_MODE", PDF_OUTPUT_MODE)
    return configured if configured in output_mode_choices else PDF_OUTPUT_MODE


def load_reflow_module():
    """Load the reflow pipeline from the shared workspace scripts folder."""
    current = Path(__file__).resolve()
    candidates = [Path.cwd() / "scripts" / "reflow_translated_article.py"]
    candidates.extend(
        parent / "scripts" / "reflow_translated_article.py"
        for parent in current.parents
    )
    for candidate in candidates:
        if candidate.exists():
            spec = importlib.util.spec_from_file_location(
                "pdf2zh_reflow_translated_article",
                candidate,
            )
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            return module
    raise gr.Error(
        "SCI journal reflow script was not found. Please keep scripts/reflow_translated_article.py next to this package."
    )


def build_sci_reflow_outputs(
    source_pdf: Path,
    translated_pdf: Path,
    output_root: Path,
    progress=gr.Progress(),
) -> tuple[Path, Path]:
    reflow = load_reflow_module()
    output_dir = output_root / f"{translated_pdf.stem.replace('-mono', '')}_sci_reflow"
    images_dir = output_dir / "images"
    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    progress(0.92, desc="Extracting translated text and source figures...")
    translated_text_pdf = reflow.reflow_text_pdf_path(translated_pdf)
    paragraphs = reflow.extract_translated_paragraphs(translated_text_pdf)
    paragraphs, extracted_captions = reflow.separate_figure_captions(paragraphs)
    paragraphs = reflow.replace_references_with_source(paragraphs, source_pdf)

    progress(0.95, desc="Building SCI journal layout...")
    figures = reflow.extract_figures(source_pdf, images_dir)
    figures = reflow.attach_figure_captions(
        figures,
        extracted_captions,
        reflow.article_figure_caption_overrides(paragraphs),
    )
    markdown_path = output_dir / "translated_reflow.md"
    markdown_path.write_text(
        reflow.build_markdown(paragraphs, figures, output_dir),
        encoding="utf-8",
    )

    docx_path = output_dir / "translated_reflow.docx"
    reference_docx = reflow.write_reference_docx(output_dir)
    reflow.build_docx(markdown_path, docx_path, reference_docx)

    latex_path = output_dir / "translated_reflow_journal.tex"
    latex_path.write_text(
        reflow.build_latex(paragraphs, figures, output_dir),
        encoding="utf-8",
    )
    pdf_path = output_dir / "translated_reflow_journal.pdf"
    reflow.build_pdf(latex_path, pdf_path)
    reflow.write_report(
        output_dir,
        source_pdf,
        translated_text_pdf,
        paragraphs,
        figures,
        docx_path,
        pdf_path,
    )
    return docx_path, pdf_path

# The following variables associate strings with translators
service_map: dict[str, type[BaseTranslator]] = get_display_service_map()

# The following variables associate strings with specific languages
lang_map = {
    "Simplified Chinese": "zh",
    "Traditional Chinese": "zh-TW",
    "English": "en",
    "French": "fr",
    "German": "de",
    "Japanese": "ja",
    "Korean": "ko",
    "Russian": "ru",
    "Spanish": "es",
    "Italian": "it",
}

# The following variable associate strings with page ranges
page_map = {
    "All": None,
    "First": [0],
    "First 5 pages": list(range(0, 5)),
    "Others": None,
}

# Check if this is a public demo, which has resource limits
flag_demo = False

# Limit resources
if ConfigManager.get("PDF2ZH_DEMO"):
    flag_demo = True
    service_map = {
        "Google": get_translator_class("google"),
    }
    page_map = {
        "First": [0],
        "First 20 pages": list(range(0, 20)),
    }
    client_key = ConfigManager.get("PDF2ZH_CLIENT_KEY")
    server_key = ConfigManager.get("PDF2ZH_SERVER_KEY")


# Limit Enabled Services
enabled_services: T.Optional[T.List[str]] = ConfigManager.get("ENABLED_SERVICES")
if isinstance(enabled_services, list):
    default_services = ["Google", "Bing"]
    enabled_services_names = [str(_).lower().strip() for _ in enabled_services]
    enabled_services = [
        k
        for k in service_map.keys()
        if str(k).lower().strip() in enabled_services_names
    ]
    if len(enabled_services) == 0:
        raise RuntimeError("No services available.")
    enabled_services = list(dict.fromkeys(default_services + enabled_services))
else:
    enabled_services = list(service_map.keys())
default_service = choose_default_display_service(enabled_services)


# Configure about Gradio show keys
hidden_gradio_details: bool = bool(ConfigManager.get("HIDDEN_GRADIO_DETAILS"))


# Public demo control
def verify_recaptcha(response):
    """
    This function verifies the reCAPTCHA response.
    """
    recaptcha_url = "https://www.google.com/recaptcha/api/siteverify"
    data = {"secret": server_key, "response": response}
    result = requests.post(recaptcha_url, data=data, timeout=10).json()
    return result.get("success")


def filename_from_content_disposition(content: str | None) -> str | None:
    if not content:
        return None
    message = Message()
    message["content-disposition"] = content
    return message.get_filename()


def safe_pdf_filename(filename: str | None) -> str:
    safe_name = os.path.basename((filename or "").replace("\\", "/"))
    stem = Path(safe_name).stem or "download"
    return f"{stem}.pdf"


def download_with_limit(url: str, save_path: Path, size_limit: int | None) -> Path:
    """
    This function downloads a file from a URL and saves it to a specified path.

    Inputs:
        - url: The URL to download the file from
        - save_path: The path to save the file to
        - size_limit: The maximum size of the file to download

    Returns:
        - The path of the downloaded file
    """
    save_path.mkdir(parents=True, exist_ok=True)
    total_size = 0
    partial_path = None
    try:
        with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as response:
            response.raise_for_status()
            content_length = response.headers.get("Content-Length")
            if size_limit and content_length:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    logger.debug(
                        "Invalid Content-Length from %s: %r", url, content_length
                    )
                else:
                    if declared_size > size_limit:
                        raise gr.Error("Exceeds file size limit")

            filename = filename_from_content_disposition(
                response.headers.get("Content-Disposition")
            )
            if not filename:
                filename = os.path.basename(unquote(urlparse(url).path))
            target_path = save_path / safe_pdf_filename(filename)
            partial_path = target_path.with_suffix(target_path.suffix + ".part")
            with open(partial_path, "wb") as file:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                    if not chunk:
                        continue
                    total_size += len(chunk)
                    if size_limit and total_size > size_limit:
                        raise gr.Error("Exceeds file size limit")
                    file.write(chunk)
            partial_path.replace(target_path)
            partial_path = None
            return target_path
    finally:
        if partial_path is not None:
            partial_path.unlink(missing_ok=True)


def parse_page_selection(page_range: str, page_input: str | None) -> list[int] | None:
    if page_range != "Others":
        return page_map[page_range]

    raw = (page_input or "").strip()
    if not raw:
        raise gr.Error("Please enter pages like 1,3-5.")

    selected_pages: list[int] = []
    try:
        for token in raw.split(","):
            token = token.strip()
            if not token:
                continue
            if "-" in token:
                start_text, end_text = (part.strip() for part in token.split("-", 1))
                start, end = int(start_text), int(end_text)
                if start < 1 or end < start:
                    raise ValueError
                selected_pages.extend(range(start - 1, end))
            else:
                page = int(token)
                if page < 1:
                    raise ValueError
                selected_pages.append(page - 1)
    except ValueError as exc:
        raise gr.Error("Invalid page range. Use pages like 1,3-5.") from exc

    if not selected_pages:
        raise gr.Error("Please enter at least one page.")
    return list(dict.fromkeys(selected_pages))


def stop_translate_file(state: dict) -> None:
    """
    This function stops the translation process.

    Inputs:
        - state: The state of the translation process

    Returns:- None
    """
    session_id = state.get("session_id")
    if session_id is None:
        return
    if session_id in cancellation_event_map:
        logger.info(f"Stopping translation for session {session_id}")
        cancellation_event_map[session_id].set()


def translate_file(
    file_type,
    file_input,
    link_input,
    service,
    lang_from,
    lang_to,
    page_range,
    page_input,
    prompt,
    threads,
    skip_subset_fonts,
    ignore_cache,
    vfont,
    output_mode,
    engine_choice,
    layout_match_choice,
    recaptcha_response,
    state,
    progress=gr.Progress(),
    *envs,
):
    """
    This function translates a PDF file from one language to another.

    Inputs:
        - file_type: The type of file to translate
        - file_input: The file to translate
        - link_input: The link to the file to translate
        - service: The translation service to use
        - lang_from: The language to translate from
        - lang_to: The language to translate to
        - page_range: The range of pages to translate
        - page_input: The input for the page range
        - prompt: The custom prompt for the llm
        - threads: The number of threads to use
        - recaptcha_response: The reCAPTCHA response
        - state: The state of the translation process
        - progress: The progress bar
        - envs: The environment variables

    Returns:
        - The translated file
        - The translated file
        - The translated file
        - The progress bar
        - The progress bar
        - The progress bar
    """
    # Translate PDF content using selected service.
    if flag_demo and not verify_recaptcha(recaptcha_response):
        raise gr.Error("reCAPTCHA fail")

    progress(0, desc="Starting translation...")

    output = Path("pdf2zh_files")
    output.mkdir(parents=True, exist_ok=True)

    if file_type == "File":
        if not file_input:
            raise gr.Error("No input")
        source_file = getattr(file_input, "name", file_input)
        file_path = Path(shutil.copy(source_file, output))
    else:
        if not link_input:
            raise gr.Error("No input")
        file_path = download_with_limit(
            link_input,
            output,
            5 * 1024 * 1024 if flag_demo else None,
        )

    filename = file_path.stem
    file_raw = file_path

    translator = service_map[service]
    engine = "legacy" if str(engine_choice).startswith("Legacy") else "babeldoc"
    layout_match = (
        "none" if str(layout_match_choice).lower().startswith("off") else "original-box"
    )
    selected_page = parse_page_selection(page_range, page_input)
    if should_build_sci_reflow(output_mode) and selected_page is not None:
        raise gr.Error("SCI journal PDF + Word requires translating all pages.")
    lang_from = lang_map[lang_from]
    lang_to = lang_map[lang_to]

    _envs = {}
    for i, env in enumerate(translator.envs.items()):
        _envs[env[0]] = envs[i] if i < len(envs) else env[1]
    for k, v in _envs.items():
        if str(k).upper().endswith("API_KEY") and is_masked_or_invalid_secret(v):
            # Load Real API_KEYs from local configure file
            real_keys: str = ConfigManager.get_env_by_translatername(
                translator, k, None
            )
            _envs[k] = real_keys

    logger.debug("Files before translation: %s", os.listdir(output))

    def progress_bar(t: tqdm.tqdm):
        desc = getattr(t, "desc", "Translating...") or "Translating..."
        total = getattr(t, "total", None) or 1
        progress(min(max(t.n / total, 0), 1), desc=desc)

    try:
        threads = int(threads)
    except (TypeError, ValueError):
        threads = 1

    session_id = uuid.uuid4()
    cancellation_event = threading.Event()
    state["session_id"] = session_id
    cancellation_event_map[session_id] = cancellation_event

    param = {
        "files": [str(file_raw)],
        "pages": selected_page,
        "lang_in": lang_from,
        "lang_out": lang_to,
        "service": f"{translator.name}",
        "output": output,
        "thread": int(threads),
        "callback": progress_bar,
        "cancellation_event": cancellation_event,
        "envs": _envs,
        "prompt": Template(prompt) if prompt else None,
        "skip_subset_fonts": skip_subset_fonts,
        "ignore_cache": ignore_cache,
        "vfont": vfont,  # 添加自定义公式字体正则表达式
        "engine": engine,
        "layout_match": layout_match,
        "visual_safe_pdf": True,
        "visual_safe_scale": 2.0,
        "model": BABELDOC_MODEL if engine == "babeldoc" else get_current_model(),
    }

    try:
        result_files = translate(**param)
    except CancelledError as exc:
        raise gr.Error("Translation cancelled") from exc
    finally:
        cancellation_event_map.pop(session_id, None)
    logger.debug("Files after translation: %s", os.listdir(output))

    file_mono, file_dual = map(Path, result_files[0])
    if not file_mono.exists() or not file_dual.exists():
        raise gr.Error("No output")

    journal_docx = None
    journal_pdf = None
    preview_file = file_mono
    if should_build_sci_reflow(output_mode):
        journal_docx, journal_pdf = build_sci_reflow_outputs(
            source_pdf=file_raw,
            translated_pdf=file_mono,
            output_root=output,
            progress=progress,
        )
        preview_file = journal_pdf

    progress(1.0, desc="Translation complete!")

    return (
        str(file_mono),
        str(preview_file),
        str(file_dual),
        str(journal_pdf) if journal_pdf else None,
        str(journal_docx) if journal_docx else None,
        gr.update(visible=True),
        gr.update(visible=True),
        gr.update(visible=journal_pdf is not None),
        gr.update(visible=journal_docx is not None),
        gr.update(visible=True),
    )


def babeldoc_translate_file(**kwargs):
    from babeldoc.high_level import init as babeldoc_init

    babeldoc_init()
    from babeldoc.high_level import async_translate as babeldoc_translate
    from babeldoc.translation_config import TranslationConfig as YadtConfig

    translator = create_translator(
        kwargs["service"],
        kwargs["lang_in"],
        kwargs["lang_out"],
        envs=kwargs["envs"],
        prompt=kwargs["prompt"],
        ignore_cache=kwargs["ignore_cache"],
    )
    import asyncio
    from babeldoc.main import create_progress_handler

    for file in kwargs["files"]:
        file = file.strip("\"'")
        yadt_config = YadtConfig(
            input_file=file,
            font=None,
            pages=",".join((str(x) for x in getattr(kwargs, "raw_pages", []))),
            output_dir=kwargs["output"],
            doc_layout_model=BABELDOC_MODEL,
            translator=translator,
            debug=False,
            lang_in=kwargs["lang_in"],
            lang_out=kwargs["lang_out"],
            no_dual=False,
            no_mono=False,
            qps=kwargs["thread"],
            use_rich_pbar=False,
            disable_rich_text_translate=not supports_rich_text_translate(translator),
            skip_clean=kwargs["skip_subset_fonts"],
            report_interval=0.5,
        )

        async def yadt_translate_coro(yadt_config):
            progress_context, progress_handler = create_progress_handler(yadt_config)

            # 开始翻译
            with progress_context:
                async for event in babeldoc_translate(yadt_config):
                    progress_handler(event)
                    if yadt_config.debug:
                        logger.debug(event)
                    kwargs["callback"](progress_context)
                    if kwargs["cancellation_event"].is_set():
                        yadt_config.cancel_translation()
                        raise CancelledError
                    if event["type"] == "finish":
                        result = event["translate_result"]
                        logger.info("Translation Result:")
                        logger.info(f"  Original PDF: {result.original_pdf_path}")
                        logger.info(f"  Time Cost: {result.total_seconds:.2f}s")
                        logger.info(f"  Mono PDF: {result.mono_pdf_path or 'None'}")
                        logger.info(f"  Dual PDF: {result.dual_pdf_path or 'None'}")
                        file_mono = result.mono_pdf_path
                        file_dual = result.dual_pdf_path
                        break
            import gc

            gc.collect()
            return (
                str(file_mono),
                str(file_mono),
                str(file_dual),
                gr.update(visible=True),
                gr.update(visible=True),
                gr.update(visible=True),
            )

        return asyncio.run(yadt_translate_coro(yadt_config))


# Global setup
custom_blue = gr.themes.Color(
    c50="#E8F3FF",
    c100="#BEDAFF",
    c200="#94BFFF",
    c300="#6AA1FF",
    c400="#4080FF",
    c500="#165DFF",  # Primary color
    c600="#0E42D2",
    c700="#0A2BA6",
    c800="#061D79",
    c900="#03114D",
    c950="#020B33",
)

custom_css = """
    :root {
        --pdf2zh-bg: #f6f8fb;
        --pdf2zh-surface: #ffffff;
        --pdf2zh-ink: #172033;
        --pdf2zh-muted: #657084;
        --pdf2zh-line: #dce3ee;
        --pdf2zh-blue: #165DFF;
        --pdf2zh-teal: #0f9f96;
        --pdf2zh-soft-blue: #edf4ff;
        --pdf2zh-soft-teal: #e9fbf8;
    }

    body, .gradio-container {
        background: var(--pdf2zh-bg) !important;
        color: var(--pdf2zh-ink) !important;
        font-family:
            Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
            "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif !important;
        letter-spacing: 0 !important;
    }

    footer {visibility: hidden}
    .secondary-text {color: var(--pdf2zh-muted) !important;}
    .env-warning {color: #b45309 !important;}
    .env-success {color: #047857 !important;}

    .app-header {
        border: 1px solid var(--pdf2zh-line);
        border-radius: 8px;
        padding: 20px 24px;
        background:
            linear-gradient(135deg, rgba(22, 93, 255, 0.08), transparent 42%),
            linear-gradient(315deg, rgba(15, 159, 150, 0.10), transparent 48%),
            var(--pdf2zh-surface);
        box-shadow: 0 10px 30px rgba(23, 32, 51, 0.07);
    }

    .app-header h1 {
        margin: 0 0 6px !important;
        color: var(--pdf2zh-ink);
        font-size: 30px !important;
        line-height: 1.16 !important;
        font-weight: 760 !important;
        letter-spacing: 0 !important;
    }

    .app-header p {
        margin: 0 !important;
        max-width: 840px;
        color: var(--pdf2zh-muted);
        font-size: 14px;
        line-height: 1.6;
    }

    .workspace-row {
        align-items: stretch;
        gap: 16px !important;
    }

    .control-panel, .preview-panel {
        border: 1px solid var(--pdf2zh-line) !important;
        border-radius: 8px !important;
        background: var(--pdf2zh-surface) !important;
        box-shadow: 0 10px 30px rgba(23, 32, 51, 0.06);
        padding: 14px !important;
    }

    .panel-title h2, .panel-title h3 {
        margin: 0 0 10px !important;
        color: var(--pdf2zh-ink);
        font-size: 16px !important;
        line-height: 1.35 !important;
        font-weight: 720 !important;
        letter-spacing: 0 !important;
    }

    .section-label {
        margin-top: 8px !important;
        color: var(--pdf2zh-muted) !important;
        font-size: 12px !important;
        font-weight: 700 !important;
        text-transform: uppercase;
        letter-spacing: 0.04em !important;
    }

    .input-file {
        border: 1.4px dashed var(--pdf2zh-blue) !important;
        border-radius: 8px !important;
        background: var(--pdf2zh-soft-blue) !important;
        min-height: 116px !important;
    }

    .result-strip {
        border-top: 1px solid var(--pdf2zh-line);
        padding-top: 12px !important;
        margin-top: 6px !important;
    }

    button.primary, .primary > button {
        background: var(--pdf2zh-blue) !important;
        border-color: var(--pdf2zh-blue) !important;
        box-shadow: 0 8px 18px rgba(22, 93, 255, 0.22) !important;
    }

    button.secondary, .secondary > button {
        border-color: var(--pdf2zh-line) !important;
        color: var(--pdf2zh-ink) !important;
        background: #fff !important;
    }

    .progress-bar-wrap, .progress-bar {
        border-radius: 8px !important;
    }

    .pdf-canvas canvas {
        width: 100%;
        background: #ffffff;
    }

    .pdf-preview {
        min-height: 72vh !important;
        border-radius: 8px !important;
        overflow: hidden !important;
        background: #eef2f7 !important;
    }

    .api-note {
        border-left: 3px solid var(--pdf2zh-teal);
        padding: 8px 12px;
        background: var(--pdf2zh-soft-teal);
        border-radius: 6px;
        color: #21544f;
        font-size: 13px;
        line-height: 1.55;
    }

    .service-front {
        margin-top: 18px;
        border: 1px solid var(--pdf2zh-line);
        border-radius: 8px;
        padding: 18px 22px;
        background: #ffffff;
        box-shadow: 0 10px 30px rgba(23, 32, 51, 0.05);
    }

    .service-front h2 {
        margin: 0 0 6px !important;
        color: var(--pdf2zh-ink);
        font-size: 22px !important;
        line-height: 1.25 !important;
        font-weight: 760 !important;
    }

    .service-front p {
        margin: 0 !important;
        max-width: 900px;
        color: var(--pdf2zh-muted);
        font-size: 14px;
        line-height: 1.6;
    }

    .service-workspace {
        align-items: stretch;
        gap: 16px !important;
        margin-top: 14px;
    }

    .service-panel {
        border: 1px solid var(--pdf2zh-line) !important;
        border-radius: 8px !important;
        background: var(--pdf2zh-surface) !important;
        box-shadow: 0 10px 30px rgba(23, 32, 51, 0.05);
        padding: 14px !important;
    }

    .service-status {
        border-left: 3px solid var(--pdf2zh-blue);
        padding: 10px 12px;
        border-radius: 6px;
        background: var(--pdf2zh-soft-blue);
        color: #26406f;
        font-size: 13px;
        line-height: 1.55;
    }

    .service-output textarea, .api-code textarea {
        font-family:
            "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono",
            monospace !important;
        font-size: 13px !important;
        line-height: 1.55 !important;
    }

    @media (max-width: 980px) {
        .app-header h1 {font-size: 24px !important;}
        .control-panel, .preview-panel {padding: 12px !important;}
        .pdf-preview {min-height: 560px !important;}
        .service-front h2 {font-size: 19px !important;}
    }
    """

demo_recaptcha = """
    <script src="https://www.google.com/recaptcha/api.js?render=explicit" async defer></script>
    <script type="text/javascript">
        var onVerify = function(token) {
            el=document.getElementById('verify').getElementsByTagName('textarea')[0];
            el.value=token;
            el.dispatchEvent(new Event('input'));
        };
    </script>
    """

tech_details_string = f"""
                    <summary>Technical details</summary>
                    - GitHub: <a href="https://github.com/Byaidu/PDFMathTranslate">Byaidu/PDFMathTranslate</a><br>
                    - BabelDOC: <a href="https://github.com/funstory-ai/BabelDOC">funstory-ai/BabelDOC</a><br>
                    - GUI by: <a href="https://github.com/reycn">Rongxin</a><br>
                    - pdf2zh Version: {__version__} <br>
                    - BabelDOC Version: {babeldoc_version}
                """
cancellation_event_map = {}


def is_masked_or_invalid_secret(value: object) -> bool:
    text = "" if value is None else str(value).strip()
    if text in {"", "***"}:
        return True
    if text.lower() in {"your key", "your api key", "api key", "你的key", "你的 key"}:
        return True
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        return True
    return False


def display_env_value(label: str, value: object) -> str:
    if "API_KEY" in str(label).upper() and value:
        return "***"
    return "" if value is None else str(value)


def collect_service_envs(
    translator: type[BaseTranslator], provided_values: tuple[object, ...]
) -> dict:
    configured = ConfigManager.get_translator_by_name(translator.name) or {}
    collected = dict(configured)
    for i, (key, default) in enumerate(translator.envs.items()):
        raw_value = "" if i >= len(provided_values) else provided_values[i]
        if str(key).upper().endswith("API_KEY") and is_masked_or_invalid_secret(
            raw_value
        ):
            value = configured.get(key, default)
        else:
            value = raw_value
        collected[key] = "" if value is None else value
    return collected


def service_env_updates(service_name: str):
    translator = service_map[service_name]
    configured = ConfigManager.get_translator_by_name(translator.name) or {}
    updates = []
    for i in range(3):
        if i < len(translator.envs):
            key, default = list(translator.envs.items())[i]
            value = configured.get(key, ConfigManager.get_env_by_translatername(
                translator, key, default
            ))
            updates.append(
                gr.update(
                    label=key,
                    value=display_env_value(key, value),
                    visible=True,
                )
            )
        else:
            updates.append(gr.update(label=f"API 参数 {i + 1}", value="", visible=False))
    return updates


def service_status_html(service_name: str) -> str:
    translator = service_map[service_name]
    configured = ConfigManager.get_translator_by_name(translator.name) or {}
    env_keys = list(translator.envs.keys())
    configured_count = sum(1 for key in env_keys if configured.get(key))
    if env_keys:
        env_summary = f"{configured_count}/{len(env_keys)} 个参数已配置"
    else:
        env_summary = "此服务不需要额外 API 参数"
    prompt_state = "支持自定义 Prompt" if translator.CustomPrompt else "使用内置 Prompt"
    return (
        '<div class="service-status">'
        f"<strong>{service_name}</strong><br>"
        f"服务标识：<code>{translator.name}</code><br>"
        f"{env_summary} · {prompt_state}"
        "</div>"
    )


def build_service_api_payload(
    service_name: str,
    lang_from: str,
    lang_to: str,
    threads: str,
    engine_choice: str,
    layout_match_choice: str,
) -> str:
    translator = service_map[service_name]
    try:
        thread_count = int(threads)
    except (TypeError, ValueError):
        thread_count = 4
    engine = "legacy" if str(engine_choice).startswith("Legacy") else "babeldoc"
    layout_match = (
        "none" if str(layout_match_choice).lower().startswith("off") else "original-box"
    )
    payload = {
        "endpoint": "POST /v1/translate",
        "multipart": {
            "file": "document.pdf",
            "data": {
                "lang_in": lang_map[lang_from],
                "lang_out": lang_map[lang_to],
                "service": translator.name,
                "thread": thread_count,
                "engine": engine,
                "layout_match": layout_match,
                "skip_subset_fonts": True,
                "ignore_cache": False,
                "visual_safe_pdf": True,
                "visual_safe_scale": 2.0,
            },
        },
        "poll": "GET /v1/translate/{id}",
        "download": [
            "GET /v1/translate/{id}/mono",
            "GET /v1/translate/{id}/dual",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def update_translation_service_frontend(service_name: str):
    translator = service_map[service_name]
    return (
        *service_env_updates(service_name),
        gr.update(visible=translator.CustomPrompt, value=""),
        service_status_html(service_name),
    )


def save_translation_service_config(service_name: str, *env_values):
    translator = service_map[service_name]
    ConfigManager.set_translator_by_name(
        translator.name,
        collect_service_envs(translator, env_values),
    )
    return service_status_html(service_name)


def test_translation_service(
    service_name: str,
    lang_from: str,
    lang_to: str,
    source_text: str,
    prompt: str,
    ignore_cache: bool,
    *env_values,
) -> tuple[str, str]:
    source_text = (source_text or "").strip()
    if not source_text:
        raise gr.Error("请输入需要试译的文本。")
    translator_class = service_map[service_name]
    envs = collect_service_envs(translator_class, env_values)
    translator = create_translator(
        translator_class.name,
        lang_map[lang_from],
        lang_map[lang_to],
        envs=envs,
        prompt=Template(prompt) if prompt else None,
        ignore_cache=ignore_cache,
    )
    result = translator.translate(source_text, ignore_cache=ignore_cache)
    return result, service_status_html(service_name)


# The following code creates the GUI
with gr.Blocks(
    title="PDFMathTranslate - PDF Translation with preserved formats",
    theme=gr.themes.Default(
        primary_hue=custom_blue, spacing_size="sm", radius_size="sm"
    ),
    css=custom_css,
    head=demo_recaptcha if flag_demo else "",
) as demo:
    gr.HTML(
        """
        <header class="app-header">
            <h1>PDFMathTranslate 工作台</h1>
            <p>上传 PDF、选择翻译服务与版式策略，保留公式、图文结构并导出单语、双语、SCI 重排 PDF 与 Word 文件。</p>
        </header>
        """
    )

    with gr.Row(elem_classes=["workspace-row"]):
        with gr.Column(scale=5, min_width=360, elem_classes=["control-panel"]):
            gr.Markdown("## 源文件", elem_classes=["panel-title"])
            file_type = gr.Radio(
                choices=["File", "Link"],
                label="输入方式",
                value="File",
            )
            file_input = gr.File(
                label="选择 PDF 文件" + (" | 小于 5 MB" if flag_demo else ""),
                file_count="single",
                file_types=[".pdf"],
                type="filepath",
                elem_classes=["input-file"],
            )
            link_input = gr.Textbox(
                label="PDF 链接",
                placeholder="https://example.com/document.pdf",
                visible=False,
                interactive=True,
            )
            gr.Markdown("服务与语言", elem_classes=["section-label"])
            service = gr.Dropdown(
                label="翻译服务",
                choices=enabled_services,
                value=default_service,
            )
            envs = []
            default_translator = service_map[default_service]
            default_env_items = list(default_translator.envs.items())
            for i in range(3):
                env_label = f"API 参数 {i + 1}"
                env_value = ""
                env_visible = False
                if i < len(default_env_items):
                    env_label, env_default = default_env_items[i]
                    env_value = ConfigManager.get_env_by_translatername(
                        default_translator, env_label, env_default
                    )
                    env_visible = True
                    if (
                        hidden_gradio_details
                        and "MODEL" not in str(env_label).upper()
                        and env_value
                    ):
                        env_visible = False
                    env_value = display_env_value(env_label, env_value)
                envs.append(
                    gr.Textbox(
                        label=env_label,
                        value=env_value or "",
                        visible=env_visible,
                        interactive=True,
                        type=(
                            "password"
                            if "KEY" in str(env_label).upper()
                            or "TOKEN" in str(env_label).upper()
                            else "text"
                        ),
                    )
                )
            with gr.Row():
                lang_from = gr.Dropdown(
                    label="源语言",
                    choices=lang_map.keys(),
                    value=ConfigManager.get("PDF2ZH_LANG_FROM", "English"),
                )
                lang_to = gr.Dropdown(
                    label="目标语言",
                    choices=lang_map.keys(),
                    value=ConfigManager.get("PDF2ZH_LANG_TO", "Simplified Chinese"),
                )
            gr.Markdown("页面与输出", elem_classes=["section-label"])
            page_range = gr.Radio(
                choices=page_map.keys(),
                label="翻译页码",
                value=list(page_map.keys())[0],
            )

            page_input = gr.Textbox(
                label="自定义页码",
                placeholder="例如：1,3,5-8",
                visible=False,
                interactive=True,
            )
            output_mode = gr.Radio(
                choices=output_mode_choices,
                label="输出内容",
                value=default_output_mode(),
                interactive=True,
            )

            with gr.Accordion("高级参数", open=False):
                gr.Markdown("#### 实验选项")
                threads = gr.Textbox(
                    label="线程数", interactive=True, value="4"
                )
                skip_subset_fonts = gr.Checkbox(
                    label="跳过字体子集化", interactive=True, value=True
                )
                ignore_cache = gr.Checkbox(
                    label="忽略缓存", interactive=True, value=False
                )
                vfont = gr.Textbox(
                    label="公式字体正则（vfont）",
                    interactive=True,
                    value=ConfigManager.get("PDF2ZH_VFONT", ""),
                )
                prompt = gr.Textbox(
                    label="LLM 自定义 Prompt",
                    interactive=True,
                    visible=False,
                    lines=4,
                )
                engine_choice = gr.Dropdown(
                    label="版式引擎",
                    choices=["BabelDOC 高保真", "Legacy 兼容"],
                    interactive=True,
                    value="BabelDOC 高保真",
                )
                layout_match_choice = gr.Dropdown(
                    label="BabelDOC 版式匹配",
                    choices=["Match original boxes", "Off"],
                    interactive=True,
                    value="Match original boxes",
                )
                envs.append(prompt)

            with gr.Accordion("API 接入", open=False):
                gr.HTML(
                    """
                    <div class="api-note">
                        Gradio 事件名：<code>translate_pdf</code>。
                        项目内置 Flask API：<code>POST /v1/translate</code>、
                        <code>GET /v1/translate/{id}</code>、
                        <code>GET /v1/translate/{id}/mono|dual</code>。
                    </div>
                    """
                )

            def on_select_service(service, evt: gr.EventData):
                translator = service_map[service]
                _envs = []
                for i in range(4):
                    _envs.append(gr.update(visible=False, value=""))
                for i, env in enumerate(translator.envs.items()):
                    label = env[0]
                    value = ConfigManager.get_env_by_translatername(
                        translator, env[0], env[1]
                    )
                    visible = True
                    if hidden_gradio_details:
                        if (
                            "MODEL" not in str(label).upper()
                            and value
                            and hidden_gradio_details
                        ):
                            visible = False
                        # Hidden Keys From Gradio
                        if "API_KEY" in label.upper():
                            value = "***"  # We use "***" Present Real API_KEY
                    _envs[i] = gr.update(
                        visible=visible,
                        label=label,
                        value=display_env_value(label, value),
                    )
                _envs[-1] = gr.update(visible=translator.CustomPrompt)
                return _envs

            def on_select_filetype(file_type):
                return (
                    gr.update(visible=file_type == "File"),
                    gr.update(visible=file_type == "Link"),
                )

            def on_select_page(choice):
                if choice == "Others":
                    return gr.update(visible=True)
                else:
                    return gr.update(visible=False)

            def on_vfont_change(value):
                ConfigManager.set("PDF2ZH_VFONT", value)

            def on_output_mode_change(value):
                ConfigManager.set("PDF2ZH_OUTPUT_MODE", value)

            recaptcha_response = gr.Textbox(
                label="reCAPTCHA Response", elem_id="verify", visible=False
            )
            recaptcha_box = gr.HTML('<div id="recaptcha-box"></div>')
            with gr.Row():
                translate_btn = gr.Button("开始翻译", variant="primary")
                cancellation_btn = gr.Button("取消任务", variant="secondary")
            page_range.select(
                on_select_page,
                page_range,
                page_input,
                api_name=False,
            )
            service.select(
                on_select_service,
                service,
                envs,
                api_name=False,
            )
            vfont.change(
                on_vfont_change,
                inputs=vfont,
                outputs=None,
                api_name=False,
            )
            output_mode.change(
                on_output_mode_change,
                inputs=output_mode,
                outputs=None,
                api_name=False,
            )
            file_type.select(
                on_select_filetype,
                file_type,
                [file_input, link_input],
                api_name=False,
                js=(
                    f"""
                    (a,b)=>{{
                        try{{
                            grecaptcha.render('recaptcha-box',{{
                                'sitekey':'{client_key}',
                                'callback':'onVerify'
                            }});
                        }}catch(error){{}}
                        return [a];
                    }}
                    """
                    if flag_demo
                    else ""
                ),
            )

        with gr.Column(scale=9, min_width=520, elem_classes=["preview-panel"]):
            gr.Markdown("## 文档预览", elem_classes=["panel-title"])
            preview = PDF(
                label="PDF Preview",
                visible=True,
                height=900,
                elem_classes=["pdf-preview"],
            )
            with gr.Column(elem_classes=["result-strip"]):
                output_title = gr.Markdown("## 翻译结果", visible=False)
                with gr.Row():
                    output_file_mono = gr.File(
                        label="单语 PDF", visible=False
                    )
                    output_file_dual = gr.File(
                        label="双语 PDF", visible=False
                    )
                with gr.Row():
                    output_file_journal_pdf = gr.File(
                        label="SCI Journal PDF", visible=False
                    )
                    output_file_journal_docx = gr.File(
                        label="可编辑 Word", visible=False
                    )
            tech_details_tog = gr.Markdown(
                tech_details_string,
                elem_classes=["secondary-text"],
            )

    gr.HTML(
        """
        <section class="service-front">
            <h2>翻译服务</h2>
            <p>集中管理服务参数、试译文本并查看 API 调用结构。这里的配置会写入本机 PDFMathTranslate 配置，PDF 工作台会复用同一套翻译服务。</p>
        </section>
        """
    )
    with gr.Row(elem_classes=["service-workspace"]):
        with gr.Column(scale=5, min_width=360, elem_classes=["service-panel"]):
            gr.Markdown("## 服务配置", elem_classes=["panel-title"])
            service_console_service = gr.Dropdown(
                label="翻译服务",
                choices=enabled_services,
                value=default_service,
            )
            service_status = gr.HTML(service_status_html(default_service))
            service_envs = []
            default_console_translator = service_map[default_service]
            default_console_config = (
                ConfigManager.get_translator_by_name(default_console_translator.name)
                or {}
            )
            default_console_env_items = list(default_console_translator.envs.items())
            for i in range(3):
                env_label = f"API 参数 {i + 1}"
                env_value = ""
                env_visible = False
                if i < len(default_console_env_items):
                    env_label, env_default = default_console_env_items[i]
                    env_value = default_console_config.get(
                        env_label,
                        ConfigManager.get_env_by_translatername(
                            default_console_translator,
                            env_label,
                            env_default,
                        ),
                    )
                    env_value = display_env_value(env_label, env_value)
                    env_visible = True
                service_envs.append(
                    gr.Textbox(
                        label=env_label,
                        value=env_value,
                        visible=env_visible,
                        interactive=True,
                    )
                )
            service_prompt = gr.Textbox(
                label="自定义 Prompt",
                visible=service_map[default_service].CustomPrompt,
                lines=4,
                interactive=True,
                placeholder=(
                    "可使用 ${lang_in}、${lang_out}、${text}，留空时使用内置科学文献翻译 Prompt。"
                ),
            )
            with gr.Row():
                service_save_btn = gr.Button("保存服务参数", variant="secondary")
                service_reset_btn = gr.Button("刷新配置", variant="secondary")

        with gr.Column(scale=7, min_width=520, elem_classes=["service-panel"]):
            gr.Markdown("## 试译与 API", elem_classes=["panel-title"])
            with gr.Row():
                service_lang_from = gr.Dropdown(
                    label="源语言",
                    choices=lang_map.keys(),
                    value=ConfigManager.get("PDF2ZH_LANG_FROM", "English"),
                )
                service_lang_to = gr.Dropdown(
                    label="目标语言",
                    choices=lang_map.keys(),
                    value=ConfigManager.get("PDF2ZH_LANG_TO", "Simplified Chinese"),
                )
            service_sample = gr.Textbox(
                label="试译文本",
                lines=5,
                value=(
                    "Recent advances in PDF layout analysis enable more faithful "
                    "translation while preserving formulas, figures, and references."
                ),
                interactive=True,
            )
            service_ignore_cache = gr.Checkbox(
                label="本次试译忽略缓存",
                value=False,
                interactive=True,
            )
            service_test_btn = gr.Button("试译文本", variant="primary")
            service_test_output = gr.Textbox(
                label="试译结果",
                lines=7,
                interactive=False,
                elem_classes=["service-output"],
            )
            with gr.Accordion("API 请求示例", open=False):
                with gr.Row():
                    service_api_threads = gr.Textbox(
                        label="线程数",
                        value="4",
                        interactive=True,
                    )
                    service_api_engine = gr.Dropdown(
                        label="版式引擎",
                        choices=["BabelDOC 高保真", "Legacy 兼容"],
                        value="BabelDOC 高保真",
                        interactive=True,
                    )
                    service_api_layout = gr.Dropdown(
                        label="版式匹配",
                        choices=["Match original boxes", "Off"],
                        value="Match original boxes",
                        interactive=True,
                    )
                service_api_payload = gr.Code(
                    label="请求结构",
                    language="json",
                    value=build_service_api_payload(
                        default_service,
                        ConfigManager.get("PDF2ZH_LANG_FROM", "English"),
                        ConfigManager.get("PDF2ZH_LANG_TO", "Simplified Chinese"),
                        "4",
                        "BabelDOC 高保真",
                        "Match original boxes",
                    ),
                    interactive=False,
                    elem_classes=["api-code"],
                )

    # Event handlers
    file_input.upload(
        lambda x: x,
        inputs=file_input,
        outputs=preview,
        api_name=False,
        js=(
            f"""
            (a,b)=>{{
                try{{
                    grecaptcha.render('recaptcha-box',{{
                        'sitekey':'{client_key}',
                        'callback':'onVerify'
                    }});
                }}catch(error){{}}
                return [a];
            }}
            """
            if flag_demo
            else ""
        ),
    )

    state = gr.State({"session_id": None})

    translate_btn.click(
        translate_file,
        inputs=[
            file_type,
            file_input,
            link_input,
            service,
            lang_from,
            lang_to,
            page_range,
            page_input,
            prompt,
            threads,
            skip_subset_fonts,
            ignore_cache,
            vfont,
            output_mode,
            engine_choice,
            layout_match_choice,
            recaptcha_response,
            state,
            *envs,
        ],
        outputs=[
            output_file_mono,
            preview,
            output_file_dual,
            output_file_journal_pdf,
            output_file_journal_docx,
            output_file_mono,
            output_file_dual,
            output_file_journal_pdf,
            output_file_journal_docx,
            output_title,
        ],
        api_name="translate_pdf",
    ).then(
        lambda: None,
        api_name=False,
        js="()=>{grecaptcha.reset()}" if flag_demo else "",
    )

    cancellation_btn.click(
        stop_translate_file,
        inputs=[state],
        api_name="cancel_translation",
    )

    service_console_service.select(
        update_translation_service_frontend,
        inputs=service_console_service,
        outputs=[
            *service_envs,
            service_prompt,
            service_status,
        ],
        api_name=False,
    )
    service_reset_btn.click(
        update_translation_service_frontend,
        inputs=service_console_service,
        outputs=[
            *service_envs,
            service_prompt,
            service_status,
        ],
        api_name=False,
    )
    service_save_btn.click(
        save_translation_service_config,
        inputs=[service_console_service, *service_envs],
        outputs=service_status,
        api_name="save_translation_service",
    )
    service_test_btn.click(
        test_translation_service,
        inputs=[
            service_console_service,
            service_lang_from,
            service_lang_to,
            service_sample,
            service_prompt,
            service_ignore_cache,
            *service_envs,
        ],
        outputs=[service_test_output, service_status],
        api_name="test_translation_service",
    )
    for api_input in [
        service_console_service,
        service_lang_from,
        service_lang_to,
        service_api_threads,
        service_api_engine,
        service_api_layout,
    ]:
        api_input.change(
            build_service_api_payload,
            inputs=[
                service_console_service,
                service_lang_from,
                service_lang_to,
                service_api_threads,
                service_api_engine,
                service_api_layout,
            ],
            outputs=service_api_payload,
            api_name=False,
        )


def parse_user_passwd(file_path: str) -> tuple:
    """
    Parse the user name and password from the file.

    Inputs:
        - file_path: The file path to read.
    Outputs:
        - tuple_list: The list of tuples of user name and password.
        - content: The content of the file
    """
    tuple_list = []
    content = ""
    if not file_path:
        return tuple_list, content
    if len(file_path) == 2:
        try:
            with open(file_path[1], "r", encoding="utf-8") as file:
                content = file.read()
        except FileNotFoundError:
            logger.warning("Auth message file not found: %s", file_path[1])
    try:
        with open(file_path[0], "r", encoding="utf-8") as file:
            tuple_list = [
                tuple(line.strip().split(",")) for line in file if line.strip()
            ]
    except FileNotFoundError:
        logger.warning("Auth file not found: %s", file_path[0])
    return tuple_list, content


def setup_gui(
    share: bool = False, auth_file: list | None = None, server_port=7860
) -> None:
    """
    Setup the GUI with the given parameters.

    Inputs:
        - share: Whether to share the GUI.
        - auth_file: The file path to read the user name and password.

    Outputs:
        - None
    """
    if auth_file is None:
        auth_file = ["", ""]
    user_list, html = parse_user_passwd(auth_file)
    if flag_demo:
        demo.launch(server_name="0.0.0.0", max_file_size="5mb", inbrowser=True)
    else:
        if len(user_list) == 0:
            try:
                demo.launch(
                    server_name="0.0.0.0",
                    debug=True,
                    inbrowser=True,
                    share=share,
                    server_port=server_port,
                )
            except Exception:
                logger.warning(
                    "Error launching GUI using 0.0.0.0.\nThis may be caused by global mode of proxy software."
                )
                try:
                    demo.launch(
                        server_name="127.0.0.1",
                        debug=True,
                        inbrowser=True,
                        share=share,
                        server_port=server_port,
                    )
                except Exception:
                    logger.warning(
                        "Error launching GUI using 127.0.0.1.\nThis may be caused by global mode of proxy software."
                    )
                    demo.launch(
                        debug=True, inbrowser=True, share=True, server_port=server_port
                    )
        else:
            try:
                demo.launch(
                    server_name="0.0.0.0",
                    debug=True,
                    inbrowser=True,
                    share=share,
                    auth=user_list,
                    auth_message=html,
                    server_port=server_port,
                )
            except Exception:
                logger.warning(
                    "Error launching GUI using 0.0.0.0.\nThis may be caused by global mode of proxy software."
                )
                try:
                    demo.launch(
                        server_name="127.0.0.1",
                        debug=True,
                        inbrowser=True,
                        share=share,
                        auth=user_list,
                        auth_message=html,
                        server_port=server_port,
                    )
                except Exception:
                    logger.warning(
                        "Error launching GUI using 127.0.0.1.\nThis may be caused by global mode of proxy software."
                    )
                    demo.launch(
                        debug=True,
                        inbrowser=True,
                        share=True,
                        auth=user_list,
                        auth_message=html,
                        server_port=server_port,
                    )


# For auto-reloading while developing
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    setup_gui()
