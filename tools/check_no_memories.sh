#!/bin/bash
# Fails if synthesis would infer any memory, ROM, dynamic shift or latch. Run before every hardening run.
# Needs yosys or yowasp-yosys.
set -e
cd "$(dirname "$0")/.."
YOSYS=$(command -v yosys || command -v yowasp-yosys)
LOG=$(mktemp)
$YOSYS -p "read_verilog src/geb_round.v src/project.v; hierarchy -top tt_um_mealycpp_geb; proc; opt; memory -nomap; flatten; opt; stat" > "$LOG" 2>&1
STAT=$(awk '/Number of cells/{f=1} f' "$LOG")
if echo "$STAT" | grep -E '\$mem|\$memrd|\$memwr|\$shiftx|\$shift |\$dlatch|\$adlatch|\$sr '; then
  echo "FAIL: memory, dynamic shift or latch cells found"; exit 1
fi
echo "$STAT" | grep -E "Number of cells|dff|sdff" | sed 's/^ *//'
echo "OK: no memories, no dynamic shifts, no latches"
