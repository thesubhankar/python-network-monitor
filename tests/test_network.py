"""Tests for networking utilities, host validation, and connectivity tracking."""

from __future__ import annotations

import socket
from unittest.mock import MagicMock

import pytest

from networking import network


def test_validate_target_accepts_valid_ipv4_and_hostnames() -> None:
    assert network.validate_target("8.8.8.8").is_valid
    assert network.validate_target("192.168.1.1").normalized_target == "192.168.1.1"
    assert network.validate_target("127.0.0.1").target_type == "ipv4"

    host_res = network.validate_target("example.com")
    assert host_res.is_valid
    assert host_res.target_type == "hostname"

    fqdn_res = network.validate_target("sub.domain-1.org.")
    assert fqdn_res.is_valid
    assert fqdn_res.normalized_target == "sub.domain-1.org"

    local_res = network.validate_target("localhost")
    assert local_res.is_valid


@pytest.mark.parametrize(
    "bad_target",
    [
        "",
        "   ",
        "8.8.8.8; ls",
        "8.8.8.8 && whoami",
        "example.com | cat",
        "http://example.com",
        "999.999.1.1",
        "192.168.1",
        "::1",
        "2001:db8::1",
        "-badhost.com",
        "bad..com",
        "host.123",
        "a" * 254,
        12345,
    ],
)
def test_validate_target_rejects_invalid_and_unsafe_inputs(bad_target) -> None:
    result = network.validate_target(bad_target)  # type: ignore[arg-type]
    assert result.is_valid is False
    assert result.error


def test_get_network_info_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network.socket, "gethostname", lambda: "monitor-host")

    fake_sock = MagicMock()
    fake_sock.getsockname.return_value = ("192.168.10.25", 0)
    fake_sock.__enter__.return_value = fake_sock
    fake_sock.__exit__.return_value = None
    monkeypatch.setattr(network.socket, "socket", lambda *args, **kwargs: fake_sock)

    monkeypatch.setattr(
        network.socket,
        "getaddrinfo",
        lambda host, port, family=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.168.10.25", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.5", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 0)),
        ],
    )
    monkeypatch.setattr(network.platform, "system", lambda: "Linux")
    monkeypatch.setattr(network.platform, "release", lambda: "6.8.0")

    info = network.get_network_info()
    assert info.hostname == "monitor-host"
    assert info.local_ipv4 == "192.168.10.25"
    assert info.ipv4_addresses == ["192.168.10.25", "10.0.0.5"]
    assert info.platform_name == "Linux 6.8.0"


def test_get_local_ipv4_fallback_when_udp_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_sock = MagicMock()
    fake_sock.connect.side_effect = OSError("No route")
    fake_sock.__enter__.return_value = fake_sock
    fake_sock.__exit__.return_value = None
    monkeypatch.setattr(network.socket, "socket", lambda *args, **kwargs: fake_sock)
    monkeypatch.setattr(network.socket, "gethostname", lambda: "local-box")
    monkeypatch.setattr(
        network.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.16.0.8", 0)),
        ],
    )

    assert network.get_local_ipv4() == "172.16.0.8"


def test_check_internet_connectivity_success_and_tracker(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.__exit__.return_value = None
    monkeypatch.setattr(network.socket, "create_connection", lambda addr, timeout=2.5: fake_conn)

    tracker = network.ConnectivityTracker()
    assert tracker.get_last_successful_check() is None

    result, last_ok = tracker.check(host="1.1.1.1", port=443)
    assert result.status == network.STATUS_ONLINE
    assert result.host == "1.1.1.1"
    assert result.port == 443
    assert result.latency_ms is not None
    assert last_ok is not None
    assert tracker.get_last_successful_check() == last_ok


def test_check_internet_connectivity_timeout_and_preserves_last_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = network.ConnectivityTracker()

    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.__exit__.return_value = None
    monkeypatch.setattr(network.socket, "create_connection", lambda addr, timeout=2.5: fake_conn)
    _, first_success = tracker.check(host="1.1.1.1", port=443)

    def _raise_timeout(*args, **kwargs):
        raise socket.timeout("timed out")

    monkeypatch.setattr(network.socket, "create_connection", _raise_timeout)
    result, last_ok = tracker.check(host="8.8.8.8", port=53)
    assert result.status == network.STATUS_OFFLINE
    assert result.latency_ms is None
    assert "Timed out" in result.message
    assert last_ok == first_success


def test_check_internet_connectivity_rejects_bad_host_and_port() -> None:
    bad_host = network.check_internet_connectivity(host="bad;host")
    assert bad_host.status == network.STATUS_ERROR

    bad_port = network.check_internet_connectivity(host="1.1.1.1", port=99999)
    assert bad_port.status == network.STATUS_ERROR


def test_validate_http_url_and_check_http_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    ok, normalized, err = network.validate_http_url("example.com")
    assert ok is True
    assert normalized == "https://example.com"
    assert err == ""

    bad_scheme, _, err_scheme = network.validate_http_url("ftp://example.com")
    assert bad_scheme is False
    assert "http://" in err_scheme

    bad_space, _, _ = network.validate_http_url("https://example.com/bad path")
    assert bad_space is False

    fake_resp = MagicMock()
    fake_resp.status = 200
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = None
    monkeypatch.setattr(network.urllib.request, "urlopen", lambda req, timeout=5.0: fake_resp)

    res = network.check_http_endpoint("https://example.com")
    assert res.online is True
    assert res.status == network.STATUS_ONLINE
    assert res.status_code == 200
    assert res.latency_ms is not None


def test_lookup_dns_records_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        network.socket,
        "getaddrinfo",
        lambda host, port, family=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0)),
        ],
    )
    res = network.lookup_dns_records("example.com")
    assert res.status == network.STATUS_ONLINE
    assert res.addresses == ["93.184.216.34"]

    bad_res = network.lookup_dns_records("bad;host")
    assert bad_res.status == network.STATUS_ERROR
    assert bad_res.addresses == []
