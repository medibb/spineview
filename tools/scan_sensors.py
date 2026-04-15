#!/usr/bin/env python3
"""
Movella DOT BLE Scanner
=======================
Scans for nearby Movella DOT sensors and prints their MAC addresses.
Sensors should be powered on (LED blinking) before scanning.

Usage:
    python scan_sensors.py
    python scan_sensors.py --timeout 15
"""

import asyncio
import argparse
import sys


async def scan_for_dots(timeout=10):
    """Scan for Movella DOT sensors via BLE."""
    try:
        from bleak import BleakScanner
    except ImportError:
        print("Error: 'bleak' package required. Install with: pip install bleak")
        sys.exit(1)

    print(f"Scanning for BLE devices ({timeout} seconds)...")
    print("Make sure Movella DOT sensors are powered ON (LED should be blinking).\n")

    # bleak 2.x returns (device, advertisement_data) tuples
    discovered = {}

    def detection_callback(device, adv_data):
        discovered[device.address] = (device, adv_data)

    scanner = BleakScanner(detection_callback=detection_callback)
    await scanner.start()
    await asyncio.sleep(timeout)
    await scanner.stop()

    # Process results
    dot_devices = []
    all_devices = []

    for addr, (device, adv_data) in discovered.items():
        name = device.name or adv_data.local_name or "(unknown)"
        rssi = adv_data.rssi if adv_data else -999
        all_devices.append((addr, name, rssi))

        # Movella DOT typically advertises as "Movella DOT" or "Xsens DOT"
        if name and ("dot" in name.lower() or "xsens" in name.lower() or "movella" in name.lower()):
            dot_devices.append((addr, name, rssi))

    # Print results
    if dot_devices:
        print(f"{'='*60}")
        print(f"  Found {len(dot_devices)} Movella DOT sensor(s)!")
        print(f"{'='*60}")
        for addr, name, rssi in sorted(dot_devices, key=lambda x: x[2], reverse=True):
            signal = "Strong" if rssi > -60 else "Medium" if rssi > -80 else "Weak"
            print(f"  {name}")
            print(f"    MAC:    {addr}")
            print(f"    RSSI:   {rssi} dBm ({signal})")
            print()

        if len(dot_devices) >= 2:
            print("Ready to connect! Use these MAC addresses with dot_collector.py:")
            addrs = [d[0] for d in sorted(dot_devices, key=lambda x: x[1])]
            print(f'  python dot_collector.py --server http://localhost:8000 \\')
            print(f'      --spine-mac {addrs[0]} \\')
            print(f'      --pelvis-mac {addrs[1]}')
        elif len(dot_devices) == 1:
            print("Only 1 sensor found. Need 2 sensors (spine + pelvis).")
            print("Make sure the second sensor is powered on.")
    else:
        print("No Movella DOT sensors found.\n")
        print("Troubleshooting:")
        print("  1. Make sure sensors are powered ON (press button, LED blinks)")
        print("  2. Sensors should NOT be connected to another device (phone/tablet)")
        print("  3. Keep sensors within 2 meters of your PC")
        print("  4. Check Windows Bluetooth is enabled")
        print("  5. Try increasing scan timeout: python scan_sensors.py --timeout 20")

    # Show all BLE devices found for debugging
    print(f"\n--- All BLE devices found ({len(all_devices)} total) ---")
    for addr, name, rssi in sorted(all_devices, key=lambda x: x[2], reverse=True):
        print(f"  {addr}  RSSI={rssi:4d}  {name}")


def main():
    parser = argparse.ArgumentParser(description='Scan for Movella DOT BLE sensors')
    parser.add_argument('--timeout', type=int, default=10, help='Scan timeout in seconds (default: 10)')
    args = parser.parse_args()

    asyncio.run(scan_for_dots(args.timeout))


if __name__ == '__main__':
    main()
