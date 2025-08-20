# Ground Station Simulator (Telemetry + Anomalies + Dashboard)

Python-based simulator that generates satellite subsystem telemetry (power, thermal, comms), detects anomalies (health limits + rolling 3σ), logs everything, and provides:
- CLI command link (PING / GET STATUS / SET MODE / REBOOT)
- Analysis scripts: charts, PDF report
- Live Plotly Dash dashboard

## Quickstart (Windows)

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

# Terminal 1: start telemetry + command server
python simulator.py

# Terminal 2: CLI
python cli_client.py --repl
# commands: PING / GET STATUS / SET MODE SAFE|NOMINAL|SCIENCE / REBOOT

# Analysis
python analyze_logs.py --window 30 --pdf reports\telemetry_report.pdf

# Dashboard
python app_dash.py   # open http://127.0.0.1:8050

Files

simulator.py — telemetry + anomalies + TCP command server (logs to logs/)

cli_client.py — command-line client

analyze_logs.py — charts, 3σ flags, PDF bundling, mode timeline

app_dash.py — Plotly Dash dashboard (metric bands, anomalies, mode view)

health_limits.yaml — editable health limits (per metric)