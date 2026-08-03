from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, render_template, request
from werkzeug.exceptions import HTTPException

from cameraq.api import api
from cameraq.errors import CameraQError
from cameraq.runtime import RuntimeServices, build_runtime


def default_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def create_app(
    *,
    project_root: Path | None = None,
    config_path: Path | None = None,
    backend_override: str | None = None,
    runtime: RuntimeServices | None = None,
) -> Flask:
    root = (project_root or default_project_root()).resolve()
    selected_config = (config_path or root / "config" / "cameraq.json").resolve()
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.json.sort_keys = False
    app.config.update(PROPAGATE_EXCEPTIONS=False)

    active_runtime = runtime or build_runtime(root, selected_config, backend_override=backend_override)
    app.extensions["cameraq_services"] = active_runtime
    app.register_blueprint(api)

    @app.after_request
    def prevent_stale_ui_documents(response):
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/library")
    def library():
        return render_template("library.html")

    @app.get("/settings")
    def settings():
        return render_template("settings.html")

    @app.get("/help")
    def help_page():
        return render_template("help.html")

    @app.errorhandler(CameraQError)
    def handle_cameraq_error(error: CameraQError):
        return {
            "ok": False,
            "error": {"code": error.code, "message": error.message},
        }, error.status_code

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        if request.path.startswith("/api/"):
            return {
                "ok": False,
                "error": {"code": error.name.lower().replace(" ", "_"), "message": error.description},
            }, error.code
        return error

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        active_runtime.logging.get_logger("api").exception("Unhandled request error: %s", error)
        if request.path.startswith("/api/"):
            return {
                "ok": False,
                "error": {"code": "internal_error", "message": "An unexpected internal error occurred."},
            }, 500
        raise error

    return app
