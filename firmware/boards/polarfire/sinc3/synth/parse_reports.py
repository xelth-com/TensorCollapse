#!/usr/bin/env python3
"""Turn Libero's report artifacts into the sinc3 results table.

Reads synth/reports/<freq>mhz_{resources.rpt,timing_max.xml,synplify.srr} as
copied out by build_sinc3.tcl and prints a compact summary (and writes
synth/reports/summary.txt).
"""

from __future__ import annotations

import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REP = os.path.join(HERE, "reports")

RES_KEYS = ["4LUT", "DFF", "User I/O", "uSRAM", "LSRAM", "Math",
            "H-Chip Global", "PLL"]


def parse_resources(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|", line)
        if m:
            name, used, total, pct = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
            if name in RES_KEYS:
                out[name] = (used, total, pct)
    return out


def parse_timing(path: str) -> dict:
    """Worst register-to-register slack / min period from the multi-corner XML."""
    if not os.path.exists(path):
        return {}
    root = ET.parse(path).getroot()
    best = None

    def rows_of(table):
        hdr = [c.text or "" for c in table.find("header")]
        for row in table.findall("row"):
            cells = [c.text or "" for c in row.findall("cell")]
            if len(cells) == len(hdr):
                yield dict(zip(hdr, cells))

    def walk(node, secname=""):
        nonlocal best
        for child in node:
            if child.tag == "section":
                nm = child.find("name")
                walk(child, nm.text if nm is not None and nm.text else secname)
            elif child.tag == "table" and "Register to Register" in secname:
                for r in rows_of(child):
                    try:
                        slack = float(r.get("Slack (ns)", ""))
                        period = float(r.get("Minimum Period (ns)", ""))
                    except ValueError:
                        continue
                    if best is None or slack < best["slack"]:
                        best = {
                            "slack": slack,
                            "min_period": period,
                            "frm": r.get("From", ""),
                            "to": r.get("To", ""),
                            "corner": r.get("Operating Conditions", ""),
                        }
            else:
                walk(child, secname)

    walk(root)
    return best or {}


def parse_synplify(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    txt = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(
        r"^(\S+)\s+([\d.]+)\s*MHz\s+([\d.]+)\s*MHz\s+([\d.]+)\s+([\d.]+)\s+(-?[\d.]+)",
        txt, re.M)
    if not m:
        return {}
    return {"clock": m.group(1), "req_mhz": float(m.group(2)),
            "est_mhz": float(m.group(3)), "slack": float(m.group(6))}


def main() -> int:
    freqs = sys.argv[1:] or ["100", "200"]
    lines = []
    w = lines.append

    w("sinc3 on MPFS095T-1FCSG325E (PolarFire SoC, FCSG325, speed -1, EXT, 1.0 V)")
    w("OSR=64 -> W=19-bit datapath, 3 integrators + 3 combs, 16-bit output")
    w("")

    any_ok = False
    for f in freqs:
        res = parse_resources(os.path.join(REP, f"{f}mhz_resources.rpt"))
        tim = parse_timing(os.path.join(REP, f"{f}mhz_timing_max.xml"))
        syn = parse_synplify(os.path.join(REP, f"{f}mhz_synplify.srr"))
        if not res and not tim:
            w(f"--- {f} MHz target: NO REPORTS (run did not complete)")
            w("")
            continue
        any_ok = True
        w(f"--- {f} MHz target " + "-" * 46)
        if res:
            w("  resources (post-compile, place & route):")
            for k in RES_KEYS:
                if k in res:
                    used, total, pct = res[k]
                    w(f"      {k:<14} {used:>6} / {total:<7} ({pct}%)")
        if syn:
            w(f"  Synplify Pro estimate : {syn['est_mhz']:.1f} MHz "
              f"(slack {syn['slack']:+.3f} ns vs {syn['req_mhz']:.0f} MHz)")
        if tim:
            fmax = 1000.0 / tim["min_period"] if tim["min_period"] else float("nan")
            verdict = "MET" if tim["slack"] >= 0 else "VIOLATED"
            w(f"  SmartTime post-layout : slack {tim['slack']:+.3f} ns  "
              f"[{verdict}]  worst corner {tim['corner']}")
            w(f"      min period {tim['min_period']:.3f} ns  ->  Fmax {fmax:.1f} MHz")
            w(f"      critical path: {tim['frm']}  ->  {tim['to']}")
        w("")

    out = "\n".join(lines)
    print(out)
    os.makedirs(REP, exist_ok=True)
    with open(os.path.join(REP, "summary.txt"), "w", newline="\n") as fh:
        fh.write(out + "\n")
    return 0 if any_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
