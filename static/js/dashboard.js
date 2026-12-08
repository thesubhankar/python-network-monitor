(() => {
  "use strict";

  const POLL_INTERVAL_MS = 2000;
  const MAX_CHART_POINTS = 60;
  const MAX_TABLE_ROWS = 50;

  const bodyDataset = document.body.dataset;
  const LIMITS = {
    minInterval: Number(bodyDataset.minInterval) || 2,
    maxInterval: Number(bodyDataset.maxInterval) || 300,
    minAttempts: Number(bodyDataset.minAttempts) || 1,
    maxAttempts: Number(bodyDataset.maxAttempts) || 10,
  };

  // DOM References
  const els = {
    globalAlert: document.getElementById("global-alert"),
    globalAlertText: document.getElementById("global-alert-text"),
    globalAlertClose: document.getElementById("global-alert-close"),

    headerConnDot: document.getElementById("header-connectivity-dot"),
    headerConnText: document.getElementById("header-connectivity-text"),
    headerMonitorDot: document.getElementById("header-monitor-dot"),
    headerMonitorText: document.getElementById("header-monitor-text"),
    exportCsvBtn: document.getElementById("export-csv-btn"),

    refreshNetworkBtn: document.getElementById("refresh-network-btn"),
    probeForm: document.getElementById("connectivity-target-form"),
    probeHostInput: document.getElementById("probe-host-input"),
    probeCheckBtn: document.getElementById("probe-check-btn"),
    netHostname: document.getElementById("net-hostname"),
    netLocalIp: document.getElementById("net-local-ip"),
    netPlatform: document.getElementById("net-platform"),
    netConnBadge: document.getElementById("net-connectivity-badge"),
    netProbeTarget: document.getElementById("net-probe-target"),
    netLastSuccess: document.getElementById("net-last-success"),
    netConnMessage: document.getElementById("net-connectivity-message"),

    pingForm: document.getElementById("ping-form"),
    pingTargetInput: document.getElementById("ping-target-input"),
    pingAttemptsInput: document.getElementById("ping-attempts-input"),
    pingSubmitBtn: document.getElementById("ping-submit-btn"),
    pingError: document.getElementById("ping-error"),
    pingResultBox: document.getElementById("ping-result-box"),

    httpForm: document.getElementById("http-form"),
    httpUrlInput: document.getElementById("http-url-input"),
    httpSubmitBtn: document.getElementById("http-submit-btn"),
    httpError: document.getElementById("http-error"),
    httpResultBox: document.getElementById("http-result-box"),

    dnsForm: document.getElementById("dns-form"),
    dnsTargetInput: document.getElementById("dns-target-input"),
    dnsSubmitBtn: document.getElementById("dns-submit-btn"),
    dnsError: document.getElementById("dns-error"),
    dnsResultBox: document.getElementById("dns-result-box"),

    monitorForm: document.getElementById("monitor-form"),
    monitorTargetInput: document.getElementById("monitor-target-input"),
    monitorIntervalInput: document.getElementById("monitor-interval-input"),
    monitorLatencyThreshold: document.getElementById("monitor-latency-threshold"),
    monitorFailureThreshold: document.getElementById("monitor-failure-threshold"),
    monitorStartBtn: document.getElementById("monitor-start-btn"),
    monitorStopBtn: document.getElementById("monitor-stop-btn"),
    monitorClearBtn: document.getElementById("monitor-clear-btn"),
    monitorError: document.getElementById("monitor-error"),
    monitorThresholdAlert: document.getElementById("monitor-threshold-alert"),
    monitorSessionMeta: document.getElementById("monitor-session-meta"),

    metricState: document.getElementById("metric-state"),
    metricTargetSub: document.getElementById("metric-target-sub"),
    metricUptime: document.getElementById("metric-uptime"),
    metricUptimeSub: document.getElementById("metric-uptime-sub"),
    metricTotalChecks: document.getElementById("metric-total-checks"),
    metricChecksBreakdown: document.getElementById("metric-checks-breakdown"),
    metricPacketLoss: document.getElementById("metric-packet-loss"),
    metricFailedSub: document.getElementById("metric-failed-sub"),
    metricAvgLatency: document.getElementById("metric-avg-latency"),
    metricLatestLatency: document.getElementById("metric-latest-latency"),
    metricLatestTime: document.getElementById("metric-latest-time"),
    metricMinMaxLatency: document.getElementById("metric-minmax-latency"),
    metricJitter: document.getElementById("metric-jitter"),

    latencyChartCanvas: document.getElementById("latency-chart"),
    latencyChartEmpty: document.getElementById("latency-chart-empty"),
    statusChartCanvas: document.getElementById("status-chart"),
    statusChartEmpty: document.getElementById("status-chart-empty"),

    historyCountLabel: document.getElementById("history-count-label"),
    historyTableBody: document.getElementById("history-table-body"),
  };

  let latencyChart = null;
  let statusChart = null;
  let pollTimerId = null;
  let isMonitorActionPending = false;

  function showGlobalAlert(message, type = "error") {
    els.globalAlertText.textContent = message;
    els.globalAlert.classList.remove("hidden", "alert-error", "alert-success");
    els.globalAlert.classList.add(type === "success" ? "alert-success" : "alert-error");
  }

  function hideGlobalAlert() {
    els.globalAlert.classList.add("hidden");
  }

  function showInlineError(el, message) {
    el.textContent = message;
    el.classList.remove("hidden");
  }

  function clearInlineError(el) {
    el.textContent = "";
    el.classList.add("hidden");
  }

  function validateTargetClient(value) {
    const cleaned = (value || "").trim();
    if (!cleaned) {
      return "Please enter an IPv4 address or domain name.";
    }
    if (/[\s;&|`$<>\"'\\/]/.test(cleaned)) {
      return "Target contains spaces or unsupported special characters.";
    }
    if (cleaned.includes(":")) {
      return "Only IPv4 addresses and domain names are supported.";
    }
    if (cleaned.length > 253) {
      return "Target exceeds maximum hostname length (253 characters).";
    }
    return null;
  }

  function createStatusBadge(status) {
    const span = document.createElement("span");
    span.classList.add("badge");
    if (status === "Online") {
      span.classList.add("badge-online");
    } else if (status === "Offline") {
      span.classList.add("badge-offline");
    } else if (status === "Error") {
      span.classList.add("badge-error");
    } else {
      span.classList.add("badge-neutral");
    }
    span.textContent = status || "Unknown";
    return span;
  }

  function formatLatency(latencyMs) {
    if (latencyMs === null || latencyMs === undefined || Number.isNaN(Number(latencyMs))) {
      return "N/A";
    }
    return `${Number(latencyMs).toFixed(2)} ms`;
  }

  function renderSummaryBox(container, fields, detailText) {
    container.classList.remove("empty-state-box");
    container.textContent = "";

    const grid = document.createElement("div");
    grid.className = "ping-summary-grid";

    fields.forEach((field) => {
      const cell = document.createElement("div");
      const labelEl = document.createElement("span");
      labelEl.className = "ping-summary-label";
      labelEl.textContent = field.label;
      cell.appendChild(labelEl);

      if (field.badge) {
        cell.appendChild(createStatusBadge(field.badge));
      } else {
        const valEl = document.createElement("span");
        valEl.className = "ping-summary-value";
        if (field.mono) {
          valEl.classList.add("mono");
        }
        valEl.textContent = field.value;
        cell.appendChild(valEl);
      }
      grid.appendChild(cell);
    });

    const detail = document.createElement("p");
    detail.className = "helper-note";
    detail.style.marginTop = "0.75rem";
    detail.textContent = detailText;

    container.appendChild(grid);
    container.appendChild(detail);
  }

  async function requestJson(url, options = {}) {
    const response = await fetch(url, options);
    const contentType = response.headers.get("content-type") || "";
    const isJson = contentType.includes("application/json");
    const payload = isJson ? await response.json() : null;

    if (!response.ok) {
      const errMsg =
        (payload && payload.error) || `Request failed with status ${response.status}.`;
      throw new Error(errMsg);
    }
    return payload;
  }

  // Network Information
  async function loadNetworkInfo(customHost = null) {
    const hostToUse = customHost !== null ? customHost : els.probeHostInput.value.trim();
    if (hostToUse) {
      const validationErr = validateTargetClient(hostToUse);
      if (validationErr) {
        showGlobalAlert(`Probe host error: ${validationErr}`, "error");
        return;
      }
    }

    els.refreshNetworkBtn.disabled = true;
    els.probeCheckBtn.disabled = true;
    const originalRefreshText = els.refreshNetworkBtn.textContent;
    els.refreshNetworkBtn.textContent = "Checking...";

    try {
      const query = hostToUse ? `?host=${encodeURIComponent(hostToUse)}` : "";
      const data = await requestJson(`/api/network-info${query}`);

      els.netHostname.textContent = data.hostname || "Unknown";
      if (data.ipv4_addresses && data.ipv4_addresses.length > 1) {
        els.netLocalIp.textContent = `${data.local_ipv4 || data.ipv4_addresses[0]} (${data.ipv4_addresses.length} interfaces)`;
      } else {
        els.netLocalIp.textContent = data.local_ipv4 || "Unavailable";
      }
      els.netPlatform.textContent = data.platform || "Unknown";

      const conn = data.connectivity || {};
      els.netConnBadge.textContent = "";
      els.netConnBadge.appendChild(createStatusBadge(conn.status));
      els.netProbeTarget.textContent = `${conn.host || "—"}:${conn.port || "—"}`;
      els.netLastSuccess.textContent = conn.last_successful_check || "Never";
      els.netConnMessage.textContent = conn.message || "";

      els.headerConnDot.classList.remove("dot-online", "dot-offline", "dot-neutral");
      if (conn.online) {
        els.headerConnDot.classList.add("dot-online");
        els.headerConnText.textContent = `Connectivity: Online (${conn.host})`;
      } else {
        els.headerConnDot.classList.add("dot-offline");
        els.headerConnText.textContent = `Connectivity: ${conn.status || "Offline"}`;
      }
    } catch (err) {
      els.headerConnDot.classList.remove("dot-online", "dot-offline", "dot-neutral");
      els.headerConnDot.classList.add("dot-offline");
      els.headerConnText.textContent = "Connectivity: Check Failed";
      showGlobalAlert(err.message, "error");
    } finally {
      els.refreshNetworkBtn.disabled = false;
      els.probeCheckBtn.disabled = false;
      els.refreshNetworkBtn.textContent = originalRefreshText;
    }
  }

  // Ping Test
  async function handlePingSubmit(event) {
    event.preventDefault();
    clearInlineError(els.pingError);

    const target = els.pingTargetInput.value.trim();
    const targetErr = validateTargetClient(target);
    if (targetErr) {
      showInlineError(els.pingError, targetErr);
      return;
    }

    const attempts = Number(els.pingAttemptsInput.value);
    if (!Number.isInteger(attempts) || attempts < LIMITS.minAttempts || attempts > LIMITS.maxAttempts) {
      showInlineError(
        els.pingError,
        `Packets must be a whole number between ${LIMITS.minAttempts} and ${LIMITS.maxAttempts}.`
      );
      return;
    }

    els.pingSubmitBtn.disabled = true;
    const prevText = els.pingSubmitBtn.textContent;
    els.pingSubmitBtn.textContent = "Pinging...";

    try {
      const result = await requestJson("/api/ping", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target, attempts }),
      });

      renderSummaryBox(
        els.pingResultBox,
        [
          { label: "Target", value: result.target, mono: true },
          { label: "Resolved IP", value: result.resolved_ip || "N/A", mono: true },
          { label: "Reachability", badge: result.status },
          { label: "Response Time", value: formatLatency(result.latency_ms), mono: true },
          {
            label: "Packets",
            value: `${result.received} received / ${result.sent} sent (${result.lost} lost)`,
          },
          { label: "Checked At", value: result.timestamp || "—", mono: true },
        ],
        result.error ? `Detail: ${result.error}` : `Detail: ${result.message || "OK"}`
      );
    } catch (err) {
      showInlineError(els.pingError, err.message);
    } finally {
      els.pingSubmitBtn.disabled = false;
      els.pingSubmitBtn.textContent = prevText;
    }
  }

  // HTTP / Website Check
  async function handleHttpSubmit(event) {
    event.preventDefault();
    clearInlineError(els.httpError);

    const url = els.httpUrlInput.value.trim();
    if (!url || /\s/.test(url)) {
      showInlineError(els.httpError, "Please enter a valid URL without spaces (e.g. https://example.com).");
      return;
    }

    els.httpSubmitBtn.disabled = true;
    const prevText = els.httpSubmitBtn.textContent;
    els.httpSubmitBtn.textContent = "Checking...";

    try {
      const result = await requestJson("/api/http-check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });

      renderSummaryBox(
        els.httpResultBox,
        [
          { label: "URL", value: result.url, mono: true },
          { label: "Status", badge: result.status },
          {
            label: "HTTP Code",
            value: result.status_code !== null && result.status_code !== undefined ? String(result.status_code) : "N/A",
            mono: true,
          },
          { label: "Response Time", value: formatLatency(result.latency_ms), mono: true },
        ],
        result.message || "Completed"
      );
    } catch (err) {
      showInlineError(els.httpError, err.message);
    } finally {
      els.httpSubmitBtn.disabled = false;
      els.httpSubmitBtn.textContent = prevText;
    }
  }

  // DNS Lookup
  async function handleDnsSubmit(event) {
    event.preventDefault();
    clearInlineError(els.dnsError);

    const target = els.dnsTargetInput.value.trim();
    const targetErr = validateTargetClient(target);
    if (targetErr) {
      showInlineError(els.dnsError, targetErr);
      return;
    }

    els.dnsSubmitBtn.disabled = true;
    const prevText = els.dnsSubmitBtn.textContent;
    els.dnsSubmitBtn.textContent = "Resolving...";

    try {
      const result = await requestJson("/api/dns-lookup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target }),
      });

      const addressList =
        result.addresses && result.addresses.length > 0
          ? result.addresses.join(", ")
          : "None";

      renderSummaryBox(
        els.dnsResultBox,
        [
          { label: "Hostname", value: result.hostname, mono: true },
          { label: "Status", badge: result.status },
          { label: "IPv4 Addresses", value: addressList, mono: true },
          { label: "Checked At", value: result.checked_at || "—", mono: true },
        ],
        result.message || ""
      );
    } catch (err) {
      showInlineError(els.dnsError, err.message);
    } finally {
      els.dnsSubmitBtn.disabled = false;
      els.dnsSubmitBtn.textContent = prevText;
    }
  }

  // Charts
  function initCharts() {
    if (typeof window.Chart === "undefined") {
      els.latencyChartEmpty.textContent =
        "Chart.js could not be loaded (offline or blocked). Numeric metrics and history table remain active.";
      els.statusChartEmpty.textContent =
        "Chart.js could not be loaded (offline or blocked). Numeric metrics and history table remain active.";
      return;
    }

    const commonGridColor = "rgba(148, 163, 184, 0.12)";
    const commonTickColor = "#94a3b8";

    latencyChart = new window.Chart(els.latencyChartCanvas.getContext("2d"), {
      type: "line",
      data: {
        labels: [],
        datasets: [
          {
            label: "Response Time (ms)",
            data: [],
            borderColor: "#38bdf8",
            backgroundColor: "rgba(56, 189, 248, 0.16)",
            borderWidth: 2,
            pointRadius: 3,
            pointHoverRadius: 5,
            fill: true,
            tension: 0.25,
            spanGaps: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: {
            labels: { color: "#cbd5e1" },
          },
        },
        scales: {
          x: {
            ticks: { color: commonTickColor, maxTicksLimit: 8 },
            grid: { color: commonGridColor },
          },
          y: {
            beginAtZero: true,
            ticks: { color: commonTickColor },
            grid: { color: commonGridColor },
            title: { display: true, text: "ms", color: commonTickColor },
          },
        },
      },
    });

    statusChart = new window.Chart(els.statusChartCanvas.getContext("2d"), {
      type: "bar",
      data: {
        labels: [],
        datasets: [
          {
            label: "Status (1 = Online, 0 = Offline)",
            data: [],
            backgroundColor: [],
            borderRadius: 4,
            barPercentage: 0.75,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: {
            labels: { color: "#cbd5e1" },
          },
          tooltip: {
            callbacks: {
              label(ctx) {
                return ctx.raw === 1 ? "Online" : "Offline / Error";
              },
            },
          },
        },
        scales: {
          x: {
            ticks: { color: commonTickColor, maxTicksLimit: 8 },
            grid: { color: commonGridColor },
          },
          y: {
            min: 0,
            max: 1.15,
            ticks: {
              stepSize: 1,
              color: commonTickColor,
              callback(value) {
                if (value === 1) return "Online";
                if (value === 0) return "Offline";
                return "";
              },
            },
            grid: { color: commonGridColor },
          },
        },
      },
    });
  }

  function updateCharts(history) {
    const recent = (history || []).slice(-MAX_CHART_POINTS);
    const hasSamples = recent.length > 0;

    if (typeof window.Chart === "undefined" || !latencyChart || !statusChart) {
      els.latencyChartEmpty.classList.toggle("hidden", false);
      els.statusChartEmpty.classList.toggle("hidden", false);
      return;
    }

    els.latencyChartEmpty.classList.toggle("hidden", hasSamples);
    els.statusChartEmpty.classList.toggle("hidden", hasSamples);

    const labels = recent.map((s) => {
      const parts = (s.timestamp || "").split(" ");
      return parts.length > 1 ? parts[1] : s.timestamp;
    });

    latencyChart.data.labels = labels;
    latencyChart.data.datasets[0].data = recent.map((s) =>
      s.online && s.latency_ms !== null && s.latency_ms !== undefined ? s.latency_ms : null
    );
    latencyChart.update("none");

    statusChart.data.labels = labels;
    statusChart.data.datasets[0].data = recent.map((s) => (s.online ? 1 : 0));
    statusChart.data.datasets[0].backgroundColor = recent.map((s) =>
      s.online ? "rgba(34, 197, 94, 0.78)" : "rgba(239, 68, 68, 0.78)"
    );
    statusChart.update("none");
  }

  // History Table
  function updateHistoryTable(history) {
    const samples = history || [];
    els.historyCountLabel.textContent =
      samples.length === 1 ? "1 sample" : `${samples.length} samples`;

    els.historyTableBody.textContent = "";

    if (samples.length === 0) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 6;
      cell.className = "table-empty-cell";
      cell.textContent =
        "No monitoring samples recorded yet. Start monitoring above to begin collecting data.";
      row.appendChild(cell);
      els.historyTableBody.appendChild(row);
      return;
    }

    const recentNewestFirst = samples.slice(-MAX_TABLE_ROWS).reverse();
    recentNewestFirst.forEach((sample) => {
      const row = document.createElement("tr");

      const tsCell = document.createElement("td");
      tsCell.className = "mono";
      tsCell.textContent = sample.timestamp || "—";

      const targetCell = document.createElement("td");
      targetCell.className = "mono";
      targetCell.textContent = sample.target || "—";

      const statusCell = document.createElement("td");
      statusCell.appendChild(createStatusBadge(sample.status));

      const latencyCell = document.createElement("td");
      latencyCell.className = "mono";
      latencyCell.textContent = formatLatency(sample.latency_ms);

      const packetsCell = document.createElement("td");
      packetsCell.className = "mono";
      packetsCell.textContent = `${sample.received ?? 0}/${sample.sent ?? 0}`;

      const msgCell = document.createElement("td");
      msgCell.textContent = sample.error || sample.message || "—";

      row.append(tsCell, targetCell, statusCell, latencyCell, packetsCell, msgCell);
      els.historyTableBody.appendChild(row);
    });
  }

  // Monitor Status & Controls
  function renderMonitorStatus(data) {
    const running = Boolean(data.running);
    const stats = data.statistics || {};
    const alerts = data.alerts || {};
    const history = data.history || [];

    // Header badge
    els.headerMonitorDot.classList.remove("dot-online", "dot-offline", "dot-neutral");
    els.headerMonitorDot.classList.add(running ? "dot-online" : "dot-neutral");
    els.headerMonitorText.textContent = running
      ? `Monitor: Running (${data.target})`
      : "Monitor: Stopped";

    // Controls
    if (!isMonitorActionPending) {
      els.monitorStartBtn.disabled = running;
      els.monitorStopBtn.disabled = !running;
      els.monitorClearBtn.disabled = running || history.length === 0;
      els.monitorTargetInput.disabled = running;
      els.monitorIntervalInput.disabled = running;
      els.monitorLatencyThreshold.disabled = running;
      els.monitorFailureThreshold.disabled = running;
    }

    if (running && data.target && !els.monitorTargetInput.value.trim()) {
      els.monitorTargetInput.value = data.target;
    }

    // Session metadata
    if (running) {
      els.monitorSessionMeta.textContent = `Monitoring ${data.target} every ${data.interval_seconds}s (started ${data.started_at || "now"})`;
    } else if (data.stopped_at) {
      els.monitorSessionMeta.textContent = `Last session stopped at ${data.stopped_at}`;
    } else {
      els.monitorSessionMeta.textContent = "Idle";
    }

    // Threshold alerts
    const warnings = alerts.active_warnings || [];
    if (warnings.length > 0) {
      els.monitorThresholdAlert.textContent = warnings.join(" | ");
      els.monitorThresholdAlert.classList.remove("hidden");
    } else {
      els.monitorThresholdAlert.textContent = "";
      els.monitorThresholdAlert.classList.add("hidden");
    }

    // Metric cards (handle empty state cleanly without NaN)
    els.metricState.textContent = data.state || (running ? "Running" : "Stopped");
    els.metricTargetSub.textContent = data.target
      ? `Target: ${data.target}`
      : "No active target";

    if (stats.uptime_percentage === null || stats.uptime_percentage === undefined) {
      els.metricUptime.textContent = "—";
      els.metricUptimeSub.textContent = "No samples yet";
    } else {
      els.metricUptime.textContent = `${Number(stats.uptime_percentage).toFixed(1)}%`;
      els.metricUptimeSub.textContent = `${stats.successful_checks} online checks`;
    }

    const totalChecks = stats.total_checks ?? 0;
    const passedChecks = stats.successful_checks ?? 0;
    const failedChecks = stats.failed_checks ?? 0;

    els.metricTotalChecks.textContent = String(totalChecks);
    els.metricChecksBreakdown.textContent = `${passedChecks} passed · ${failedChecks} failed`;

    els.metricPacketLoss.textContent =
      stats.packet_loss_pct !== null && stats.packet_loss_pct !== undefined
        ? `${Number(stats.packet_loss_pct).toFixed(1)}%`
        : "—";
    els.metricFailedSub.textContent = `${failedChecks} failed check(s)`;

    els.metricAvgLatency.textContent =
      stats.average_response_ms !== null && stats.average_response_ms !== undefined
        ? `${Number(stats.average_response_ms).toFixed(2)} ms`
        : "—";

    els.metricLatestLatency.textContent =
      stats.latest_response_ms !== null && stats.latest_response_ms !== undefined
        ? `${Number(stats.latest_response_ms).toFixed(2)} ms`
        : "—";

    els.metricLatestTime.textContent = data.latest_sample
      ? `At ${data.latest_sample.timestamp}`
      : "Awaiting sample";

    if (
      stats.min_response_ms !== null &&
      stats.min_response_ms !== undefined &&
      stats.max_response_ms !== null &&
      stats.max_response_ms !== undefined
    ) {
      els.metricMinMaxLatency.textContent = `${Number(stats.min_response_ms).toFixed(1)} / ${Number(stats.max_response_ms).toFixed(1)} ms`;
    } else {
      els.metricMinMaxLatency.textContent = "—";
    }

    els.metricJitter.textContent =
      stats.jitter_ms !== null && stats.jitter_ms !== undefined
        ? `${Number(stats.jitter_ms).toFixed(2)} ms`
        : "—";

    updateCharts(history);
    updateHistoryTable(history);
  }

  async function refreshMonitorStatus() {
    try {
      const status = await requestJson("/api/monitor/status");
      renderMonitorStatus(status);
    } catch (err) {
      console.error("Failed to fetch monitor status:", err);
    }
  }

  async function handleMonitorStart(event) {
    event.preventDefault();
    clearInlineError(els.monitorError);

    const target = els.monitorTargetInput.value.trim();
    const targetErr = validateTargetClient(target);
    if (targetErr) {
      showInlineError(els.monitorError, targetErr);
      return;
    }

    const interval = Number(els.monitorIntervalInput.value);
    if (
      !Number.isFinite(interval) ||
      interval < LIMITS.minInterval ||
      interval > LIMITS.maxInterval
    ) {
      showInlineError(
        els.monitorError,
        `Interval must be between ${LIMITS.minInterval} and ${LIMITS.maxInterval} seconds.`
      );
      return;
    }

    const rawLatThreshold = els.monitorLatencyThreshold.value.trim();
    const rawFailThreshold = els.monitorFailureThreshold.value.trim();

    isMonitorActionPending = true;
    els.monitorStartBtn.disabled = true;
    els.monitorStartBtn.textContent = "Starting...";

    try {
      const resp = await requestJson("/api/monitor/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target,
          interval,
          latency_threshold_ms: rawLatThreshold ? Number(rawLatThreshold) : null,
          failure_alert_threshold: rawFailThreshold ? Number(rawFailThreshold) : null,
        }),
      });
      isMonitorActionPending = false;
      renderMonitorStatus(resp.monitor);
      showGlobalAlert(`Monitoring started for ${target}.`, "success");
    } catch (err) {
      isMonitorActionPending = false;
      showInlineError(els.monitorError, err.message);
      await refreshMonitorStatus();
    } finally {
      isMonitorActionPending = false;
      els.monitorStartBtn.textContent = "Start Monitoring";
    }
  }

  async function handleMonitorStop() {
    clearInlineError(els.monitorError);
    isMonitorActionPending = true;
    els.monitorStopBtn.disabled = true;
    els.monitorStopBtn.textContent = "Stopping...";

    try {
      const resp = await requestJson("/api/monitor/stop", { method: "POST" });
      isMonitorActionPending = false;
      renderMonitorStatus(resp.monitor);
      showGlobalAlert(resp.message || "Monitoring stopped.", "success");
    } catch (err) {
      isMonitorActionPending = false;
      showInlineError(els.monitorError, err.message);
      await refreshMonitorStatus();
    } finally {
      isMonitorActionPending = false;
      els.monitorStopBtn.textContent = "Stop Monitoring";
    }
  }

  async function handleMonitorClear() {
    clearInlineError(els.monitorError);
    isMonitorActionPending = true;
    els.monitorClearBtn.disabled = true;

    try {
      const resp = await requestJson("/api/monitor/clear", { method: "POST" });
      isMonitorActionPending = false;
      renderMonitorStatus(resp.monitor);
      showGlobalAlert("Monitoring history cleared.", "success");
    } catch (err) {
      isMonitorActionPending = false;
      showInlineError(els.monitorError, err.message);
      await refreshMonitorStatus();
    } finally {
      isMonitorActionPending = false;
    }
  }

  async function handleExportCsv() {
    hideGlobalAlert();
    els.exportCsvBtn.disabled = true;
    const prevText = els.exportCsvBtn.textContent;
    els.exportCsvBtn.textContent = "Exporting...";

    try {
      const response = await fetch("/api/report/export");
      if (!response.ok) {
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
          const payload = await response.json();
          throw new Error(payload.error || "Unable to export CSV report.");
        }
        throw new Error(`Export failed with status ${response.status}.`);
      }

      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const match = disposition.match(/filename="?([^"]+)"?/i);
      const filename = match ? match[1] : "network_monitor_report.csv";

      const downloadUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = downloadUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(downloadUrl);

      showGlobalAlert(`Exported report: ${filename}`, "success");
    } catch (err) {
      showGlobalAlert(err.message, "error");
    } finally {
      els.exportCsvBtn.disabled = false;
      els.exportCsvBtn.textContent = prevText;
    }
  }

  function bindPresetChips() {
    document.querySelectorAll(".preset-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const targetId = chip.getAttribute("data-preset-target");
        const value = chip.getAttribute("data-value");
        const input = document.getElementById(targetId);
        if (input && !input.disabled && value) {
          input.value = value;
          input.focus();
        }
      });
    });
  }

  function startPolling() {
    if (pollTimerId !== null) {
      window.clearInterval(pollTimerId);
    }
    pollTimerId = window.setInterval(refreshMonitorStatus, POLL_INTERVAL_MS);
  }

  function bindEvents() {
    els.globalAlertClose.addEventListener("click", hideGlobalAlert);
    els.refreshNetworkBtn.addEventListener("click", () => loadNetworkInfo());
    els.probeForm.addEventListener("submit", (event) => {
      event.preventDefault();
      loadNetworkInfo();
    });
    els.pingForm.addEventListener("submit", handlePingSubmit);
    els.httpForm.addEventListener("submit", handleHttpSubmit);
    els.dnsForm.addEventListener("submit", handleDnsSubmit);
    els.monitorForm.addEventListener("submit", handleMonitorStart);
    els.monitorStopBtn.addEventListener("click", handleMonitorStop);
    els.monitorClearBtn.addEventListener("click", handleMonitorClear);
    els.exportCsvBtn.addEventListener("click", handleExportCsv);
    bindPresetChips();
  }

  document.addEventListener("DOMContentLoaded", () => {
    initCharts();
    bindEvents();
    loadNetworkInfo();
    refreshMonitorStatus();
    startPolling();
  });
})();
