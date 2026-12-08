"""Tests for cross-platform ping command construction, parsing, and error handling."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

import pytest

from networking.network import STATUS_ERROR, STATUS_OFFLINE, STATUS_ONLINE
from networking import ping_test


def test_build_ping_command_for_supported_operating_systems() -> None:
    win_cmd = ping_test.build_ping_command("8.8.8.8", attempts=3, timeout_ms=2000, system_name="Windows")
    assert win_cmd == ["ping", "-n", "3", "-w", "2000", "8.8.8.8"]

    mac_cmd = ping_test.build_ping_command("example.com", attempts=2, timeout_ms=1500, system_name="Darwin")
    assert mac_cmd == ["ping", "-c", "2", "-W", "1500", "example.com"]

    linux_cmd = ping_test.build_ping_command("1.1.1.1", attempts=4, timeout_ms=2500, system_name="Linux")
    assert linux_cmd == ["ping", "-c", "4", "-W", "2", "1.1.1.1"]


def test_build_ping_command_rejects_unsafe_target_and_bad_attempts() -> None:
    with pytest.raises(ValueError):
        ping_test.build_ping_command("8.8.8.8 && dir")

    with pytest.raises(ValueError):
        ping_test.build_ping_command("8.8.8.8", attempts=0)

    with pytest.raises(ValueError):
        ping_test.build_ping_command("8.8.8.8", attempts=99)

    with pytest.raises(ValueError):
        ping_test.build_ping_command("8.8.8.8", attempts=True)  # type: ignore[arg-type]


def test_parse_ping_output_windows_success() -> None:
    sample = """
Pinging 8.8.8.8 with 32 bytes of data:
Reply from 8.8.8.8: bytes=32 time=14ms TTL=117
Reply from 8.8.8.8: bytes=32 time=18ms TTL=117

Ping statistics for 8.8.8.8:
    Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = 14ms, Maximum = 18ms, Average = 16ms
"""
    status, latency, sent, received, lost, detail = ping_test.parse_ping_output(sample, 0, 2)
    assert status == STATUS_ONLINE
    assert latency == 16.0
    assert (sent, received, lost) == (2, 2, 0)
    assert "2/2 replies received" in detail


def test_parse_ping_output_unix_success_and_partial_loss() -> None:
    sample = """
PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.
64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=11.4 ms

--- 1.1.1.1 ping statistics ---
2 packets transmitted, 1 received, 50% packet loss, time 1001ms
rtt min/avg/max/mdev = 11.400/11.400/11.400/0.000 ms
"""
    status, latency, sent, received, lost, detail = ping_test.parse_ping_output(sample, 0, 2)
    assert status == STATUS_ONLINE
    assert latency == 11.4
    assert (sent, received, lost) == (2, 1, 1)
    assert "1 lost" in detail


def test_parse_ping_output_timeout_returns_none_latency() -> None:
    sample = """
Pinging 192.0.2.1 with 32 bytes of data:
Request timed out.
Request timed out.

Ping statistics for 192.0.2.1:
    Packets: Sent = 2, Received = 0, Lost = 2 (100% loss),
"""
    status, latency, sent, received, lost, detail = ping_test.parse_ping_output(sample, 1, 2)
    assert status == STATUS_OFFLINE
    assert latency is None
    assert (sent, received, lost) == (2, 0, 2)
    assert "timed out" in detail.lower()


def test_ping_target_handles_subprocess_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=5)

    monkeypatch.setattr(ping_test.subprocess, "run", _raise_timeout)
    result = ping_test.ping_target("8.8.8.8", attempts=2)

    assert result.status == STATUS_OFFLINE
    assert result.latency_ms is None
    assert result.sent == 2
    assert result.received == 0
    assert result.lost == 2
    assert "timed out" in result.error.lower()


def test_ping_target_handles_missing_ping_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ping_test.subprocess,
        "run",
        MagicMock(side_effect=FileNotFoundError("ping not found")),
    )
    result = ping_test.ping_target("8.8.8.8", attempts=2)

    assert result.status == STATUS_ERROR
    assert "not found" in result.error.lower()


def test_ping_target_handles_dns_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ping_test,
        "resolve_hostname",
        lambda host: (None, f"DNS resolution failed for '{host}'"),
    )
    result = ping_test.ping_target("nonexistent.invalid", attempts=2)

    assert result.status == STATUS_OFFLINE
    assert result.resolved_ip is None
    assert "DNS resolution failed" in result.error


def test_ping_target_success_has_empty_error(monkeypatch: pytest.MonkeyPatch) -> None:
    completed = subprocess.CompletedProcess(
        args=["ping"],
        returncode=0,
        stdout="Reply from 1.1.1.1: bytes=32 time=10ms TTL=56\nPackets: Sent = 1, Received = 1, Lost = 0 (0% loss),",
        stderr="",
    )
    monkeypatch.setattr(ping_test.subprocess, "run", lambda *args, **kwargs: completed)

    result = ping_test.ping_target("1.1.1.1", attempts=1)
    assert result.status == STATUS_ONLINE
    assert result.online is True
    assert result.latency_ms == 10.0
    assert result.error == ""
    assert "1/1 replies received" in result.message
