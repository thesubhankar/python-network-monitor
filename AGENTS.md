# AGENTS.md — Python Network Monitoring System

## 1. Project Overview

Build a complete, functional **Python Network Monitoring System** as a Flask-based web application.

The application must help a user inspect basic network information, test connectivity to hosts, monitor reachability and response time over time, view monitoring statistics, and export monitoring results as CSV reports.

This is a real working application, not a static UI mockup.

## 2. Mandatory Technology Stack

### Backend
- Python 3.10+
- Flask
- Python standard libraries where appropriate:
  - `socket`
  - `subprocess`
  - `platform`
  - `threading`
  - `queue` (only if useful)
  - `ipaddress`
  - `csv`
  - `datetime`
  - `time`
  - `logging`
- `pytest` for automated tests

### Frontend
- HTML5
- CSS3
- Vanilla JavaScript (ES6+)
- Chart.js for charts (use a CDN or document a local installation approach)

### Important restrictions
- Do not use Tkinter or CustomTkinter.
- Do not build a desktop GUI.
- Do not replace Flask with Streamlit, Django, or another framework.
- Do not add a database unless it is genuinely needed; CSV reporting and in-memory monitoring history are sufficient for the initial version.
- Keep the application beginner-friendly and easy to run locally.

## 3. Suggested Project Structure

Follow this structure unless there is a clear technical reason to adjust it. If you change it, explain why in the README.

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

## 4. Core Application Features

### 4.1 Network information
Display:
- Local hostname
- Local/private IP address
- Operating system/platform
- Internet connectivity status
- Last successful connectivity check time

Do not assume that a particular public DNS server or external host is always reachable. Make the connectivity target configurable.

### 4.2 Ping test
Allow the user to enter a hostname or IP address and run a connectivity test.

Display:
- Target host
- Reachability result
- Response time in milliseconds, when available
- Error or timeout information when the target cannot be reached

Validate input before running a test. Reject malformed or unsafe input. Support Windows and Linux/macOS where reasonably possible by selecting the correct ping command arguments based on the operating system.

### 4.3 Continuous monitoring
Provide working **Start Monitoring** and **Stop Monitoring** controls.

Monitoring should:
- Accept a validated target host.
- Run checks at a configurable interval with a sensible minimum interval.
- Record timestamp, target, online/offline status, and response time.
- Maintain a bounded in-memory history so memory use does not grow indefinitely.
- Update dashboard data without blocking Flask request handling.
- Stop cleanly when requested.

Use a background worker thread or another simple, safe background mechanism. Do not start a new worker for every browser refresh or status request. Prevent duplicate monitor workers.

### 4.4 Dashboard statistics
Show useful metrics based on collected monitoring samples:
- Total checks
- Successful checks
- Failed checks
- Uptime percentage
- Average response time when samples exist
- Latest response time
- Current monitoring state

Handle the empty-history case gracefully. Do not show misleading values such as `NaN` or fabricated measurements.

### 4.5 Charts
Use Chart.js to display monitoring history, such as:
- Response time over time
- Online/offline status over time

Charts must use actual backend data. Update them when new samples arrive. Show a helpful empty state before monitoring begins.

### 4.6 CSV reports
Allow the user to export collected monitoring history as a CSV file.

Include suitable columns:
- Timestamp
- Target
- Status
- Response time (ms)
- Error/message (if available)

Use safe filenames and prevent path traversal. If there is no history, return a clear message instead of generating a misleading report.

## 5. Flask Backend Requirements

### 5.1 Application setup
- Create the Flask application in `app.py`.
- Keep route definitions in `routes/api.py` or another clearly organized routes module.
- Keep network operations separate from HTTP route handlers.
- Use a reusable monitoring manager/service.
- Configure the reports directory through `config.py` or a similarly clear configuration approach.
- Provide a clear local development run command.

### 5.2 Required pages and API endpoints
Implement a dashboard page:
- `GET /` — render `templates/index.html`.

Implement API endpoints with consistent JSON responses. At minimum:
- `GET /api/network-info` — return local network/system information and connectivity status.
- `POST /api/ping` — validate and ping a supplied host.
- `POST /api/monitor/start` — start monitoring a validated target and interval.
- `POST /api/monitor/stop` — stop the active monitor.
- `GET /api/monitor/status` — return monitor state, latest sample, history, and statistics.
- `GET /api/report/export` — download monitoring history as CSV.

Use suitable HTTP status codes for validation errors, conflicts, and unexpected failures. Return clear JSON error messages. Never expose stack traces or sensitive internal details to the browser.

### 5.3 Request validation
- Validate JSON bodies and required fields.
- Validate host input with appropriate hostname/IP checks.
- Validate monitoring intervals and enforce safe minimum/maximum values.
- Do not accept user-supplied shell commands or arbitrary command arguments.
- Handle missing, malformed, or unsupported values gracefully.

### 5.4 Thread safety
- Protect shared monitor state and history with `threading.Lock` or another suitable synchronization method.
- Do not modify shared history from multiple threads without protection.
- Ensure the Stop action signals the worker to stop and waits safely where appropriate.
- Avoid deadlocks and do not hold locks while performing slow network operations.
- Do not create multiple background threads for the same active monitoring session.

## 6. Networking and Process Safety

- Use `subprocess.run()` with an argument list; never use `shell=True`.
- Set a timeout for every external ping command.
- Never build shell commands by concatenating user input.
- Validate hosts before passing them to networking functions.
- Catch expected exceptions such as `socket.gaierror`, `subprocess.TimeoutExpired`, and `OSError`.
- Avoid scanning networks, ports, or devices unless explicitly requested and authorized. The initial project is for basic connectivity monitoring only.
- Do not collect passwords, credentials, or private user data.
- Do not claim that a host is offline solely because one particular external DNS service is unreachable; show the actual test result and target.

## 7. Frontend and UI Requirements

Create a polished, responsive web dashboard.

### Visual direction
- Professional network operations / monitoring dashboard.
- Dark theme by default.
- Clear visual hierarchy and readable typography.
- Responsive layout for desktop, tablet, and mobile.
- Use cards for key metrics.
- Use clear online/offline/monitoring indicators.
- Use accessible contrast and visible focus states.
- Avoid excessive animation, clutter, and decorative elements that reduce readability.

### Dashboard layout
Include:
1. Header with project name and overall connection/monitoring indicator.
2. Network information section.
3. Ping test panel with host input and test button.
4. Monitoring controls with target and interval inputs.
5. Metric cards for uptime, checks, failures, and average latency.
6. Charts for latency and status history.
7. Recent monitoring activity/history table.
8. CSV export control.

### Frontend behavior
- Use `fetch()` to call Flask API endpoints.
- Use JavaScript polling at a reasonable interval to refresh monitoring status.
- Do not reload the entire page for routine updates.
- Disable or show loading states on controls while requests are running.
- Display API errors clearly.
- Validate form values on the frontend for usability, while always validating again on the backend.
- Keep JavaScript in `static/js/dashboard.js` and CSS in `static/css/style.css`.
- Do not put all application logic inline in the HTML template.

## 8. Error Handling and Logging

- Configure Python logging for useful diagnostic messages.
- Show user-friendly errors in the web interface.
- Handle unavailable networks, invalid hosts, timeouts, and permission issues.
- Ensure one failed ping does not crash the monitoring worker.
- Ensure a report export failure returns a clear response.
- Do not silently swallow unexpected exceptions.

## 9. Testing Requirements

Use `pytest`.

Write tests for:
- Local network information functions (mock environment-dependent calls as needed).
- Host validation.
- Ping command construction for supported operating systems.
- Ping timeout and failure handling.
- Monitoring start/stop behavior.
- Prevention of duplicate monitoring workers.
- Statistics calculations, including empty history.
- Flask dashboard route.
- API success and validation/error responses.
- CSV export behavior.

Tests must not depend on the user's actual internet connection. Mock external network and subprocess calls where appropriate.

Run the test suite and fix failures before declaring the project complete.

## 10. Dependencies

Create `requirements.txt` with only required dependencies, such as:
- Flask
- pytest (development/testing dependency)

Use Python standard-library modules for networking and CSV handling wherever possible. Document any optional frontend libraries such as Chart.js.

## 11. README.md Requirements

Write a complete, beginner-friendly `README.md` containing:
- Project title and overview
- Features
- Technology stack
- Folder structure
- Prerequisites
- Virtual environment setup for Windows and Linux/macOS
- Dependency installation
- How to run the Flask application
- Local URL (normally `http://127.0.0.1:5000`)
- How to use ping testing
- How to start and stop monitoring
- How to export CSV reports
- API endpoint summary with example request bodies
- Testing instructions
- Troubleshooting
- Screenshots section with placeholders/instructions
- Future improvements
- GitHub setup and push instructions

Do not claim that screenshots, tests, or features exist unless they have actually been created or verified.

## 12. Git and Repository Hygiene

- Use the repository name `python-network-monitor`.
- Use the project folder name `python-network-monitor`.
- Add a suitable `.gitignore` for Python, virtual environments, cache files, IDE settings, and generated report files if they should not be committed.
- Do not commit `.env`, credentials, local secrets, or unnecessary generated files.
- Keep source code organized and use meaningful names.
- Add comments where they clarify non-obvious logic; avoid excessive comments.

## 13. Code Quality

- Use clear function and variable names.
- Keep functions focused and reasonably small.
- Add docstrings to important modules and public functions.
- Separate networking logic, monitoring logic, API routes, and frontend code.
- Avoid duplicated code.
- Avoid unnecessary dependencies and overengineering.
- Make the app runnable by following the README from a clean checkout.

## 14. Implementation Workflow

Follow this order:

1. Inspect the project workspace and existing files.
2. Read this entire `AGENTS.md`.
3. Summarize the implementation plan.
4. Create or update the project structure.
5. Implement and test networking utility functions.
6. Implement the monitoring manager and thread-safe lifecycle.
7. Implement Flask routes and API responses.
8. Build the HTML dashboard.
9. Add responsive CSS and JavaScript interactions.
10. Connect real API data to metrics, history, and charts.
11. Implement CSV export.
12. Write and run automated tests.
13. Fix bugs and verify the app can start locally.
14. Complete `README.md` and `.gitignore`.
15. Review the final project against every requirement in this file.

Do not stop after creating a plan or a visual prototype. Implement the actual working application.

## 15. Final Completion Report

When finished, provide a concise report stating:
- What features were implemented.
- The final folder structure.
- Dependencies installed or required.
- Exact commands to run the application.
- The local URL.
- Tests executed and their actual results.
- Any limitations or features not completed.

Never claim a test passed unless it was actually run and passed. Never claim the application is fully functional if required features remain incomplete.
