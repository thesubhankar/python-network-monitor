"""Core networking helpers, target validation, and internet reachability checks.

This module relies strictly on Python's standard library so it works without
administrator privileges across Windows, Linux, and macOS.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import ipaddress
import logging
import platform
import re
import socket
import threading
import time
import urllib.error
from urllib.parse import urlparse
import urllib.request

logger = logging.getLogger(__name__)

STATUS_ONLINE = "Online"
STATUS_OFFLINE = "Offline"
STATUS_UNKNOWN = "Unknown"
STATUS_ERROR = "Error"

DEFAULT_CONNECTIVITY_HOST = "1.1.1.1"
DEFAULT_CONNECTIVITY_HOSTS: tuple[str, ...] = ("1.1.1.1", "8.8.8.8")
DEFAULT_CONNECTIVITY_PORTS: dict[str, int] = {
    "1.1.1.1": 443,
    "8.8.8.8": 53,
}

# RFC 1123 hostname label: 1-63 alphanumeric chars or hyphens, no leading/trailing hyphen.
_HOSTNAME_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_UNSAFE_CHARS_RE = re.compile(r"[\s;&|`$<>\"'\\/]")


@dataclass(frozen=True)
class TargetValidationResult:
    """Outcome of validating a user-supplied IPv4 address or domain name."""

    is_valid: bool
    normalized_target: str
    target_type: str  # "ipv4", "hostname", or "invalid"
    error: str = ""


@dataclass(frozen=True)
class ConnectivityResult:
    """Result of checking reachability against a configurable endpoint."""

    status: str
    host: str
    port: int
    latency_ms: float | None
    message: str
    checked_at: str = ""


@dataclass(frozen=True)
class NetworkInfo:
    """Summary of local machine network identity obtainable portably."""

    hostname: str
    local_ipv4: str | None
    ipv4_addresses: list[str]
    platform_name: str
    note: str


def current_timestamp() -> str:
    """Return a clean local timestamp formatted for UI display and CSV export."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_hostname() -> str:
    """Return the local machine's hostname, or 'Unknown' if lookup fails."""
    try:
        hostname = socket.gethostname().strip()
        return hostname if hostname else "Unknown"
    except OSError as exc:
        logger.warning("Failed to get machine hostname: %s", exc)
        return "Unknown"


def get_local_ipv4(probe_host: str = "1.1.1.1", probe_port: int = 80) -> str | None:
    """Determine the primary local IPv4 address without hardcoding addresses.

    Uses a UDP socket connect() call to ask the OS routing table which local
    interface would be used to reach `probe_host`. UDP connect() does not send
    any network packets. Falls back to hostname resolution if no route exists.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            sock.connect((probe_host, probe_port))
            ip_addr = sock.getsockname()[0]
            if ip_addr and not ip_addr.startswith("127."):
                return ip_addr
    except OSError as exc:
        logger.debug("UDP route lookup for local IPv4 failed (%s); trying fallback.", exc)

    # Fallback: resolve the local hostname via OS name resolution.
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            candidate = info[4][0]
            if candidate and not candidate.startswith("127."):
                return candidate
    except OSError as exc:
        logger.warning("Fallback local IPv4 lookup failed: %s", exc)

    return None


def get_local_ipv4_addresses() -> list[str]:
    """Collect unique non-loopback local IPv4 addresses available via socket APIs."""
    discovered: list[str] = []

    primary = get_local_ipv4()
    if primary:
        discovered.append(primary)

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip_addr = info[4][0]
            if ip_addr and not ip_addr.startswith("127.") and ip_addr not in discovered:
                discovered.append(ip_addr)
    except OSError as exc:
        logger.debug("Could not enumerate addresses via getaddrinfo: %s", exc)

    return discovered


def get_network_info() -> NetworkInfo:
    """Gather local hostname, primary IPv4, platform, and portable address summary."""
    hostname = get_hostname()
    local_ipv4 = get_local_ipv4()
    addresses = get_local_ipv4_addresses()
    platform_name = f"{platform.system()} {platform.release()}".strip()

    note = (
        "Local IP discovery uses the OS socket stack. Machines with multiple "
        "interfaces (Wi-Fi, Ethernet, VPN) may report multiple local IPv4 addresses."
    )
    return NetworkInfo(
        hostname=hostname,
        local_ipv4=local_ipv4,
        ipv4_addresses=addresses,
        platform_name=platform_name or "Unknown",
        note=note,
    )


def validate_target(target: str) -> TargetValidationResult:
    """Validate that `target` is a safe IPv4 address or domain name.

    Rejects empty inputs, whitespace, shell metacharacters, IPv6 literals,
    and malformed IPv4 addresses before any subprocess or DNS call runs.
    """
    if not isinstance(target, str):
        return TargetValidationResult(False, "", "invalid", "Target must be a text string.")

    cleaned = target.strip()
    if not cleaned:
        return TargetValidationResult(
            False, "", "invalid", "Please enter an IPv4 address or domain name."
        )

    if _UNSAFE_CHARS_RE.search(cleaned):
        return TargetValidationResult(
            False,
            cleaned,
            "invalid",
            "Target contains spaces or unsupported special characters.",
        )

    # Remove an optional trailing dot from FQDN hostnames, unless the whole string is "."
    candidate = cleaned[:-1] if cleaned.endswith(".") and len(cleaned) > 1 else cleaned

    if len(candidate) > 253:
        return TargetValidationResult(
            False,
            candidate,
            "invalid",
            "Target exceeds the maximum hostname length of 253 characters.",
        )

    # 1. Check if it is a valid IP literal using Python's ipaddress module.
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if isinstance(ip_obj, ipaddress.IPv4Address):
            return TargetValidationResult(True, str(ip_obj), "ipv4")
        return TargetValidationResult(
            False,
            candidate,
            "invalid",
            "Only IPv4 addresses and domain names are supported (IPv6 entered).",
        )

    # 2. Reject malformed numeric-only dotted strings like "999.999.1.1" or "192.168.1".
    labels = candidate.split(".")
    if all(label.isdigit() for label in labels if label):
        return TargetValidationResult(
            False,
            candidate,
            "invalid",
            f"'{candidate}' is not a valid IPv4 address.",
        )

    # 3. Validate each domain label according to RFC 1123 rules.
    if any(not label or not _HOSTNAME_LABEL_RE.match(label) for label in labels):
        return TargetValidationResult(
            False,
            candidate,
            "invalid",
            f"'{candidate}' is not a valid IPv4 address or domain name.",
        )

    # Top-level domain label cannot be all numeric (e.g. "host.123").
    if labels[-1].isdigit():
        return TargetValidationResult(
            False,
            candidate,
            "invalid",
            f"'{candidate}' is not a valid domain name.",
        )

    return TargetValidationResult(True, candidate, "hostname")


def resolve_hostname(hostname: str) -> tuple[str | None, str | None]:
    """Resolve a validated hostname to an IPv4 address.

    Returns (resolved_ipv4, None) on success, or (None, error_message) on failure.
    """
    try:
        results = socket.getaddrinfo(hostname, None, family=socket.AF_INET)
        if not results:
            return None, f"No IPv4 address returned for '{hostname}'."
        resolved_ip = results[0][4][0]
        return resolved_ip, None
    except socket.gaierror as exc:
        return None, f"DNS resolution failed for '{hostname}': {exc}"
    except OSError as exc:
        return None, f"Network error resolving '{hostname}': {exc}"


def default_port_for_host(host: str) -> int:
    """Return a sensible TCP port for connectivity checks against known public hosts."""
    return DEFAULT_CONNECTIVITY_PORTS.get(host, 443)


def check_internet_connectivity(
    host: str = DEFAULT_CONNECTIVITY_HOST,
    port: int | None = None,
    timeout: float = 2.5,
) -> ConnectivityResult:
    """Check reachability to a configurable host using a short TCP probe.

    A failed check means this specific host/port could not be reached; it does
    not guarantee that the entire internet is down.
    """
    checked_at = current_timestamp()
    validation = validate_target(host)
    if not validation.is_valid:
        return ConnectivityResult(
            status=STATUS_ERROR,
            host=str(host),
            port=port if port is not None else 443,
            latency_ms=None,
            message=f"Invalid connectivity check host: {validation.error}",
            checked_at=checked_at,
        )

    target_host = validation.normalized_target
    target_port = port if port is not None else default_port_for_host(target_host)

    if isinstance(target_port, bool) or not isinstance(target_port, int) or not (1 <= target_port <= 65535):
        return ConnectivityResult(
            status=STATUS_ERROR,
            host=target_host,
            port=443,
            latency_ms=None,
            message=f"Port {target_port} is outside the valid 1-65535 range.",
            checked_at=checked_at,
        )

    if timeout <= 0:
        return ConnectivityResult(
            status=STATUS_ERROR,
            host=target_host,
            port=target_port,
            latency_ms=None,
            message="Connectivity timeout must be greater than 0 seconds.",
            checked_at=checked_at,
        )

    start = time.perf_counter()
    try:
        with socket.create_connection((target_host, target_port), timeout=timeout):
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return ConnectivityResult(
            status=STATUS_ONLINE,
            host=target_host,
            port=target_port,
            latency_ms=elapsed_ms,
            message=f"Reachable via {target_host}:{target_port} ({elapsed_ms:.1f} ms).",
            checked_at=checked_at,
        )
    except socket.gaierror as exc:
        logger.info("Connectivity DNS lookup failed for %s: %s", target_host, exc)
        return ConnectivityResult(
            status=STATUS_OFFLINE,
            host=target_host,
            port=target_port,
            latency_ms=None,
            message=(
                f"DNS lookup failed for {target_host}. Note: a single target failure "
                "does not confirm the entire internet is down."
            ),
            checked_at=checked_at,
        )
    except (socket.timeout, TimeoutError):
        logger.info("Connectivity check timed out for %s:%s", target_host, target_port)
        return ConnectivityResult(
            status=STATUS_OFFLINE,
            host=target_host,
            port=target_port,
            latency_ms=None,
            message=(
                f"Timed out reaching {target_host}:{target_port}. The target may "
                "block traffic or be temporarily unavailable."
            ),
            checked_at=checked_at,
        )
    except OSError as exc:
        logger.info("Connectivity check failed for %s:%s (%s)", target_host, target_port, exc)
        return ConnectivityResult(
            status=STATUS_OFFLINE,
            host=target_host,
            port=target_port,
            latency_ms=None,
            message=(
                f"Could not reach {target_host}:{target_port} ({exc}). Note: the "
                "target may block this port even when internet access works."
            ),
            checked_at=checked_at,
        )


class ConnectivityTracker:
    """Thread-safe tracker that remembers the last successful connectivity check time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_successful_check: str | None = None

    def check(
        self,
        host: str = DEFAULT_CONNECTIVITY_HOST,
        port: int | None = None,
        timeout: float = 2.5,
    ) -> tuple[ConnectivityResult, str | None]:
        """Run a connectivity check and update last successful timestamp if reachable."""
        result = check_internet_connectivity(host=host, port=port, timeout=timeout)
        with self._lock:
            if result.status == STATUS_ONLINE:
                self._last_successful_check = result.checked_at or current_timestamp()
            return result, self._last_successful_check

    def get_last_successful_check(self) -> str | None:
        """Return the timestamp of the last successful connectivity check, if any."""
        with self._lock:
            return self._last_successful_check


@dataclass(frozen=True)
class DnsLookupResult:
    """Result of resolving a hostname to IPv4 addresses."""

    hostname: str
    addresses: list[str]
    status: str
    message: str
    checked_at: str


@dataclass(frozen=True)
class HttpCheckResult:
    """Result of an HTTP/HTTPS endpoint reachability check."""

    url: str
    status: str
    online: bool
    status_code: int | None
    latency_ms: float | None
    message: str
    checked_at: str


def lookup_dns_records(target: str) -> DnsLookupResult:
    """Resolve a validated hostname (or IPv4) to all unique IPv4 addresses."""
    checked_at = current_timestamp()
    validation = validate_target(target)
    if not validation.is_valid:
        return DnsLookupResult(
            hostname=target.strip() if isinstance(target, str) else "",
            addresses=[],
            status=STATUS_ERROR,
            message=validation.error,
            checked_at=checked_at,
        )

    normalized = validation.normalized_target
    if validation.target_type == "ipv4":
        return DnsLookupResult(
            hostname=normalized,
            addresses=[normalized],
            status=STATUS_ONLINE,
            message=f"'{normalized}' is already a valid IPv4 address.",
            checked_at=checked_at,
        )

    try:
        results = socket.getaddrinfo(normalized, None, family=socket.AF_INET)
        unique_ips: list[str] = []
        for entry in results:
            ip_addr = entry[4][0]
            if ip_addr and ip_addr not in unique_ips:
                unique_ips.append(ip_addr)

        if not unique_ips:
            return DnsLookupResult(
                hostname=normalized,
                addresses=[],
                status=STATUS_OFFLINE,
                message=f"No IPv4 A records found for '{normalized}'.",
                checked_at=checked_at,
            )

        return DnsLookupResult(
            hostname=normalized,
            addresses=unique_ips,
            status=STATUS_ONLINE,
            message=f"Resolved '{normalized}' to {len(unique_ips)} IPv4 address(es).",
            checked_at=checked_at,
        )
    except socket.gaierror as exc:
        return DnsLookupResult(
            hostname=normalized,
            addresses=[],
            status=STATUS_OFFLINE,
            message=f"DNS resolution failed for '{normalized}': {exc}",
            checked_at=checked_at,
        )
    except OSError as exc:
        return DnsLookupResult(
            hostname=normalized,
            addresses=[],
            status=STATUS_ERROR,
            message=f"Network error resolving '{normalized}': {exc}",
            checked_at=checked_at,
        )


def validate_http_url(raw_url: str) -> tuple[bool, str, str]:
    """Validate an HTTP/HTTPS URL and return (is_valid, normalized_url, error)."""
    if not isinstance(raw_url, str):
        return False, "", "URL must be a text string."

    cleaned = raw_url.strip()
    if not cleaned:
        return False, "", "Please enter a website URL (e.g. https://example.com)."

    if any(ch.isspace() for ch in cleaned):
        return False, "", "URL must not contain spaces."

    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    parsed = urlparse(candidate)

    if parsed.scheme.lower() not in ("http", "https"):
        return False, "", "Only http:// and https:// URLs are supported."

    if not parsed.hostname:
        return False, "", "URL is missing a valid hostname."

    host_check = validate_target(parsed.hostname)
    if not host_check.is_valid:
        return False, "", f"Invalid URL host: {host_check.error}"

    try:
        port = parsed.port
    except ValueError:
        return False, "", "URL contains an invalid port number."

    if port is not None and not (1 <= port <= 65535):
        return False, "", "URL port must be between 1 and 65535."

    normalized = parsed._replace(scheme=parsed.scheme.lower()).geturl()
    return True, normalized, ""


def check_http_endpoint(url: str, timeout: float = 5.0) -> HttpCheckResult:
    """Perform a safe HTTP/HTTPS GET check and measure status code and response time."""
    checked_at = current_timestamp()
    is_valid, normalized_url, error_msg = validate_http_url(url)
    if not is_valid:
        return HttpCheckResult(
            url=url.strip() if isinstance(url, str) else "",
            status=STATUS_ERROR,
            online=False,
            status_code=None,
            latency_ms=None,
            message=error_msg,
            checked_at=checked_at,
        )

    if timeout <= 0:
        return HttpCheckResult(
            url=normalized_url,
            status=STATUS_ERROR,
            online=False,
            status_code=None,
            latency_ms=None,
            message="HTTP check timeout must be greater than 0 seconds.",
            checked_at=checked_at,
        )

    req = urllib.request.Request(
        normalized_url,
        headers={"User-Agent": "PythonNetworkMonitor/1.0"},
        method="GET",
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            code = getattr(resp, "status", None) or resp.getcode()
            is_ok = code is not None and int(code) < 500
            return HttpCheckResult(
                url=normalized_url,
                status=STATUS_ONLINE if is_ok else STATUS_OFFLINE,
                online=is_ok,
                status_code=int(code) if code is not None else None,
                latency_ms=elapsed_ms,
                message=f"HTTP {code} responded in {elapsed_ms:.1f} ms.",
                checked_at=checked_at,
            )
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        is_ok = exc.code < 500
        return HttpCheckResult(
            url=normalized_url,
            status=STATUS_ONLINE if is_ok else STATUS_OFFLINE,
            online=is_ok,
            status_code=int(exc.code),
            latency_ms=elapsed_ms,
            message=f"HTTP {exc.code} ({exc.reason}) in {elapsed_ms:.1f} ms.",
            checked_at=checked_at,
        )
    except urllib.error.URLError as exc:
        return HttpCheckResult(
            url=normalized_url,
            status=STATUS_OFFLINE,
            online=False,
            status_code=None,
            latency_ms=None,
            message=f"Could not reach {normalized_url}: {exc.reason}",
            checked_at=checked_at,
        )
    except (TimeoutError, socket.timeout):
        return HttpCheckResult(
            url=normalized_url,
            status=STATUS_OFFLINE,
            online=False,
            status_code=None,
            latency_ms=None,
            message=f"HTTP request to {normalized_url} timed out after {timeout:.1f}s.",
            checked_at=checked_at,
        )
    except OSError as exc:
        return HttpCheckResult(
            url=normalized_url,
            status=STATUS_OFFLINE,
            online=False,
            status_code=None,
            latency_ms=None,
            message=f"HTTP check failed for {normalized_url}: {exc}",
            checked_at=checked_at,
        )
