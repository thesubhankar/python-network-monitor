"""Thread-safe continuous network monitoring service and CSV export helpers."""

from __future__ import annotations

from collections import deque
import csv
from dataclasses import asdict, dataclass
import io
import logging
import math
import threading
from typing import Any, Callable

from networking.network import (
    STATUS_ERROR,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    current_timestamp,
    validate_target,
)
from networking.ping_test import (
    DEFAULT_PING_ATTEMPTS,
    DEFAULT_TIMEOUT_MS,
    PingResult,
    ping_target,
)

logger = logging.getLogger(__name__)

DEFAULT_HISTORY_LIMIT = 500
DEFAULT_INTERVAL_SECONDS = 5
MIN_INTERVAL_SECONDS = 2
MAX_INTERVAL_SECONDS = 300


class MonitorConflictError(RuntimeError):
    """Raised when attempting to start a monitor while one is already active."""


class EmptyHistoryError(ValueError):
    """Raised when exporting a report while no monitoring samples exist."""


@dataclass(frozen=True)
class MonitorSample:
    """Single monitoring check record stored in bounded memory history."""

    timestamp: str
    target: str
    resolved_ip: str | None
    status: str
    online: bool
    latency_ms: float | None
    sent: int
    received: int
    lost: int
    message: str
    error: str

    def to_dict(self) -> dict[str, Any]:
        """Convert sample to a JSON-serializable dictionary."""
        return asdict(self)


def _sanitize_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula injection while preserving plain text."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def validate_interval(
    interval_seconds: Any,
    min_interval: int = MIN_INTERVAL_SECONDS,
    max_interval: int = MAX_INTERVAL_SECONDS,
) -> float:
    """Validate monitoring interval and enforce safe min/max boundaries."""
    if isinstance(interval_seconds, bool):
        raise ValueError("Monitoring interval must be a number of seconds.")

    try:
        numeric = float(interval_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError("Monitoring interval must be a valid number.") from exc

    if not math.isfinite(numeric):
        raise ValueError("Monitoring interval must be a finite number.")

    if numeric < min_interval or numeric > max_interval:
        raise ValueError(
            f"Monitoring interval must be between {min_interval} and {max_interval} seconds."
        )

    return int(numeric) if numeric.is_integer() else round(numeric, 2)


def validate_latency_threshold(value: Any) -> float | None:
    """Validate optional high-latency threshold in milliseconds."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Latency threshold must be a positive number in milliseconds.")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Latency threshold must be a valid number.") from exc
    if not math.isfinite(numeric) or numeric <= 0 or numeric > 60000:
        raise ValueError("Latency threshold must be between 1 and 60000 ms.")
    return round(numeric, 2)


def validate_failure_threshold(value: Any) -> int | None:
    """Validate optional consecutive-failure alert threshold."""
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            if isinstance(value, str) and value.strip().isdigit():
                value = int(value.strip())
            else:
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise ValueError("Failure alert threshold must be a whole number.") from exc
    if value < 1 or value > 100:
        raise ValueError("Failure alert threshold must be between 1 and 100.")
    return value


class MonitorService:
    """Manages a single background monitoring worker and bounded sample history."""

    def __init__(
        self,
        ping_fn: Callable[..., PingResult] = ping_target,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        min_interval: int = MIN_INTERVAL_SECONDS,
        max_interval: int = MAX_INTERVAL_SECONDS,
        default_attempts: int = DEFAULT_PING_ATTEMPTS,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        if history_limit < 1:
            raise ValueError("history_limit must be at least 1.")

        self._ping_fn = ping_fn
        self._history_limit = history_limit
        self._min_interval = min_interval
        self._max_interval = max_interval
        self._default_attempts = default_attempts
        self._timeout_ms = timeout_ms

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._generation = 0

        self._running = False
        self._target: str | None = None
        self._interval_seconds: float | None = None
        self._started_at: str | None = None
        self._stopped_at: str | None = None

        self._history: deque[MonitorSample] = deque(maxlen=history_limit)
        self._total_checks = 0
        self._successful_checks = 0
        self._failed_checks = 0
        self._latency_sum = 0.0
        self._latency_count = 0
        self._min_latency: float | None = None
        self._max_latency: float | None = None
        self._prev_latency: float | None = None
        self._jitter_sum = 0.0
        self._jitter_count = 0
        self._packets_sent = 0
        self._packets_lost = 0
        self._consecutive_failures = 0
        self._latency_threshold_ms: float | None = None
        self._failure_alert_threshold: int | None = None

    @property
    def is_running(self) -> bool:
        """Return True when the background monitor worker is active."""
        with self._lock:
            return self._running and self._thread is not None and self._thread.is_alive()

    def start(
        self,
        target: str,
        interval_seconds: Any = DEFAULT_INTERVAL_SECONDS,
        attempts: int | None = None,
        latency_threshold_ms: Any = None,
        failure_alert_threshold: Any = None,
    ) -> dict[str, Any]:
        """Validate target/interval and start background monitoring if not already active."""
        validation = validate_target(target)
        if not validation.is_valid:
            raise ValueError(validation.error)

        clean_interval = validate_interval(
            interval_seconds,
            min_interval=self._min_interval,
            max_interval=self._max_interval,
        )
        clean_latency_threshold = validate_latency_threshold(latency_threshold_ms)
        clean_failure_threshold = validate_failure_threshold(failure_alert_threshold)
        ping_attempts = self._default_attempts if attempts is None else attempts

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise MonitorConflictError(
                    f"Monitoring is already running for '{self._target}'. Stop it first."
                )

            self._stop_event.clear()
            self._generation += 1
            generation = self._generation
            self._running = True
            self._target = validation.normalized_target
            self._interval_seconds = clean_interval
            self._latency_threshold_ms = clean_latency_threshold
            self._failure_alert_threshold = clean_failure_threshold
            self._consecutive_failures = 0
            self._started_at = current_timestamp()
            self._stopped_at = None

            thread = threading.Thread(
                target=self._worker_loop,
                args=(validation.normalized_target, clean_interval, ping_attempts, generation),
                name=f"netmon-{validation.normalized_target}",
                daemon=True,
            )
            self._thread = thread
            thread.start()

        logger.info(
            "Started continuous monitoring for target=%s interval=%ss",
            validation.normalized_target,
            clean_interval,
        )
        return self.get_status()

    def stop(self, join_timeout: float = 5.0) -> tuple[bool, dict[str, Any]]:
        """Signal the active monitoring worker to stop and wait safely for exit."""
        with self._lock:
            was_running = self._running or (
                self._thread is not None and self._thread.is_alive()
            )
            self._stop_event.set()
            thread = self._thread

        if thread is not None and thread.is_alive():
            thread.join(timeout=join_timeout)

        with self._lock:
            if self._thread is not None and not self._thread.is_alive():
                self._thread = None
                self._running = False
                if was_running and self._stopped_at is None:
                    self._stopped_at = current_timestamp()

        if was_running:
            logger.info("Stopped continuous monitoring.")

        return was_running, self.get_status()

    def _record_sample(self, sample: MonitorSample, generation: int) -> None:
        """Append a monitoring sample under lock if this worker generation is current."""
        with self._lock:
            if generation != self._generation:
                return

            self._history.append(sample)
            self._total_checks += 1
            self._packets_sent += max(0, sample.sent)
            self._packets_lost += max(0, sample.lost)

            if sample.online:
                self._successful_checks += 1
                self._consecutive_failures = 0
                if sample.latency_ms is not None:
                    lat = sample.latency_ms
                    self._latency_sum += lat
                    self._latency_count += 1
                    self._min_latency = lat if self._min_latency is None else min(self._min_latency, lat)
                    self._max_latency = lat if self._max_latency is None else max(self._max_latency, lat)
                    if self._prev_latency is not None:
                        self._jitter_sum += abs(lat - self._prev_latency)
                        self._jitter_count += 1
                    self._prev_latency = lat
            else:
                self._failed_checks += 1
                self._consecutive_failures += 1

    def _worker_loop(
        self,
        target: str,
        interval_seconds: float,
        attempts: int,
        generation: int,
    ) -> None:
        """Background worker that executes ping checks without holding the state lock."""
        try:
            while not self._stop_event.is_set():
                try:
                    result = self._ping_fn(
                        target,
                        attempts=attempts,
                        timeout_ms=self._timeout_ms,
                    )
                    is_online = result.status == STATUS_ONLINE
                    sample = MonitorSample(
                        timestamp=result.timestamp or current_timestamp(),
                        target=result.target or target,
                        resolved_ip=result.resolved_ip,
                        status=result.status,
                        online=is_online,
                        latency_ms=result.latency_ms,
                        sent=result.sent,
                        received=result.received,
                        lost=result.lost,
                        message=result.message,
                        error=result.error,
                    )
                except Exception as exc:
                    logger.exception("Unexpected error during monitoring ping for %s", target)
                    err_msg = f"Unexpected monitoring check error: {exc}"
                    sample = MonitorSample(
                        timestamp=current_timestamp(),
                        target=target,
                        resolved_ip=None,
                        status=STATUS_ERROR,
                        online=False,
                        latency_ms=None,
                        sent=0,
                        received=0,
                        lost=0,
                        message=err_msg,
                        error=err_msg,
                    )

                self._record_sample(sample, generation)

                if self._stop_event.wait(timeout=interval_seconds):
                    break
        finally:
            with self._lock:
                if generation == self._generation:
                    self._running = False
                    if self._stopped_at is None:
                        self._stopped_at = current_timestamp()

    def get_status(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of monitor state, history, and statistics."""
        with self._lock:
            is_active = self._running and self._thread is not None and self._thread.is_alive()
            history_list = [sample.to_dict() for sample in self._history]
            latest_sample = history_list[-1] if history_list else None

            total = self._total_checks
            successful = self._successful_checks
            failed = self._failed_checks

            uptime_pct = round((successful / total) * 100.0, 2) if total > 0 else None
            avg_latency = (
                round(self._latency_sum / self._latency_count, 2)
                if self._latency_count > 0
                else None
            )
            latest_latency = latest_sample["latency_ms"] if latest_sample else None
            jitter_ms = (
                round(self._jitter_sum / self._jitter_count, 2)
                if self._jitter_count > 0
                else None
            )
            packet_loss_pct = (
                round((self._packets_lost / self._packets_sent) * 100.0, 2)
                if self._packets_sent > 0
                else None
            )

            high_latency_active = bool(
                self._latency_threshold_ms is not None
                and latest_sample is not None
                and latest_sample["online"]
                and latest_latency is not None
                and latest_latency > self._latency_threshold_ms
            )
            downtime_alert_active = bool(
                self._failure_alert_threshold is not None
                and self._consecutive_failures >= self._failure_alert_threshold
            )
            active_warnings: list[str] = []
            if high_latency_active and latest_latency is not None:
                active_warnings.append(
                    f"High latency alert: {latest_latency:.2f} ms exceeds threshold ({self._latency_threshold_ms:.0f} ms)."
                )
            if downtime_alert_active:
                active_warnings.append(
                    f"Downtime alert: {self._consecutive_failures} consecutive failed check(s) (threshold: {self._failure_alert_threshold})."
                )

            return {
                "running": is_active,
                "state": "Running" if is_active else "Stopped",
                "target": self._target,
                "interval_seconds": self._interval_seconds,
                "started_at": self._started_at,
                "stopped_at": self._stopped_at,
                "history_limit": self._history_limit,
                "latest_sample": latest_sample,
                "history": history_list,
                "statistics": {
                    "total_checks": total,
                    "successful_checks": successful,
                    "failed_checks": failed,
                    "uptime_percentage": uptime_pct,
                    "average_response_ms": avg_latency,
                    "latest_response_ms": latest_latency,
                    "min_response_ms": round(self._min_latency, 2) if self._min_latency is not None else None,
                    "max_response_ms": round(self._max_latency, 2) if self._max_latency is not None else None,
                    "jitter_ms": jitter_ms,
                    "packet_loss_pct": packet_loss_pct,
                },
                "alerts": {
                    "latency_threshold_ms": self._latency_threshold_ms,
                    "failure_alert_threshold": self._failure_alert_threshold,
                    "consecutive_failures": self._consecutive_failures,
                    "high_latency_active": high_latency_active,
                    "downtime_alert_active": downtime_alert_active,
                    "active_warnings": active_warnings,
                },
            }

    def clear_history(self) -> None:
        """Reset recorded history and statistics counters."""
        with self._lock:
            self._history.clear()
            self._total_checks = 0
            self._successful_checks = 0
            self._failed_checks = 0
            self._latency_sum = 0.0
            self._latency_count = 0
            self._min_latency = None
            self._max_latency = None
            self._prev_latency = None
            self._jitter_sum = 0.0
            self._jitter_count = 0
            self._packets_sent = 0
            self._packets_lost = 0
            self._consecutive_failures = 0

    def has_history(self) -> bool:
        """Return True if at least one monitoring sample has been recorded."""
        with self._lock:
            return len(self._history) > 0

    def build_csv_report(self) -> str:
        """Build CSV text for all collected monitoring samples."""
        with self._lock:
            samples = list(self._history)

        if not samples:
            raise EmptyHistoryError("No monitoring history is available to export yet.")

        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(
            ["Timestamp", "Target", "Status", "Response time (ms)", "Error/message"]
        )

        for sample in samples:
            response_time = (
                f"{sample.latency_ms:.2f}" if sample.latency_ms is not None else "N/A"
            )
            detail = sample.error if sample.error else sample.message
            writer.writerow(
                [
                    _sanitize_csv_cell(sample.timestamp),
                    _sanitize_csv_cell(sample.target),
                    _sanitize_csv_cell(sample.status),
                    _sanitize_csv_cell(response_time),
                    _sanitize_csv_cell(detail),
                ]
            )

        return output.getvalue()
