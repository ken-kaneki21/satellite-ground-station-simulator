#!/usr/bin/env python3
import argparse
import json
import socket
import sys

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 50505

def send_cmd(cmd: str, host=DEFAULT_HOST, port=DEFAULT_PORT):
    with socket.create_connection((host, port), timeout=5) as s:
        s.sendall((cmd + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        if not data:
            print("No response.")
            return 1
        try:
            resp = json.loads(data.decode("utf-8"))
            print(json.dumps(resp, indent=2))
        except json.JSONDecodeError:
            print("Raw response:", data.decode("utf-8"))
    return 0

def repl(host, port):
    print(f"Connected to {host}:{port}. Type commands. Examples:\n"
          f"  PING\n  GET STATUS\n  SET MODE SAFE\n  SET MODE SCIENCE\n  REBOOT\n  Ctrl+C to quit.\n")
    try:
        while True:
            cmd = input("gs> ").strip()
            if not cmd:
                continue
            try:
                with socket.create_connection((host, port), timeout=5) as s:
                    s.sendall((cmd + "\n").encode("utf-8"))
                    data = b""
                    while not data.endswith(b"\n"):
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                print(json.dumps(json.loads(data.decode("utf-8")), indent=2))
            except KeyboardInterrupt:
                raise
            except Exception as e:
                print("Error:", e)
    except KeyboardInterrupt:
        print("\nbye.")

def main():
    ap = argparse.ArgumentParser(description="Ground Station CLI Client")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--cmd", help="Send a single command and exit (quote if needed).")
    ap.add_argument("--repl", action="store_true", help="Interactive mode.")
    args = ap.parse_args()

    if args.repl:
        repl(args.host, args.port)
    elif args.cmd:
        sys.exit(send_cmd(args.cmd, args.host, args.port))
    else:
        ap.print_help()

if __name__ == "__main__":
    main()
