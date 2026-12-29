#!/usr/bin/env python3
"""
fee101_display.py — send UART commands to the FEE 101 (Siemens C515C) display.

Protocol summary (from firmware analysis, see DISPLAY_COMMAND_ANALYSIS.md):
  * UART 8-N-1, polled receive on the 8051 side (RX staging XRAM 0x8178/0x8179,
    byte + XOR-check).  The firmware image never programs TH1/TL1, so the baud
    rate is whatever the bootloader/hardware leaves behind -> use `scan` to find it.
  * Commands are single ASCII chars; some take one argument char:
        T<char>  B<char>   write chars into the 10-digit display buffer
        D<arg>   L<arg>    set displayed value / page selector
        0-8               digit keys: select display digit-group
        ESC S E H M Y h m s   mode/select keys
        0x00-0x04 0x14 0xFE  control bytes
  * The device transmits a 0x00 byte on every main-loop iteration, so a passive
    listener can confirm the baud rate.

Baud-rate math for the confirmed 6 MHz crystal (Timer1 mode 2, SMOD=1):
  baud = 31250 / (256 - TH1), i.e. 122 (TH1=0, reset default), 300 (TH1=152),
  600 (TH1=204), 1200 (TH1=230), 2400 (TH1=243); SMOD=0 halves these.
  4800/9600 are NOT cleanly reachable from 6 MHz.

The blanking latch makes ladder-style tests useless: once the display blanks it
stays blank until power-cycled, so only the FIRST rate of any run is observable.
`hunt` therefore forces one power cycle per rate and records your observation.

NOTE: the protocol is raw VM bytecode — idle-mode bytes ARE
the opcodes.  hunt/ladder/send now send raw opcode bytes by default (no invented
checksum).  Earlier runs sent raw ASCII like "T1T2T3T4", and framed variants with an
appended XOR byte; both were treated as invalid by the device, which blanks the
display on invalid input.

Examples:
  ./fee101_display.py hunt                       # guided baud hunt, 1 power cycle/rate
  ./fee101_display.py hunt --rates 122,300,1200  # hunt only these rates
  ./fee101_display.py hunt --probe 54 31         # custom probe bytes (hex)
  ./fee101_display.py hunt --probe 543165       # explicit valid frame T1+xor
  ./fee101_display.py hunt --relay-port /dev/ttyUSB1 --relay-baud 9600   # use relay board instead of manual power cycling
  ./fee101_display.py scan                      # find the baud rate
  ./fee101_display.py listen                     # watch device output
  ./fee101_display.py -b 9600 send T 1           # type 'T1'
  ./fee101_display.py -b 9600 send 4             # digit key '4'
  ./fee101_display.py -b 9600 send raw 1b        # ESC byte
  ./fee101_display.py -b 9600 send text "FEE!"   # arbitrary string
  ./fee101_display.py -b 9600 demo                # guided display demo
  ./fee101_display.py -b 9600 repl                # interactive prompt
"""

import argparse
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is required:  pip3 install --user --break-system-packages pyserial")

DEFAULT_PORT = "/dev/ttyUSB0"
# Baud rates to try when scanning.  The firmware never writes TH1/TL1 or sets
# TR1 — it inherits Timer 1 from the bootloader.  With the confirmed 6 MHz
# crystal and Timer1 mode 2:  baud = (2**SMOD/32) * 500000/(256-TH1)
#   SMOD=1: TH1=0 -> 122.07, TH1=152 -> 300.5, TH1=204 -> 601, TH1=230 -> 1202,
#           TH1=243 -> 2404.   SMOD=0 halves all of these.
# Standard 4800/9600 are NOT cleanly reachable from 6 MHz (would need 6.5/3.25
# timer counts) — but the bootloader may use Timer1 mode 1 + software reload, so
# keep the standard rates in the list anyway.
LOW_BAUDS = [61, 50, 57, 75, 93, 100, 110, 115, 120, 122, 125, 134, 135, 150,
             166, 200, 225, 244, 250, 264, 267, 300, 384]
SCAN_BAUDS = LOW_BAUDS + [600, 1200, 1250, 2400, 2500, 4800, 9600, 14400,
                           19200, 38400, 57600, 115200, 230400, 460800, 921600]
# Ordered candidates for `hunt` (one power cycle each).  Low rates first because
# the firmware-side math points there; standard rates kept as a fallback in case
# the bootloader runs Timer1 in mode 1 with a software reload.
HUNT_BAUDS = [122, 61, 125, 250, 300, 150, 600, 1200, 2400,
              110, 135, 200, 4800, 9600, 19200, 38400, 57600, 115200]

# Named single-char / two-char commands recognized by the firmware (verified
# against the command-character comparison sites in the disassembly).
SINGLE_CHAR_COMMANDS = {
    "esc": b"\x1b", "stx": b"\x02", "nul": b"\x00",
    "s": b"S", "e": b"E", "h": b"H", "m": b"M",
    "y": b"Y", "hs": b"h", "ms": b"m", "ss": b"s",
    "d0": b"0", "d1": b"1", "d2": b"2", "d3": b"3",
    "d4": b"4", "d5": b"5", "d6": b"6", "d7": b"7", "d8": b"8",
}
# Commands that take one argument character:  T<x> B<x> D<x> L<x>
ARG_COMMANDS = {"t": "T", "b": "B", "d": "D", "l": "L"}


def open_port(port, baud, timeout=0.3, no_lines=False):
    ser = serial.Serial(port, baudrate=baud, bytesize=serial.EIGHTBITS,
                        parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
                        timeout=timeout, write_timeout=1.0,
                        dsrdtr=False, rtscts=False, xonxoff=False)
    if no_lines:
        # pyserial asserts DTR+RTS on open; if those lines are wired to the
        # device's reset/power that alone can blank the display.
        ser.dtr = False
        ser.rts = False
    return ser


def send_bytes(ser, payload, delay=0.0):
    """Write payload to the device, optionally pausing `delay` s between bytes."""
    for i, b in enumerate(payload):
        ser.write(bytes([b]))
        if delay and i < len(payload) - 1:
            time.sleep(delay)
    ser.flush()


def read_response(ser, seconds=0.5, label="device"):
    """Collect whatever the device sends for `seconds` and print it.

    NOTE: the device streams a 0x00 byte on every main-loop iteration, so a
    burst-aware loop would never time out.  Use a fixed window instead.
    """
    end = time.time() + seconds
    buf = bytearray()
    while time.time() < end:
        chunk = ser.read(4096)
        if chunk:
            buf += chunk
    if buf:
        printable = "".join(chr(c) if 32 <= c < 127 else "." for c in buf)
        print(f"[{label}] {len(buf)} byte(s): {buf.hex(' ')}")
        print(f"[{label}] ascii : {printable}")
    else:
        print(f"[{label}] (no response)")
    return bytes(buf)


def xor_bytes(payload):
    x = 0
    for b in payload:
        x ^= b
    return bytes([x])


# ---------------------------------------------------------------- commands ---

def resolve_command(tokens):
    """Map CLI tokens to the raw byte string the firmware expects."""
    if not tokens:
        return b""
    name = tokens[0].lower()
    if name == "raw":
        if len(tokens) < 2:
            sys.exit("'raw' needs at least one hex byte, e.g.: raw 1b 02 fe")
        return bytes(int(t, 16) for t in tokens[1:])
    if name == "text":
        return " ".join(tokens[1:]).encode("latin-1")
    if name in SINGLE_CHAR_COMMANDS:
        return SINGLE_CHAR_COMMANDS[name]
    if name in ARG_COMMANDS:
        if len(tokens) < 2:
            sys.exit(f"command '{tokens[0]}' needs one argument character, e.g.: {tokens[0]} 1")
        arg = tokens[1]
        if len(arg) != 1:
            sys.exit(f"argument for '{tokens[0]}' must be exactly one character (got '{arg}')")
        return ARG_COMMANDS[name].encode() + arg.encode("latin-1")
    # fall back: treat the token as a literal character string
    return tokens[0].encode("latin-1")


# ----------------------------------------------------------------- modes ------

def apply_framing(payload, frame):
    if frame == "xor":
        return payload + xor_bytes(payload)
    if frame == "notxor":
        return payload + bytes([~xor_bytes(payload)[0] & 0xFF])
    if frame == "zero":
        return payload + b"\x00"
    if frame == "ff":
        return payload + b"\xff"
    if frame == "nul-prefix":
        return b"\x00" + payload
    return payload


def cmd_send(args):
    payload = resolve_command(args.command)
    frame_mode = "none" if args.command and args.command[0].lower() == "text" else args.frame
    payload = apply_framing(payload, frame_mode)
    ser = open_port(args.port, args.baud, no_lines=args.no_lines)
    print(f"-> {args.port} @ {args.baud}: {payload.hex(' ')}  ({payload!r})")
    try:
        send_bytes(ser, payload, args.delay)
        read_response(ser, args.wait)
    finally:
        ser.close()


def cmd_sweep(args):
    """Send each known command character in turn, slowly, so the display can be
    watched.  Prints what is sent every `--pause` seconds."""
    chars = [
        (b"\x00", "NUL"), (b"\x01", "0x01"), (b"\x02", "STX"), (b"\x03", "0x03"),
        (b"\x04", "0x04"), (b"\x14", "0x14"), (b"\x1b", "ESC"), (b"\xfe", "0xFE"),
    ]
    chars += [(bytes([c]), chr(c)) for c in range(ord('0'), ord('9'))]
    chars += [(c.encode(), c) for c in "BD-EHL-MSTY"]
    chars += [(c.encode(), c) for c in "hms"]
    # two-char commands with a digit and with '8' argument
    for pre in "TB":
        for arg in "12345678":
            chars.append((f"{pre}{arg}".encode(), f"{pre}{arg}"))
    for arg in "123":
        chars.append((f"L{arg}".encode(), f"L{arg}"))
        chars.append((f"D{arg}".encode(), f"D{arg}"))
    ser = open_port(args.port, args.baud, no_lines=args.no_lines)
    print(f"sweeping {len(chars)} commands on {args.port} @ {args.baud}; "
          f"one every {args.pause}s — watch the display. Ctrl-C to stop.")
    try:
        while True:
            for payload, label in chars:
                frame = apply_framing(payload, args.frame)
                sys.stdout.write(f"\r sending {frame.hex(' '):<12} ({label})   ")
                sys.stdout.flush()
                send_bytes(ser, frame, args.delay)
                time.sleep(args.pause)
            time.sleep(args.pause * 2)
    except KeyboardInterrupt:
        print()
    finally:
        ser.close()


def cmd_listen(args):
    ser = open_port(args.port, args.baud, timeout=0.2, no_lines=args.no_lines)
    print(f"listening on {args.port} @ {args.baud} (Ctrl-C to stop)")
    print("the device sends a 0x00 byte every main-loop iteration; a steady")
    print("stream of 0x00 means the baud rate is correct.")
    try:
        while True:
            data = ser.read(4096)
            if data:
                now = time.strftime("%H:%M:%S")
                print(f"{now} {len(data):4d} B  hex: {data[:64].hex(' ')}"
                      + (" ..." if len(data) > 64 else ""))
    except KeyboardInterrupt:
        pass
    finally:
        ser.close()


def cmd_ladder(args):
    """Send the same probe pattern at a ladder of baud rates, pausing at each so
    the display can be watched.  The rate at which the device behaves differently
    (text appears / nothing happens / recognisable response) is the real one."""
    rates = [int(r, 0) for r in args.rates.split(",")] if args.rates else SCAN_BAUDS
    probe = bytes(int(t, 16) for t in args.probe.split()) if args.probe else b"T1"
    frame = apply_framing(probe, args.frame)
    print(f"ladder over {rates}")
    print(f"probe: {frame.hex(' ')} ({frame!r}) — watch the display; note any rate that differs")
    for baud in rates:
        try:
            ser = open_port(args.port, baud, no_lines=args.no_lines)
        except serial.SerialException as exc:
            print(f"{baud:>7}: open failed: {exc}")
            return
        input(f"  >>> {baud} baud — press Enter to send probe (s to skip) ")
        try:
            send_bytes(ser, frame * args.repeat, args.delay)
            resp = read_response(ser, args.wait)
            print(f"  {baud:>7}: sent {len(frame)*args.repeat} byte(s)"
                  + (f", got {resp.hex(' ')}" if resp else ", no response"))
        except KeyboardInterrupt:
            pass
        finally:
            ser.close()
        time.sleep(0.2)


def cmd_scan(args):
    print(f"scanning {args.port} for the FEE 101 UART baud rate ...")
    found = []
    for baud in SCAN_BAUDS:
        try:
            ser = open_port(args.port, baud, timeout=0.15, no_lines=args.no_lines)
        except serial.SerialException as exc:
            print(f"  {baud:>7}: open failed: {exc}")
            return
        # passive: does the device emit its 0x00 request stream?
        passive = ser.read(64)
        active = b""
        if not passive:
            # active probe: send NUL + 'T1' and look for any echo/response
            try:
                send_bytes(ser, b"\x00T1")
                active = ser.read(256)
            except serial.SerialException:
                pass
        ser.close()
        tag = ""
        if passive:
            tag = f"<-- passive stream! ({len(passive)} bytes)"
            found.append(baud)
        elif active:
            tag = f"<-- device responded! ({len(active)} bytes)"
            found.append(baud)
        print(f"  {baud:>7}: {'silent' if not tag else tag}")
        time.sleep(0.05)
    if found:
        print(f"\nlikely baud rate(s): {found}")
        print(f"use them with:  {sys.argv[0]} -b {found[0]} send ...")
    else:
        print("\nno response at any rate; device may be unplugged or held in reset")


def cmd_demo(args):
    """Send a sequence that exercises every display-changing command class."""
    ser = open_port(args.port, args.baud)
    steps = [
        (b"\x00",            "NUL            (reset display selection state)"),
        (b"4",               "digit '4'      (selector 0x8490 <- 1)"),
        (b"5",               "digit '5'      (selector 0x8490 <- 2)"),
        (b"6",               "digit '6'      (selector 0x8490 <- 3)"),
        (b"7",               "digit '7'      (selector 0x8490 <- 4)"),
        (b"L1",              "L1             (0x8491 <- 1)"),
        (b"L2",              "L2             (0x8491 <- 2)"),
        (b"T1",              "T1             (write char into display buffer)"),
        (b"T2",              "T2"),
        (b"T3",              "T3"),
        (b"B1",              "B1             (buffered text write)"),
        (b"\x1b",            "ESC            (mode flag 0x8150 <- 1)"),
        (b"S",               "S              (mode: 0x8151 <- 1, cursor <- 0)"),
        (b"E",               "E              (mode select)"),
        (b"D1",              "D1             (display parameters 0x8157-59)"),
    ]
    try:
        for payload, desc in steps:
            frame = apply_framing(payload, args.frame)
            print(f"-> {frame.hex(' '):<8} {desc}")
            send_bytes(ser, frame, args.delay)
            time.sleep(args.pause)
        read_response(ser, 1.0)
    finally:
        ser.close()


def cmd_repl(args):
    ser = open_port(args.port, args.baud, no_lines=args.no_lines)
    print("interactive mode — type commands (T 1, L2, 4, esc, S, raw 1b 02, text hello)")
    print("'quit' to exit")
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
            try:
                payload = resolve_command(line.split())
                send_bytes(ser, payload, args.delay)
                read_response(ser, args.wait)
            except SystemExit as exc:
                print(exc)
    finally:
        ser.close()


OBS_CODES = {
    "b": "blanked",
    "t": "TEXT APPEARS",
    "n": "no change (still FEE 01.01)",
    "p": "partial/other text change",
    "f": "flicker/garbled",
    "s": "skipped",
}


def cmd_hunt(args):
    """Guided baud-rate hunt: ONE power cycle per rate.

    The blanking latch means any run that sends at multiple rates without a
    power cycle in between only gives information about the first rate.  So this
    mode drives the experiment: for each candidate rate it waits for you to
    power-cycle the device, you confirm the banner is back, it sends the probe,
    listens for a response, and records what you saw on the display.
    """
    rates = [int(r, 0) for r in args.rates.split(",")] if args.rates else HUNT_BAUDS
    probe = bytes(int(t, 16) for t in args.probe.split()) if args.probe else b"T1"
    frame = apply_framing(probe, args.frame)
    print(f"hunt over {len(rates)} rate(s): {rates}")
    print(f"probe: {frame.hex(' ')} ({frame!r}) x{args.repeat}, inter-byte delay {args.delay}s")
    print(f"logging to: {args.log or time.strftime('hunt_log_%Y%m%d_%H%M%S.tsv')}")
    print()
    print("RULE: blanking latches until power-cycle, so ALWAYS power-cycle the device")
    print("      before each rate, even if the previous rate showed nothing.")
    print("      An observation of 'n' (no change) means the device did not react at")
    print("      all — which for a wrong baud rate is EXPECTED, not a contradiction.")
    print()
    print("NOTE: if the relay board is an Arduino UNO/Nano (not Leonardo/Micro),")
    print("      opening its port resets it and the first command is lost.")
    print("      See relay_status_test.py for a diagnostic that shows this.")
    print()
    # Relay-based power control: if --relay-port is set, cycle the 12V display
    # power through the attached relay board over its own UART instead of
    # requiring manual power cycling between rates.
    relay = None
    if getattr(args, "relay_port", None):
        relay = open_port(args.relay_port, args.relay_baud, no_lines=False)
        relay_on_b = args.relay_on.encode("ascii") if args.relay_on else b"H"
        relay_off_b = args.relay_off.encode("ascii") if args.relay_off else b"L"
        print(f"relay control: {args.relay_port} @ {args.relay_baud} baud "
              f"(on={args.relay_on!r}, off={args.relay_off!r}) — cycling display power via relay")
        # The relay board resets when its port is opened and swallows the first
        # command after that.  Send two off commands so the real cycle is not
        # eaten by the board's boot, and wait for the second to be acknowledged.
        send_bytes(relay, relay_off_b, args.delay)
        time.sleep(max(args.settle, 1.0))
        send_bytes(relay, relay_off_b, args.delay)
        time.sleep(max(args.settle, 1.0))
    results = []
    try:
        log_path = args.log if args.log else time.strftime("hunt_log_%Y%m%d_%H%M%S.tsv")
        logf = open(log_path, "a") if log_path else None
    except OSError as exc:
        sys.exit(f"cannot open log file {log_path}: {exc}")
    try:
        for i, baud in enumerate(rates):
            print(f"--- [{i + 1}/{len(rates)}] rate = {baud} baud ---")
            try:
                ser = open_port(args.port, baud, no_lines=args.no_lines)
            except serial.SerialException as exc:
                print(f"  open failed: {exc}")
                results.append((baud, None, "open-failed"))
                continue
            try:
                if relay is not None:
                    # Relay-based power cycle: relay off -> on, then wait for boot.
                    # Send each command twice: the first after port open is lost.
                    send_bytes(relay, relay_off_b, args.delay)
                    time.sleep(max(args.settle, 0.5))
                    send_bytes(relay, relay_off_b, args.delay)
                    time.sleep(max(args.settle, 0.5))
                    relay_resp_off = read_response(relay, min(args.wait, 0.5), label="relay-off-status")
                    send_bytes(relay, relay_on_b, args.delay)
                    time.sleep(max(args.settle, 0.5))
                    send_bytes(relay, relay_on_b, args.delay)
                    time.sleep(max(args.settle, 0.5))
                    relay_resp_on = read_response(relay, min(args.wait, 0.5), label="relay-on-status")
                    time.sleep(max(args.settle, 2.0))
                    print("    relay off->on cycle complete; waiting for 'FEE 01.01' banner before probe")
                else:
                    input(">>> Power-cycle the device now. When 'FEE 01.01' is on the "
                          "display, press Enter to send the probe ('s' to skip): ")
                ser.reset_input_buffer()
                time.sleep(args.settle)
                send_bytes(ser, frame * args.repeat, args.delay)
                resp = read_response(ser, args.wait, label=f"{baud}baud-tx")
                obs = input("    What did the display do? "
                           "[b]blanked [t]TEXT [p]partial [f]flicker [n]no change [s]skip: ").strip().lower()[:1]
                label = OBS_CODES.get(obs, "unspecified" if obs else "skipped")
                print(f"    recorded: {baud} baud -> {label}"
                      + (f", device sent {resp.hex(' ')}" if resp else ""))
                if logf:
                    logf.write("%s\t%d\t%s\t%s\t%s\n" % (
                        time.strftime("%Y-%m-%d %H:%M:%S"), baud,
                        frame.hex(" "), label,
                        resp.hex(" ") if resp else ""))
                    logf.flush()
                results.append((baud, resp, label))
            except (KeyboardInterrupt, EOFError):
                print("  (interrupted)")
                break
            finally:
                ser.close()
            time.sleep(0.3)
    finally:
        # Keep the relay control port open for the whole hunt (opening it appears
        # to reset the relay board, which swallows the first command after open).
        if relay is not None and relay.is_open:
            relay.close()
        if logf:
            logf.close()
    print()
    print("=== hunt summary ===")
    for baud, resp, label in results:
        mark = " <== candidate" if label.startswith("TEXT") or resp else ""
        print(f"  {baud:>7} baud: {label}" + (f" (device sent {resp.hex(' ')})" if resp else "") + mark)
    if any(l.startswith("TEXT") for _b, _r, l in results):
        print("\nA rate produced TEXT — that is the device's real baud rate.")
        print("Next: re-run with different --probe patterns at that rate to map the frame format.")
    else:
        print("\nNo rate produced text yet. If everything blanked, the device IS receiving")
        print("bytes at every rate (blanking = garbage-in reaction) and the discriminator")
        print("must be probe CONTENT, not rate. If everything was 'no change', the port or")
        print("wiring is suspect — verify with: ./fee101_display.py listen at 122.")


# ------------------------------------------------------------------ main -----

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-p", "--port", default=DEFAULT_PORT, help="serial port (default %(default)s)")
    ap.add_argument("-b", "--baud", type=int, default=9600, help="baud rate (default %(default)s; use 'scan' to find it)")
    ap.add_argument("--delay", type=float, default=0.002, help="inter-byte delay in seconds (default %(default)s)")
    ap.add_argument("--pause", type=float, default=0.15, help="pause between demo steps (default %(default)s)")
    ap.add_argument("--wait", type=float, default=0.4, help="seconds to wait for a response (default %(default)s)")
    ap.add_argument("--xor", action="store_true", help=argparse.SUPPRESS)  # legacy alias
    ap.add_argument("--frame", choices=["none", "xor", "notxor", "zero", "ff", "nul-prefix"],
                    default="none",
                    help="append framing/checksum byte: xor|notxor|zero|ff|nul-prefix (firmware "
                         "XOR-checks received bytes against staging regs 0x8179/0x817A; format unconfirmed)")
    ap.add_argument("--no-lines", action="store_true",
                    help="deassert DTR/RTS after opening (test whether port-open alone blanks the display)")
    ap.add_argument("--repeat", type=int, default=4, help="repeat count for ladder probe (default %(default)s)")
    ap.add_argument("--probe", default=None, help="hex bytes to send in ladder mode (default 'T1T2T3')")
    ap.add_argument("--rates", default=None, help="comma-separated baud rates for ladder/scan override")
    sub = ap.add_subparsers(dest="mode")

    p_send = sub.add_parser("send", help="send one command")
    p_send.add_argument("command", nargs="+", help="command name (t,b,d,l,esc,s,e,h,m,y,0-8,...) or 'raw <hex bytes>' or 'text <string>")
    p_send.set_defaults(func=cmd_send)  # send T 1 -> sends raw VM opcode bytes by default

    p_listen = sub.add_parser("listen", help="passively watch device output")
    p_listen.set_defaults(func=cmd_listen)

    p_sweep = sub.add_parser("sweep", help="slowly cycle every known command char so the display can be watched")
    p_sweep.set_defaults(func=cmd_sweep)

    p_scan = sub.add_parser("scan", help="scan for the device baud rate")
    p_scan.set_defaults(func=cmd_scan)

    p_ladder = sub.add_parser("ladder", help="send a probe pattern at a ladder of baud rates, stepping manually")
    p_ladder.add_argument("rates", nargs="?", default=None, help="comma-separated baud list (default: low+standard)")
    p_ladder.set_defaults(func=cmd_ladder)  # ladder sends raw VM opcode bytes by default

    p_hunt = sub.add_parser("hunt", help="guided baud hunt: one power cycle per rate, records observations")
    p_hunt.add_argument("--rates", default=None, help="comma-separated baud list (default: HUNT_BAUDS)")
    p_hunt.add_argument("--probe", default=None, help="hex bytes to probe with, e.g. '54 31' (default 'T1' -> raw opcode bytes 54 31)")
    p_hunt.add_argument("--settle", type=float, default=0.5, help="seconds to wait after power-cycle confirm before sending (default %(default)s)")
    p_hunt.add_argument("--log", default=None, help="TSV log file for this run (default: hunt_log_<timestamp>.tsv; '' to disable)")
    p_hunt.add_argument("--relay-port", default=None, help=argparse.SUPPRESS)
    p_hunt.add_argument("--relay-baud", type=int, default=9600, help=argparse.SUPPRESS)
    p_hunt.add_argument("--relay-on", default="H", help=argparse.SUPPRESS)
    p_hunt.add_argument("--relay-off", default="L", help=argparse.SUPPRESS)
    # Accept the global options after the subcommand too (e.g. `hunt --repeat 1`).
    # default=argparse.SUPPRESS keeps the main-parser defaults when not given here.
    p_hunt.add_argument("-p", "--port", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("-b", "--baud", type=int, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--delay", type=float, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--pause", type=float, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--wait", type=float, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--xor", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--frame", choices=["none", "xor", "notxor", "zero", "ff", "nul-prefix"],
                       default=argparse.SUPPRESS,
                       help=argparse.SUPPRESS)
    p_hunt.add_argument("--no-lines", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.add_argument("--repeat", type=int, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_hunt.set_defaults(func=cmd_hunt)

    p_demo = sub.add_parser("demo", help="send a demo sequence exercising all display commands")
    p_demo.set_defaults(func=cmd_demo)

    p_repl = sub.add_parser("repl", help="interactive command prompt")
    p_repl.set_defaults(func=cmd_repl)

    args = ap.parse_args()
    if not args.mode:
        ap.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()