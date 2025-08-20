#!/usr/bin/env python3
import asyncio
import json
import random
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

TELEM_PERIOD_SEC = 1.0
CSV_FLUSH_EVERY_N = 10
LOGS_DIR = Path("logs")
LOGS_DIR.mkdir(exist_ok=True)

CMD_HOST = "127.0.0.1"
CMD_PORT = 50505

def now_iso():
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"

def load_limits(path: Path):
    with open(path, "r") as f:
        return yaml.safe_load(f)

LIMITS = load_limits(Path("health_limits.yaml"))

# --- normalize limits to floats at startup ---
def _to_float(x):
    try:
        return float(x)
    except Exception:
        raise ValueError(f"Health limit value is not numeric: {x!r}")

for _subsys, items in LIMITS.items():
    for _key, pair in items.items():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"Bad limits for {_subsys}.{_key}: {pair!r}")
        pair[0] = _to_float(pair[0])
        pair[1] = _to_float(pair[1])
# --- end normalization ---

def within_limits(subsys: str, key: str, val: float) -> bool:
    lo, hi = LIMITS[subsys][key]
    v = float(val)
    return (v >= lo) and (v <= hi)

def gen_power():
    v = np.random.normal(28.0, 0.2)
    i = np.random.normal(3.0, 0.4)
    return {"bus_voltage_v": float(v), "bus_current_a": float(i)}

def gen_thermal():
    payload = np.random.normal(25.0, 3.0)
    battery = np.random.normal(22.0, 2.0)
    return {"payload_temp_c": float(payload), "battery_temp_c": float(battery)}

def gen_comms():
    rssi = np.random.normal(-90.0, 5.0)
    ber = max(0.0, min(1.0, abs(np.random.normal(1e-5, 5e-6))))
    return {"rssi_dbm": float(rssi), "ber": float(ber)}

def inject_fault(prob=0.10, packet=None):
    if random.random() > prob or not packet:
        return packet
    subsys = random.choice(list(packet.keys() - {"timestamp"}))
    key = random.choice(list(packet[subsys].keys()))
    lo, hi = LIMITS[subsys][key]
    span = hi - lo
    if random.random() < 0.5:
        packet[subsys][key] = lo - span * random.uniform(0.1, 0.3)
    else:
        packet[subsys][key] = hi + span * random.uniform(0.1, 0.3)
    packet["fault_injected"] = f"{subsys}.{key}"
    return packet

def make_telem_packet():
    pkt = {
        "timestamp": now_iso(),
        "power": gen_power(),
        "thermal": gen_thermal(),
        "comms": gen_comms(),
    }
    return inject_fault(prob=0.10, packet=pkt)

def detect_anomalies(pkt: dict):
    alerts = []
    for subsys, readings in pkt.items():
        if subsys in ("timestamp", "fault_injected"):
            continue
        for key, val in readings.items():
            if not within_limits(subsys, key, val):
                alerts.append((f"{subsys}.{key}", float(val), list(LIMITS[subsys][key])))
    return alerts

class CsvLogger:
    def __init__(self, out_path: Path):
        self.out_path = out_path
        self.buffer = []

    def add(self, pkt: dict, anomalies: list):
        flat = {
            "timestamp": pkt["timestamp"],
            "power.bus_voltage_v": pkt["power"]["bus_voltage_v"],
            "power.bus_current_a": pkt["power"]["bus_current_a"],
            "thermal.payload_temp_c": pkt["thermal"]["payload_temp_c"],
            "thermal.battery_temp_c": pkt["thermal"]["battery_temp_c"],
            "comms.rssi_dbm": pkt["comms"]["rssi_dbm"],
            "comms.ber": pkt["comms"]["ber"],
            "fault_injected": pkt.get("fault_injected", ""),
            "anomaly_count": len(anomalies)
        }
        self.buffer.append(flat)

    def flush_if_needed(self, every_n=CSV_FLUSH_EVERY_N):
        if len(self.buffer) >= every_n:
            df = pd.DataFrame(self.buffer)
            header = not self.out_path.exists()
            df.to_csv(self.out_path, mode="a", index=False, header=header)
            self.buffer.clear()

# --- NEW: Command logger (to logs/commands.csv) ---
class CommandLogger:
    def __init__(self, out_path: Path):
        self.out_path = out_path
        self.out_path.parent.mkdir(exist_ok=True)
        if not self.out_path.exists():
            # create with header
            pd.DataFrame(columns=[
                "timestamp","client","cmd","ok","msg",
                "mode_before","mode_after","exec_count_after"
            ]).to_csv(self.out_path, index=False)

    def log(self, *, ts, client, cmd, ok, msg, mode_before, mode_after, exec_count_after):
        row = {
            "timestamp": ts,
            "client": client,
            "cmd": cmd,
            "ok": bool(ok),
            "msg": msg,
            "mode_before": mode_before,
            "mode_after": mode_after,
            "exec_count_after": int(exec_count_after),
        }
        pd.DataFrame([row]).to_csv(self.out_path, mode="a", index=False, header=False)

SPACECRAFT_STATE = {
    "mode": "NOMINAL",
    "last_cmd_utc": None,
    "exec_count": 0
}

CMD_LOGGER = CommandLogger(LOGS_DIR / "commands.csv")

async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    addr = writer.get_extra_info("peername")
    client = str(addr)
    print(f"[CMD] Client connected: {addr}")
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.decode("utf-8").strip()

            mode_before = SPACECRAFT_STATE["mode"]
            resp = await execute_command(cmd)
            out = json.dumps(resp) + "\n"
            writer.write(out.encode("utf-8"))
            await writer.drain()

            # Log command with before/after mode
            CMD_LOGGER.log(
                ts=now_iso(),
                client=client,
                cmd=cmd,
                ok=resp.get("ok"),
                msg=resp.get("msg", ""),
                mode_before=mode_before,
                mode_after=SPACECRAFT_STATE["mode"],
                exec_count_after=SPACECRAFT_STATE["exec_count"],
            )
    except ConnectionResetError:
        pass
    finally:
        writer.close()
        await writer.wait_closed()
        print(f"[CMD] Client disconnected: {addr}")

async def execute_command(cmd: str) -> dict:
    SPACECRAFT_STATE["last_cmd_utc"] = now_iso()
    SPACECRAFT_STATE["exec_count"] += 1
    parts = cmd.split()
    if not parts:
        return {"ok": False, "msg": "EMPTY_CMD"}

    head = parts[0].upper()
    if head == "PING":
        return {"ok": True, "msg": "PONG"}
    if head == "GET" and len(parts) >= 2 and parts[1].upper() == "STATUS":
        return {"ok": True, "state": SPACECRAFT_STATE}
    if head == "SET" and len(parts) >= 3 and parts[1].upper() == "MODE":
        mode = parts[2].upper()
        if mode in ("SAFE", "NOMINAL", "SCIENCE"):
            SPACECRAFT_STATE["mode"] = mode
            return {"ok": True, "msg": f"MODE_SET_{mode}"}
        else:
            return {"ok": False, "msg": f"INVALID_MODE_{mode}"}
    if head == "REBOOT":
        await asyncio.sleep(0.5)
        SPACECRAFT_STATE["mode"] = "SAFE"
        return {"ok": True, "msg": "REBOOTED_SAFE"}
    return {"ok": False, "msg": f"UNKNOWN_CMD_{cmd}"}

async def run_command_server():
    server = await asyncio.start_server(handle_client, CMD_HOST, CMD_PORT)
    addr = ", ".join(str(s.getsockname()) for s in server.sockets)
    print(f"[CMD] Server listening on {addr}")
    async with server:
        await server.serve_forever()

async def telemetry_task():
    csv = CsvLogger(LOGS_DIR / "telemetry.csv")
    print("[TELEM] Started. Period:", TELEM_PERIOD_SEC, "s")
    while True:
        pkt = make_telem_packet()
        anomalies = detect_anomalies(pkt)
        if anomalies:
            print(f"[{pkt['timestamp']}] ANOMALY x{len(anomalies)} ->", end=" ")
            for path, val, lim in anomalies:
                print(f"{path}={val:.3f} not in [{lim[0]}, {lim[1]}];", end=" ")
            print()
            with open(LOGS_DIR / "anomalies.log", "a") as f:
                f.write(json.dumps({"ts": pkt["timestamp"], "anomalies": anomalies}) + "\n")
        else:
            pv = pkt["power"]["bus_voltage_v"]; pi = pkt["power"]["bus_current_a"]
            pt = pkt["thermal"]["payload_temp_c"]; rr = pkt["comms"]["rssi_dbm"]
            print(f"[{pkt['timestamp']}] V={pv:.2f}V I={pi:.2f}A Tpay={pt:.1f}°C RSSI={rr:.1f}dBm")
        csv.add(pkt, anomalies)
        csv.flush_if_needed(CSV_FLUSH_EVERY_N)
        await asyncio.sleep(TELEM_PERIOD_SEC)

async def main():
    await asyncio.gather(telemetry_task(), run_command_server())

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nShutting down…")
