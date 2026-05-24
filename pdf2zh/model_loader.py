"""Helpers for resolving the document layout model explicitly."""

from __future__ import annotations

from pdf2zh.doclayout import ModelInstance, OnnxModel


def resolve_model(onnx_path: str | None = None) -> OnnxModel:
    """Load and store the document layout model used by current entrypoints."""
    ModelInstance.value = OnnxModel(onnx_path) if onnx_path else OnnxModel.load_available()
    return ModelInstance.value


def get_current_model() -> OnnxModel:
    """Return the current model, loading the default model if needed."""
    if ModelInstance.value is None:
        return resolve_model()
    return ModelInstance.value
