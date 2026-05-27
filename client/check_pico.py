#!/usr/bin/env python3
"""Probe Pico USB serial: detect REPL vs main.py JSON stream."""

from __future__ import annotations

import argparse
import json
import sys
import time

import serial


def open_port(path: str, baud: int) -> serial.Serial:
    # Avoid toggling DTR on open (can reset / interrupt main.py).
    ser = serial.Serial()
    ser.port = path
    ser.baudrate = baud
    ser.timeout = 0.25
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


def read_for(ser: serial.Serial, seconds: float) -> str:
    end = time.time() + seconds
    chunks: list[bytes] = []
    while time.time() < end:
        chunks.append(ser.read(512))
    return b"".join(chunks).decode("utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Pico serial / main.py")
    parser.add_argument(
        "--port",
        default="/dev/cu.usbmodem111301",
        help="USB serial device path",
    )
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument(
        "--reboot",
        action="store_true",
        help="Send Ctrl-D soft reboot before listening",
    )
    args = parser.parse_args()

    print(f"Opening {args.port} (DTR/RTS low)...")
    try:
        ser = open_port(args.port, args.baud)
    except serial.SerialException as exc:
        print(f"Cannot open port: {exc}", file=sys.stderr)
        print("Close Thonny and stop server.py if they hold the port.", file=sys.stderr)
        return 1

    try:
        if args.reboot:
            print("Sending Ctrl-D (soft reboot)...")
            ser.write(b"\x04")
            ser.flush()
            time.sleep(0.2)
            ser.write(b"\x02")  # Ctrl-B: exit raw REPL if active
            ser.flush()

        print("Listening 4s for output...")
        text = read_for(ser, 4.0)
        if not text.strip():
            print("No data received.")
            print(
                "Likely causes: main.py missing on Pico, stuck before boot, "
                "or another app holds the port."
            )
            return 2

        print("--- received ---")
        print(text[:3000])
        if len(text) > 3000:
            print("... (truncated)")

        if '"i2c_devices"' in text:
            for line in text.splitlines():
                if "i2c_devices" in line or "boot_error" in line or "mcp4725" in line:
                    print(" ", line.strip()[:120])

        if '"type": "boot"' in text or '"type": "telemetry"' in text:
            print("\nOK: main.py appears to be running (JSON telemetry).")
        elif ">>>" in text or "raw REPL" in text:
            print("\nREPL active — main.py is NOT running.")
            print("Copy main.py to the Pico, reset (unplug), then re-run this script.")
        else:
            print("\nUnknown output; inspect text above.")

        print("\nSending start command...")
        ser.write((json.dumps({"cmd": "start"}) + "\n").encode("utf-8"))
        ser.flush()
        reply = read_for(ser, 2.0)
        if reply.strip():
            print("--- reply ---")
            print(reply[:1500])
        else:
            print("No reply to start command.")

        return 0
    finally:
        ser.close()


if __name__ == "__main__":
    raise SystemExit(main())
