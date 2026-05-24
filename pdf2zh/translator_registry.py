"""Central translator registration helpers.

This module keeps UI, CLI, and converter code from each maintaining their own
copy of the supported translator list.
"""

from __future__ import annotations

import os
from collections import OrderedDict
from string import Template
from typing import Iterable, Optional

from pdf2zh.config import ConfigManager
from pdf2zh.translator import (
    AnythingLLMTranslator,
    ArgosTranslator,
    AzureOpenAITranslator,
    AzureTranslator,
    BaseTranslator,
    BingTranslator,
    DeepLTranslator,
    DeepLXTranslator,
    DeepseekTranslator,
    DifyTranslator,
    GeminiTranslator,
    FreeTranslator,
    GoogleTranslator,
    GrokTranslator,
    GroqTranslator,
    ModelScopeTranslator,
    OllamaTranslator,
    OpenAITranslator,
    OpenAIlikedTranslator,
    QwenMtTranslator,
    SiliconTranslator,
    TencentTranslator,
    XinferenceTranslator,
    ZhipuTranslator,
)

QUALITY_SERVICE_ORDER = ("qwen-mt", "openai", "deepseek")


TRANSLATOR_CLASSES: tuple[type[BaseTranslator], ...] = (
    FreeTranslator,
    GoogleTranslator,
    BingTranslator,
    DeepLTranslator,
    DeepLXTranslator,
    OllamaTranslator,
    XinferenceTranslator,
    AzureOpenAITranslator,
    OpenAITranslator,
    ZhipuTranslator,
    ModelScopeTranslator,
    SiliconTranslator,
    GeminiTranslator,
    AzureTranslator,
    TencentTranslator,
    DifyTranslator,
    AnythingLLMTranslator,
    ArgosTranslator,
    GrokTranslator,
    GroqTranslator,
    DeepseekTranslator,
    OpenAIlikedTranslator,
    QwenMtTranslator,
)

TRANSLATORS_BY_NAME: dict[str, type[BaseTranslator]] = {
    translator.name: translator for translator in TRANSLATOR_CLASSES
}

DISPLAY_NAME_TO_SERVICE = OrderedDict(
    [
        ("Free (Google+Bing)", "free"),
        ("Google", "google"),
        ("Bing", "bing"),
        ("DeepL", "deepl"),
        ("DeepLX", "deeplx"),
        ("Ollama", "ollama"),
        ("Xinference", "xinference"),
        ("AzureOpenAI", "azure-openai"),
        ("OpenAI", "openai"),
        ("Zhipu", "zhipu"),
        ("ModelScope", "modelscope"),
        ("Silicon", "silicon"),
        ("Gemini", "gemini"),
        ("Azure", "azure"),
        ("Tencent", "tencent"),
        ("Dify", "dify"),
        ("AnythingLLM", "anythingllm"),
        ("Argos Translate", "argos"),
        ("Grok", "grok"),
        ("Groq", "groq"),
        ("DeepSeek", "deepseek"),
        ("OpenAI-liked", "openailiked"),
        ("Ali Qwen-Translation", "qwen-mt"),
    ]
)


def split_service(service: str) -> tuple[str, Optional[str]]:
    """Return translator service name and optional model from service string."""
    service_name, _, service_model = (service or "").partition(":")
    return service_name, service_model or None


def canonicalize_service_name(service: str | None) -> str:
    """Return a canonical translator service name, accepting GUI display labels."""
    service_name, service_model = split_service(service or "")
    service_key = service_name.lower().strip()
    display_map = {
        display_name.lower().strip(): canonical
        for display_name, canonical in DISPLAY_NAME_TO_SERVICE.items()
    }
    canonical = display_map.get(service_key, service_key)
    return f"{canonical}:{service_model}" if service_model else canonical


def get_translator_class(service_name: str) -> type[BaseTranslator]:
    """Look up a translator class by canonical service name."""
    service_key, _ = split_service(canonicalize_service_name(service_name))
    try:
        return TRANSLATORS_BY_NAME[service_key]
    except KeyError as exc:
        raise ValueError("Unsupported translation service") from exc


def create_translator(
    service: str,
    lang_in: str,
    lang_out: str,
    envs: Optional[dict] = None,
    prompt: Optional[Template] = None,
    ignore_cache: bool = False,
) -> BaseTranslator:
    """Create a translator instance from a service string.

    The service string may include a model suffix, e.g. ``ollama:gemma2:9b``.
    """
    service_name, service_model = split_service(service)
    translator_class = get_translator_class(service_name)
    return translator_class(
        lang_in,
        lang_out,
        service_model,
        envs=envs or {},
        prompt=prompt,
        ignore_cache=ignore_cache,
    )


def _configured_env_value(translator: type[BaseTranslator], key: str):
    value = os.environ.get(key)
    if value and value != "***":
        return value
    configured = ConfigManager.get_translator_by_name(translator.name) or {}
    value = configured.get(key)
    if value and value != "***":
        return value
    return None


def _service_has_configured_key(service_name: str) -> bool:
    translator = get_translator_class(service_name)
    api_keys = [key for key in translator.envs if key.upper().endswith("API_KEY")]
    if not api_keys:
        return False
    return any(_configured_env_value(translator, key) for key in api_keys)


def _available_canonical_services(available_services: Iterable[str] | None):
    if available_services is None:
        return set(TRANSLATORS_BY_NAME)
    return {
        split_service(canonicalize_service_name(service))[0]
        for service in available_services
    }


def choose_default_service(available_services: Iterable[str] | None = None) -> str:
    """Choose the best canonical service for quality-focused defaults."""
    available = _available_canonical_services(available_services)
    configured_default = ConfigManager.get("PDF2ZH_DEFAULT_SERVICE", None)
    if configured_default:
        canonical_default = canonicalize_service_name(str(configured_default))
        service_name, _ = split_service(canonical_default)
        if service_name in available:
            return canonical_default

    for service_name in QUALITY_SERVICE_ORDER:
        if service_name in available and _service_has_configured_key(service_name):
            return service_name

    if "free" in available:
        return "free"
    return "google" if "google" in available else next(iter(available), "google")


def choose_default_display_service(
    available_display_names: Iterable[str] | None = None,
) -> str:
    """Choose the GUI display label matching the quality-focused default service."""
    if available_display_names is None:
        available_display_names = DISPLAY_NAME_TO_SERVICE.keys()
    display_by_service = {
        service_name: display_name
        for display_name, service_name in DISPLAY_NAME_TO_SERVICE.items()
        if display_name in available_display_names
    }
    canonical_default = choose_default_service(display_by_service.keys())
    service_name, _ = split_service(canonical_default)
    return display_by_service.get(service_name, next(iter(available_display_names), "Google"))


def list_translators() -> tuple[type[BaseTranslator], ...]:
    """Return registered translator classes in UI/CLI display order."""
    return TRANSLATOR_CLASSES


def get_display_service_map() -> dict[str, type[BaseTranslator]]:
    """Return GUI display labels mapped to translator classes."""
    return {
        display_name: get_translator_class(service_name)
        for display_name, service_name in DISPLAY_NAME_TO_SERVICE.items()
    }
