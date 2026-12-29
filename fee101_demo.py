#!/usr/bin/env python3
"""
FEE 101 Display Controller — demo CLI

Protocol (hardware-verified 2026-12-28):
  9600 8N1 · frame = ESC(0x1B) 'S'(0x53) <cmd> <b1> <b2> <data…> ESC(0x1B) 'E'(0x45)
  
  cmd bytes:
    'T' (0x54) → display data left-aligned
    'B' (0x42) → display data right-aligned
    'L' (0x4C) → display fixed text "DESIGNA"   (power-cycle gated!)
    'D' (0x44) → restore boot banner "FEE 01.01" (power-cycle gated!)

  Hardware behavior note (verified 2026-12-28): L and D only take effect on
  a freshly power-cycled display — the firmware gates them behind a post-boot
  state and they are inert mid-session, regardless of frame format. T and B
  are not gated and work at any time.
  
  b1,b2 are ignored (always sent as 0x00, 0x30 in verified frames).
  data bytes are rendered as literal characters on the 10-position dot matrix.
  
Usage:
  ./fee101_demo.py show --align left "12.50"
  ./fee101_demo.py show --align right "999"
  ./fee101_demo.py banner
  ./fee101_demo.py text "DESIGNA"
  ./fee101_demo.py clear
  ./fee101_demo.py listen        # watch device TX output
"""
import argparse
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial required: pip3 install pyserial")

DEFAULT_PORT = "/dev/ttyUSB0"
DEFAULT_BAUD = 9600


def send_frame(port: str, baud: int, cmd: bytes, data: bytes = b"", 
               b1: bytes = b"\x00", b2: bytes = b"\x30", timeout: float = 0.5):
    """Send a complete frame to the display.

    Pass b1=None to omit the two ignored header bytes entirely (used for the
    L/D fixed-text frames; note L/D are power-cycle gated on real hardware —
    the format is not what limits them).
    """
    header = bytes([0x1B, 0x53, cmd[0]])
    if b1 is not None:
        header += bytes([b1[0], b2[0]])
    frame = header + data + bytes([0x1B, 0x45])
    with serial.Serial(port, baud, timeout=timeout, dsrdtr=False, rtscts=False, xonxoff=False) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(frame)
        ser.flush()
        time.sleep(0.1)
        # Drain any device output (if any)
        ser.read(65536)
    return frame


def listen(port: str, baud: int, duration: float = 5.0):
    """Listen for device output."""
    with serial.Serial(port, baud, timeout=0.5) as ser:
        print(f"Listening on {port} @ {baud} for {duration}s ...", file=sys.stderr)
        end = time.time() + duration
        total = 0
        while time.time() < end:
            data = ser.read(65536)
            if data:
                total += len(data)
                print(f"  RX: {data.hex(' ')}", file=sys.stderr)
        print(f"Total: {total} bytes", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description="FEE 101 display controller")
    ap.add_argument("--port", default=DEFAULT_PORT, help=f"serial port (default: {DEFAULT_PORT})")
    ap.add_argument("--baud", type=int, default=DEFAULT_BAUD, help=f"baud rate (default: {DEFAULT_BAUD})")
    sub = ap.add_subparsers(dest="command", help="command to execute")
    
    # show command
    p_show = sub.add_parser("show", help="display text with alignment")
    p_show.add_argument("--align", choices=["left", "right"], default="left", help="text alignment")
    p_show.add_argument("text", nargs="?", default="", help="text to display (default: empty)")
    
    # banner command
    sub.add_parser("banner", help="restore boot banner 'FEE 01.01'")
    
    # text command
    p_text = sub.add_parser("text", help="display fixed text (L command)")
    p_text.add_argument("content", nargs="?", default="", help="text content (ignored, always shows 'DESIGNA')")
    
    # clear command
    sub.add_parser("clear", help="blank the display (invalid frame → reject)")
    
    # listen command
    p_listen = sub.add_parser("listen", help="monitor device TX output")
    p_listen.add_argument("--duration", type=float, default=5.0, help="listen duration in seconds")
    
    args = ap.parse_args()
    
    if not args.command:
        ap.print_help()
        sys.exit(1)
    
    if args.command == "show":
        cmd_byte = ord('T') if args.align == "left" else ord('B')
        data = args.text.encode("ascii", errors="replace")
        frame = send_frame(args.port, args.baud, bytes([cmd_byte]), data)
        print(f"Sent: {frame.hex(' ')}", file=sys.stderr)
    
    elif args.command == "banner":
        # D is power-cycle gated: only takes effect on a freshly powered-up display
        frame = send_frame(args.port, args.baud, b"D", data=b"12345678", b1=None)
        print(f"Sent: {frame.hex(' ')}", file=sys.stderr)
    
    elif args.command == "text":
        # L is power-cycle gated: only takes effect on a freshly powered-up display
        frame = send_frame(args.port, args.baud, b"L", data=b"12345678", b1=None)
        print(f"Sent: {frame.hex(' ')} (displays 'DESIGNA')", file=sys.stderr)
    
    elif args.command == "clear":
        # Send an invalid command to trigger blank/reject state
        frame = send_frame(args.port, args.baud, b"X")
        print(f"Sent: {frame.hex(' ')} (invalid cmd → blank)", file=sys.stderr)
    
    elif args.command == "listen":
        listen(args.port, args.baud, args.duration)


if __name__ == "__main__":
    main()