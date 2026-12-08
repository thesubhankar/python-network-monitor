# Python Network Monitoring System

A lightweight, beginner-friendly **Flask web application** for inspecting local network details, testing host reachability, continuously monitoring latency and uptime in real time, and exporting collected results to CSV reports.

---

## Features

- **Local Network Information**: Displays machine hostname, primary local IPv4 address (and interface count when multiple exist), operating system/platform, configurable connectivity probe status, and timestamp of the last successful check.
- **Cross-Platform Ping Test**: Validates IPv4 addresses and domain names, executes the OS `ping` utility safely (`subprocess.run(..., shell=False)`), and reports reachability, packet statistics, and latency (ms) on Windows, Linux, and macOS.
- **HTTP / Website Uptime Check & DNS Lookup**: Checks `http://` / `https://` endpoints for HTTP status code and response time (helpful when ICMP ping is blocked) and resolves domain names to IPv4 A records.
- **Continuous Background Monitoring & Alerts**: Thread-safe worker (`threading.Lock` + `threading.Event`) that checks a target at a configurable interval (2–300 seconds), prevents duplicate workers, maintains bounded in-memory history (default 500 samples), and triggers configurable high-latency and consecutive-failure warnings.
- **Live Operations Dashboard**: Dark-themed responsive UI with quick target presets, 8 metric cards (state, uptime %, total checks, packet loss %, average/latest/min/max latency, and jitter), real-time Chart.js graphs, and a recent activity table.
- **CSV Report Export**: Generates sanitized CSV reports inside `reports/` with timestamp, target, status, response time (ms), and error/message columns.

---

## Technology Stack

- **Backend**: Python 3.10+, Flask, Python Standard Library (`socket`, `subprocess`, `platform`, `threading`, `ipaddress`, `csv`, `datetime`, `logging`)
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (ES6+), Chart.js 4 (via CDN)
- **Testing**: `pytest`

---

## Folder Structure

```text
python-network-monitor/
│
├── app.py
├── config.py
├── requirements.txt
├── README.md
├── AGENTS.md
├── .gitignore
│
├── networking/
│   ├── __init__.py
│   ├── network.py
│   ├── ping_test.py
│   └── monitor.py
│
├── routes/
│   ├── __init__.py
│   └── api.py
│
├── templates/
│   └── index.html
│
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       └── dashboard.js
│
├── reports/
│   └── .gitkeep
│
└── tests/
    ├── __init__.py
    ├── test_network.py
    ├── test_ping.py
    └── test_api.py
```

---

## Prerequisites

- **Python 3.10 or newer** installed and available on your `PATH`.
- System `ping` utility (included by default on Windows, macOS, and standard Linux distributions).
- Internet access is only needed to load Chart.js from the jsDelivr CDN or test external hosts (the dashboard and local ping tests still function offline).

---

## Setup & Installation

### 1. Create and Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Windows (Command Prompt):**
```cmd
python -m venv .venv
.venv\Scripts\activate.bat
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

> **Note on Chart.js:** The frontend loads Chart.js 4 from `cdn.jsdelivr.net` in `templates/index.html`. If you run in a strictly air-gapped environment, download `chart.umd.min.js` into `static/js/` and update the `<script>` tag in `templates/index.html` to point to `{{ url_for('static', filename='js/chart.umd.min.js') }}`.

---

## Running the Application

Start the Flask server from the project root:

```bash
python app.py
```

Then open your browser and visit:

```text
http://127.0.0.1:5000
```

### Optional Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NETMON_HOST` | `127.0.0.1` | Host interface to bind |
| `NETMON_PORT` | `5000` | Port to listen on |
| `NETMON_CONNECTIVITY_HOST` | `1.1.1.1` | Default TCP connectivity probe host |
| `NETMON_CONNECTIVITY_PORT` | `443` | Default TCP connectivity probe port |
| `NETMON_REPORTS_DIR` | `./reports` | Directory where exported CSV files are written |

---

## Using the Dashboard

### Ping Testing
1. In the **Ping Test** panel, enter a valid IPv4 address (e.g., `8.8.8.8` or `127.0.0.1`) or hostname (e.g., `example.com`).
2. Choose packet attempts (`1`–`10`).
3. Click **Run Ping** to see reachability status, resolved IP, round-trip latency, and packet counts.

### Continuous Monitoring
1. In the **Continuous Monitoring** panel, enter a target host or IPv4 address.
2. Set the polling interval in seconds (`2`–`300`).
3. Click **Start Monitoring**. The dashboard automatically refreshes every 2 seconds to update metric cards, Chart.js graphs, and the activity table.
4. Click **Stop Monitoring** at any time to cleanly stop the background worker.

### Exporting CSV Reports
1. Once at least one monitoring sample has been recorded, click **Export CSV** in the top header.
2. A timestamped CSV file (for example, `network_monitor_report_20261208_220500.csv`) is saved in `reports/` and downloaded to your browser.
3. If no samples have been collected yet, the UI displays a clear message instead of downloading an empty report.

---

## API Endpoint Summary

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Render the HTML dashboard |
| `GET` | `/api/network-info` | Return local hostname, IPv4, OS, and connectivity check (supports optional `?host=...&port=...`) |
| `POST` | `/api/ping` | Validate and ping a target host |
| `POST` | `/api/http-check` | Validate an HTTP/HTTPS URL and check its status code and response time |
| `POST` | `/api/dns-lookup` | Resolve a domain name to IPv4 A records |
| `POST` | `/api/monitor/start` | Start continuous background monitoring with optional latency/failure alert thresholds |
| `POST` | `/api/monitor/stop` | Stop active monitoring |
| `GET` | `/api/monitor/status` | Return current state, latest sample, bounded history, and statistics |
| `POST` | `/api/monitor/clear` | Clear collected history when monitoring is stopped |
| `GET` | `/api/report/export` | Download collected monitoring history as CSV |

### Example Request Bodies

**`POST /api/ping`**
```json
{
  "target": "8.8.8.8",
  "attempts": 2
}
```

**`POST /api/monitor/start`**
```json
{
  "target": "1.1.1.1",
  "interval": 5,
  "latency_threshold_ms": 150,
  "failure_alert_threshold": 3
}
```

**`POST /api/http-check`**
```json
{
  "url": "https://example.com"
}
```

**`POST /api/dns-lookup`**
```json
{
  "target": "example.com"
}
```

---

## Running Tests

Run the full automated test suite (all external network and subprocess calls are mocked, so no internet connection is required):

```bash
python -m pytest -v
```

---

## Troubleshooting

- **`System 'ping' utility was not found`**: Ensure your OS `ping` command is installed and included in the system `PATH` (on minimal Linux containers, install `iputils-ping`).
- **All pings show `Offline` / timed out**: Some firewalls, corporate networks, or cloud servers drop ICMP Echo Requests even when HTTP/HTTPS traffic works. Test `127.0.0.1` to confirm local `ping` execution works.
- **Charts show an offline notice**: If your browser cannot reach `cdn.jsdelivr.net`, Chart.js will not load, while all metric cards, ping tests, and the activity table continue working normally.
- **`409 Conflict` when starting monitoring**: Only one continuous monitoring session can run at a time. Click **Stop Monitoring** before starting a new target.

---

## Screenshots

> Add screenshots of your running dashboard here (for example, under a `docs/screenshots/` folder):
>
> - `![Dashboard Overview](docs/screenshots/dashboard-overview.png)`
> - `![Monitoring Charts](docs/screenshots/monitoring-charts.png)`

---

## Future Improvements

- Multi-target concurrent monitoring profiles
- Configurable alert thresholds (e.g., high-latency or consecutive-failure warnings)
- Optional local Chart.js bundle for offline environments
- Optional SQLite persistence for long-term historical retention

---

## GitHub Setup & Push Instructions

```bash
git init
git add .
git commit -m "Initial commit: Python Network Monitoring System"
git branch -M main
git remote add origin https://github.com/<your-username>/python-network-monitor.git
git push -u origin main
```
