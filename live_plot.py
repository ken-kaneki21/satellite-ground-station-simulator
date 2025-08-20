#!/usr/bin/env python3
import time
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation

LOGS = Path("logs")
CSV = LOGS / "telemetry.csv"

def parse_ts(ts: str):
    return pd.to_datetime(ts.replace("Z", "+00:00"))

def load_df():
    if not CSV.exists():
        return pd.DataFrame()
    df = pd.read_csv(CSV)
    if df.empty:
        return df
    df["timestamp"] = df["timestamp"].map(parse_ts)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7))
fig.suptitle("Live Telemetry")

line_v, = ax1.plot([], [], label="power.bus_voltage_v")
ax1.set_ylabel("Voltage (V)")
ax1.legend(loc="upper left")

line_rssi, = ax2.plot([], [], label="comms.rssi_dbm")
ax2.set_ylabel("RSSI (dBm)")
ax2.set_xlabel("Time (UTC)")
ax2.legend(loc="upper left")

def init():
    for ax in (ax1, ax2):
        ax.clear()
    ax1.set_ylabel("Voltage (V)")
    ax2.set_ylabel("RSSI (dBm)")
    ax2.set_xlabel("Time (UTC)")
    ax1.legend([line_v], ["power.bus_voltage_v"], loc="upper left")
    ax2.legend([line_rssi], ["comms.rssi_dbm"], loc="upper left")
    return line_v, line_rssi

def update(frame):
    df = load_df()
    if df.empty:
        return line_v, line_rssi

    x = df["timestamp"]
    yv = df["power.bus_voltage_v"]
    yr = df["comms.rssi_dbm"]

    ax1.clear()
    ax2.clear()

    ax1.plot(x, yv, label="power.bus_voltage_v")
    ax1.set_ylabel("Voltage (V)")
    ax1.legend(loc="upper left")

    ax2.plot(x, yr, label="comms.rssi_dbm")
    ax2.set_ylabel("RSSI (dBm)")
    ax2.set_xlabel("Time (UTC)")
    ax2.legend(loc="upper left")

    fig.tight_layout()
    return line_v, line_rssi

ani = FuncAnimation(fig, update, init_func=init, interval=1000, blit=False)
plt.show()
