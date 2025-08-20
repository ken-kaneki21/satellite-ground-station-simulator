#!/usr/bin/env python3
import argparse
import json
from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

LOGS = Path("logs")
REPORTS = Path("reports")
REPORTS.mkdir(exist_ok=True)

METRICS = [
    ("power.bus_voltage_v", "Voltage (V)", "ts_power_voltage_bands.png"),
    ("power.bus_current_a", "Current (A)", "ts_power_current_bands.png"),
    ("thermal.payload_temp_c", "Payload Temp (°C)", "ts_payload_temp_bands.png"),
    ("thermal.battery_temp_c", "Battery Temp (°C)", "ts_battery_temp_bands.png"),
    ("comms.rssi_dbm", "RSSI (dBm)", "ts_rssi_bands.png"),
    ("comms.ber", "BER", "ts_ber_bands.png"),
]

MODE_ORDER = ["SAFE", "NOMINAL", "SCIENCE"]
MODE_TO_CODE = {m:i for i,m in enumerate(MODE_ORDER)}

def parse_ts(ts: str) -> pd.Timestamp:
    return pd.to_datetime(ts.replace("Z", "+00:00"))

def load_telem():
    telem = LOGS / "telemetry.csv"
    if not telem.exists():
        raise FileNotFoundError("logs/telemetry.csv not found (run simulator first).")
    df = pd.read_csv(telem)
    df["timestamp"] = df["timestamp"].map(parse_ts)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df

def load_anomalies():
    alog = LOGS / "anomalies.log"
    if not alog.exists():
        return pd.DataFrame(columns=["ts", "path", "value", "lo", "hi"])
    rows = []
    with open(alog, "r") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            ts = parse_ts(rec["ts"])
            for path, val, lim in rec["anomalies"]:
                rows.append({"ts": ts, "path": path, "value": float(val), "lo": float(lim[0]), "hi": float(lim[1])})
    if not rows:
        return pd.DataFrame(columns=["ts", "path", "value", "lo", "hi"])
    return pd.DataFrame(rows).sort_values("ts").reset_index(drop=True)

def load_commands():
    cmdcsv = LOGS / "commands.csv"
    if not cmdcsv.exists():
        return pd.DataFrame(columns=["timestamp","cmd","mode_before","mode_after","exec_count_after"])
    df = pd.read_csv(cmdcsv)
    if df.empty:
        return df
    df["timestamp"] = df["timestamp"].map(parse_ts)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df

def basic_stats(df):
    metrics = [m for m,_,_ in METRICS]
    stats = {}
    for m in metrics:
        s = df[m].describe(percentiles=[0.01, 0.05, 0.5, 0.95, 0.99])
        stats[m] = {
            "min": float(s["min"]),
            "p01": float(s["1%"]),
            "p05": float(s["5%"]),
            "median": float(s["50%"]),
            "p95": float(s["95%"]),
            "p99": float(s["99%"]),
            "max": float(s["max"]),
            "mean": float(s["mean"]),
            "std": float(s["std"]),
            "count": int(s["count"]),
        }
    return pd.DataFrame(stats).T

def rolling_mu_sigma(series: pd.Series, window: int):
    roll_mu = series.rolling(window=window, min_periods=max(2, window//5)).mean()
    roll_sd = series.rolling(window=window, min_periods=max(2, window//5)).std()
    return roll_mu, roll_sd

def plot_ts_with_bands_and_markers(df, an, col, ylabel, fname, window):
    # rolling stats
    mu, sd = rolling_mu_sigma(df[col], window)
    upper = mu + 3*sd
    lower = mu - 3*sd
    mask_defined = mu.notna() & sd.notna()
    # 3σ outliers
    mask_out3 = pd.Series(False, index=df.index)
    mask_out3[mask_defined] = (df[col][mask_defined] > upper[mask_defined]) | (df[col][mask_defined] < lower[mask_defined])
    # health-limit anomalies for this metric (from anomalies.log)
    metric_key = col  # same dot-path
    if metric_key.startswith("power."):
        metric_path = "power." + metric_key.split(".",1)[1]
    else:
        metric_path = metric_key
    if an is not None and not an.empty:
        an_m = an[an["path"] == metric_path]
    else:
        an_m = pd.DataFrame(columns=["ts","value"])

    plt.figure()
    # raw
    plt.plot(df["timestamp"], df[col], label=col)
    # rolling μ
    plt.plot(df["timestamp"], mu, linestyle="--", label=f"roll μ ({window})")
    # bands
    plt.plot(df["timestamp"], upper, linestyle=":", label="μ + 3σ")
    plt.plot(df["timestamp"], lower, linestyle=":", label="μ - 3σ")
    # 3σ outliers (small circles)
    plt.scatter(df["timestamp"][mask_out3], df[col][mask_out3], s=15, marker="o", label="outlier (±3σ)")
    # health-limit anomalies (X markers) — align by nearest timestamps
    if not an_m.empty:
        # join anomalies to nearest telem timestamp for y value
        # (simple approach: reindex by nearest time)
        telem = df.set_index("timestamp")[col]
        y_vals = []
        for ts in an_m["ts"]:
            # find nearest telem sample
            idx = telem.index.get_indexer([ts], method="nearest")[0]
            y_vals.append(telem.iloc[idx])
        plt.scatter(an_m["ts"], y_vals, s=25, marker="x", label="health-limit anomaly")

    plt.xlabel("Time (UTC)")
    plt.ylabel(ylabel)
    plt.title(f"{col} (rolling window={window})")
    plt.legend()
    plt.tight_layout()
    out = REPORTS / fname
    plt.savefig(out, dpi=150)
    plt.close()
    return out

def plot_scatter(df, xcol, ycol, fname, xlabel=None, ylabel=None, title=None):
    plt.figure()
    plt.scatter(df[xcol], df[ycol], s=10)
    plt.xlabel(xlabel or xcol)
    plt.ylabel(ylabel or ycol)
    plt.title(title or f"{ycol} vs {xcol}")
    plt.tight_layout()
    out = REPORTS / fname
    plt.savefig(out, dpi=150)
    plt.close()
    return out

def plot_mode_timeline(cmds, outname="mode_timeline.png"):
    if cmds.empty:
        print("No commands.csv yet; skipping mode timeline.")
        return None
    # Build a timeline using mode_after (or mode_before for first row)
    times = cmds["timestamp"]
    modes = cmds["mode_after"].fillna(cmds["mode_before"])
    modes = modes.fillna("NOMINAL")  # default
    codes = modes.map(MODE_TO_CODE).fillna(1).astype(int)  # NOMINAL=1 default

    plt.figure(figsize=(10, 3))
    plt.step(times, codes, where="post", label="Spacecraft Mode")
    plt.yticks(list(MODE_TO_CODE.values()), list(MODE_TO_CODE.keys()))
    plt.xlabel("Time (UTC)")
    plt.ylabel("Mode")
    plt.title("Spacecraft Mode vs Time")
    plt.tight_layout()
    out = REPORTS / outname
    plt.savefig(out, dpi=150)
    plt.close()
    return out

def main():
    ap = argparse.ArgumentParser(description="Analyze logs with health-limit vs 3σ markers and mode timeline.")
    ap.add_argument("--window", type=int, default=30, help="rolling window (samples)")
    ap.add_argument("--pdf", type=str, default="", help="optional single PDF path")
    args = ap.parse_args()

    df = load_telem()
    an = load_anomalies()
    cmds = load_commands()

    # stats
    stats_df = basic_stats(df)
    stats_csv = REPORTS / "summary_stats.csv"
    stats_df.to_csv(stats_csv, index=True)

    # plots per metric
    saved_pngs = []
    for col, ylabel, fname in METRICS:
        saved_pngs.append(plot_ts_with_bands_and_markers(df, an, col, ylabel, fname, window=args.window))

    # scatter
    saved_pngs.append(
        plot_scatter(df, "comms.rssi_dbm", "comms.ber", "scatter_ber_vs_rssi.png",
                     xlabel="RSSI (dBm)", ylabel="BER", title="BER vs RSSI")
    )

    # mode timeline
    mode_png = plot_mode_timeline(cmds, outname="mode_timeline.png")
    if mode_png:
        saved_pngs.append(mode_png)

    print("Saved charts:")
    for p in saved_pngs:
        print(" -", p)
    print("Also wrote:", stats_csv)

    # optional PDF bundle
    if args.pdf:
        pdf_path = Path(args.pdf)
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        with PdfPages(pdf_path) as pdf:
            for p in saved_pngs:
                img = plt.imread(p)
                plt.figure()
                plt.imshow(img)
                plt.axis("off")
                plt.title(Path(p).name)
                pdf.savefig(bbox_inches="tight")
                plt.close()
        print("PDF written:", pdf_path)

if __name__ == "__main__":
    main()
