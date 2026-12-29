# cli_demo — FEE 101 Display Controller

Clean, minimal tools for driving the DESIGNA parking fee display over UART.

## Quick start

```bash
# Install dependency
pip3 install pyserial

# Make scripts executable
chmod +x fee101_demo.py demo.sh repl.py clock_display.py

# Try it
./fee101_demo.py show --align left "12.50"
./demo.sh
./repl.py
./clock_display.py            # HH:MM AM/PM (default port /dev/ttyUSB0)
./clock_display.py --seconds  # HH:MM:SS
```

## Files

- **fee101_demo.py** — main CLI with subcommands (show, banner, text, clear, listen)
- **demo.sh** — scripted demo cycling through all display modes
- **repl.py** — interactive REPL for line-by-line commands
- **clock_display.py** — live clock showing the current time on the display
- **README.md** — full documentation

## Protocol summary

```
9600 8N1 · frame = ESC(0x1B) 'S'(0x53) <cmd> <b1> <b2> <data…> ESC(0x1B) 'E'(0x45)

Commands:
  T → left-aligned text
  B → right-aligned text
  L → fixed "DESIGNA"
  D → boot banner "FEE 01.01"
```

## clock_display.py

Live clock that shows the current time on the display via the T (left-align) command.
Refreshes once per second and only re-sends when the displayed time changes.

```bash
./clock_display.py             # default /dev/ttyUSB0, 12-hour "h:MM AM"
./clock_display.py --seconds   # "HH:MM:SS"
./clock_display.py /dev/ttyUSB1
```

## Notes

See README.md for the full hardware-verified protocol, command behavior,
gating caveats (L/D power-cycle gating), and reverse-engineering context.
This folder is self-contained — no files outside `cli_demo/` are required.
