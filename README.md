# FEE 101 Display Controller — Demo CLI

Clean, minimal CLI wrapping the hardware-verified UART protocol for the DESIGNA parking fee display.

## Protocol (hardware-verified 2026-12-28)

```
9600 8N1 · frame = ESC(0x1B) 'S'(0x53) <cmd> <b1> <b2> <data…> ESC(0x1B) 'E'(0x45)

cmd bytes:
  'T' (0x54) → display data left-aligned
  'B' (0x42) → display data right-aligned  
  'L' (0x4C) → display fixed text "DESIGNA"   (power-cycle gated!)
  'D' (0x44) → restore boot banner "FEE 01.01" (power-cycle gated!)

b1,b2 are ignored (always sent as 0x00, 0x30 in verified frames).
data bytes are rendered as literal characters on the 10-position dot matrix.
L and D only take effect on a freshly power-cycled display (firmware gates
them behind a post-boot state); T and B work at any time.
```

## Installation

```bash
pip3 install pyserial
chmod +x fee101_demo.py
```

## Usage

### Display text with alignment

```bash
# Left-aligned (T command)
./fee101_demo.py show --align left "12.50"
./fee101_demo.py show --align left "99"

# Right-aligned (B command)
./fee101_demo.py show --align right "999"
./fee101_demo.py show --align right "12345"
```

### Boot banner

```bash
# Restore the default "FEE 01.01" banner (D command)
# ⚠️ Only takes effect on a freshly power-cycled display — see note below
./fee101_demo.py banner
```

### Fixed text

```bash
# Display "DESIGNA" (L command — content argument is ignored)
# ⚠️ Only takes effect on a freshly power-cycled display — see note below
./fee101_demo.py text
./fee101_demo.py text "anything"  # argument ignored, always shows DESIGNA
```

> **⚠️ D/L power-cycle gating (hardware-confirmed 2026-12-28):** the `L` and
> `D` commands only take effect on a freshly power-cycled display. The firmware
> gates them behind a post-boot state; sent mid-session they are inert no matter
> how often they are repeated. `T` and `B` are not gated and work at any time.

### Clear display (blank/reject state)

```bash
# Send invalid command → device blanks display + lights rejection LEDs
./fee101_demo.py clear
```

### Monitor device output

```bash
# Listen for device TX (device is silent in normal operation)
./fee101_demo.py listen --duration 5
```

### Custom port / baud

```bash
./fee101_demo.py --port /dev/ttyUSB1 --baud 9600 show --align left "test"
```

## Examples

```bash
# Show price left-aligned
./fee101_demo.py show --align left "$5.00"

# Show amount due right-aligned  
./fee101_demo.py show --align right "999"

# Cycle through all display modes
./fee101_demo.py banner
sleep 1
./fee101_demo.py text
sleep 1
./fee101_demo.py show --align left "12345"
sleep 1
./fee101_demo.py show --align right "67890"
```

## Notes

- The device has **no TX output** in normal operation (confirmed by extensive listening tests)
- Baud rate is **9600 8N1** (hardware-verified; other rates may blank the display)
- The device **recovers live** from invalid frames — no power-cycle required
- Relay board (if present) is optional; the display can be driven continuously via UART
- The 3 indicator LEDs (by AMOUNT/DUE silkscreen) light steadily when the device is in
  reject/blank state (invalid command received), dark when showing valid content

## Hardware setup

- **Display**: DESIGNA parking fee display with Infineon SAF-C515C-8EM MCU
- **UART**: RS-232 via MAX232 (or direct TTL if you bypass the MAX232)
- **Baud**: 9600 fixed (device firmware never programs its UART BRG; inherits from bootloader)
- **Power**: +12V, GND (only 4 wires: RX, TX, +12V, GND)

## Reverse engineering context

This display was reverse-engineered through:
1. Firmware extraction (32 KiB EEPROM dump)
2. Disassembly (disasm51 + custom analysis tools)
3. Emulation (s51/8051 simulator with UART injection)
4. Hardware testing (webcam oracle + relay power-cycling)

This document is self-contained: the reverse-engineering steps above and the
protocol/behavior notes elsewhere in this README capture the hardware-verified
findings. All commands above have been confirmed against the physical display
(2026-12-28).

## License

Reverse engineering for interoperability / educational purposes.