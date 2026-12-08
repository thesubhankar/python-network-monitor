"""Tests for MonitorService lifecycle, Flask routes, API validation, and CSV export."""

from __future__ import annotations

import csv
import io
import time
from unittest.mock import MagicMock

import pytest

from app import create_app
from networking.monitor import (
    EmptyHistoryError,
    MonitorConflictError,
    MonitorService,
)
from networking.network import (
    STATUS_OFFLINE,
    STATUS_ONLINE,
    ConnectivityResult,
    NetworkInfo,
)
from networking.ping_test import PingResult


def _make_ping_result(
    target: str = "1.1.1.1",
    online: bool = True,
    latency_ms: float | None = 12.5,
) -> PingResult:
    return PingResult(
        target=target,
        resolved_ip=target,
        status=STATUS_ONLINE if online else STATUS_OFFLINE,
        latency_ms=latency_ms if online else None,
        sent=2,
        received=2 if online else 0,
        lost=0 if online else 2,
        message="2/2 replies received" if online else "Request timed out.",
        error="" if online else "Request timed out.",
        raw_output="",
        timestamp="2026-12-08 22:00:00",
    )


def test_monitor_service_empty_statistics_and_bounded_history() -> None:
    call_count = 0

    def fake_ping(target: str, attempts: int = 2, timeout_ms: int = 2000) -> PingResult:
        nonlocal call_count
        call_count += 1
        if call_count % 2 == 1:
            return _make_ping_result(target=target, online=True, latency_ms=10.0 + call_count)
        return _make_ping_result(target=target, online=False, latency_ms=None)

    service = MonitorService(
        ping_fn=fake_ping,
        history_limit=3,
        min_interval=0,
        max_interval=60,
    )

    initial = service.get_status()
    assert initial["running"] is False
    assert initial["state"] == "Stopped"
    assert initial["statistics"]["total_checks"] == 0
    assert initial["statistics"]["uptime_percentage"] is None
    assert initial["statistics"]["average_response_ms"] is None
    assert initial["statistics"]["latest_response_ms"] is None

    with pytest.raises(EmptyHistoryError):
        service.build_csv_report()

    service.start("1.1.1.1", interval_seconds=0.02)

    # Attempting to start a second worker while active must raise MonitorConflictError
    with pytest.raises(MonitorConflictError):
        service.start("8.8.8.8", interval_seconds=0.02)

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if service.get_status()["statistics"]["total_checks"] >= 4:
            break
        time.sleep(0.02)

    was_running, final_status = service.stop(join_timeout=2.0)
    assert was_running is True
    assert final_status["running"] is False
    assert final_status["state"] == "Stopped"
    assert len(final_status["history"]) <= 3
    assert final_status["statistics"]["total_checks"] >= 4
    assert final_status["statistics"]["uptime_percentage"] is not None


def test_monitor_service_survives_ping_exception() -> None:
    calls = 0

    def flaky_ping(target: str, attempts: int = 2, timeout_ms: int = 2000) -> PingResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient failure")
        return _make_ping_result(target=target, online=True, latency_ms=15.0)

    service = MonitorService(
        ping_fn=flaky_ping,
        min_interval=0,
        max_interval=60,
    )
    service.start("1.1.1.1", interval_seconds=0.02)

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if service.get_status()["statistics"]["total_checks"] >= 2:
            break
        time.sleep(0.02)

    _, status = service.stop(join_timeout=2.0)
    assert status["statistics"]["total_checks"] >= 2
    assert status["statistics"]["failed_checks"] >= 1
    assert status["statistics"]["successful_checks"] >= 1


@pytest.fixture()
def client(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "REPORTS_DIR": tmp_path / "reports",
            "MONITOR_MIN_INTERVAL": 1,
            "MONITOR_MAX_INTERVAL": 60,
        }
    )
    with app.test_client() as test_client:
        yield test_client
    app.extensions["monitor_service"].stop(join_timeout=1.0)


def test_dashboard_route_renders_html(client) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert b"Python Network Monitoring System" in response.data
    assert b"Start Monitoring" in response.data


def test_api_network_info_returns_mocked_data(client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "routes.api.get_network_info",
        lambda: NetworkInfo(
            hostname="test-node",
            local_ipv4="192.168.1.42",
            ipv4_addresses=["192.168.1.42"],
            platform_name="Linux 6.8",
            note="Portable socket summary",
        ),
    )
    tracker = client.application.extensions["connectivity_tracker"]
    monkeypatch.setattr(
        tracker,
        "check",
        lambda host, port, timeout: (
            ConnectivityResult(
                status=STATUS_ONLINE,
                host=host,
                port=port or 443,
                latency_ms=8.5,
                message="Reachable",
                checked_at="2026-12-08 22:01:00",
            ),
            "2026-12-08 22:01:00",
        ),
    )

    resp = client.get("/api/network-info")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["hostname"] == "test-node"
    assert payload["local_ipv4"] == "192.168.1.42"
    assert payload["connectivity"]["online"] is True
    assert payload["connectivity"]["last_successful_check"] == "2026-12-08 22:01:00"

    bad_resp = client.get("/api/network-info?host=bad;host")
    assert bad_resp.status_code == 400


def test_api_ping_validation_and_success(client, monkeypatch: pytest.MonkeyPatch) -> None:
    bad_json = client.post("/api/ping", data="not-json", content_type="text/plain")
    assert bad_json.status_code == 400

    bad_target = client.post("/api/ping", json={"target": "8.8.8.8; rm -rf /"})
    assert bad_target.status_code == 400
    assert "error" in bad_target.get_json()

    bad_attempts = client.post("/api/ping", json={"target": "8.8.8.8", "attempts": 99})
    assert bad_attempts.status_code == 400

    monkeypatch.setattr(
        "routes.api.ping_target",
        lambda target, attempts=2, timeout_ms=2000: _make_ping_result(
            target=target, online=True, latency_ms=14.2
        ),
    )
    ok_resp = client.post("/api/ping", json={"target": "8.8.8.8", "attempts": 2})
    assert ok_resp.status_code == 200
    data = ok_resp.get_json()
    assert data["target"] == "8.8.8.8"
    assert data["online"] is True
    assert data["latency_ms"] == 14.2


def test_api_monitor_lifecycle_and_csv_export(client, tmp_path) -> None:
    # Exporting before any samples exist should return a clear 400 error
    empty_export = client.get("/api/report/export")
    assert empty_export.status_code == 400
    assert "No monitoring history" in empty_export.get_json()["error"]

    # Validation errors on start
    assert client.post("/api/monitor/start", json={"target": ""}).status_code == 400
    assert (
        client.post(
            "/api/monitor/start",
            json={"target": "1.1.1.1", "interval": 0},
        ).status_code
        == 400
    )

    service: MonitorService = client.application.extensions["monitor_service"]
    service._ping_fn = MagicMock(
        return_value=_make_ping_result(target="1.1.1.1", online=True, latency_ms=9.75)
    )

    start_resp = client.post(
        "/api/monitor/start",
        json={"target": "1.1.1.1", "interval": 1},
    )
    assert start_resp.status_code == 200

    # Duplicate start returns 409 Conflict
    dup_resp = client.post(
        "/api/monitor/start",
        json={"target": "8.8.8.8", "interval": 2},
    )
    assert dup_resp.status_code == 409

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        status_resp = client.get("/api/monitor/status")
        assert status_resp.status_code == 200
        if status_resp.get_json()["statistics"]["total_checks"] >= 1:
            break
        time.sleep(0.05)

    stop_resp = client.post("/api/monitor/stop")
    assert stop_resp.status_code == 200
    assert stop_resp.get_json()["was_running"] is True
    assert stop_resp.get_json()["monitor"]["running"] is False

    export_resp = client.get("/api/report/export")
    assert export_resp.status_code == 200
    assert "text/csv" in export_resp.headers["Content-Type"]
    assert "attachment" in export_resp.headers["Content-Disposition"]

    csv_text = export_resp.data.decode("utf-8")
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0] == ["Timestamp", "Target", "Status", "Response time (ms)", "Error/message"]
    assert len(rows) >= 2
    assert rows[1][1] == "1.1.1.1"
    assert rows[1][2] == "Online"
    assert rows[1][3] == "9.75"

    # Verify the report was saved safely inside REPORTS_DIR
    saved_csvs = list((tmp_path / "reports").glob("*.csv"))
    assert len(saved_csvs) == 1

    # Unknown API endpoint returns JSON 404
    not_found = client.get("/api/does-not-exist")
    assert not_found.status_code == 404
    assert "error" in not_found.get_json()


def test_monitor_service_jitter_minmax_and_alert_thresholds() -> None:
    samples = [
        _make_ping_result(target="1.1.1.1", online=True, latency_ms=10.0),
        _make_ping_result(target="1.1.1.1", online=True, latency_ms=200.0),
        _make_ping_result(target="1.1.1.1", online=False, latency_ms=None),
        _make_ping_result(target="1.1.1.1", online=False, latency_ms=None),
    ]
    idx = 0

    def seq_ping(target: str, attempts: int = 2, timeout_ms: int = 2000) -> PingResult:
        nonlocal idx
        res = samples[min(idx, len(samples) - 1)]
        idx += 1
        return res

    service = MonitorService(ping_fn=seq_ping, min_interval=0, max_interval=60)
    service.start(
        "1.1.1.1",
        interval_seconds=0.02,
        latency_threshold_ms=100,
        failure_alert_threshold=2,
    )

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if service.get_status()["statistics"]["total_checks"] >= 4:
            break
        time.sleep(0.02)

    _, status = service.stop(join_timeout=2.0)
    stats = status["statistics"]
    alerts = status["alerts"]

    assert stats["min_response_ms"] == 10.0
    assert stats["max_response_ms"] == 200.0
    assert stats["jitter_ms"] == 190.0
    assert stats["packet_loss_pct"] is not None
    assert alerts["downtime_alert_active"] is True
    assert alerts["consecutive_failures"] >= 2
    assert any("Downtime alert" in w for w in alerts["active_warnings"])


def test_api_http_check_and_dns_lookup(client, monkeypatch: pytest.MonkeyPatch) -> None:
    bad_http = client.post("/api/http-check", json={"url": "ftp://example.com"})
    assert bad_http.status_code == 400

    from networking.network import DnsLookupResult, HttpCheckResult

    monkeypatch.setattr(
        "routes.api.check_http_endpoint",
        lambda url, timeout=5.0: HttpCheckResult(
            url=url,
            status=STATUS_ONLINE,
            online=True,
            status_code=200,
            latency_ms=42.1,
            message="HTTP 200 responded in 42.1 ms.",
            checked_at="2026-12-08 22:12:00",
        ),
    )
    ok_http = client.post("/api/http-check", json={"url": "https://example.com"})
    assert ok_http.status_code == 200
    assert ok_http.get_json()["status_code"] == 200
    assert ok_http.get_json()["online"] is True

    bad_dns = client.post("/api/dns-lookup", json={"target": "bad;host"})
    assert bad_dns.status_code == 400

    monkeypatch.setattr(
        "routes.api.lookup_dns_records",
        lambda target: DnsLookupResult(
            hostname=target,
            addresses=["93.184.216.34"],
            status=STATUS_ONLINE,
            message="Resolved 'example.com' to 1 IPv4 address(es).",
            checked_at="2026-12-08 22:12:00",
        ),
    )
    ok_dns = client.post("/api/dns-lookup", json={"target": "example.com"})
    assert ok_dns.status_code == 200
    assert ok_dns.get_json()["addresses"] == ["93.184.216.34"]
