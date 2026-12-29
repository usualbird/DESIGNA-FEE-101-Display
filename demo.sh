#!/usr/bin/env bash
# FEE 101 Display Demo — quick interactive session

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FEE101="$SCRIPT_DIR/fee101_demo.py"

echo "=== FEE 101 Display Demo ==="
echo
echo "1. Left-aligned text"
"$FEE101" show --align left "12.50"
sleep 1.5

echo "2. Right-aligned text"
"$FEE101" show --align right "999"
sleep 1.5

echo "3. Boot banner (D command)"
"$FEE101" banner
sleep 1.5

echo "4. Fixed text (L command → 'DESIGNA')"
"$FEE101" text
sleep 1.5

echo "5. Blank display (invalid command)"
"$FEE101" clear
sleep 1.5

echo
echo "Demo complete. Display should show valid content or be blanked."
echo "Run './fee101_demo.py --help' for all options."