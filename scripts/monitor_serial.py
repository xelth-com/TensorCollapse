#!/usr/bin/env python3
import serial
import time
import sys

def main():
    if len(sys.argv) < 2:
        print("Usage: monitor_serial.py <PORT>")
        sys.exit(1)

    port = sys.argv[1]
    baud = 115200
    timeout = 6  # Listen for 6 seconds

    print(f"[*] Connecting to {port} at {baud} baud...")

    # Retry loop in case esptool hasn't fully released the port yet
    ser = None
    for _ in range(10):
        try:
            ser = serial.Serial(port, baud, timeout=1)
            break
        except Exception:
            time.sleep(0.5)

    if not ser:
        print(f"[-] Could not open {port}.")
        sys.exit(1)

    print("[+] Port opened. Listening for hardware telemetry...\n")

    end_time = time.time() + timeout
    while time.time() < end_time:
        try:
            line = ser.readline()
            if line:
                print("ESP32-C5: " + line.decode('utf-8', errors='replace').strip())
        except serial.SerialException:
            break

    ser.close()
    print("\n[*] Monitoring complete.")

if __name__ == "__main__":
    main()
