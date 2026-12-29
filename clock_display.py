#!/usr/bin/env python3
"""
clock_display.py - Display current time on DESIGNA parking fee display

Connects to /dev/ttyUSB0 at 9600 baud and updates the display with the
current time. By default shows HH:MM; use --seconds for HH:MM:SS.

Usage:
  clock_display.py [--seconds] [PORT]
"""

import sys
import time
from datetime import datetime

try:
    import serial
except ImportError:
    sys.exit("pyserial is required: pip3 install --user --break-system-packages pyserial")


def send_time_frame(port, baud, text):
    """Send a T (left-align) command frame to display the given text."""
    # Frame format: ESC(0x1B) 'S'(0x53) 'T'(0x54) 0x00 0x30 <data> ESC(0x1B) 'E'(0x45)
    frame = bytes([0x1B, 0x53, 0x54, 0x00, 0x30]) + text.encode('ascii') + bytes([0x1B, 0x45])
    
    port.write(frame)
    port.flush()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    port_name = args[0] if args else "/dev/ttyUSB0"
    show_seconds = "--seconds" in sys.argv
    baud = 9600
    
    print(f"Connecting to {port_name} at {baud} baud...")
    print("Press Ctrl+C to exit")
    
    try:
        ser = serial.Serial(
            port=port_name,
            baudrate=baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.1,
            write_timeout=1.0,
            dsrdtr=False,
            rtscts=False,
            xonxoff=False
        )
        
        fmt = "%H:%M:%S" if show_seconds else "%l:%M %p"
        print(f"Connected! Displaying time in {fmt} format (Ctrl+C to stop)...")
        
        last = None
        while True:
            time_str = datetime.now().strftime(fmt)
            # Note: the firmware has NO partial-refresh command — every T frame
            # rewrites the whole 10-position display buffer (XRAM 0x8497+) and
            # the device's own Timer-0 ISR continuously rescans all digits anyway.
            # So we just skip sending when nothing changed.
            if time_str != last:
                send_time_frame(ser, baud, time_str)
                last = time_str
            time.sleep(1.0)
            
    except KeyboardInterrupt:
        print("\nStopped by user")
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
    finally:
        if 'ser' in locals():
            ser.close()


if __name__ == "__main__":
    main()
