"""Flask HTTP routes for the network monitoring dashboard and JSON API."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename

from networking.monitor import EmptyHistoryError, MonitorConflictError, MonitorService
from networking.network import (
    STATUS_ONLINE,
    ConnectivityTracker,
    check_http_endpoint,
    get_network_info,
    lookup_dns_records,
    validate_http_url,
    validate_target,
)
from networking.ping_test import ping_target, validate_attempts

logger = logging.getLogger(__name__)

web_bp = Blueprint("web", __name__)


def _get_monitor_service() -> MonitorService:
    return current_app.extensions["monitor_service"]


def _get_connectivity_tracker() -> ConnectivityTracker:
    return current_app.extensions["connectivity_tracker"]


def _json_error(message: str, status_code: int = 400):
    return jsonify({"error": message}), status_code


def _parse_json_object() -> tuple[dict[str, Any] | None, Any]:
    """Parse a JSON request body and ensure it is a JSON object."""
    if not request.is_json:
        return None, _json_error("Request body must be valid JSON.", 400)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, _json_error("Request body must be a JSON object.", 400)
    return data, None


@web_bp.get("/")
def dashboard():
    """Render the main network monitoring web dashboard."""
    return render_template(
        "index.html",
        app_name=current_app.config["APP_NAME"],
        connectivity_host=current_app.config["CONNECTIVITY_HOST"],
        connectivity_port=current_app.config["CONNECTIVITY_PORT"],
        default_interval=current_app.config["MONITOR_DEFAULT_INTERVAL"],
        min_interval=current_app.config["MONITOR_MIN_INTERVAL"],
        max_interval=current_app.config["MONITOR_MAX_INTERVAL"],
        default_attempts=current_app.config["PING_DEFAULT_ATTEMPTS"],
        min_attempts=current_app.config["PING_MIN_ATTEMPTS"],
        max_attempts=current_app.config["PING_MAX_ATTEMPTS"],
        default_latency_threshold=current_app.config["MONITOR_DEFAULT_LATENCY_THRESHOLD_MS"],
        default_failure_threshold=current_app.config["MONITOR_DEFAULT_FAILURE_ALERT_THRESHOLD"],
    )


@web_bp.get("/api/network-info")
def api_network_info():
    """Return local machine network details and configurable connectivity status."""
    raw_host = request.args.get("host")
    raw_port = request.args.get("port")

    host = current_app.config["CONNECTIVITY_HOST"]
    if raw_host is not None and raw_host.strip() != "":
        validation = validate_target(raw_host)
        if not validation.is_valid:
            return _json_error(f"Invalid connectivity host: {validation.error}", 400)
        host = validation.normalized_target

    port: int | None = current_app.config["CONNECTIVITY_PORT"]
    if raw_port is not None and raw_port.strip() != "":
        try:
            port = int(raw_port)
        except ValueError:
            return _json_error("Connectivity port must be a whole number.", 400)
        if not (1 <= port <= 65535):
            return _json_error("Connectivity port must be between 1 and 65535.", 400)
    elif raw_host is not None and raw_host.strip() != "" and host != current_app.config["CONNECTIVITY_HOST"]:
        port = None

    try:
        info = get_network_info()
        tracker = _get_connectivity_tracker()
        connectivity, last_successful = tracker.check(
            host=host,
            port=port,
            timeout=float(current_app.config["CONNECTIVITY_TIMEOUT"]),
        )
    except Exception:
        logger.exception("Failed to gather network info.")
        return _json_error("Unable to inspect local network information.", 500)

    return jsonify(
        {
            "hostname": info.hostname,
            "local_ipv4": info.local_ipv4,
            "ipv4_addresses": info.ipv4_addresses,
            "platform": info.platform_name,
            "note": info.note,
            "connectivity": {
                "status": connectivity.status,
                "online": connectivity.status == STATUS_ONLINE,
                "host": connectivity.host,
                "port": connectivity.port,
                "latency_ms": connectivity.latency_ms,
                "message": connectivity.message,
                "checked_at": connectivity.checked_at,
                "last_successful_check": last_successful,
            },
        }
    )


@web_bp.post("/api/ping")
def api_ping():
    """Validate a target host and run a single cross-platform ping test."""
    data, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    target = data.get("target")
    if not isinstance(target, str):
        return _json_error("Field 'target' is required and must be a string.", 400)

    validation = validate_target(target)
    if not validation.is_valid:
        return _json_error(validation.error, 400)

    attempts = data.get("attempts", current_app.config["PING_DEFAULT_ATTEMPTS"])
    try:
        validated_attempts = validate_attempts(attempts)
    except ValueError as exc:
        return _json_error(str(exc), 400)

    try:
        result = ping_target(
            validation.normalized_target,
            attempts=validated_attempts,
            timeout_ms=int(current_app.config["PING_TIMEOUT_MS"]),
        )
    except Exception:
        logger.exception("Unexpected failure during ping test for %s", validation.normalized_target)
        return _json_error("Ping test failed unexpectedly.", 500)

    return jsonify(
        {
            "target": result.target,
            "resolved_ip": result.resolved_ip,
            "status": result.status,
            "online": result.online,
            "latency_ms": result.latency_ms,
            "sent": result.sent,
            "received": result.received,
            "lost": result.lost,
            "message": result.message,
            "error": result.error,
            "timestamp": result.timestamp,
        }
    )


@web_bp.post("/api/http-check")
def api_http_check():
    """Validate an HTTP/HTTPS URL and check its status code and response time."""
    data, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    raw_url = data.get("url")
    if not isinstance(raw_url, str):
        return _json_error("Field 'url' is required and must be a string.", 400)

    is_valid, normalized_url, error_msg = validate_http_url(raw_url)
    if not is_valid:
        return _json_error(error_msg, 400)

    try:
        result = check_http_endpoint(
            normalized_url,
            timeout=float(current_app.config["HTTP_CHECK_TIMEOUT"]),
        )
    except Exception:
        logger.exception("Unexpected failure during HTTP check for %s", normalized_url)
        return _json_error("HTTP check failed unexpectedly.", 500)

    return jsonify(
        {
            "url": result.url,
            "status": result.status,
            "online": result.online,
            "status_code": result.status_code,
            "latency_ms": result.latency_ms,
            "message": result.message,
            "checked_at": result.checked_at,
        }
    )


@web_bp.post("/api/dns-lookup")
def api_dns_lookup():
    """Validate a hostname/IPv4 and return resolved IPv4 A records."""
    data, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    target = data.get("target")
    if not isinstance(target, str):
        return _json_error("Field 'target' is required and must be a string.", 400)

    validation = validate_target(target)
    if not validation.is_valid:
        return _json_error(validation.error, 400)

    try:
        result = lookup_dns_records(validation.normalized_target)
    except Exception:
        logger.exception("Unexpected failure during DNS lookup for %s", validation.normalized_target)
        return _json_error("DNS lookup failed unexpectedly.", 500)

    return jsonify(
        {
            "hostname": result.hostname,
            "addresses": result.addresses,
            "status": result.status,
            "message": result.message,
            "checked_at": result.checked_at,
        }
    )


@web_bp.post("/api/monitor/start")
def api_monitor_start():
    """Start continuous background monitoring for a validated host and interval."""
    data, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    target = data.get("target")
    if not isinstance(target, str):
        return _json_error("Field 'target' is required and must be a string.", 400)

    raw_interval = data.get(
        "interval",
        data.get("interval_seconds", current_app.config["MONITOR_DEFAULT_INTERVAL"]),
    )

    attempts = data.get("attempts")
    if attempts is not None:
        try:
            attempts = validate_attempts(attempts)
        except ValueError as exc:
            return _json_error(str(exc), 400)

    monitor = _get_monitor_service()
    try:
        status = monitor.start(
            target=target,
            interval_seconds=raw_interval,
            attempts=attempts,
            latency_threshold_ms=data.get("latency_threshold_ms"),
            failure_alert_threshold=data.get("failure_alert_threshold"),
        )
    except MonitorConflictError as exc:
        return _json_error(str(exc), 409)
    except ValueError as exc:
        return _json_error(str(exc), 400)
    except Exception:
        logger.exception("Unexpected error starting continuous monitoring.")
        return _json_error("Unable to start monitoring.", 500)

    return jsonify({"message": "Monitoring started.", "monitor": status})


@web_bp.post("/api/monitor/stop")
def api_monitor_stop():
    """Stop active continuous background monitoring cleanly."""
    monitor = _get_monitor_service()
    try:
        was_running, status = monitor.stop()
    except Exception:
        logger.exception("Unexpected error stopping continuous monitoring.")
        return _json_error("Unable to stop monitoring cleanly.", 500)

    message = (
        "Monitoring stopped." if was_running else "Monitoring is already stopped."
    )
    return jsonify(
        {
            "message": message,
            "was_running": was_running,
            "monitor": status,
        }
    )


@web_bp.get("/api/monitor/status")
def api_monitor_status():
    """Return current monitor state, latest sample, bounded history, and statistics."""
    monitor = _get_monitor_service()
    try:
        return jsonify(monitor.get_status())
    except Exception:
        logger.exception("Failed to read monitoring status.")
        return _json_error("Unable to read monitoring status.", 500)


@web_bp.post("/api/monitor/clear")
def api_monitor_clear():
    """Clear collected monitoring history when monitoring is stopped."""
    monitor = _get_monitor_service()
    if monitor.is_running:
        return _json_error("Stop monitoring before clearing history.", 409)

    monitor.clear_history()
    return jsonify({"message": "Monitoring history cleared.", "monitor": monitor.get_status()})


@web_bp.get("/api/report/export")
def api_report_export():
    """Export collected monitoring history as a safe downloadable CSV report."""
    monitor = _get_monitor_service()
    try:
        csv_content = monitor.build_csv_report()
    except EmptyHistoryError as exc:
        return _json_error(str(exc), 400)
    except Exception:
        logger.exception("Failed to generate CSV report content.")
        return _json_error("Failed to generate monitoring report.", 500)

    reports_dir = Path(current_app.config["REPORTS_DIR"]).resolve()
    timestamp_slug = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = secure_filename(f"network_monitor_report_{timestamp_slug}.csv")
    if not safe_name:
        safe_name = "network_monitor_report.csv"

    target_path = (reports_dir / safe_name).resolve()
    if not target_path.is_relative_to(reports_dir):
        logger.error("Blocked invalid report export path: %s", target_path)
        return _json_error("Invalid report filename.", 400)

    try:
        reports_dir.mkdir(parents=True, exist_ok=True)
        target_path.write_text(csv_content, encoding="utf-8", newline="")
        return send_file(
            target_path,
            mimetype="text/csv; charset=utf-8",
            as_attachment=True,
            download_name=safe_name,
        )
    except OSError:
        logger.exception("Failed to write CSV report file to %s", target_path)
        return _json_error("Could not write CSV report file on server.", 500)
