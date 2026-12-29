#!/usr/bin/env python3
"""
FEE 101 Interactive REPL — send commands line by line.

Usage:
  ./repl.py [--port /dev/ttyUSB0] [--baud 9600]

Commands:
  T <text>     — display text left-aligned
  B <text>     — display text right-aligned
  L            — display "DESIGNA"
  D            — restore boot banner "FEE 01.01"
  X            — send invalid command (blank display)
  raw <hex>    — send raw frame hex (e.g., 1b5354003031311b45)
  quit         — exit

Hardware behavior note (verified 2026-12-28): D and L only take effect on a
freshly power-cycled display — the device firmware gates them behind a
post-boot state, so they are inert no matter how many times they are sent
mid-session. T and B are not gated and work at any time. This is a
device-side limitation, not a framing bug; no UART frame sequence observed
so far re-arms D/L without a power cycle.
"""
import argparse
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial required")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=9600)
    args = ap.parse_args()

    ser = serial.Serial(args.port, args.baud, timeout=0.5, dsrdtr=False,
                        rtscts=False, xonxoff=False)
    print(f"Connected to {args.port} @ {args.baud}")
    print("Commands: T <text>, B <text>, L, D, X, raw <hex>, quit")

    try:
        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break

            if not line:
                continue

            if line.lower() in ("quit", "exit", "q"):
                break

            parts = line.split(None, 1)
            cmd = parts[0].upper()
            arg = parts[1] if len(parts) > 1 else ""

            if cmd == "T":
                frame = bytes([0x1B, 0x53, 0x54, 0x00, 0x30]) + arg.encode() + bytes([0x1B, 0x45])
                ser.write(frame)
                ser.flush()
                time.sleep(0.1)
                print(f"Sent: {frame.hex(' ')}")

            elif cmd == "B":
                frame = bytes([0x1B, 0x53, 0x42, 0x00, 0x30]) + arg.encode() + bytes([0x1B, 0x45])
                ser.write(frame)
                ser.flush()
                time.sleep(0.1)
                print(f"Sent: {frame.hex(' ')}")

            elif cmd == "L":
                # NOTE: L/D are power-cycle gated on real hardware — they only
                # take effect on a freshly powered-up display, regardless of
                # frame format. Payload here matches the hw_frame_trial format.
                frame = bytes([0x1B, 0x53, 0x4C]) + b"12345678" + bytes([0x1B, 0x45])
                ser.write(frame)
                ser.flush()
                time.sleep(0.1)
                print(f"Sent: {frame.hex(' ')} (displays 'DESIGNA')")

            elif cmd == "D":
                frame = bytes([0x1B, 0x53, 0x44]) + b"12345678" + bytes([0x1B, 0x45])
                ser.write(frame)
                ser.flush()
                time.sleep(0.1)
                print(f"Sent: {frame.hex(' ')} (boot banner)")

            elif cmd == "X":
                frame = bytes([0x1B, 0x53, 0x58, 0x00, 0x30]) + bytes([0x1B, 0x45])
                ser.write(frame)
                ser.flush()
                time.sleep(0.1)
                print(f"Sent: {frame.hex(' ')} (invalid → blank)")

            elif cmd == "RAW":
                try:
                    frame = bytes.fromhex(arg)
                    ser.write(frame)
                    ser.flush()
                    time.sleep(0.1)
                    print(f"Sent: {frame.hex(' ')}")
                except ValueError as e:
                    print(f"Error: {e}")

            else:
                print(f"Unknown command: {cmd}")

    finally:
        ser.close()
        print("Disconnected.")


if __name__ == "__main__":
    main()