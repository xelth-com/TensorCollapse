#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# run_synth.sh -- headless Libero SoC synthesis + place & route for sinc3.
#
#   ./run_synth.sh              # 100 MHz and 200 MHz
#   ./run_synth.sh 100          # just 100 MHz
#
# Everything is scripted; no GUI. Artifacts land in synth/reports/.
# ---------------------------------------------------------------------------
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

LIBERO_BIN="${LIBERO_BIN:-C:/Microchip/Libero_SoC_2026.1/Libero_SoC/Designer/bin}"
LICFILE="${MSCC_LICENSE_FILE:-C:\\Users\\Dmytro\\flexlm\\License.dat}"

# Uncounted node-locked license -> read straight from the file, no daemon.
export LM_LICENSE_FILE="${LM_LICENSE_FILE:-$LICFILE}"
export SNPSLMD_LICENSE_FILE="${SNPSLMD_LICENSE_FILE:-$LICFILE}"
export SALT_LICENSE_SERVER="${SALT_LICENSE_SERVER:-$LICFILE}"
export MGLS_LICENSE_FILE="${MGLS_LICENSE_FILE:-$LICFILE}"

PY="${PYTHON:-python}"
FREQS=("$@")
[ ${#FREQS[@]} -eq 0 ] && FREQS=(100 200)

mkdir -p reports
rc=0
for F in "${FREQS[@]}"; do
    echo "=============================================================="
    echo " Libero flow: sinc3 @ ${F} MHz -> MPFS095T-1FCSG325E"
    echo "=============================================================="
    rm -rf "work_${F}mhz"
    LOG="reports/${F}mhz_libero.log"
    # libero.exe always exits 0 -- the "### DONE" marker is the real status.
    "$LIBERO_BIN/libero.exe" SCRIPT:build_sinc3.tcl SCRIPT_ARGS:"$F" > "$LOG" 2>&1
    tail -2 "$LOG"
    if grep -q '### DONE .* pnr=OK' "$LOG"; then
        echo "  -> synthesis + P&R completed"
    elif grep -q '### SYNTHESIZE OK' "$LOG"; then
        echo "  -> synthesis OK, PLACEROUTE FAILED (see $LOG)"; rc=1
    else
        echo "  -> FLOW FAILED (see $LOG)"; rc=1
    fi
done

echo
"$PY" parse_reports.py "${FREQS[@]}"
exit $rc
