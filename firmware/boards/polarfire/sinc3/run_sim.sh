#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# run_sim.sh -- headless RTL-vs-golden regression for the sinc3 decimator.
#
#   1. python golden/sinc3_model.py selftest   (model sanity: DC/droop/SNR)
#      python golden/cic_closed_form.py        (model vs the analytic CIC
#                                               transfer function -- proves the
#                                               ORACLE, not just the RTL)
#   2. python golden/sinc3_model.py gen        (write vectors/*_stimulus.txt
#                                               and vectors/*_golden_out.txt)
#   3. vlog rtl + tb, then one vsim -c per case -> vectors/*_rtl_out.txt
#   4. python golden/sinc3_model.py compare    (bit-exact diff)
#
# Usage:  ./run_sim.sh [--sim questa|modelsim] [--keep]
#
# Runs on Windows under Git Bash / MSYS as well as on Linux.
# ---------------------------------------------------------------------------
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

LIBERO="${LIBERO_ROOT:-C:/Microchip/Libero_SoC_2026.1/Libero_SoC}"
LICFILE="${MSCC_LICENSE_FILE:-C:\\Users\\Dmytro\\flexlm\\License.dat}"

SIM=questa
KEEP=0
while [ $# -gt 0 ]; do
    case "$1" in
        --sim)  SIM="$2"; shift 2 ;;
        --keep) KEEP=1; shift ;;
        *) echo "unknown arg: $1"; exit 2 ;;
    esac
done

case "$SIM" in
    questa)   SIMBIN="$LIBERO/QuestaSim_Pro/win64" ;;
    modelsim) SIMBIN="$LIBERO/ModelSim_Pro/win32acoem" ;;
    *) echo "--sim must be questa or modelsim"; exit 2 ;;
esac
[ -x "$SIMBIN/vsim.exe" ] || SIMBIN="${SIMBIN%/win64}/linux_x86_64"

# --- licensing -------------------------------------------------------------
# Uncounted node-locked license: NO lmgrd/actlmgrd/saltd daemon is needed,
# the tools read the .dat file directly. Questa 2025.3 (Siemens SALT) reads
# SALT_LICENSE_SERVER; older Mentor flows read MGLS_LICENSE_FILE; Libero and
# Synplify read LM_LICENSE_FILE / SNPSLMD_LICENSE_FILE.
export LM_LICENSE_FILE="${LM_LICENSE_FILE:-$LICFILE}"
export SNPSLMD_LICENSE_FILE="${SNPSLMD_LICENSE_FILE:-$LICFILE}"
export MGLS_LICENSE_FILE="${MGLS_LICENSE_FILE:-$LICFILE}"
export SALT_LICENSE_SERVER="${SALT_LICENSE_SERVER:-$LICFILE}"

PY="${PYTHON:-python}"
VLIB="$SIMBIN/vlib"
VLOG="$SIMBIN/vlog"
VSIM="$SIMBIN/vsim"

echo "=============================================================="
echo " sinc3 regression"
echo "   simulator : $SIM  ($SIMBIN)"
echo "   license   : $LICFILE"
echo "=============================================================="

# --- 1. golden model self-test --------------------------------------------
echo
echo "--- [1/4] golden model self-test"
"$PY" golden/sinc3_model.py selftest || { echo "GOLDEN SELFTEST FAILED"; exit 1; }
echo
echo "--- [1b/4] golden model vs closed-form CIC transfer function"
"$PY" golden/cic_closed_form.py || { echo "CIC CLOSED-FORM CHECK FAILED"; exit 1; }

# --- 2. vectors ------------------------------------------------------------
echo
echo "--- [2/4] generating vectors"
rm -f vectors/*_rtl_out.txt
"$PY" golden/sinc3_model.py gen || exit 1

# --- 3. simulate -----------------------------------------------------------
echo
echo "--- [3/4] compiling + simulating"
rm -rf sim/work sim/transcript
mkdir -p sim
( cd sim && "$VLIB" work >/dev/null ) || exit 1

"$VLOG" -work sim/work rtl/sinc3.v tb/tb_sinc3.v > sim/vlog.log 2>&1
if [ $? -ne 0 ]; then cat sim/vlog.log; echo "VLOG FAILED"; exit 1; fi
grep -E '^(-- Compiling|Errors:)' sim/vlog.log | sed 's/^/    /'

rc=0
while read -r NAME OSR NBITS NOUT; do
    [ -z "${NAME:-}" ] && continue
    # exercise the DIN_VALID gating on a couple of cases: identical output
    # must come out with random idle cycles inserted between input bits
    GAPS=0
    case "$NAME" in prbs|osr32_dc) GAPS=2 ;; esac

    printf '    %-14s OSR=%-4s gaps=%s ... ' "$NAME" "$OSR" "$GAPS"
    LOG="sim/${NAME}.log"
    "$VSIM" -c -quiet -work sim/work \
            -GOSR="$OSR" \
            "+CASE=$NAME" "+VECDIR=vectors" "+GAPS=$GAPS" \
            -do "run -all; quit -f" \
            tb_sinc3 > "$LOG" 2>&1
    if grep -qiE '^# \*\* (Error|Fatal)|FATAL' "$LOG"; then
        echo "SIM ERROR (see $LOG)"; rc=1
    else
        echo "$(grep -o 'in=[0-9]* out=[0-9]*' "$LOG" | head -1)"
    fi
done < vectors/cases.txt
[ $rc -ne 0 ] && { echo "SIMULATION FAILED"; exit 1; }

# --- 4. bit-exact compare --------------------------------------------------
echo
echo "--- [4/4] bit-exact compare RTL vs golden"
"$PY" golden/sinc3_model.py compare
rc=$?

[ $KEEP -eq 0 ] && rm -rf sim/work

echo
if [ $rc -eq 0 ]; then
    echo "=============================================================="
    echo " SINC3_SIM_OK  --  RTL is bit-exact against the golden model"
    echo "=============================================================="
else
    echo "=============================================================="
    echo " SINC3_SIM_FAIL"
    echo "=============================================================="
fi
exit $rc
