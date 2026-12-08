"""Flask application entry point for the Python Network Monitoring System."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from config import Config
from networking.monitor import MonitorService
from networking.network import ConnectivityTracker
from routes.api import web_bp


def _configure_logging() -> None:
    """Configure application-wide standard logging without duplicate handlers."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    _configure_logging()

    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    reports_dir = Path(app.config["REPORTS_DIR"]).resolve()
    reports_dir.mkdir(parents=True, exist_ok=True)
    app.config["REPORTS_DIR"] = reports_dir

    app.extensions["connectivity_tracker"] = ConnectivityTracker()
    app.extensions["monitor_service"] = MonitorService(
        history_limit=int(app.config["MONITOR_HISTORY_LIMIT"]),
        min_interval=int(app.config["MONITOR_MIN_INTERVAL"]),
        max_interval=int(app.config["MONITOR_MAX_INTERVAL"]),
        default_attempts=int(app.config["PING_DEFAULT_ATTEMPTS"]),
        timeout_ms=int(app.config["PING_TIMEOUT_MS"]),
    )

    app.register_blueprint(web_bp)
    _register_error_handlers(app)

    return app


def _register_error_handlers(app: Flask) -> None:
    """Return consistent JSON errors for API routes without exposing internals."""

    @app.errorhandler(404)
    def handle_not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Requested API endpoint was not found."}), 404
        return error

    @app.errorhandler(405)
    def handle_method_not_allowed(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "HTTP method is not allowed for this endpoint."}), 405
        return error

    @app.errorhandler(500)
    def handle_internal_error(error):
        logging.getLogger(__name__).exception("Unhandled server error: %s", error)
        if request.path.startswith("/api/"):
            return jsonify({"error": "An unexpected internal server error occurred."}), 500
        return "An unexpected internal server error occurred.", 500


app = create_app()

if __name__ == "__main__":
    app.run(
        host=app.config["HOST"],
        port=int(app.config["PORT"]),
        debug=bool(app.config["DEBUG"]),
        use_reloader=False,
    )
