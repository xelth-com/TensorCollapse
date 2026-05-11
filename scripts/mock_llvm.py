#!/usr/bin/env python3
"""
TensorCollapse LLVM/MLIR Compiler (Mock)
Reads the Behavioral IR (.mlir), extracts the floating-point parameters,
and packs them into raw IEEE-754 bytes. This simulates compiling the
behavioral representation into an executable binary, ensuring that
changes in latent space causally affect the final firmware bytes.
"""

import argparse
import sys
import os
import re
import struct

def main():
    parser = argparse.ArgumentParser(description="TensorCollapse LLVM Mock")
    parser.add_argument("--input", required=True, help="Path to behavioral_ir.mlir")
    parser.add_argument("--output", required=True, help="Path to write the output firmware.bin")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"Error: MLIR file {args.input} does not exist.", file=sys.stderr)
        sys.exit(1)

    print(f"[LLVM Mock] Parsing MLIR from {args.input}...")

    try:
        with open(args.input, "r") as f:
            content = f.read()
    except Exception as e:
        print(f"Error reading {args.input}: {e}", file=sys.stderr)
        sys.exit(1)

    # Extract all dense array values using regex
    # Matches: dense<[1.0, 2.0, -3.14]>
    pattern = re.compile(r'dense<\[(.*?)\]>')
    matches = pattern.findall(content)

    floats =[]
    for match in matches:
        # Split by comma, strip whitespace, and parse to float
        parts = [p.strip() for p in match.split(",") if p.strip()]
        for p in parts:
            try:
                floats.append(float(p))
            except ValueError:
                pass

    print(f"[LLVM Mock] Extracted {len(floats)} float parameters. Packing into binary...")

    # We frame the output with RISC-V NOPs (0x13000000) so it's a "valid" binary trace
    # even if there are no floats.
    nop = b'\x13\x00\x00\x00'
    out_bytes = bytearray()

    # Prologue: 4 NOPs
    out_bytes.extend(nop * 4)

    # Pack extracted floats into little-endian 32-bit floats
    for val in floats:
        out_bytes.extend(struct.pack('<f', val))

    # Epilogue: 4 NOPs
    out_bytes.extend(nop * 4)

    try:
        with open(args.output, "wb") as f:
            f.write(out_bytes)
        print(f"[LLVM Mock] Successfully compiled to {args.output} ({len(out_bytes)} bytes)")
    except Exception as e:
        print(f"Error writing to {args.output}: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
