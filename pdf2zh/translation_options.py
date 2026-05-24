"""Shared translation option object used by entrypoints and core services."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, fields
from string import Template
from typing import Any, Dict, Optional

from pdf2zh.doclayout import OnnxModel


@dataclass
class TranslationOptions:
    pages: Optional[list[int]] = None
    lang_in: str = ""
    lang_out: str = ""
    service: str = ""
    thread: int = 0
    vfont: str = ""
    vchar: str = ""
    callback: object = None
    cancellation_event: Optional[asyncio.Event] = None
    model: Optional[OnnxModel] = None
    envs: Optional[Dict] = None
    prompt: Optional[Template] = None
    skip_subset_fonts: bool = True
    ignore_cache: bool = False
    engine: str = "babeldoc"
    fallback: bool = True
    layout_match: str = "original-box"
    visual_qa_pages: int = 0
    visual_safe_pdf: bool = True
    visual_safe_scale: float = 2.0

    @classmethod
    def from_kwargs(cls, **kwargs: Any) -> "TranslationOptions":
        allowed = {field.name for field in fields(cls)}
        values = {key: value for key, value in kwargs.items() if key in allowed}
        return cls(**values)

    @classmethod
    def from_namespace(cls, namespace: Any) -> "TranslationOptions":
        return cls.from_kwargs(**vars(namespace))
