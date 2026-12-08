"""Application configuration for the Python Network Monitoring System."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class Config:
    """Default configuration values, overridable via environment variables."""

    APP_NAME = "Python Network Monitoring System"
    SECRET_KEY = os.environ.get("NETMON_SECRET_KEY", "dev-local-network-monitor")

    REPORTS_DIR = Path(
        os.environ.get("NETMON_REPORTS_DIR", str(BASE_DIR / "reports"))
    ).resolve()

    # Configurable internet connectivity probe target (do not assume one DNS is always reachable)
    CONNECTIVITY_HOST = os.environ.get("NETMON_CONNECTIVITY_HOST", "1.1.1.1")
    CONNECTIVITY_PORT = int(os.environ.get("NETMON_CONNECTIVITY_PORT", "443"))
    CONNECTIVITY_TIMEOUT = float(os.environ.get("NETMON_CONNECTIVITY_TIMEOUT", "2.5"))

    # Ping test defaults & safe bounds
    PING_DEFAULT_ATTEMPTS = 2
    PING_MIN_ATTEMPTS = 1
    PING_MAX_ATTEMPTS = 10
    PING_TIMEOUT_MS = 2000

    # HTTP/HTTPS website check timeout
    HTTP_CHECK_TIMEOUT = float(os.environ.get("NETMON_HTTP_TIMEOUT", "5.0"))

    # Continuous monitoring defaults & safe bounds
    MONITOR_DEFAULT_INTERVAL = 5
    MONITOR_MIN_INTERVAL = 2
    MONITOR_MAX_INTERVAL = 300
    MONITOR_HISTORY_LIMIT = 500
    MONITOR_DEFAULT_LATENCY_THRESHOLD_MS = 150.0
    MONITOR_DEFAULT_FAILURE_ALERT_THRESHOLD = 3

    # Server defaults
    HOST = os.environ.get("NETMON_HOST", "127.0.0.1")
    PORT = int(os.environ.get("NETMON_PORT", "5000"))
    DEBUG = os.environ.get("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
