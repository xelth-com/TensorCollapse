#!/usr/bin/env python3
"""
TensorCollapse fleet probe - non-destructive COM port identification.

COM numbers shift on this machine every time boards are re-plugged, so nothing
in the fleet may hard-code them. This walks the serial ports, works out what is
on each one WITHOUT disturbing it, and prints a port map.

Safety rules this script obeys:

  * Bluetooth virtual ports are recognized from their hardware id and never
    opened at all (opening one can take seconds and wake a paired device).
  * Ports are opened with DTR and RTS deasserted BEFORE the open, so the
    classic ESP auto-reset circuit (and the USB-Serial-JTAG equivalent) is not
    triggered. Identification is pure listening.
  * A port already held by another process (a monitor, a running wifi_sim
    session) raises on open; that is reported as `busy` and skipped, never
    retried or forced.
  * `esptool chip-id` is the only way to tell an ESP32-C5 from an ESP32-S31
    when a board is silent, but it RESETS the board. It is therefore opt-in
    (`--chip-id`) and refuses any port whose banner looks like the Korvo
    running `wifi_sim`, plus anything listed in `--protect`.

Usage:
  python scripts/probe_fleet.py                       # passive map
  python scripts/probe_fleet.py --seconds 4           # listen longer
  python scripts/probe_fleet.py --chip-id             # also reset+ID silent ESP ports
  python scripts/probe_fleet.py --json                # machine-readable
  python scripts/probe_fleet.py --selftest            # no hardware
"""

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from observer_fw import ESPTOOL

DEFAULT_BAUD = 115200
DEFAULT_SECONDS = 2.5

# USB VID/PID -> what the bridge is. The VID alone does not identify the CHIP:
# 303a:1001 is the USB-Serial-JTAG built into every modern Espressif part.
USB_IDS = {
    (0x303A, 0x1001): "espressif-usb-serial-jtag",
    (0x303A, 0x0002): "espressif-usb-otg",
    (0x10C4, 0xEA60): "cp210x-uart-bridge",
    (0x10C4, 0xEA70): "cp210x-uart-bridge",
    (0x1A86, 0x7523): "ch340-uart-bridge",
    (0x1A86, 0x55D4): "ch9102-uart-bridge",
    (0x0403, 0x6001): "ftdi-uart-bridge",
    (0x0403, 0x6010): "ftdi-uart-bridge",
}
ESP_LIKELY_BRIDGES = set(USB_IDS.values()) - {"espressif-usb-otg"}

# Banner -> role. Ordered: the first match wins, so protected roles come first.
BANNER_RULES = [
    ("korvo-wifi_sim", re.compile(r"WIFI_SIM_BOOT|wifi_sim-\d|\bwifi_sim\b|\"dev\":\"korvo")),
    ("tc-observer", re.compile(r"TENSOR COLLAPSE OBSERVER|\"role\":\"observer\"|TCOBS")),
    ("tc-dut", re.compile(r"TENSOR COLLAPSE DUT|\"role\":\"dut\"")),
    ("tc-behavior", re.compile(r"TC_BEHAVIOR|TC_TICK")),
    ("tc-inbody-responder", re.compile(r"TC_RESPONDER|INBODY")),
    ("esp-rom-bootloader", re.compile(r"ets [A-Z][a-z]{2} +\d|rst:0x\d+ \(|boot:0x")),
]
# Roles that must never be reset, flashed, or poked.
PROTECTED_ROLES = {"korvo-wifi_sim"}


def classify_banner(text):
    for role, rx in BANNER_RULES:
        if rx.search(text):
            return role
    return None


def list_ports():
    """Returns raw pyserial port records, sorted by COM number where possible."""
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        sys.exit("[-] pyserial not installed. pip install pyserial")

    def key(p):
        m = re.search(r"(\d+)$", p.device)
        return (0, int(m.group(1))) if m else (1, p.device)

    return sorted(lp.comports(), key=key)


def is_bluetooth(port):
    hwid = (port.hwid or "").upper()
    desc = (port.description or "").upper()
    return "BTHENUM" in hwid or "BLUETOOTH" in desc or "BLUETOOTH" in hwid


def open_no_reset(device, baud=DEFAULT_BAUD, timeout=0.2):
    """Opens a serial port WITHOUT asserting DTR/RTS.

    Both lines are deasserted before `open()`, so pyserial applies them as the
    port comes up and the board never sees the EN/BOOT pulse that the classic
    ESP auto-reset circuit (and the USB-Serial-JTAG equivalent) derives from
    them. Every read of a running board in this repo must go through here:
    a stray reset would silently revert a DUT to its compiled-in schema.
    """
    import serial

    ser = serial.Serial()
    ser.port = device
    ser.baudrate = baud
    ser.timeout = timeout
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


def is_busy_error(exc):
    msg = str(exc)
    return (
        "PermissionError" in msg
        or "Access is denied" in msg
        or "could not open" in msg
        or "Zugriff verweigert" in msg
    )


def listen(device, seconds=DEFAULT_SECONDS, baud=DEFAULT_BAUD):
    """Opens a port read-only WITHOUT asserting DTR/RTS and returns
    (status, captured_text). status is 'ok', 'busy', or 'error:<msg>'."""
    import time

    try:
        ser = open_no_reset(device, baud=baud)
    except Exception as exc:  # PermissionError / SerialException
        if is_busy_error(exc):
            return "busy", ""
        return f"error:{str(exc).splitlines()[0][:80]}", ""

    chunks, end = [], time.time() + seconds
    try:
        while time.time() < end:
            data = ser.read(512)
            if data:
                chunks.append(data.decode("utf-8", errors="replace"))
    except Exception as exc:
        return f"error:{str(exc).splitlines()[0][:80]}", "".join(chunks)
    finally:
        try:
            ser.close()
        except Exception:
            pass
    return "ok", "".join(chunks)


def chip_id(device, timeout=25):
    """Runs `esptool chip-id`. RESETS THE BOARD. Returns a chip name or None."""
    for spelling in ("chip-id", "chip_id"):
        try:
            res = subprocess.run(
                [ESPTOOL, "--port", device, spelling],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None
        blob = (res.stdout or "") + (res.stderr or "")
        m = re.search(r"Detecting chip type\.\.\.\s*(ESP32[-\w]*)", blob) or re.search(
            r"Chip is (ESP32[-\w]*)", blob
        )
        if m:
            return m.group(1)
        if "No such command" not in blob:
            return None
    return None


def summarize(text, max_lines=3):
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-max_lines:] if lines else []


def probe(seconds=DEFAULT_SECONDS, use_chip_id=False, protect=()):
    protect = {p.upper() for p in protect}
    results = []
    for p in list_ports():
        rec = {
            "port": p.device,
            "description": p.description,
            "hwid": p.hwid,
            "vid": p.vid,
            "pid": p.pid,
            "serial_number": p.serial_number,
            "bridge": USB_IDS.get((p.vid, p.pid)) if p.vid else None,
            "role": None,
            "chip": None,
            "status": None,
            "banner": [],
            "protected": p.device.upper() in protect,
        }

        if is_bluetooth(p):
            rec["role"] = "bluetooth-spp"
            rec["status"] = "skipped-not-opened"
            results.append(rec)
            continue

        status, text = listen(p.device, seconds=seconds)
        rec["status"] = status
        rec["banner"] = summarize(text)
        if status == "ok":
            rec["role"] = classify_banner(text) or ("silent" if not text.strip() else "unknown")
        elif status == "busy":
            rec["role"] = "busy-in-use"

        if rec["role"] in PROTECTED_ROLES:
            rec["protected"] = True

        if use_chip_id and not rec["protected"] and rec["status"] == "ok":
            if rec["role"] in (None, "silent", "unknown", "esp-rom-bootloader") and (
                rec["bridge"] in ESP_LIKELY_BRIDGES
            ):
                rec["chip"] = chip_id(p.device)
        results.append(rec)
    return results


def render(results):
    if not results:
        return "No serial ports found."
    w_port = max(4, max(len(r["port"]) for r in results))
    w_role = max(4, max(len(str(r["role"])) for r in results))
    w_br = max(6, max(len(str(r["bridge"])) for r in results))
    head = f"{'PORT':<{w_port}}  {'ROLE':<{w_role}}  {'BRIDGE':<{w_br}}  {'CHIP':<10}  STATUS"
    out = [head, "-" * len(head)]
    for r in results:
        mark = " [PROTECTED]" if r["protected"] else ""
        out.append(
            f"{r['port']:<{w_port}}  {str(r['role']):<{w_role}}  {str(r['bridge']):<{w_br}}  "
            f"{str(r['chip'] or '-'):<10}  {r['status']}{mark}"
        )
        for ln in r["banner"]:
            out.append(f"{'':<{w_port}}    | {ln[:100]}")
    return "\n".join(out)


def candidates(results):
    """Ports that are plausibly an idle ESP32-C5 available for the loop."""
    ok = []
    for r in results:
        if r["protected"] or r["status"] != "ok":
            continue
        if r["role"] in PROTECTED_ROLES or r["role"] == "bluetooth-spp":
            continue
        if r["bridge"] not in ESP_LIKELY_BRIDGES:
            continue
        if r["chip"] and "C5" not in r["chip"].upper():
            continue
        ok.append(r["port"])
    return ok


def selftest():
    assert classify_banner("I (312) wifi_sim: WIFI_SIM_BOOT fw=wifi_sim-1.0.0") == "korvo-wifi_sim"
    assert classify_banner('{"type":"hello","dev":"korvo-1","fw":"wifi_sim-1.0.0"}') == "korvo-wifi_sim"
    assert classify_banner(">>> TENSOR COLLAPSE OBSERVER (2-BOARD) <<<") == "tc-observer"
    assert classify_banner('TC_ROLE {"role":"dut","out_pin":"GPIO4"}') == "tc-dut"
    assert classify_banner('TCOBS {"period_ms":500}') == "tc-observer"
    assert classify_banner("rst:0x1 (POWERON_RESET),boot:0x3") == "esp-rom-bootloader"
    assert classify_banner("hello world") is None
    # wifi_sim must win even when a TC-looking token is in the same buffer.
    assert classify_banner("wifi_sim: cmd <- TC_TICK") == "korvo-wifi_sim"

    class P:
        def __init__(self, dev, hwid, desc="", vid=None, pid=None):
            self.device, self.hwid, self.description = dev, hwid, desc
            self.vid, self.pid, self.serial_number = vid, pid, None

    assert is_bluetooth(P("COM15", "BTHENUM\\{0000...}"))
    assert not is_bluetooth(P("COM6", "USB VID:PID=303A:1001", "USB Serial Device", 0x303A, 0x1001))

    rows = [
        {"port": "COM6", "role": "silent", "bridge": "espressif-usb-serial-jtag", "chip": "ESP32-C5",
         "status": "ok", "banner": [], "protected": False},
        {"port": "COM8", "role": "korvo-wifi_sim", "bridge": "cp210x-uart-bridge", "chip": None,
         "status": "ok", "banner": [], "protected": True},
        {"port": "COM15", "role": "bluetooth-spp", "bridge": None, "chip": None,
         "status": "skipped-not-opened", "banner": [], "protected": False},
        {"port": "COM9", "role": "busy-in-use", "bridge": "cp210x-uart-bridge", "chip": None,
         "status": "busy", "banner": [], "protected": False},
    ]
    assert candidates(rows) == ["COM6"], candidates(rows)
    assert "COM6" in render(rows)
    print("PROBE_FLEET_SELFTEST_OK: banner rules, bluetooth guard, candidate filter all pass.")


def main():
    ap = argparse.ArgumentParser(description="Non-destructive fleet COM port map.")
    ap.add_argument("--seconds", type=float, default=DEFAULT_SECONDS,
                    help="passive listen window per port")
    ap.add_argument("--chip-id", action="store_true",
                    help="RESETS silent ESP-looking boards to read their chip type")
    ap.add_argument("--protect", action="append", default=[],
                    help="port never to touch (repeatable)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    results = probe(seconds=args.seconds, use_chip_id=args.chip_id, protect=args.protect)
    if args.json:
        print(json.dumps({"ports": results, "candidates": candidates(results)}, indent=2))
        return

    print(render(results))
    cands = candidates(results)
    print()
    if cands:
        print(f"[+] Idle ESP-looking candidates for the observer loop: {', '.join(cands)}")
        if len(cands) >= 2:
            print(f"    python scripts/run_observer_loop.py --dut {cands[0]} --observer {cands[1]}")
    else:
        print("[-] No idle ESP boards found. Connect the two ESP32-C5 devkits and re-run.")
    protected = [r["port"] for r in results if r["protected"]]
    if protected:
        print(f"[!] Protected (never flashed by these scripts): {', '.join(protected)}")


if __name__ == "__main__":
    main()
