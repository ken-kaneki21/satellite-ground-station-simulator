#!/usr/bin/env python3
from pathlib import Path
import socket
import json
import pandas as pd
import yaml

from dash import Dash, dcc, html, Input, Output, State, callback_context
import plotly.graph_objs as go

# -----------------------
# Paths & constants
# -----------------------
LOGS = Path("logs")
CSV_TELEM = LOGS / "telemetry.csv"
LOG_ANOM = LOGS / "anomalies.log"
CSV_CMDS = LOGS / "commands.csv"
LIMITS_YAML = Path("health_limits.yaml")

METRICS = [
    ("power.bus_voltage_v", "Voltage (V)"),
    ("power.bus_current_a", "Current (A)"),
    ("thermal.payload_temp_c", "Payload Temp (°C)"),
    ("thermal.battery_temp_c", "Battery Temp (°C)"),
    ("comms.rssi_dbm", "RSSI (dBm)"),
    ("comms.ber", "BER"),
]

MODE_ORDER = ["SAFE", "NOMINAL", "SCIENCE"]
MODE_TO_CODE = {m: i for i, m in enumerate(MODE_ORDER)}

DEFAULT_WINDOW = 30         # rolling window (samples)
DEFAULT_SAMPLE_LIMIT = 1200 # show last N samples
CMD_HOST = "127.0.0.1"
CMD_PORT = 50505

# -----------------------
# Utilities
# -----------------------
def parse_ts(ts: str) -> pd.Timestamp:
    return pd.to_datetime(ts.replace("Z", "+00:00"), utc=True)

def load_telem(limit=DEFAULT_SAMPLE_LIMIT) -> pd.DataFrame:
    if not CSV_TELEM.exists():
        return pd.DataFrame()
    df = pd.read_csv(CSV_TELEM)
    if df.empty:
        return df
    df["timestamp"] = df["timestamp"].map(parse_ts)
    df = df.sort_values("timestamp")
    if limit:
        df = df.tail(limit)
    df = df.reset_index(drop=True)
    return df

def load_anomalies() -> pd.DataFrame:
    if not LOG_ANOM.exists():
        return pd.DataFrame(columns=["ts", "path", "value", "lo", "hi"])
    rows = []
    with open(LOG_ANOM, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            ts = parse_ts(rec["ts"])
            for path, val, lim in rec["anomalies"]:
                rows.append({
                    "ts": ts,
                    "path": path,
                    "value": float(val),
                    "lo": float(lim[0]),
                    "hi": float(lim[1])
                })
    if not rows:
        return pd.DataFrame(columns=["ts", "path", "value", "lo", "hi"])
    df = pd.DataFrame(rows).sort_values("ts").reset_index(drop=True)
    return df

def load_commands() -> pd.DataFrame:
    if not CSV_CMDS.exists():
        return pd.DataFrame(columns=["timestamp", "cmd", "mode_before", "mode_after", "exec_count_after"])
    df = pd.read_csv(CSV_CMDS)
    if df.empty:
        return df
    df["timestamp"] = df["timestamp"].map(parse_ts)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df

def load_limits():
    if not LIMITS_YAML.exists():
        return {}
    with open(LIMITS_YAML, "r") as f:
        raw = yaml.safe_load(f) or {}
    # flatten to {"power.bus_voltage_v": (lo, hi), ...}
    flat = {}
    for subsys, d in (raw or {}).items():
        for k, v in d.items():
            lo, hi = float(v[0]), float(v[1])
            flat[f"{subsys}.{k}"] = (lo, hi)
    return flat

def rolling_outlier_mask(series: pd.Series, window: int):
    mu = series.rolling(window=window, min_periods=max(2, window // 5)).mean()
    sd = series.rolling(window=window, min_periods=max(2, window // 5)).std()
    up = mu + 3 * sd
    lo = mu - 3 * sd
    mask_defined = mu.notna() & sd.notna()
    mask = pd.Series(False, index=series.index)
    mask[mask_defined] = (series[mask_defined] > up[mask_defined]) | (series[mask_defined] < lo[mask_defined])
    return mask, mu, up, lo

def send_cmd(cmd: str, host=CMD_HOST, port=CMD_PORT):
    try:
        with socket.create_connection((host, port), timeout=2.5) as s:
            s.sendall((cmd + "\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        if not data:
            return {"ok": False, "msg": "No response"}
        return json.loads(data.decode("utf-8"))
    except Exception as e:
        return {"ok": False, "msg": f"Error: {e}"}

# -----------------------
# Dash app
# -----------------------
app = Dash(__name__)
app.title = "Ground Station Dashboard"

metric_options = [{"label": lab, "value": key} for key, lab in METRICS]

app.layout = html.Div(style={"fontFamily": "Segoe UI, Arial", "padding": "10px"}, children=[
    html.H2("Ground Station Telemetry Dashboard"),
    html.Div([
        html.Div([
            html.Label("Metric"),
            dcc.Dropdown(id="metric-dropdown", options=metric_options, value=METRICS[0][0], clearable=False),
        ], style={"width": "28%", "display": "inline-block", "verticalAlign": "top", "marginRight": "12px"}),
        html.Div([
            html.Label("Rolling window (samples)"),
            dcc.Input(id="window-input", type="number", min=5, step=1, value=DEFAULT_WINDOW, style={"width": "100%"}),
        ], style={"width": "20%", "display": "inline-block", "verticalAlign": "top", "marginRight": "12px"}),
        html.Div([
            html.Label("Show last N samples"),
            dcc.Input(id="limit-input", type="number", min=100, step=100, value=DEFAULT_SAMPLE_LIMIT, style={"width": "100%"}),
        ], style={"width": "20%", "display": "inline-block", "verticalAlign": "top", "marginRight": "12px"}),
        html.Div([
            html.Label("Auto-refresh (ms)"),
            dcc.Input(id="refresh-ms", type="number", min=500, step=500, value=2000, style={"width": "100%"}),
        ], style={"width": "20%", "display": "inline-block", "verticalAlign": "top"}),
    ], style={"marginBottom": "8px"}),

    html.Div([
        html.Div([
            html.Button("PING", id="btn-ping"),
            html.Button("GET STATUS", id="btn-status", style={"marginLeft": "6px"}),
            html.Button("MODE: SAFE", id="btn-safe", style={"marginLeft": "6px"}),
            html.Button("MODE: NOMINAL", id="btn-nominal", style={"marginLeft": "6px"}),
            html.Button("MODE: SCIENCE", id="btn-science", style={"marginLeft": "6px"}),
            html.Button("REBOOT", id="btn-reboot", style={"marginLeft": "6px"}),
        ]),
        html.Pre(id="cmd-output", style={"background": "#111", "color": "#0f0", "padding": "8px", "whiteSpace": "pre-wrap"}),
    ], style={"margin": "6px 0 14px 0"}),

    html.Div([
        dcc.Graph(id="graph-metric", style={"height": "380px"}),
    ]),
    html.Div([
        dcc.Graph(id="graph-scatter", style={"height": "320px", "display": "inline-block", "width": "49%"}),
        dcc.Graph(id="graph-mode", style={"height": "320px", "display": "inline-block", "width": "49%"}),
    ], style={"marginTop": "8px"}),

    dcc.Interval(id="tick", interval=2000, n_intervals=0),
])

# -----------------------
# Interval setter (separate callback)
# -----------------------
@app.callback(Output("tick", "interval"), Input("refresh-ms", "value"))
def _set_interval(ms):
    try:
        return int(ms) if ms else 2000
    except Exception:
        return 2000

# -----------------------
# Command buttons
# -----------------------
@app.callback(
    Output("cmd-output", "children"),
    Input("btn-ping", "n_clicks"),
    Input("btn-status", "n_clicks"),
    Input("btn-safe", "n_clicks"),
    Input("btn-nominal", "n_clicks"),
    Input("btn-science", "n_clicks"),
    Input("btn-reboot", "n_clicks"),
    prevent_initial_call=True
)
def handle_cmd(ping, status, safe, nominal, science, reboot):
    ctx = callback_context
    if not ctx.triggered:
        return ""
    btn_id = ctx.triggered[0]["prop_id"].split(".")[0]
    if btn_id == "btn-ping":
        cmd = "PING"
    elif btn_id == "btn-status":
        cmd = "GET STATUS"
    elif btn_id == "btn-safe":
        cmd = "SET MODE SAFE"
    elif btn_id == "btn-nominal":
        cmd = "SET MODE NOMINAL"
    elif btn_id == "btn-science":
        cmd = "SET MODE SCIENCE"
    elif btn_id == "btn-reboot":
        cmd = "REBOOT"
    else:
        cmd = "PING"
    resp = send_cmd(cmd)
    return json.dumps({"cmd": cmd, "response": resp}, indent=2)

# -----------------------
# Graph updates
# -----------------------
@app.callback(
    Output("graph-metric", "figure"),
    Output("graph-scatter", "figure"),
    Output("graph-mode", "figure"),
    Input("tick", "n_intervals"),
    State("metric-dropdown", "value"),
    State("window-input", "value"),
    State("limit-input", "value"),
    State("refresh-ms", "value"),
)
def update_graphs(_n, metric_key, window, limit, _refresh_ms):
    df = load_telem(limit=limit)
    an = load_anomalies()
    cmds = load_commands()
    limits = load_limits()

    # If no data yet
    if df.empty:
        fig_empty = go.Figure()
        fig_empty.update_layout(title="No telemetry yet. Start simulator.py", template="plotly_white")
        return fig_empty, fig_empty, fig_empty

    # ---- Metric chart with μ±3σ & markers ----
    series = df[metric_key]
    mask3, mu, up, lo = rolling_outlier_mask(series, int(window or DEFAULT_WINDOW))

    # health-limit anomalies (X markers) for this metric
    metric_path = metric_key
    an_m = an[an["path"] == metric_path] if not an.empty else pd.DataFrame(columns=["ts"])
    # align to nearest telemetry times for y values
    y_lim = []
    if not an_m.empty:
        telem = df.set_index("timestamp")[metric_key]
        for ts in an_m["ts"]:
            idx = telem.index.get_indexer([ts], method="nearest")[0]
            y_lim.append(telem.iloc[idx])

    # health band (lo/hi) if available
    lo_band, hi_band = None, None
    if metric_key in limits:
        lo_band, hi_band = limits[metric_key]

    fig_metric = go.Figure()
    fig_metric.add_trace(go.Scatter(x=df["timestamp"], y=series, mode="lines", name=metric_key))
    fig_metric.add_trace(go.Scatter(x=df["timestamp"], y=mu, mode="lines", name=f"roll μ ({window})", line=dict(dash="dash")))
    fig_metric.add_trace(go.Scatter(x=df["timestamp"], y=up, mode="lines", name="μ + 3σ", line=dict(dash="dot")))
    fig_metric.add_trace(go.Scatter(x=df["timestamp"], y=lo, mode="lines", name="μ - 3σ", line=dict(dash="dot")))
    # 3σ outliers: small open circles
    fig_metric.add_trace(go.Scatter(
        x=df["timestamp"][mask3], y=series[mask3],
        mode="markers", name="outlier (±3σ)",
        marker=dict(symbol="circle-open", size=8)
    ))
    # health-limit anomalies: X markers
    if not an_m.empty and y_lim:
        fig_metric.add_trace(go.Scatter(
            x=an_m["ts"], y=y_lim,
            mode="markers", name="health-limit anomaly",
            marker=dict(symbol="x", size=10)
        ))
    # optional horizontal band for health limits
    shapes = []
    if lo_band is not None and hi_band is not None:
        shapes.append(dict(
            type="rect", xref="paper", yref="y",
            x0=0, x1=1, y0=lo_band, y1=hi_band,
            fillcolor="rgba(0, 200, 0, 0.08)", line=dict(width=0), layer="below"
        ))
    fig_metric.update_layout(
        title=f"{metric_key} (Rolling window={window})",
        xaxis_title="Time (UTC)", yaxis_title=dict(METRICS)[metric_key],
        template="plotly_white", shapes=shapes
    )

    # ---- Scatter: BER vs RSSI ----
    fig_scatter = go.Figure()
    if "comms.rssi_dbm" in df.columns and "comms.ber" in df.columns:
        fig_scatter.add_trace(go.Scatter(
            x=df["comms.rssi_dbm"], y=df["comms.ber"],
            mode="markers", name="BER vs RSSI"
        ))
        fig_scatter.update_layout(
            title="BER vs RSSI", xaxis_title="RSSI (dBm)", yaxis_title="BER", template="plotly_white"
        )
    else:
        fig_scatter.update_layout(title="BER vs RSSI (no data)", template="plotly_white")

    # ---- Mode timeline ----
    fig_mode = go.Figure()
    if not cmds.empty:
        modes = cmds["mode_after"].fillna(cmds["mode_before"]).fillna("NOMINAL")
        codes = modes.map(MODE_TO_CODE).fillna(1).astype(int)
        fig_mode.add_trace(go.Scatter(x=cmds["timestamp"], y=codes, mode="lines", name="Mode"))
        fig_mode.update_yaxes(tickmode="array", tickvals=list(MODE_TO_CODE.values()), ticktext=list(MODE_TO_CODE.keys()))
        fig_mode.update_layout(title="Spacecraft Mode vs Time", xaxis_title="Time (UTC)", yaxis_title="Mode", template="plotly_white")
    else:
        fig_mode.update_layout(title="Spacecraft Mode vs Time (no commands yet)", template="plotly_white")

    return fig_metric, fig_scatter, fig_mode

# -----------------------
# Main
# -----------------------
if __name__ == "__main__":
    # Dash 3+: use app.run(...)
    app.run(debug=True, host="127.0.0.1", port=8050)
