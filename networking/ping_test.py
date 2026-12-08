"""Safe cross-platform ping execution and output parsing.

Executes the operating system's native `ping` utility using an argument list
(`shell=False`) and parses response status, packet counts, and latency without
fabricating missing measurements.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import platform
import re
import subprocess

from networking.network import (
    STATUS_ERROR,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    current_timestamp,
    resolve_hostname,
    validate_target,
)

logger = logging.getLogger(__name__)

MIN_PING_ATTEMPTS = 1
MAX_PING_ATTEMPTS = 10
DEFAULT_PING_ATTEMPTS = 2
DEFAULT_TIMEOUT_MS = 2000

# Matches per-reply latency tokens across English and common localized ping outputs:
# e.g., "time=14ms", "time=14.2 ms", "time<1ms", "Zeit=12ms", "temps=10,4 ms"
_REPLY_TIME_RE = re.compile(
    r"(?:time|zeit|temps|tiempo|tempo)\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms",
    re.IGNORECASE,
)

# Windows summary line: "Minimum = 10ms, Maximum = 14ms, Average = 12ms"
_WINDOWS_AVG_RE = re.compile(r"Average\s*=\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE)

# Unix/macOS summary line: "rtt min/avg/max/mdev = 10.1/12.3/14.5/1.2 ms"
_UNIX_AVG_RE = re.compile(
    r"(?:rtt|round-trip)\s+min/avg/max(?:/(?:mdev|stddev))?\s*=\s*"
    r"[\d.]+/([\d.]+)/[\d.]+(?:/[\d.]+)?\s*ms",
    re.IGNORECASE,
)

# Windows packet stats: "Packets: Sent = 4, Received = 4, Lost = 0 (0% loss)"
_WINDOWS_STATS_RE = re.compile(
    r"Sent\s*=\s*(\d+)\s*,\s*Received\s*=\s*(\d+)\s*,\s*Lost\s*=\s*(\d+)",
    re.IGNORECASE,
)

# Unix/macOS packet stats: "4 packets transmitted, 4 received"
_UNIX_STATS_RE = re.compile(
    r"(\d+)\s+packets\s+transmitted\s*,\s*(\d+)\s+(?:packets\s+)?received",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PingResult:
    """Structured result of one ping command execution."""

    target: str
    resolved_ip: str | None
    status: str
    latency_ms: float | None
    sent: int
    received: int
    lost: int
    message: str
    error: str
    raw_output: str
    timestamp: str

    @property
    def online(self) -> bool:
        """Return True when the ping target responded to at least one probe."""
        return self.status == STATUS_ONLINE


def validate_attempts(attempts: int) -> int:
    """Validate that ping attempts is an integer within configured safe limits."""
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise ValueError("Ping attempts must be a whole number.")
    if not (MIN_PING_ATTEMPTS <= attempts <= MAX_PING_ATTEMPTS):
        raise ValueError(
            f"Ping attempts must be between {MIN_PING_ATTEMPTS} and {MAX_PING_ATTEMPTS}."
        )
    return attempts


def build_ping_command(
    target: str,
    attempts: int = DEFAULT_PING_ATTEMPTS,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    system_name: str | None = None,
) -> list[str]:
    """Build a platform-appropriate ping argument list (never a shell string)."""
    validation = validate_target(target)
    if not validation.is_valid:
        raise ValueError(validation.error)

    validated_attempts = validate_attempts(attempts)
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, (int, float)) or timeout_ms < 200:
        raise ValueError("Timeout must be at least 200 ms.")

    clean_timeout_ms = int(timeout_ms)
    os_name = (system_name or platform.system()).strip().lower()
    if os_name == "windows":
        return [
            "ping",
            "-n",
            str(validated_attempts),
            "-w",
            str(clean_timeout_ms),
            validation.normalized_target,
        ]
    if os_name == "darwin":
        # macOS ping -W expects timeout in milliseconds.
        return [
            "ping",
            "-c",
            str(validated_attempts),
            "-W",
            str(clean_timeout_ms),
            validation.normalized_target,
        ]

    # Linux/BSD ping -W expects timeout in whole seconds (minimum 1).
    timeout_sec = max(1, round(clean_timeout_ms / 1000))
    return [
        "ping",
        "-c",
        str(validated_attempts),
        "-W",
        str(timeout_sec),
        validation.normalized_target,
    ]


def _extract_latencies(output: str) -> list[float]:
    """Extract individual reply latencies (ms) from ping command output."""
    latencies: list[float] = []
    for operator, value_text in _REPLY_TIME_RE.findall(output):
        numeric = float(value_text.replace(",", "."))
        # Windows reports sub-millisecond replies as "time<1ms".
        if operator == "<" and numeric <= 1.0:
            latencies.append(1.0)
        else:
            latencies.append(numeric)
    return latencies


def _extract_summary_avg(output: str) -> float | None:
    """Extract OS-reported average RTT when available in summary lines."""
    win_match = _WINDOWS_AVG_RE.search(output)
    if win_match:
        return round(float(win_match.group(1).replace(",", ".")), 2)

    unix_match = _UNIX_AVG_RE.search(output)
    if unix_match:
        return round(float(unix_match.group(1)), 2)

    return None


def _extract_packet_counts(output: str) -> tuple[int, int, int] | None:
    """Extract (sent, received, lost) packet counts if present in output."""
    win_match = _WINDOWS_STATS_RE.search(output)
    if win_match:
        sent = int(win_match.group(1))
        received = int(win_match.group(2))
        lost = int(win_match.group(3))
        if sent >= 0 and 0 <= received <= sent:
            return sent, received, max(0, lost)

    unix_match = _UNIX_STATS_RE.search(output)
    if unix_match:
        sent = int(unix_match.group(1))
        received = int(unix_match.group(2))
        if sent >= 0 and 0 <= received <= sent:
            return sent, received, sent - received

    return None


def _extract_failure_detail(output: str) -> str:
    """Provide a concise diagnostic reason when a ping fails."""
    lowered = output.lower()
    if "timed out" in lowered or "100% packet loss" in lowered or "100% loss" in lowered:
        return "Request timed out (host may be offline or blocking ICMP)."
    if "destination host unreachable" in lowered or "destination net unreachable" in lowered:
        return "Destination host unreachable."
    if (
        "could not find host" in lowered
        or "unknown host" in lowered
        or "name or service not known" in lowered
    ):
        return "Host could not be resolved."
    if "transmit failed" in lowered or "network is unreachable" in lowered:
        return "Local network unreachable."
    return "No ping replies received (host offline or ICMP blocked)."


def parse_ping_output(
    output: str,
    return_code: int,
    attempts: int,
) -> tuple[str, float | None, int, int, int, str]:
    """Parse ping text output into (status, latency_ms, sent, received, lost, detail).

    Returns latency_ms=None whenever latency cannot be parsed reliably so the UI
    can display 'N/A' rather than inventing a measurement.
    """
    text = output or ""
    reply_times = _extract_latencies(text)
    summary_avg = _extract_summary_avg(text)
    packet_counts = _extract_packet_counts(text)

    if packet_counts is not None:
        sent, received, lost = packet_counts
    elif reply_times:
        sent = attempts
        received = min(len(reply_times), attempts)
        lost = max(0, sent - received)
    elif return_code == 0:
        sent = attempts
        received = attempts
        lost = 0
    else:
        sent = attempts
        received = 0
        lost = attempts

    if received > 0:
        status = STATUS_ONLINE
        if reply_times:
            has_sub_ms = any(
                "time<1ms" in m.lower() for m in re.findall(r"time[<>=]\S+", text, re.I)
            )
            if summary_avg is not None and has_sub_ms:
                latency_ms = summary_avg
            else:
                latency_ms = round(sum(reply_times) / len(reply_times), 2)
        elif summary_avg is not None:
            latency_ms = summary_avg
        else:
            latency_ms = None

        detail = (
            f"{received}/{sent} replies received"
            if lost == 0
            else f"{received}/{sent} replies received ({lost} lost)"
        )
        return status, latency_ms, sent, received, lost, detail

    return STATUS_OFFLINE, None, sent, received, lost, _extract_failure_detail(text)


def ping_target(
    target: str,
    attempts: int = DEFAULT_PING_ATTEMPTS,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> PingResult:
    """Validate target and safely execute the OS ping command.

    Note: A failed ping does not prove a host is completely offline, because
    many routers, firewalls, and cloud hosts drop ICMP Echo Requests.
    """
    timestamp = current_timestamp()

    validation = validate_target(target)
    if not validation.is_valid:
        return PingResult(
            target=target.strip() if isinstance(target, str) else "",
            resolved_ip=None,
            status=STATUS_ERROR,
            latency_ms=None,
            sent=0,
            received=0,
            lost=0,
            message=validation.error,
            error=validation.error,
            raw_output="",
            timestamp=timestamp,
        )

    try:
        validated_attempts = validate_attempts(attempts)
    except ValueError as exc:
        err_msg = str(exc)
        return PingResult(
            target=validation.normalized_target,
            resolved_ip=None,
            status=STATUS_ERROR,
            latency_ms=None,
            sent=0,
            received=0,
            lost=0,
            message=err_msg,
            error=err_msg,
            raw_output="",
            timestamp=timestamp,
        )

    normalized = validation.normalized_target
    resolved_ip: str | None = normalized if validation.target_type == "ipv4" else None

    if validation.target_type == "hostname":
        resolved_ip, dns_error = resolve_hostname(normalized)
        if dns_error:
            return PingResult(
                target=normalized,
                resolved_ip=None,
                status=STATUS_OFFLINE,
                latency_ms=None,
                sent=validated_attempts,
                received=0,
                lost=validated_attempts,
                message=dns_error,
                error=dns_error,
                raw_output="",
                timestamp=timestamp,
            )

    cmd = build_ping_command(normalized, attempts=validated_attempts, timeout_ms=timeout_ms)
    total_timeout_sec = max(3.0, (validated_attempts * (timeout_ms / 1000.0)) + 3.0)

    run_kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "timeout": total_timeout_sec,
        "shell": False,
    }
    if platform.system().lower() == "windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    try:
        completed = subprocess.run(cmd, **run_kwargs)
    except subprocess.TimeoutExpired:
        logger.warning("Ping subprocess timed out for target %s", normalized)
        err_msg = f"Ping command timed out after {total_timeout_sec:.1f}s."
        return PingResult(
            target=normalized,
            resolved_ip=resolved_ip,
            status=STATUS_OFFLINE,
            latency_ms=None,
            sent=validated_attempts,
            received=0,
            lost=validated_attempts,
            message=err_msg,
            error=err_msg,
            raw_output="",
            timestamp=timestamp,
        )
    except FileNotFoundError:
        logger.error("System ping command was not found on PATH.")
        err_msg = "System 'ping' utility was not found on this machine."
        return PingResult(
            target=normalized,
            resolved_ip=resolved_ip,
            status=STATUS_ERROR,
            latency_ms=None,
            sent=0,
            received=0,
            lost=0,
            message=err_msg,
            error=err_msg,
            raw_output="",
            timestamp=timestamp,
        )
    except OSError as exc:
        logger.error("Failed to run ping for %s: %s", normalized, exc)
        err_msg = f"Failed to execute ping: {exc}"
        return PingResult(
            target=normalized,
            resolved_ip=resolved_ip,
            status=STATUS_ERROR,
            latency_ms=None,
            sent=0,
            received=0,
            lost=0,
            message=err_msg,
            error=err_msg,
            raw_output="",
            timestamp=timestamp,
        )

    combined_output = "\n".join(
        part for part in (completed.stdout, completed.stderr) if part
    ).strip()

    status, latency_ms, sent, received, lost, detail = parse_ping_output(
        combined_output,
        completed.returncode,
        validated_attempts,
    )

    error_text = "" if status == STATUS_ONLINE else detail
    return PingResult(
        target=normalized,
        resolved_ip=resolved_ip,
        status=status,
        latency_ms=latency_ms,
        sent=sent,
        received=received,
        lost=lost,
        message=detail,
        error=error_text,
        raw_output=combined_output,
        timestamp=timestamp,
    )
