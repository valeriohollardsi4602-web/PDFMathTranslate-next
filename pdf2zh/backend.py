from __future__ import annotations

import io
import json
import logging
from json import JSONDecodeError
from typing import Any

import tqdm
from flask import Flask, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

from pdf2zh.config import ConfigManager

try:
    from celery import Celery, Task
    from celery.result import AsyncResult
except ModuleNotFoundError as exc:
    Celery = None  # type: ignore[assignment]
    Task = None  # type: ignore[assignment]
    AsyncResult = None  # type: ignore[assignment]
    _CELERY_IMPORT_ERROR: ModuleNotFoundError | None = exc
else:
    _CELERY_IMPORT_ERROR = None


logger = logging.getLogger(__name__)
DEFAULT_MAX_UPLOAD_BYTES = 200 * 1024 * 1024

flask_app = Flask("pdf2zh")
flask_app.config.from_mapping(
    CELERY=dict(
        broker_url=ConfigManager.get("CELERY_BROKER", "redis://127.0.0.1:6379/0"),
        result_backend=ConfigManager.get("CELERY_RESULT", "redis://127.0.0.1:6379/0"),
    )
)


def celery_init_app(app: Flask) -> Any:
    if Celery is None or Task is None:
        raise RuntimeError(
            "Celery is required for the Flask translation API. "
            "Install the backend dependencies before starting this service."
        ) from _CELERY_IMPORT_ERROR

    class FlaskTask(Task):  # type: ignore[misc, valid-type]
        def __call__(self, *args, **kwargs):
            with app.app_context():
                return self.run(*args, **kwargs)

    celery_app = Celery(app.name)
    celery_app.config_from_object(app.config["CELERY"])
    celery_app.Task = FlaskTask
    celery_app.set_default()
    celery_app.autodiscover_tasks()
    app.extensions["celery"] = celery_app
    return celery_app


def _celery_unavailable_response():
    detail = str(_CELERY_IMPORT_ERROR) if _CELERY_IMPORT_ERROR else "unknown error"
    return {
        "error": "Celery backend is not available.",
        "detail": detail,
    }, 503


def _parse_request_args() -> tuple[dict[str, Any] | None, tuple[dict[str, str], int] | None]:
    raw_data = request.form.get("data") or "{}"
    try:
        args = json.loads(raw_data)
    except (JSONDecodeError, TypeError):
        return None, ({"error": "invalid JSON in form field 'data'"}, 400)
    if not isinstance(args, dict):
        return None, ({"error": "form field 'data' must be a JSON object"}, 400)
    return args, None


def _configured_byte_limit(config_key: str, default: int) -> int | None:
    configured = ConfigManager.get(config_key, None)
    if configured in (None, ""):
        return default
    try:
        limit = int(configured)
    except (TypeError, ValueError):
        logger.warning("Invalid %s=%r; using default %s", config_key, configured, default)
        return default
    return limit if limit > 0 else None


def _max_upload_bytes() -> int | None:
    return _configured_byte_limit("PDF2ZH_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES)


def _read_uploaded_file(uploaded_file) -> bytes:
    max_bytes = _max_upload_bytes()
    if max_bytes is None:
        return uploaded_file.stream.read()

    data = uploaded_file.stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RequestEntityTooLarge(
            description=f"uploaded file exceeds {max_bytes} bytes"
        )
    return data


celery_app = celery_init_app(flask_app) if Celery is not None else None


if celery_app is not None:

    @celery_app.task(bind=True)
    def translate_task(
        self,
        stream: bytes,
        args: dict,
    ):
        from pdf2zh import translate_stream
        from pdf2zh.model_loader import get_current_model

        def progress_bar(t: tqdm.tqdm):
            desc = getattr(t, "desc", "Translating...") or "Translating..."
            total = getattr(t, "total", None) or 1
            n = getattr(t, "n", 0)
            self.update_state(
                state="PROGRESS",
                meta={"n": n, "total": total, "desc": desc},
            )
            logger.info("%s: %s / %s", desc, n, total)

        engine = args.get("engine", "babeldoc")
        doc_mono, doc_dual = translate_stream(
            stream,
            callback=progress_bar,
            model=get_current_model() if engine == "legacy" else None,
            **args,
        )
        return doc_mono, doc_dual

else:

    def translate_task(*_args, **_kwargs):
        raise RuntimeError(
            "Celery is required for the Flask translation API."
        ) from _CELERY_IMPORT_ERROR


@flask_app.route("/v1/translate", methods=["POST"])
def create_translate_tasks():
    uploaded_file = request.files.get("file")
    if uploaded_file is None:
        return {"error": "missing multipart file field 'file'"}, 400

    args, error = _parse_request_args()
    if error is not None:
        return error
    if celery_app is None:
        return _celery_unavailable_response()

    try:
        stream = _read_uploaded_file(uploaded_file)
    except RequestEntityTooLarge as exc:
        return {"error": exc.description}, 413
    task = translate_task.delay(stream, args)
    return {"id": task.id}


@flask_app.route("/v1/translate/<id>", methods=["GET"])
def get_translate_task(id: str):
    if celery_app is None:
        return _celery_unavailable_response()

    result: AsyncResult = celery_app.AsyncResult(id)  # type: ignore[valid-type]
    if str(result.state) == "PROGRESS":
        return {"state": str(result.state), "info": result.info}
    return {"state": str(result.state)}


@flask_app.route("/v1/translate/<id>", methods=["DELETE"])
def delete_translate_task(id: str):
    if celery_app is None:
        return _celery_unavailable_response()

    result: AsyncResult = celery_app.AsyncResult(id)  # type: ignore[valid-type]
    result.revoke(terminate=True)
    return {"state": str(result.state)}


@flask_app.route("/v1/translate/<id>/<format>")
def get_translate_result(id: str, format: str):
    if format not in {"mono", "dual"}:
        return {"error": "format must be either 'mono' or 'dual'"}, 400
    if celery_app is None:
        return _celery_unavailable_response()

    result = celery_app.AsyncResult(id)
    if not result.ready():
        return {"error": "task not finished"}, 400
    if not result.successful():
        return {"error": "task failed"}, 400
    doc_mono, doc_dual = result.get()
    to_send = doc_mono if format == "mono" else doc_dual
    return send_file(
        io.BytesIO(to_send),
        mimetype="application/pdf",
        download_name=f"{id}.{format}.pdf",
    )


if __name__ == "__main__":
    flask_app.run()
